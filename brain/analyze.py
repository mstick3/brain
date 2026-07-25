"""Анализ транскрипта через Claude (Anthropic API)."""
import json
import re

import anthropic

from . import config

MAX_TRANSCRIPT_CHARS = 700_000  # ~175K токенов, с запасом до 1M контекста

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "theses": {"type": "array", "items": {"type": "string"}},
        "quotes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "timecode": {"type": "string"},
                },
                "required": ["text", "timecode"],
                "additionalProperties": False,
            },
        },
        "personal_ideas": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "tags", "summary", "theses", "quotes", "personal_ideas"],
    "additionalProperties": False,
}

_LANG_RULES = {
    "ru": (
        "- Весь текст ответа (title, summary, theses, personal_ideas) — НА РУССКОМ ЯЗЫКЕ, "
        "даже если транскрипт на другом языке.\n"
        '- "quotes": текст цитаты давай НА ЯЗЫКЕ ОРИГИНАЛА (как в транскрипте), а если оригинал '
        "не на русском — сразу после цитаты добавь русский перевод в скобках: "
        '"Original quote text (перевод: русский перевод)".'
    ),
    "en": (
        "- Write the entire response (title, summary, theses, personal_ideas) IN ENGLISH, "
        "even if the transcript is in another language.\n"
        '- "quotes": keep the quote text in the ORIGINAL language of the transcript; if the original '
        'is not English, append an English translation in parentheses: "Original quote (translation: ...)".'
    ),
}


def analysis_system(lang: str) -> str:
    return f"""Ты — аналитик личной базы знаний. Твой пользователь учится и строит свои проекты; его профиль приложен к запросу — опирайся на него. Ты получаешь транскрипт видео/подкаста (с таймкодами в квадратных скобках) и возвращаешь СТРОГО JSON без каких-либо пояснений вокруг.

Правила языка:
{_LANG_RULES[lang]}

Правила анализа:
- "title": краткое содержательное название заметки (не копируй кликбейтный заголовок видео, передай суть).
- "tags": 3-7 тегов латиницей в нижнем регистре через дефис (например: ai, startups, ios-dev, product, career).
- "summary": суть видео в 3-5 предложениях. Что главное сказал автор, к чему пришёл.
- "theses": 7-12 ключевых тезисов. КАЖДЫЙ тезис — конкретная мысль автора с деталями (цифры, названия, механизмы), а не вода вроде "автор говорит о важности ИИ". Плохо: "Обсуждается будущее программирования". Хорошо: "Автор считает, что через 2-3 года 80% кода будут писать агенты, а роль разработчика сместится к постановке задач и ревью".
- "quotes": 3-5 самых сильных цитат с таймкодами. "timecode" бери из ближайшей метки [MM:SS] или [H:MM:SS] в транскрипте перед цитатой.
- "personal_ideas": 2-5 идей ЛИЧНО для пользователя — только реальные пересечения услышанного с его профилем (его проект, его стек, его цели). Если пересечений мало — верни меньше идей, не выдумывай. Каждая идея — конкретное действие или эксперимент, а не "подумать о...".

Отвечай только валидным JSON по заданной схеме."""


# Накопительный учёт токенов за процесс (для оценки стоимости прогонов)
USAGE = {"input_tokens": 0, "output_tokens": 0, "requests": 0}
# Цены claude-sonnet-4-6 — для устаревшего usage_cost_usd() (бэкфилл-скрипты)
PRICE_INPUT_PER_M = 3.0
PRICE_OUTPUT_PER_M = 15.0


def _track_usage(response, model: str) -> None:
    try:
        USAGE["input_tokens"] += response.usage.input_tokens
        USAGE["output_tokens"] += response.usage.output_tokens
        USAGE["requests"] += 1
    except Exception:
        pass
    # Персистентный учёт по дням и моделям (для /status и brain model) — межпроцессный, best-effort
    try:
        import datetime as dt

        from .tasks import _load_state, _save_state

        state = _load_state()
        by_day = state.setdefault("api_usage_by_day", {})
        day = dt.date.today().isoformat()
        rec = by_day.setdefault(day, {"in": 0, "out": 0})
        rec["in"] += response.usage.input_tokens
        rec["out"] += response.usage.output_tokens
        per_model = rec.setdefault("models", {}).setdefault(model, {"in": 0, "out": 0})
        per_model["in"] += response.usage.input_tokens
        per_model["out"] += response.usage.output_tokens
        for key in sorted(by_day)[:-7]:
            del by_day[key]
        _save_state(state)
    except Exception:
        pass


def usage_cost_usd() -> float:
    return (
        USAGE["input_tokens"] * PRICE_INPUT_PER_M / 1e6
        + USAGE["output_tokens"] * PRICE_OUTPUT_PER_M / 1e6
    )


def day_cost_usd(day_record: dict) -> float:
    """Стоимость дня из записи api_usage_by_day с учётом раскладки по моделям.

    Токены без атрибуции по модели (старые записи или прогоны до апгрейда)
    считаются по ценам MODEL_FAST."""
    models = day_record.get("models") or {}
    total = 0.0
    attributed_in = attributed_out = 0
    for model, rec in models.items():
        pin, pout = config.MODEL_PRICES.get(model, config.MODEL_PRICES[config.MODEL_FAST])
        total += rec.get("in", 0) * pin / 1e6 + rec.get("out", 0) * pout / 1e6
        attributed_in += rec.get("in", 0)
        attributed_out += rec.get("out", 0)
    rest_in = max(0, day_record.get("in", 0) - attributed_in)
    rest_out = max(0, day_record.get("out", 0) - attributed_out)
    pin, pout = config.MODEL_PRICES[config.MODEL_FAST]
    return total + rest_in * pin / 1e6 + rest_out * pout / 1e6


def _client() -> anthropic.Anthropic:
    config.require_api_key()
    return anthropic.Anthropic()


def _extract_json(text: str) -> dict:
    """Достаёт JSON из ответа, даже если модель обернула его в ```json ... ```."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    if not text.startswith("{"):
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1:
            raise ValueError(f"В ответе модели нет JSON: {text[:200]}")
        text = text[start : end + 1]
    return json.loads(text)


# У Fable 5 thinking всегда включён и его токены считаются в max_tokens —
# маленький лимит съедается размышлением до первого символа ответа.
SMART_MIN_MAX_TOKENS = 16000
RETRY_MAX_TOKENS_CAP = 32000


def _smart_floor(max_tokens: int, model: str) -> int:
    if model == config.MODEL_SMART:
        return max(max_tokens, SMART_MIN_MAX_TOKENS)
    return max_tokens


# Выше этого лимита SDK требует streaming («operations that may take longer than 10 minutes»)
STREAM_FROM_MAX_TOKENS = 8192


def _create_message(client, **params):
    """messages.create, но с большим max_tokens — через streaming API с сборкой полного ответа."""
    if params.get("max_tokens", 0) > STREAM_FROM_MAX_TOKENS:
        with client.messages.stream(**params) as stream:
            return stream.get_final_message()
    return client.messages.create(**params)


def _json_request(client, model: str, max_tokens: int, system: str, user_content: str, schema: dict):
    try:
        return _create_message(
            client,
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user_content}],
            output_config={"format": {"type": "json_schema", "schema": schema}},
        )
    except anthropic.BadRequestError:
        # Модель/аккаунт без structured outputs — обычный запрос + разбор JSON
        return _create_message(
            client,
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user_content}],
        )


def _call_claude_json(
    system: str, user_content: str, schema: dict, max_tokens: int = 8000, model: str | None = None
) -> dict:
    """Вызов Claude со структурным выводом; фолбэк на обычный запрос + парсинг.

    model=None — MODEL_FAST (массовый слой); мыслительные вызовы передают MODEL_SMART явно.
    Битый/обрезанный JSON — одна повторная попытка с удвоенным лимитом; после неё —
    RuntimeError с человеческим текстом (для показа пользователю без трейсбека)."""
    model = model or config.MODEL_FAST
    max_tokens = _smart_floor(max_tokens, model)
    client = _client()
    last_err: Exception | None = None
    for attempt in (1, 2):
        response = _json_request(client, model, max_tokens, system, user_content, schema)
        _track_usage(response, model)
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            if not text:
                raise ValueError(f"пустой ответ (stop_reason={response.stop_reason})")
            return _extract_json(text)
        except ValueError as e:  # включает json.JSONDecodeError
            last_err = e
            if attempt == 1:
                max_tokens = min(max_tokens * 2, RETRY_MAX_TOKENS_CAP)
                user_content += (
                    "\n\nВАЖНО: предыдущий ответ оборвался или не был валидным JSON. "
                    "Верни ПОЛНЫЙ валидный JSON по схеме, без каких-либо пояснений вокруг."
                )
    raise RuntimeError(
        "Модель дважды вернула неполный или невалидный ответ — попробуй ещё раз через минуту."
    ) from last_err


def call_claude_text(
    system: str, user_content: str, max_tokens: int = 4000, model: str | None = None
) -> str:
    model = model or config.MODEL_FAST
    max_tokens = _smart_floor(max_tokens, model)
    client = _client()
    response = _create_message(
        client,
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user_content}],
    )
    _track_usage(response, model)
    return next((b.text for b in response.content if b.type == "text"), "")


def call_claude_messages(
    system: str, messages: list[dict], max_tokens: int = 2500, model: str | None = None
) -> str:
    """Вызов с историей диалога (для brain chat)."""
    model = model or config.MODEL_FAST
    max_tokens = _smart_floor(max_tokens, model)
    client = _client()
    response = _create_message(
        client,
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=messages,
    )
    _track_usage(response, model)
    return next((b.text for b in response.content if b.type == "text"), "")


def analyze_transcript(transcript: str, video_info: dict, profile: str) -> dict:
    """Анализирует транскрипт, возвращает dict по ANALYSIS_SCHEMA."""
    lang = config.get_output_language()
    truncated = ""
    if len(transcript) > MAX_TRANSCRIPT_CHARS:
        transcript = transcript[:MAX_TRANSCRIPT_CHARS]
        truncated = "\n\n(Транскрипт обрезан из-за длины — анализируй то, что есть.)"

    user_content = (
        f"<профиль_пользователя>\n{profile}\n</профиль_пользователя>\n\n"
        f"<видео>\nНазвание: {video_info.get('title')}\n"
        f"Канал: {video_info.get('channel')}\n"
        f"URL: {video_info.get('url')}\n</видео>\n\n"
        f"<транскрипт>\n{transcript}{truncated}\n</транскрипт>\n\n"
        "Проанализируй транскрипт и верни JSON по схеме."
    )
    result = _call_claude_json(analysis_system(lang), user_content, ANALYSIS_SCHEMA)
    for key in ("title", "tags", "summary", "theses", "quotes", "personal_ideas"):
        if key not in result:
            raise RuntimeError(f"В ответе Claude нет поля '{key}'. Попробуйте ещё раз.")
    return result
