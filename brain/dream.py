"""brain dream — «сновидение»: анализ последних материалов и предложения по профилю интересов.

Идея из доклада Anthropic (Lamis Mukta): отдельный фоновый процесс «переваривает»
накопленный опыт и предлагает обновления долговременной памяти. Dream только
ПРЕДЛАГАЕТ изменения; применяет их отдельная команда brain dream --apply
(с бэкапом старого профиля). Меняется только раздел «## Интересы» профиля.
"""
import datetime as dt
import json
import re

from . import config
from .analyze import _call_claude_json
from .notes import all_notes, note_date
from .reflect import _extract_sections
from .storage import write_json_atomic
from .tasks import _load_state, _save_state, read_profile

DREAM_NOTES_LIMIT = 20  # сколько последних заметок попадает в сон

INTERESTS_RE = re.compile(r"(## Интересы\s*\n)(.*?)(?=\n## |\Z)", re.DOTALL)

DREAM_SCHEMA = {
    "type": "object",
    "properties": {
        "observations_markdown": {"type": "string"},
        "profile_changes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "was": {"type": "string"},
                    "becomes": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["was", "becomes", "reason"],
                "additionalProperties": False,
            },
        },
        "new_interests_section": {"type": "string"},
        "candidate_topics": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 3,
            "maxItems": 5,
        },
        "headline": {"type": "string"},
    },
    "required": [
        "observations_markdown",
        "profile_changes",
        "new_interests_section",
        "candidate_topics",
        "headline",
    ],
    "additionalProperties": False,
}

DREAM_SYSTEM = """Ты — «сновидящий» процесс личной базы знаний. Как мозг во сне консолидирует память, ты анализируешь ПОСЛЕДНИЕ материалы владельца и предлагаешь обновления его профиля интересов. Тебе даны: текущий раздел «Интересы» профиля, темы разведчика и выжимки последних материалов с датами. Материалы разных типов: видео, научные статьи arXiv, обсуждения HN, блоги, Reddit (тип виден по каналу или пометке source_type).

Найди:
1. Повторяющиеся темы — что владелец потребляет чаще всего (называй конкретные материалы).
2. Сдвиги в интересах — какие темы появились недавно, какие набирают вес, какие из профиля угасли (в профиле есть, а в последних материалах не встречаются). ОСОБО отмечай темы, которые видны И в науке (arXiv), И в практике (HN/блоги/видео) — это сильнейший сигнал реального сдвига; тема только в одном слое — ранний сигнал или хайп.
3. Паттерны потребления — форматы, типы источников, спикеры, глубина.

Верни СТРОГО JSON с полями:
- "observations_markdown": markdown-наблюдения по пунктам 1-3 выше (плотно, с примерами материалов и дат).
- "profile_changes": список конкретных правок раздела «Интересы»: {"was": "текущая строка (или \\"(нет)\\" для новой)", "becomes": "новая строка (или \\"(удалить)\\")", "reason": "почему, с опорой на материалы"}. Будь консервативен: не удаляй пункт без сильного сигнала угасания; уточнять формулировку лучше, чем удалять.
- "new_interests_section": ПОЛНЫЙ новый текст раздела, начиная со строки "## Интересы" — текущий раздел с применёнными правками из profile_changes (ровно теми же, ничего сверх).
- "candidate_topics": 3-5 новых тем-кандидатов для отслеживания разведчиком — короткие поисковые запросы (можно на английском), которых нет среди текущих тем.
- "headline": главный сдвиг интересов одной фразой до 100 символов.

Правила: {lang_line} Не выдумывай — только то, что видно в материалах. Профиль не редактируй нигде, кроме раздела «Интересы»."""

_DREAM_LANG = {
    "ru": "Пиши на русском языке.",
    "en": "Write everything in English.",
}


def _recent_notes_digest(limit: int) -> tuple[str, int]:
    notes = all_notes(include_reflections=False)
    notes.sort(key=note_date, reverse=True)
    notes = notes[:limit]
    parts = []
    for n in notes:
        meta = n["meta"]
        tags = ", ".join(meta.get("tags") or [])
        stype = meta.get("source_type") or "video"
        parts.append(
            f'<материал title="{meta.get("title")}" channel="{meta.get("channel")}" '
            f'source_type="{stype}" date="{str(meta.get("date_added", ""))[:10]}" tags="{tags}">\n'
            f"{_extract_sections(n['body'])[:2500]}\n</материал>"
        )
    return "\n\n".join(parts), len(notes)


def _current_interests() -> str:
    m = INTERESTS_RE.search(read_profile())
    if not m:
        raise SystemExit("В profile.md нет раздела «## Интересы» — dream не знает, что обновлять.")
    return f"{m.group(1)}{m.group(2).strip()}"


def _current_topics() -> list[str]:
    if config.TOPICS_PATH.exists():
        try:
            data = json.loads(config.TOPICS_PATH.read_text())
            return data if isinstance(data, list) else data.get("topics", [])
        except json.JSONDecodeError:
            pass
    return []


def _build_dream_markdown(result: dict, today: str, notes_count: int) -> str:
    changes = []
    for c in result["profile_changes"]:
        changes.append(f"- **Было:** {c['was']}\n  **Стало:** {c['becomes']}\n  _Почему:_ {c['reason']}")
    changes_block = "\n".join(changes) or "- (изменений не предложено — профиль актуален)"
    topics_block = "\n".join(f'- `brain topics add "{t}"`' for t in result["candidate_topics"])
    return f"""---
title: "Dream {today}: {result['headline']}"
date: {dt.datetime.now().isoformat(timespec="seconds")}
notes_analyzed: {notes_count}
type: dream
---

# 💭 Dream {today}

> {result['headline']}

## Наблюдения

{result['observations_markdown'].strip()}

## Предлагаемые изменения профиля (было → стало)

{changes_block}

Применить к разделу «Интересы» профиля: `brain dream --apply` (старый профиль сохранится в бэкап).

## Темы-кандидаты для отслеживания

{topics_block}

## Новый раздел «Интересы» целиком (это применит --apply)

{result['new_interests_section'].strip()}
"""


def run_dream(limit: int = DREAM_NOTES_LIMIT) -> str:
    """Строит dream, сохраняет в dreams/YYYY-MM-DD-dream.md (+ сайдкар .json для --apply)."""
    from .tasks import _compact_for_smart

    config.ensure_dirs()
    lang = config.get_output_language()
    corpus, notes_count = _recent_notes_digest(limit)
    if notes_count == 0:
        raise SystemExit("База пуста — сновидеть не о чем. Добавьте видео: brain add <url>")
    corpus = _compact_for_smart(corpus)
    interests = _current_interests()
    topics = _current_topics()
    print(f"Анализирую последние {notes_count} материалов...", flush=True)

    user_content = (
        f"<текущие_интересы>\n{interests}\n</текущие_интересы>\n\n"
        f"<темы_разведчика>\n{chr(10).join('- ' + t for t in topics) or '(нет)'}\n</темы_разведчика>\n\n"
        f"<последние_материалы count=\"{notes_count}\">\n{corpus}\n</последние_материалы>\n\n"
        f"Сегодня {dt.date.today().isoformat()}. Проанализируй и предложи обновления."
    )
    system = DREAM_SYSTEM.replace("{lang_line}", _DREAM_LANG[lang])
    result = _call_claude_json(system, user_content, DREAM_SCHEMA, max_tokens=6000, model=config.MODEL_SMART)

    section = result["new_interests_section"].strip()
    if not section.startswith("## Интересы"):
        section = "## Интересы\n\n" + section
        result["new_interests_section"] = section

    today = dt.date.today().isoformat()
    md_path = config.DREAMS_DIR / f"{today}-dream.md"
    md_path.write_text(_build_dream_markdown(result, today, notes_count), encoding="utf-8")
    sidecar = config.DREAMS_DIR / f"{today}-dream.json"
    sidecar.write_text(
        json.dumps(
            {"date": today, "new_interests_section": section, "applied": False},
            ensure_ascii=False,
            indent=2,
        )
    )

    state = _load_state()
    state["last_dream"] = {"date": today, "headline": result["headline"], "path": str(md_path)}
    _save_state(state)

    _send_summary_to_telegram(result, md_path, today)
    return str(md_path)


def apply_dream(date: str | None = None) -> str:
    """Применяет dream к разделу «Интересы» profile.md с бэкапом. Возвращает путь бэкапа.

    date=None — берём последний (поведение brain dream --apply); date="YYYY-MM-DD" — конкретный
    сон (так дожимает кнопка «✅ Применить» в Telegram, даже если сгенерирован не только что)."""
    config.ensure_dirs()
    if date:
        sidecar = config.DREAMS_DIR / f"{date}-dream.json"
        if not sidecar.exists():
            raise SystemExit(f"Сна за {date} не найдено.")
    else:
        sidecars = sorted(config.DREAMS_DIR.glob("*-dream.json"))
        if not sidecars:
            raise SystemExit("Снов ещё нет — сначала выполните: brain dream")
        sidecar = sidecars[-1]
    data = json.loads(sidecar.read_text())
    if data.get("applied"):
        raise SystemExit(
            f"Последний dream ({data['date']}) уже применён. Сгенерируйте новый: brain dream"
        )

    profile = read_profile()
    if not INTERESTS_RE.search(profile):
        raise SystemExit("В profile.md нет раздела «## Интересы» — применять некуда.")

    ts = dt.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    backup = config.DREAMS_DIR / f"profile-backup-{ts}.md"
    backup.write_text(profile, encoding="utf-8")

    new_section = data["new_interests_section"].strip()
    updated = INTERESTS_RE.sub(lambda m: new_section + "\n", profile, count=1)
    config.PROFILE_PATH.write_text(updated, encoding="utf-8")

    data["applied"] = True
    data["applied_at"] = dt.datetime.now().isoformat(timespec="seconds")
    data["backup"] = str(backup)
    write_json_atomic(sidecar, data)
    return str(backup)


def _send_summary_to_telegram(result: dict, path, today: str) -> None:
    """Выжимка сна в Telegram с кнопками ✅ Применить / ❌ Пропустить — никакого молчаливого
    автоприменения к profile.md, решение всегда за владельцем. Ошибки не роняют dream."""
    try:
        from .telegram import is_configured, send_with_inline

        if not is_configured():
            return
        changes = "\n".join(
            f"• {c['was']} → {c['becomes']}" for c in result["profile_changes"]
        ) or "• изменений не предложено"
        text = (
            f"💭 Dream: {result['headline']}\n\n"
            f"Предлагаемые изменения профиля:\n{changes}\n\n"
            f"Полный файл: {path}"
        )
        buttons = [
            [
                {"text": "✅ Применить", "callback_data": f"dream:apply:{today}"},
                {"text": "❌ Пропустить", "callback_data": f"dream:skip:{today}"},
            ]
        ]
        if send_with_inline(text, buttons):
            print("Предложение сна отправлено в Telegram — жду решения кнопкой.")
    except Exception as e:
        print(f"Telegram: {type(e).__name__}: {e} — dream сохранён локально.")
