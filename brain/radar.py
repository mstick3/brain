"""brain radar — «Радар комментариев»: свежие темы для LinkedIn-комментариев с моим углом.

Brain НЕ ищет посты в LinkedIn (невозможно и запрещено правилами платформы) — он выбирает
из свежих материалов базы (24-48 ч) 2-3 горячие темы, даёт готовый поисковый запрос и
уникальный угол владельца. Сам пост владелец находит и комментирует вручную.

Реплай на радар-сообщение «напиши коммент по теме 2» → write_comment() готовит 2 варианта.
"""
import datetime as dt

from . import config, persona
from .analyze import _call_claude_json
from .notes import all_notes, note_date
from .tasks import _load_state, _save_state, read_profile

FRESH_HOURS = 48
MAX_NOTES = 20
NOTE_CAP = 1500  # символов «сути+тезисов» заметки в корпус — радар работает по конспектам

RADAR_SCHEMA = {
    "type": "object",
    "properties": {
        "topics": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "essence": {"type": "string"},
                    "search_query": {"type": "string"},
                    "angle": {"type": "string"},
                    "liveliness": {"type": "string"},
                },
                "required": ["title", "essence", "search_query", "angle", "liveliness"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["topics"],
    "additionalProperties": False,
}

RADAR_SYSTEM = """Ты — радар тем для LinkedIn-комментариев владельца базы знаний (профиль приложен). Тебе даны конспекты СВЕЖИХ материалов (последние 24-48 часов) и сигналы разведчиков (что найдено и с какими оценками).

Выбери МАКСИМУМ 2-3 темы, каждая обязана пройти ОБА фильтра:
(а) Тема широко обсуждается ПРЯМО СЕЙЧАС. Признаки: встречается в нескольких источниках разных типов, высокий балл на HN, громкий релиз/новость. Нишевую тему из одного тихого источника не бери.
(б) У владельца есть УНИКАЛЬНЫЙ угол — конкретная мысль из его опыта, которую не напишет средний комментатор. Его грани бери из профиля: биография и путь, доменная экспертиза, проекты, как он учится.[[ANGLE]] Тема без его угла — ПРОПУСКАЙ, даже если горячая.

Если ни одна тема не проходит оба фильтра — верни ПУСТОЙ список topics. Честное «нет тем» лучше натянутых.

РАЗНООБРАЗИЕ УГЛОВ: не повторяй один и тот же заход в каждой теме — чередуй разные грани его опыта из профиля (практика агентов, доменная экспертиза, обучение, семья, надёжность систем). Если приложены вчерашние углы — не повторяй их.

ПРИВАТНОСТЬ (жёстко): ноль деталей основной работы (никаких агентов на работе, метрик, отделов — максимум «ИИ стал частью моей основной работы»); Brain как продукт не раскрывать (можно «строю личных агентов для себя»); только защищаемые факты из профиля — ничего не выдумывай.

Поля каждой темы:
- "title": название темы одной строкой, по-русски.
- "essence": 1-2 предложения — что произошло и почему обсуждают.
- "search_query": готовый поисковый запрос для LinkedIn, 2-4 слова НА АНГЛИЙСКОМ.
- "angle": 1-2 предложения ПО-РУССКИ — какую конкретную мысль может дать именно он (не «у меня уникальный взгляд», а сама мысль).
- "liveliness": где искать живое обсуждение — конкретные авторы (Mollick, Willison, крупные имена по теме) и/или критерий («пост за 24 ч с 20+ комментариями по запросу выше»).

Верни строго JSON по схеме."""


def _fresh_corpus() -> tuple[str, int]:
    from .reflect import _extract_sections

    cutoff = dt.datetime.now() - dt.timedelta(hours=FRESH_HOURS)
    notes = [n for n in all_notes(include_reflections=False) if note_date(n) >= cutoff]
    notes.sort(key=note_date, reverse=True)
    notes = notes[:MAX_NOTES]
    parts = []
    for n in notes:
        meta = n["meta"]
        stype = meta.get("source_type") or "video"
        parts.append(
            f'<материал title="{meta.get("title")}" источник="{meta.get("channel")}" '
            f'тип="{stype}" date="{str(meta.get("date_added", ""))[:10]}">\n'
            f"{_extract_sections(n['body'])[:NOTE_CAP]}\n</материал>"
        )
    return "\n\n".join(parts), len(notes)


def _signals_block(state: dict) -> str:
    """Сводки разведчиков (добавленное и предложенное с оценками) — дешёвый сигнал горячести."""
    lines = []
    for key, label in (("last_sources", "статьи/HN/блоги"), ("last_discover", "видео")):
        rec = state.get(key) or {}
        for kind in ("added", "suggested"):
            for item in rec.get(kind, []):
                lines.append(f"- [{label}] {item}")
    return "\n".join(lines) or "(сигналов нет)"


def _prev_angles(state: dict) -> str:
    prev = (state.get("last_radar") or {}).get("topics") or []
    return "\n".join(f"- {t['angle']}" for t in prev) or "(вчерашних углов нет)"


def format_radar(topics: list[dict]) -> str:
    if not topics:
        return "🎯 Сегодня сильных тем для комментариев нет."
    parts = [f"🎯 Темы для комментариев ({dt.date.today().strftime('%d.%m')})"]
    for i, t in enumerate(topics, 1):
        parts.append(
            f"\n{i}. 🎯 {t['title']}\n"
            f"📰 Суть: {t['essence']}\n"
            f"🔍 Искать в LinkedIn: {t['search_query']}\n"
            f"💬 Твой угол: {t['angle']}\n"
            f"⚡ Живость: {t['liveliness']}"
        )
    parts.append("\nНаписать черновик: ответь реплаем «напиши коммент по теме N».")
    return "\n".join(parts)


def run_radar(send: bool = True) -> list[dict]:
    """Строит радар, сохраняет в state.last_radar, шлёт в Telegram. Возвращает темы."""
    state = _load_state()
    corpus, notes_count = _fresh_corpus()
    if notes_count == 0:
        topics: list[dict] = []
    else:
        user_content = (
            f"<профиль>\n{read_profile()}\n</профиль>\n\n"
            f"<вчерашние_углы>\n{_prev_angles(state)}\n</вчерашние_углы>\n\n"
            f"<сигналы_разведчиков>\n{_signals_block(state)}\n</сигналы_разведчиков>\n\n"
            f"<свежие_материалы count=\"{notes_count}\">\n{corpus}\n</свежие_материалы>\n\n"
            f"Сегодня {dt.date.today().isoformat()}. Выбери темы."
        )
        result = _call_claude_json(
            radar_system(), user_content, RADAR_SCHEMA, max_tokens=4000, model=config.MODEL_SMART
        )
        topics = result.get("topics", [])[:3]

    state = _load_state()
    state["last_radar"] = {"date": dt.date.today().isoformat(), "topics": topics}
    _save_state(state)

    if send:
        try:
            from .telegram import is_configured, send_message

            if is_configured():
                send_message(format_radar(topics))
        except Exception as e:
            print(f"Радар: отправка в Telegram не удалась: {type(e).__name__}: {e}")
    return topics


COMMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "comment_1": {"type": "string"},
        "comment_2": {"type": "string"},
    },
    "required": ["comment_1", "comment_2"],
    "additionalProperties": False,
}

def radar_system() -> str:
    """Промпт радара. Личный угол — из профиля (раздел «Мой угол»), не из кода."""
    angle = persona.line("Мой угол", " Его угол по профилю", fallback="")
    return RADAR_SYSTEM.replace("[[ANGLE]]", angle)


COMMENT_SYSTEM = """Ты пишешь LinkedIn-КОММЕНТАРИИ (не посты) от лица владельца. Дан его голос, профиль и тема из радара с его углом.

Верни СТРОГО JSON с двумя РАЗНЫМИ вариантами комментария НА АНГЛИЙСКОМ (посты по этой теме в LinkedIn англоязычные):
- "comment_1": вариант, раскрывающий угол владельца прямо — личный опыт, конкретика.
- "comment_2": вариант с другим заходом — вопрос к автору поста, лёгкое несогласие или дополнение, тоже через опыт владельца.

Требования: 300-700 знаков каждый; живой человеческий язык, как реплика в разговоре, а не мини-пост; без хэштегов, без эмодзи-мишуры, без лести автору («great post!») и без штампов из раздела «Запрещено» голоса. Комментарий должен ДОБАВЛЯТЬ к дискуссии мысль, а не пересказывать пост.

ПРИВАТНОСТЬ — соблюдай раздел «ЖЁСТКОЕ ПРАВИЛО ПРИВАТНОСТИ» голоса БУКВАЛЬНО: ноль деталей основной работы (максимум «AI became part of my day job»), Brain как продукт не раскрывать («I build personal agents for myself» — можно), только защищаемые факты."""


def write_comment(topic_number: int) -> tuple[dict | None, dict | None]:
    """Готовит 2 варианта комментария по теме N из последнего радара.

    Возвращает (тема, {comment_1, comment_2}) или (None, None), если темы нет."""
    from .post import load_voice

    state = _load_state()
    topics = (state.get("last_radar") or {}).get("topics") or []
    if not (1 <= topic_number <= len(topics)):
        return None, None
    topic = topics[topic_number - 1]
    user_content = (
        f"<голос>\n{load_voice()}\n</голос>\n\n"
        f"<профиль>\n{read_profile()}\n</профиль>\n\n"
        f"<тема>\nНазвание: {topic['title']}\nСуть: {topic['essence']}\n"
        f"Угол владельца: {topic['angle']}\n</тема>\n\n"
        "Напиши 2 варианта комментария."
    )
    result = _call_claude_json(
        COMMENT_SYSTEM, user_content, COMMENT_SCHEMA, max_tokens=3000, model=config.MODEL_SMART
    )
    return topic, result
