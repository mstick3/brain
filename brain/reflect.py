"""brain reflect — недельная саморефлексия над всей базой знаний."""
import datetime as dt
import re

import yaml

from . import config
from .analyze import _call_claude_json, call_claude_text
from .notes import all_notes
from .tasks import _load_state, _save_state, read_profile

MAP_REDUCE_THRESHOLD = 80
BATCH_SIZE = 40

REFLECT_SCHEMA = {
    "type": "object",
    "properties": {
        "reflection_markdown": {"type": "string"},
        "headline": {"type": "string"},
    },
    "required": ["reflection_markdown", "headline"],
    "additionalProperties": False,
}

_REFLECT_LANG = {
    "ru": "Пиши на русском языке.",
    "en": "Write everything in English.",
}

REFLECT_SYSTEM = """Ты — рефлексирующий аналитик личной базы знаний. Тебе даны выжимки ВСЕХ материалов базы и профиль владельца. База содержит материалы РАЗНЫХ типов: видео и подкасты, научные статьи arXiv, обсуждения Hacker News, инженерные блоги, Reddit — тип виден по каналу (arXiv, Hacker News, имя блога) или пометке source_type. Твоя задача — увидеть картину ЦЕЛИКОМ: паттерны поперёк источников, а не пересказ отдельных материалов.

ОСОБОЕ ПРАВИЛО про типы источников: когда тренд виден И в науке (arXiv), И в практике (HN, блоги, видео практиков) — это СИЛЬНЕЙШИЙ сигнал, выделяй такие совпадения явно («наука и практика сходятся: ...»). Когда тренд звучит только в одном слое — это либо ранний сигнал (наука опережает), либо хайп (практика шумит без научной базы) — говори, какой из двух случаев ты видишь и почему.

Верни СТРОГО JSON с полями:
- "reflection_markdown": markdown-рефлексия ровно с такой структурой разделов:
## Главные темы месяца
(какие идеи повторяются у РАЗНЫХ спикеров и источников — обязательно называй, кто и в каком материале это говорил; тема без 2+ независимых источников сюда не попадает; помечай, когда тема подтверждена и наукой, и практикой)
## Противоречия
(где умные люди расходятся во мнениях: суть спора, кто на какой стороне, чьи аргументы сильнее и почему; отдельно отмечай случаи, где наука противоречит практике)
## Что набирает ход
(сигналы новых трендов: что месяц назад не звучало, а теперь повторяется; для каждого — виден ли он в науке, в практике или в обоих слоях)
## Незамеченное
(важное, о чём говорят мало: недооценённые мысли из одного-двух источников, которые заслуживают внимания)
## Практические выводы
(универсальные, применимые выводы из всего корпуса — по делу, без банальностей)
## Лично для меня
(через профиль владельца: что всё это значит для его проектов и целей — конкретно)
- "headline": главный вывод рефлексии одной короткой фразой до 100 символов.

Правила: {lang_line} Не выдумывай — опирайся только на выжимки. Указывай источники по названию/спикеру. Пиши плотно: инсайты, а не вода."""

COMPRESS_SYSTEM = """Сожми выжимки материалов в компактный конспект для последующего мета-анализа.
Для каждого материала сохрани: название, спикер/канал, 2-4 самые важные конкретные мысли (с цифрами и позициями, если есть).
Пиши плотно, без воды, на русском. Формат: "- <Название> (<канал>): мысль; мысль; мысль" — по одной строке-абзацу на материал."""


def _extract_sections(body: str) -> str:
    """Суть + ключевые тезисы из тела заметки."""
    m = re.search(r"## Суть\s*(.*?)(?=\n## )", body, re.DOTALL)
    summary = m.group(1).strip() if m else ""
    m = re.search(r"## Ключевые тезисы\s*(.*?)(?=\n## )", body, re.DOTALL)
    theses = m.group(1).strip() if m else ""
    return f"{summary}\n{theses}".strip() or body[:2000]


def _note_digest(note: dict) -> str:
    meta = note["meta"]
    stype = meta.get("source_type") or "video"
    return (
        f'### {meta.get("title")} — {meta.get("channel")} '
        f'[{stype}] ({str(meta.get("date_added", ""))[:10]})\n'
        f"{_extract_sections(note['body'])[:3500]}"
    )


def run_reflect() -> str:
    """Строит рефлексию, сохраняет в vault/reflections/, индексирует. Возвращает путь."""
    from .indexer import index_note_path

    config.ensure_dirs()
    lang = config.get_output_language()
    notes = all_notes(include_reflections=False)
    if not notes:
        raise SystemExit("База пуста — рефлексировать не над чем.")

    digests = [_note_digest(n) for n in notes]
    print(f"Материалов в базе: {len(notes)}", flush=True)

    if len(notes) > MAP_REDUCE_THRESHOLD:
        print(f"Больше {MAP_REDUCE_THRESHOLD} — map-reduce: сжимаю пачками по {BATCH_SIZE}...", flush=True)
        compressed = []
        for i in range(0, len(digests), BATCH_SIZE):
            batch = digests[i : i + BATCH_SIZE]
            print(f"  сжимаю {i + 1}-{i + len(batch)}...", flush=True)
            compressed.append(
                call_claude_text(COMPRESS_SYSTEM, "\n\n".join(batch), max_tokens=6000)
            )
        corpus = "\n\n".join(compressed)
    else:
        corpus = "\n\n".join(digests)

    print("Строю рефлексию...", flush=True)
    user_content = (
        f"<профиль_владельца>\n{read_profile()}\n</профиль_владельца>\n\n"
        f"<выжимки_базы count=\"{len(notes)}\">\n{corpus}\n</выжимки_базы>\n\n"
        f"Сегодня {dt.date.today().isoformat()}. Построй рефлексию."
    )
    system = REFLECT_SYSTEM.format(lang_line=_REFLECT_LANG[lang])
    result = _call_claude_json(system, user_content, REFLECT_SCHEMA, max_tokens=8000, model=config.MODEL_SMART)

    today = dt.date.today().isoformat()
    frontmatter = yaml.safe_dump(
        {
            "title": f"Недельная рефлексия {today}: {result['headline']}",
            "channel": "Brain Reflect",
            "url": "",
            "date_added": dt.datetime.now().isoformat(timespec="seconds"),
            "duration": "",
            "language": lang,
            "tags": ["reflection"],
        },
        allow_unicode=True,
        sort_keys=False,
    ).strip()
    path = config.REFLECTIONS_DIR / f"{today}-reflection.md"
    path.write_text(f"---\n{frontmatter}\n---\n\n{result['reflection_markdown'].strip()}\n", encoding="utf-8")

    print("Индексирую рефлексию...", flush=True)
    index_note_path(path)

    state = _load_state()
    state["last_reflect"] = {"date": today, "headline": result["headline"], "path": str(path)}
    _save_state(state)

    _send_summary_to_telegram(result, path)
    return str(path)


def _send_summary_to_telegram(result: dict, path) -> None:
    """Короткая выжимка рефлексии в Telegram; ошибки не роняют reflect."""
    try:
        from .telegram import is_configured, send_message

        if not is_configured():
            return
        md = result["reflection_markdown"]
        m = re.search(r"## Практические выводы\s*(.*?)(?=\n## |\Z)", md, re.DOTALL)
        conclusions = m.group(1).strip() if m else md[:1500]
        text = (
            f"🧠 Недельная рефлексия: {result['headline']}\n\n"
            f"Практические выводы:\n{conclusions}\n\n"
            f"Полный файл: {path}"
        )
        if send_message(text):
            print("Выжимка рефлексии отправлена в Telegram.")
    except Exception as e:
        print(f"Telegram: {type(e).__name__}: {e} — рефлексия сохранена локально.")
