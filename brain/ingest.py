"""Единый конвейер добавления видео: транскрипт → анализ → заметка → индекс."""
from pathlib import Path

from .analyze import analyze_transcript
from .fetchers import get_transcript
from .indexer import index_note_path, url_exists
from .notes import save_note


def add_video(url: str, profile: str, force_whisper: bool = False) -> Path | None:
    """Добавляет одно видео. Возвращает путь к заметке или None, если уже в базе."""
    if url_exists(url):
        return None
    print("  Получаю транскрипт...", flush=True)
    info = get_transcript(url, force_whisper=force_whisper)
    source = "субтитры YouTube" if info["source"] == "subtitles" else "Whisper (локально)"
    print(
        f"  Транскрипт получен ({source}, язык: {info['language']}). Анализирую через Claude...",
        flush=True,
    )
    analysis = analyze_transcript(info["transcript"], info, profile)
    note_path = save_note(analysis, info, info["transcript"])
    print("  Индексирую (эмбеддинги)...", flush=True)
    index_note_path(note_path)
    return note_path
