"""Строки CLI на языке вывода (brain lang ru|en).

Раньше сообщения конвейера были захардкожены по-русски, и англоязычный
пользователь получал английские конспекты вперемешку с русским прогрессом.
Ключ ищется в словаре, язык берётся из настроек; неизвестный ключ — это баг,
поэтому падаем сразу, а не молча печатаем пустоту.
"""
from . import config

MESSAGES: dict[str, dict[str, str]] = {
    # конвейер добавления
    "fetching_transcript": {
        "ru": "  Получаю транскрипт...",
        "en": "  Fetching transcript...",
    },
    "transcript_ready": {
        "ru": "  Транскрипт получен ({source}, язык: {language}). Анализирую через Claude...",
        "en": "  Transcript ready ({source}, language: {language}). Analyzing with Claude...",
    },
    "source_subtitles": {"ru": "субтитры YouTube", "en": "YouTube subtitles"},
    "source_whisper": {"ru": "Whisper (локально)", "en": "Whisper, local"},
    "indexing": {
        "ru": "  Индексирую (эмбеддинги)...",
        "en": "  Indexing (embeddings)...",
    },
    "no_subtitles": {
        "ru": "  Субтитров нет — переключаюсь на локальное распознавание (Whisper).",
        "en": "  No subtitles — falling back to local transcription (Whisper).",
    },
    "not_youtube": {
        "ru": "  Это не YouTube — скачиваю аудио и распознаю локально (Whisper).",
        "en": "  Not YouTube — downloading audio and transcribing locally (Whisper).",
    },
    # brain add
    "done_note": {"ru": "  Готово: {path}", "en": "  Done: {path}"},
    "already_in_base": {
        "ru": "  Уже есть в базе — пропускаю (удалите заметку из vault и выполните brain reindex, чтобы добавить заново).",
        "en": "  Already in the base — skipping (delete the note from vault and run brain reindex to re-add).",
    },
    "add_error": {"ru": "  Ошибка: {error}", "en": "  Error: {error}"},
    "add_unexpected_error": {
        "ru": "  Неожиданная ошибка: {error}",
        "en": "  Unexpected error: {error}",
    },
    "file_not_found": {
        "ru": "Ошибка: файл {path} не найден.",
        "en": "Error: file {path} not found.",
    },
    "add_usage": {
        "ru": "Укажите хотя бы одну ссылку: brain add <url> [<url>...] или brain add --file urls.txt",
        "en": "Provide at least one link: brain add <url> [<url>...] or brain add --file urls.txt",
    },
    # brain list
    "base_empty": {
        "ru": "База пуста. Добавьте первое видео: brain add <url>",
        "en": "The base is empty. Add your first video: brain add <url>",
    },
    "total_notes": {"ru": "Всего: {count}", "en": "Total: {count}"},
    # brain reindex
    "reindexed_note": {
        "ru": "  проиндексировано: {name}",
        "en": "  indexed: {name}",
    },
    "reindex_done": {
        "ru": "Индекс пересобран: {count} заметок.",
        "en": "Index rebuilt: {count} notes.",
    },
}


def t(key: str, **kwargs) -> str:
    """Сообщение на текущем языке вывода."""
    lang = config.get_output_language()
    template = MESSAGES[key].get(lang) or MESSAGES[key]["ru"]
    return template.format(**kwargs) if kwargs else template
