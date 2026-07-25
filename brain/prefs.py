"""Петля предпочтений: реакции 👍/👎 на идеи и посты, хранение в ~/brain/preferences.json.

Используется build_ideas() (tasks.py), чтобы будущие предложения учитывали,
что владельцу заходило, а что нет.
"""
import datetime as dt
import json

from . import config
from .storage import write_json_atomic

MAX_KEEP = 40  # сколько реакций каждого типа храним


def _load() -> dict:
    if config.PREFERENCES_PATH.exists():
        try:
            data = json.loads(config.PREFERENCES_PATH.read_text())
            data.setdefault("liked", [])
            data.setdefault("disliked", [])
            return data
        except json.JSONDecodeError:
            pass
    return {"liked": [], "disliked": []}


def _save(data: dict) -> None:
    write_json_atomic(config.PREFERENCES_PATH, data)


def record(kind: str, title: str, liked: bool) -> None:
    """kind: "idea" | "post". Сохраняет реакцию, режет старые записи."""
    data = _load()
    bucket = "liked" if liked else "disliked"
    data[bucket].append({"kind": kind, "title": title, "date": dt.date.today().isoformat()})
    data[bucket] = data[bucket][-MAX_KEEP:]
    _save(data)


def summary_for_prompt(limit: int = 8) -> str:
    """Компактная сводка прошлых реакций для system-промпта build_ideas()."""
    data = _load()
    liked = [f'- {i["title"]}' for i in data["liked"][-limit:]]
    disliked = [f'- {i["title"]}' for i in data["disliked"][-limit:]]
    if not liked and not disliked:
        return "(реакций пока нет — это первый прогон)"
    parts = []
    if liked:
        parts.append("Понравилось раньше (усиливай похожее):\n" + "\n".join(liked))
    if disliked:
        parts.append("Не понравилось раньше (не повторяй похожее без сильной причины):\n" + "\n".join(disliked))
    return "\n\n".join(parts)
