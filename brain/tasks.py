"""Команды ask / ideas / daily."""
import datetime as dt
import json
import subprocess

from . import config
from .analyze import _call_claude_json, call_claude_text
from .indexer import search
from .notes import all_notes, note_date
from .storage import write_json_atomic

_CITE_LINE = {
    "ru": '- Обязательно указывай источник: «(из видео "Название", канал X)», «(статья arXiv "Название")», «(обсуждение на HN)».',
    "en": '- Always name the source: \'(from the video "Title", channel X)\', \'(arXiv paper "Title")\', \'(HN discussion)\'.',
}

_LANG_LINE = {
    "ru": "Отвечай на русском языке. Цитаты из материалов давай в оригинале, добавляя русский перевод в скобках, если оригинал не на русском.",
    "en": "Write your entire answer in English. Keep quotes in their original language, adding an English translation in parentheses if needed.",
}


def _lang() -> str:
    return config.get_output_language()


ASK_SYSTEM = """Ты — ассистент личной базы знаний. В базе материалы РАЗНЫХ типов: видео и подкасты, научные статьи arXiv, обсуждения Hacker News, инженерные блоги, Reddit (тип видно по полю «канал»: arXiv, Hacker News, имя блога и т.д.).
Отвечай на вопрос пользователя, опираясь ТОЛЬКО на приложенные фрагменты из его базы.
Правила:
- {lang_line}
- По делу, без воды.
{cite_line}
- Если по вопросу есть И научные, И практические источники — опирайся на оба типа ЯВНО: «в статье X показано..., а практики на HN говорят...». Если наука и практика расходятся — покажи это прямо.
- Если в базе нет ответа — честно скажи об этом, не выдумывай.
- Если фрагменты из разных источников противоречат друг другу — отметь это."""

IDEAS_SYSTEM = """Ты — стратегический советник разработчика. Тебе дан его профиль и выжимки из видео/подкастов, которые он недавно посмотрел.
Сгенерируй 5-7 КОНКРЕТНЫХ идей для его работы и роста. Правила:
- Каждая идея — пересечение услышанного в видео с ЕГО проектами, стеком и целями из профиля.
- Формат каждой идеи: **короткий заголовок** → что сделать конкретно → откуда идея (название видео) → почему это важно именно ему.
- Идеи должны быть выполнимыми: эксперимент на выходные, фича, изменение процесса, что проверить/изучить. Не "подумать о стратегии".
- {lang_line}
- Оформи как нумерованный markdown-список.
- Не выдумывай факты про видео — используй только то, что есть в выжимках."""

BUILD_SCHEMA = {
    "type": "object",
    "properties": {
        "foundation_warning": {"type": "string"},
        "suggestions": {
            "type": "array",
            "minItems": 3,
            "maxItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "action": {"type": "string"},
                    "source": {"type": "string"},
                    "why": {"type": "string"},
                    "project": {"type": "string"},
                    "verdict": {"type": "string", "enum": ["must-have", "nice-to-have"]},
                    "effort_days": {"type": "integer"},
                },
                "required": ["title", "action", "source", "why", "project", "verdict", "effort_days"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["foundation_warning", "suggestions"],
    "additionalProperties": False,
}

BUILD_SYSTEM = """Ты — советник, который помогает пользователю СТРОИТЬ, а не просто резюмирует видео. Тебе даны его профиль (проекты, цели, слепые зоны, его собственный фильтр для идей), материалы, которые он недавно посмотрел, и его прошлые реакции на такие предложения.

Задача: предложи 3-5 КОНКРЕТНЫХ вещей, которые стоит ПОСТРОИТЬ — фичу, эксперимент, изменение процесса, пост — на пересечении услышанного и его текущих проектов. Не абстракции вроде "подумать о стратегии".

Прогоняй КАЖДУЮ идею через ЕГО ЖЕ фильтр из профиля (разделы «Что мне давать в идеях» и «Мой фильтр для новых идей»): усиливает ли она главный проект прямо сейчас? сколько реально займёт дней (не выдавай желаемое за действительное)? must-have (без этого проект/цель не движется) или nice-to-have?

ОБЯЗАТЕЛЬНО следи за слепой зоной №1 из профиля (раздел «Слабости и над чем работаю»): пользователь склонен уходить «на 10-й этаж идеи» (масштабирование, экосистемы, новые направления), когда фундамент главного текущего проекта ещё не готов. Проверь по разделу «Мои проекты», в каком реальном статусе сейчас его основной проект. Если среди твоих же идей или в услышанных материалах есть тяга к преждевременному масштабированию — прямо, без смягчения, укажи это в поле "foundation_warning" и не ставь такие идеи приоритетными. Если предостерегать не о чем — верни "foundation_warning": "" (пустая строка).

Учитывай прошлые реакции (👍/👎) на похожие предложения — усиливай направления с лайками, реже предлагай то, что было отклонено, но не будь слепым конформистом: если материалы явно указывают на важное новое направление, скажи и об этом.

Верни СТРОГО JSON, ровно с этими двумя полями верхнего уровня и БЕЗ каких-либо других полей или переименований:
- "foundation_warning": строка (см. выше; "" если предостерегать не о чем).
- "suggestions": массив из 3-5 объектов, у каждого РОВНО эти поля:
  - "title": короткий заголовок идеи (строка).
  - "action": что конкретно сделать — шаги (строка).
  - "source": из какого материала идея, название (строка).
  - "why": почему это важно именно ему, с опорой на профиль (строка).
  - "project": какой из его проектов это усиливает (строка).
  - "verdict": ровно "must-have" или "nice-to-have" (строка).
  - "effort_days": целое число дней.

{lang_line} Не выдумывай факты про материалы — используй только то, что реально в них есть. Не добавляй никаких полей, кроме перечисленных."""

DAILY_SCHEMA = {
    "type": "object",
    "properties": {
        "digest_markdown": {"type": "string"},
        "notification_text": {"type": "string"},
    },
    "required": ["digest_markdown", "notification_text"],
    "additionalProperties": False,
}

DAILY_SYSTEM = """Ты готовишь утренний дайджест-СИНТЕЗ для строителя ИИ-продуктов (профиль приложен). Материалы разных типов: научные статьи (source_type=arxiv), обсуждения Hacker News (hn), инженерные блоги (blog), Reddit (reddit), видео (video или без пометки), подкасты (podcast). Твоя ценность — не пересказ, а МЫШЛЕНИЕ: что это значит в сумме, как связано, что ему делать.

Верни СТРОГО JSON с двумя полями:
- "digest_markdown": markdown-дайджест. {lang_line} Структура строго такая:

## Главная мысль дня
ОДНА мысль, связывающая НЕСКОЛЬКО свежих материалов (2-4 предложения). Не самая громкая новость, а синтез: что сегодняшние материалы вместе говорят о том, куда всё движется. Если наука (arxiv) и практика (hn/блоги/видео) сегодня противоречат друг другу — вынеси это противоречие сюда и прямо покажи, кто что утверждает.

## Что новое
1-2 предложения на каждый новый материал: суть + самое интересное. Каждый пункт начинай с иконки типа: 🔬 arXiv / 💬 HN / 📰 блог / 🗣 Reddit / 🎥 видео / 🎙 подкаст.

## Наука → практика
ТОЛЬКО если среди новых материалов есть arXiv-статьи: что из них уже можно взять в его проекты (конкретно, с названием статьи), а что пока «наука на вырост». Если arXiv-материалов сегодня нет — полностью опусти этот раздел, не пиши его заголовок.

## Идеи дня
2-3 идеи, каждая — ДЕЙСТВИЕ (не размышление), прогнанное через его фильтр из профиля: усиливает ли главный проект, делается ли за 1-3 дня, must-have или nice-to-have. Помни его слепую зону №1: не предлагай масштабирование, пока фундамент (релиз основного проекта) не готов.

- "notification_text": главная мысль дня одной короткой фразой до 120 символов, без markdown, на том же языке — она уйдёт в push-уведомление macOS.
Отвечай только валидным JSON."""


def read_profile() -> str:
    if config.PROFILE_PATH.exists():
        return config.PROFILE_PATH.read_text(encoding="utf-8")
    return "(профиль не заполнен)"


def ask(question: str) -> str:
    results = search(question, top_k=8)
    if not results:
        return "База знаний пуста — сначала добавьте видео: brain add <url>"
    context_parts = []
    for i, r in enumerate(results, 1):
        context_parts.append(
            f'<фрагмент {i} из видео "{r["title"]}" (канал: {r["channel"]})>\n'
            f"{r['text']}\n</фрагмент {i}>"
        )
    user_content = (
        "<фрагменты_базы>\n" + "\n\n".join(context_parts) + "\n</фрагменты_базы>\n\n"
        f"Вопрос: {question}"
    )
    system = ASK_SYSTEM.format(lang_line=_LANG_LINE[_lang()], cite_line=_CITE_LINE[_lang()])
    return call_claude_text(system, user_content, max_tokens=3000, model=config.MODEL_SMART)


def _notes_digest_block(notes: list[dict], cap: int = 6000) -> str:
    parts = []
    for note in notes:
        meta = note["meta"]
        stype = meta.get("source_type") or "video"
        parts.append(
            f'<материал title="{meta.get("title")}" channel="{meta.get("channel")}" '
            f'source_type="{stype}" date="{meta.get("date_added")}">\n{note["body"][:cap]}\n</материал>'
        )
    return "\n\n".join(parts)


# --- Экономия мыслительного слоя: большой корпус сжимается Sonnet'ом до конспектов,
# --- Fable думает над конспектами, а не над полными текстами.
COMPRESS_THRESHOLD_CHARS = 45_000
COMPRESS_BATCH_CHARS = 80_000

COMPRESS_SYSTEM = """Сожми выжимки материалов в компактные конспекты для последующего мета-анализа более умной моделью.
Для КАЖДОГО материала — одна строка-абзац формата:
- <Название> (<канал/источник>, тип <source_type>): 2-4 самые важные конкретные мысли через «;» — цифры, названия, механизмы сохраняй дословно.
Не выбрасывай ни один материал. Тип источника (video/arxiv/hn/blog/reddit/podcast) сохраняй обязательно. Пиши плотно, на русском, без вступлений и заключений."""


def _compact_for_smart(block: str) -> str:
    """Корпус больше порога — жмём батчами через MODEL_FAST; иначе отдаём как есть."""
    if len(block) <= COMPRESS_THRESHOLD_CHARS:
        return block
    parts = block.split("\n\n")
    batches: list[str] = []
    cur: list[str] = []
    size = 0
    for p in parts:
        if size + len(p) > COMPRESS_BATCH_CHARS and cur:
            batches.append("\n\n".join(cur))
            cur, size = [], 0
        cur.append(p)
        size += len(p)
    if cur:
        batches.append("\n\n".join(cur))
    print(f"Сжимаю корпус для умной модели ({len(block):,} симв, {len(batches)} батч.)...", flush=True)
    return "\n".join(call_claude_text(COMPRESS_SYSTEM, b, max_tokens=4000) for b in batches)


def ideas(all_time: bool = False) -> str:
    notes = all_notes(include_reflections=False)
    if not all_time:
        cutoff = dt.datetime.now() - dt.timedelta(days=30)
        notes = [n for n in notes if note_date(n) >= cutoff]
    if not notes:
        return (
            "Нет материалов за последние 30 дней. Добавьте видео (brain add <url>) "
            "или запустите brain ideas --all"
        )
    notes.sort(key=note_date, reverse=True)
    notes = notes[:BUILD_NOTES_LIMIT]
    corpus = _compact_for_smart(_notes_digest_block(notes, cap=BUILD_NOTE_CAP))
    user_content = (
        f"<профиль>\n{read_profile()}\n</профиль>\n\n"
        f"<просмотренные_материалы>\n{corpus}\n</просмотренные_материалы>\n\n"
        "Сгенерируй 5-7 идей."
    )
    system = IDEAS_SYSTEM.format(lang_line=_LANG_LINE[_lang()])
    return call_claude_text(system, user_content, max_tokens=4000, model=config.MODEL_SMART)


BUILD_NOTES_LIMIT = 25  # свежие заметки в Идеи (вместо всех за 30 дней) — контроль стоимости
BUILD_NOTE_CAP = 3000   # символов заметки в корпус Идей


def build_ideas() -> dict:
    """Режим «Создавать»: идеи, прогнанные через профильный фильтр (must/nice-have, дни, слепая зона №1).

    В отличие от ideas() возвращает структуру (для Telegram-кнопок 👍/👎 под каждой идеей),
    а не готовый markdown-текст. Экономия: свежие BUILD_NOTES_LIMIT заметок, большой корпус
    сжимается Sonnet'ом до конспектов — Fable думает над конспектами."""
    from .prefs import summary_for_prompt

    cutoff = dt.datetime.now() - dt.timedelta(days=30)
    notes = [n for n in all_notes(include_reflections=False) if note_date(n) >= cutoff]
    if not notes:
        return {"foundation_warning": "", "suggestions": []}
    notes.sort(key=note_date, reverse=True)
    notes = notes[:BUILD_NOTES_LIMIT]
    corpus = _compact_for_smart(_notes_digest_block(notes, cap=BUILD_NOTE_CAP))
    user_content = (
        f"<профиль>\n{read_profile()}\n</профиль>\n\n"
        f"<прошлые_реакции>\n{summary_for_prompt()}\n</прошлые_реакции>\n\n"
        f"<просмотренные_материалы>\n{corpus}\n</просмотренные_материалы>\n\n"
        "Предложи, что построить."
    )
    system = BUILD_SYSTEM.format(lang_line=_LANG_LINE[_lang()])
    return _call_claude_json(system, user_content, BUILD_SCHEMA, max_tokens=4000, model=config.MODEL_SMART)


def _load_state() -> dict:
    if config.STATE_PATH.exists():
        try:
            return json.loads(config.STATE_PATH.read_text())
        except json.JSONDecodeError:
            pass
    return {}


def _save_state(state: dict) -> None:
    write_json_atomic(config.STATE_PATH, state)


def adds_today() -> int:
    """Сколько видео уже автодобавлено сегодня (подписки + разведчик)."""
    state = _load_state()
    return int(state.get("adds_by_day", {}).get(dt.date.today().isoformat(), 0))


def record_adds(n: int) -> None:
    if n <= 0:
        return
    state = _load_state()
    by_day = state.get("adds_by_day", {})
    today = dt.date.today().isoformat()
    by_day[today] = int(by_day.get(today, 0)) + n
    # держим только последние 14 дней
    keep = sorted(by_day)[-14:]
    state["adds_by_day"] = {k: by_day[k] for k in keep}
    _save_state(state)


def daily_budget_left() -> int:
    return max(0, config.MAX_ADDS_PER_DAY - adds_today())


def notify_macos(text: str, title: str = "Brain: идея дня") -> None:
    text = text.replace("\\", "").replace('"', "'")
    title = title.replace('"', "'")
    script = f'display notification "{text}" with title "{title}"'
    try:
        subprocess.run(["osascript", "-e", script], check=False, capture_output=True, timeout=15)
    except Exception:
        pass


def collect_from_follows(profile: str) -> list[str]:
    """Проверяет подписки, добавляет новые видео (очередь + лимит за запуск).

    Возвращает список названий добавленных видео."""
    from .feeds import (
        MAX_ADDS_PER_RUN,
        MAX_DURATION_SEC,
        MIN_DURATION_SEC,
        load_follows,
        load_queue,
        mark_seen,
        new_candidates,
        save_queue,
    )
    from .fetchers import FetchError, get_video_info
    from .ingest import add_video

    if not load_follows()["channels"]:
        return []

    budget = min(MAX_ADDS_PER_RUN, daily_budget_left())
    if budget <= 0:
        print(f"Дневной лимит автодобавлений ({config.MAX_ADDS_PER_DAY}) исчерпан — подписки проверю завтра.")
        return []

    print("Проверяю подписки...", flush=True)
    queued = load_queue()
    fresh = new_candidates()
    seen_ids = {c.get("video_id") for c in queued}
    candidates = (queued + [c for c in fresh if c["video_id"] not in seen_ids])[:15]

    added_titles: list[str] = []
    processed_ids: list[str] = []

    # Шаг 1: метаданные + фильтр по длительности
    enriched: list[dict] = []
    for cand in candidates:
        try:
            info = get_video_info(cand["url"])
            duration = info.get("duration") or cand.get("duration") or 0
            if duration and not (MIN_DURATION_SEC <= duration <= MAX_DURATION_SEC):
                print(
                    f"Пропускаю (длительность {int(duration) // 60} мин вне 3 мин – 4 ч): "
                    f"{info['title']}"
                )
                processed_ids.append(cand["video_id"])
                continue
            info["video_id"] = cand["video_id"]
            info["origin"] = "follow"
            enriched.append(info)
        except FetchError as e:
            print(f"Пропускаю {cand.get('title', cand['url'])}: {e}")
            processed_ids.append(cand["video_id"])
        except Exception as e:
            print(f"Неожиданная ошибка на {cand['url']}: {type(e).__name__}: {e}")
            processed_ids.append(cand["video_id"])

    # Шаг 2: оценка релевантности (тот же фильтр, что у разведчика)
    leftovers: list[dict] = []
    if enriched:
        from .discover import FOLLOW_ADD_SCORE, _append_suggestions, evaluate_candidates

        print(f"Оцениваю релевантность {len(enriched)} новых видео с подписок...", flush=True)
        try:
            evals = {e["video_id"]: e for e in evaluate_candidates(enriched, profile)}
        except Exception as e:
            print(f"Оценка не удалась ({type(e).__name__}: {e}) — видео останутся на завтра.")
            evals = None

        if evals is None:
            leftovers = enriched
        else:
            passed, rejected = [], []
            for c in enriched:
                ev = evals.get(c["video_id"])
                c["score"] = int(ev["score"]) if ev else 5
                c["reason"] = ev["reason"] if ev else "не удалось оценить"
                (passed if c["score"] >= FOLLOW_ADD_SCORE else rejected).append(c)
            passed.sort(key=lambda c: c["score"], reverse=True)

            for c in passed:
                if len(added_titles) >= budget:
                    leftovers.append(c)
                    continue
                print(f"Добавляю с подписки [{c['score']}/10]: {c['title']} ({c['channel']})")
                try:
                    note_path = add_video(c["url"], profile)
                    processed_ids.append(c["video_id"])
                    if note_path:
                        added_titles.append(c["title"])
                        print(f"  Готово: {note_path}")
                    else:
                        print("  Уже в базе — пропускаю.")
                except Exception as e:
                    print(f"  Ошибка: {type(e).__name__}: {e}")
                    processed_ids.append(c["video_id"])

            for c in rejected:
                print(
                    f"Не по темам / слабое [{c['score']}/10] → suggestions.md: "
                    f"{c['title']} ({c['channel']})"
                )
                processed_ids.append(c["video_id"])
            _append_suggestions(rejected)

    record_adds(len(added_titles))
    mark_seen(processed_ids)
    save_queue(
        [
            {k: c.get(k) for k in ("video_id", "url", "title", "channel", "published", "duration")}
            for c in leftovers
        ]
    )
    if leftovers:
        print(f"В очереди на завтра: {len(leftovers)} видео.")
    return added_titles


def _reflect_line() -> str:
    """Строка о свежей недельной рефлексии (для дайджеста понедельника)."""
    state = _load_state()
    lr = state.get("last_reflect")
    if not lr:
        return ""
    try:
        reflect_date = dt.date.fromisoformat(lr["date"])
    except (ValueError, KeyError):
        return ""
    if (dt.date.today() - reflect_date).days > 2:
        return ""
    return f"\n\n**Свежая недельная рефлексия:** {lr.get('headline', '')} (vault/reflections/{lr['date']}-reflection.md)"


def _discover_section() -> str:
    """Раздел «Разведчик вчера нашёл» для утреннего дайджеста."""
    state = _load_state()
    ld = state.get("last_discover")
    if not ld:
        return ""
    today = dt.date.today()
    yesterday = today - dt.timedelta(days=1)
    if ld.get("date") not in (today.isoformat(), yesterday.isoformat()):
        return ""
    lines = ["\n\n## Разведчик вчера нашёл\n"]
    if ld.get("added"):
        lines.append("\nДобавлено в базу автоматически:\n")
        lines.extend(f"- {t}\n" for t in ld["added"])
    if ld.get("suggested"):
        lines.append("\nВ предложениях (см. suggestions.md):\n")
        lines.extend(f"- {t}\n" for t in ld["suggested"])
    if not ld.get("added") and not ld.get("suggested"):
        lines.append(f"\nОценено {ld.get('evaluated', 0)} кандидатов — ничего стоящего, база не засорена.\n")
    return "".join(lines)


def _sources_section() -> str:
    """Раздел «Источники нашли» (arXiv/HN/блоги/Reddit) для утреннего дайджеста."""
    state = _load_state()
    ls = state.get("last_sources")
    if not ls:
        return ""
    today = dt.date.today()
    yesterday = today - dt.timedelta(days=1)
    if ls.get("date") not in (today.isoformat(), yesterday.isoformat()):
        return ""
    lines = ["\n\n## Источники нашли (arXiv / HN / блоги)\n"]
    if ls.get("added"):
        lines.append("\nДобавлено в базу автоматически:\n")
        lines.extend(f"- {t}\n" for t in ls["added"])
    if ls.get("suggested"):
        lines.append("\nВ предложениях (см. suggestions.md):\n")
        lines.extend(f"- {t}\n" for t in ls["suggested"])
    if not ls.get("added") and not ls.get("suggested"):
        lines.append(f"\nОценено {ls.get('evaluated', 0)} кандидатов — ничего стоящего.\n")
    return "".join(lines)


def daily(force: bool = False) -> str | None:
    """Утренний дайджест. Возвращает путь к файлу или None, если нового нет."""
    config.ensure_dirs()

    # Шаг 1: автосбор новых видео с подписанных каналов
    try:
        collect_from_follows(read_profile())
    except Exception as e:
        print(f"Не удалось проверить подписки: {type(e).__name__}: {e}")

    # Шаг 1.5: автосбор из новых источников (arXiv, HN, блоги, Reddit, подкасты)
    try:
        from .sources import collect_sources

        collect_sources(read_profile())
    except Exception as e:
        print(f"Не удалось собрать источники: {type(e).__name__}: {e}")

    # Шаг 2: дайджест по новым заметкам
    state = _load_state()
    last_run_raw = state.get("last_daily")
    last_run = None
    if last_run_raw:
        try:
            last_run = dt.datetime.fromisoformat(last_run_raw)
        except ValueError:
            pass

    notes = all_notes(include_reflections=False)
    if last_run and not force:
        new_notes = [n for n in notes if note_date(n) > last_run]
    else:
        cutoff = dt.datetime.now() - dt.timedelta(days=1)
        new_notes = [n for n in notes if note_date(n) >= cutoff] or (notes if force else [])

    if not new_notes:
        _send_radar()  # радар утром идёт даже без дайджеста — свежее окно у него 48 ч
        return None  # тихо выходим — уведомления не будет

    # обычный день (5-10 заметок) уходит в Fable как есть; большой — сначала жмётся Sonnet'ом
    corpus = _compact_for_smart(_notes_digest_block(new_notes))
    user_content = (
        f"<профиль>\n{read_profile()}\n</профиль>\n\n"
        f"<новые_материалы>\n{corpus}\n</новые_материалы>\n\n"
        f"Сегодня {dt.date.today().isoformat()}. Подготовь дайджест."
    )
    system = DAILY_SYSTEM.format(lang_line=_LANG_LINE[_lang()])
    result = _call_claude_json(system, user_content, DAILY_SCHEMA, max_tokens=4000, model=config.MODEL_SMART)

    digest_path = config.DIGEST_DIR / f"{dt.date.today().isoformat()}.md"
    header = f"# Дайджест {dt.date.today().isoformat()}\n\n"
    digest_path.write_text(
        header + result["digest_markdown"].strip() + _reflect_line() + _discover_section() + _sources_section() + "\n",
        encoding="utf-8",
    )

    notify_macos(result["notification_text"])
    send_digest_to_telegram(digest_path)
    _send_radar()  # отдельным сообщением сразу после дайджеста

    state["last_daily"] = dt.datetime.now().isoformat(timespec="seconds")
    _save_state(state)
    return str(digest_path)


def _send_radar() -> None:
    """Радар комментариев после дайджеста; ошибки не роняют daily."""
    try:
        from .radar import run_radar

        topics = run_radar()
        print(f"Радар комментариев: {len(topics)} тем." if topics else "Радар: сильных тем нет.")
    except Exception as e:
        print(f"Радар не отработал: {type(e).__name__}: {e}")
    _send_day_plan()


def _send_day_plan() -> None:
    """План дня от секретаря — третьим сообщением утра; ошибки не роняют daily."""
    try:
        from .day import run_day

        plan = run_day()
        print(f"План дня: {plan['main_result']['text'][:80]}")
    except Exception as e:
        print(f"План дня не отработал: {type(e).__name__}: {e}")


def send_digest_to_telegram(digest_path) -> bool:
    """Шлёт полный текст дайджеста в Telegram; ошибки не роняют daily."""
    try:
        from .telegram import is_configured, send_message

        if not is_configured():
            return False
        ok = send_message(digest_path.read_text(encoding="utf-8"))
        print("Дайджест отправлен в Telegram." if ok else "Telegram: отправка не удалась (см. .logs/telegram.log), дайджест сохранён локально.")
        return ok
    except Exception as e:
        print(f"Telegram: {type(e).__name__}: {e} — дайджест сохранён локально.")
        return False
