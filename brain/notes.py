"""Создание и чтение Markdown-заметок в vault (совместимо с Obsidian)."""
import datetime as dt
import re
from pathlib import Path

import yaml

from . import config
from .utils import fmt_duration, slugify


def build_note(analysis: dict, video_info: dict, transcript: str) -> str:
    frontmatter = {
        "title": analysis["title"],
        "channel": video_info.get("channel", ""),
        "url": video_info.get("url", ""),
        "date_added": dt.datetime.now().isoformat(timespec="seconds"),
        "duration": fmt_duration(video_info.get("duration")),
        "language": video_info.get("language", ""),
        "tags": analysis.get("tags", []),
    }
    fm = yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False).strip()

    theses = "\n".join(f"- {t}" for t in analysis.get("theses", []))
    quotes = "\n".join(
        f"> **[{q.get('timecode', '?')}]** {q.get('text', '')}\n"
        for q in analysis.get("quotes", [])
    )
    ideas = "\n".join(f"- {i}" for i in analysis.get("personal_ideas", [])) or "- (пересечений с профилем не найдено)"

    return f"""---
{fm}
---

## Суть

{analysis.get('summary', '')}

## Ключевые тезисы

{theses}

## Сильные цитаты

{quotes}
## Идеи и зацепки для меня

{ideas}

## Полный транскрипт

<details>
<summary>Показать транскрипт</summary>

{transcript}

</details>
"""


def save_note(analysis: dict, video_info: dict, transcript: str) -> Path:
    config.ensure_dirs()
    date = dt.date.today().isoformat()
    slug = slugify(analysis["title"])
    path = config.VAULT_DIR / f"{date}-{slug}.md"
    counter = 2
    while path.exists():
        path = config.VAULT_DIR / f"{date}-{slug}-{counter}.md"
        counter += 1
    path.write_text(build_note(analysis, video_info, transcript), encoding="utf-8")
    return path


def parse_note(path: Path) -> dict | None:
    """Читает заметку: frontmatter + секции + транскрипт."""
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    if not m:
        return None
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        return None
    body = m.group(2)

    transcript = ""
    dm = re.search(r"<details>.*?<summary>.*?</summary>\s*(.*?)\s*</details>", body, re.DOTALL)
    if dm:
        transcript = dm.group(1).strip()
        body_wo_transcript = body[: dm.start()].strip()
    else:
        body_wo_transcript = body.strip()

    body_wo_transcript = re.sub(r"## Полный транскрипт\s*$", "", body_wo_transcript).strip()

    return {
        "path": path,
        "meta": meta,
        "body": body_wo_transcript,
        "transcript": transcript,
    }


def is_reflection(note: dict) -> bool:
    return "reflections" in note["path"].parts


def all_notes(include_reflections: bool = True) -> list[dict]:
    config.ensure_dirs()
    notes = []
    for path in sorted(config.VAULT_DIR.rglob("*.md")):
        parsed = parse_note(path)
        if parsed and (include_reflections or "reflections" not in path.parts):
            notes.append(parsed)
    return notes


def note_date(note: dict) -> dt.datetime:
    raw = str(note["meta"].get("date_added", ""))
    try:
        return dt.datetime.fromisoformat(raw)
    except ValueError:
        return dt.datetime.fromtimestamp(note["path"].stat().st_mtime)
