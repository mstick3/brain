"""Заметка vault: сборка, разбор, round-trip, именование файлов."""
import datetime as dt

from brain import config, notes

ANALYSIS = {
    "title": "Агенты и память",
    "tags": ["ai", "agents"],
    "summary": "Про то, как агентам нужна долговременная память.",
    "theses": ["Память важнее размера модели", "Контекст ≠ память"],
    "quotes": [{"text": "Память — это компрессия опыта", "timecode": "12:30"}],
    "personal_ideas": ["Прикрутить sidecar-память к Brain"],
}

VIDEO_INFO = {
    "channel": "Тестовый канал",
    "url": "https://youtu.be/abcdefghijk",
    "duration": 3725,
    "language": "ru",
}

TRANSCRIPT = "[00:00] Начало разговора\n[12:30] Память — это компрессия опыта"


def test_build_note_contains_all_sections():
    md = notes.build_note(ANALYSIS, VIDEO_INFO, TRANSCRIPT)
    for section in ("## Суть", "## Ключевые тезисы", "## Сильные цитаты",
                    "## Идеи и зацепки для меня", "## Полный транскрипт"):
        assert section in md
    assert "**[12:30]**" in md
    assert "Тестовый канал" in md


def test_build_note_empty_ideas_gets_placeholder():
    md = notes.build_note({**ANALYSIS, "personal_ideas": []}, VIDEO_INFO, TRANSCRIPT)
    assert "(пересечений с профилем не найдено)" in md


def test_note_roundtrip(brain_home):
    path = notes.save_note(ANALYSIS, VIDEO_INFO, TRANSCRIPT)
    parsed = notes.parse_note(path)
    assert parsed is not None
    assert parsed["meta"]["title"] == "Агенты и память"
    assert parsed["meta"]["tags"] == ["ai", "agents"]
    assert parsed["meta"]["duration"] == "1:02:05"
    assert parsed["transcript"] == TRANSCRIPT
    assert "Память важнее размера модели" in parsed["body"]
    # транскрипт не должен утечь в «содержательную» часть — иначе он попадёт
    # в индекс дважды и раздует промпты
    assert "## Полный транскрипт" not in parsed["body"]


def test_save_note_does_not_overwrite_same_day_same_title(brain_home):
    first = notes.save_note(ANALYSIS, VIDEO_INFO, TRANSCRIPT)
    second = notes.save_note(ANALYSIS, VIDEO_INFO, TRANSCRIPT)
    assert first != second
    assert second.name.endswith("-2.md")
    assert first.exists() and second.exists()


def test_save_note_filename_starts_with_date(brain_home):
    path = notes.save_note(ANALYSIS, VIDEO_INFO, TRANSCRIPT)
    assert path.name.startswith(dt.date.today().isoformat())
    assert path.parent == config.VAULT_DIR


def test_parse_note_ignores_file_without_frontmatter(brain_home, tmp_path):
    bad = tmp_path / "plain.md"
    bad.write_text("просто текст без заголовка", encoding="utf-8")
    assert notes.parse_note(bad) is None


def test_parse_note_survives_broken_yaml(brain_home, tmp_path):
    bad = tmp_path / "broken.md"
    bad.write_text("---\ntitle: [не закрыт\n---\n\nтело\n", encoding="utf-8")
    assert notes.parse_note(bad) is None


def test_all_notes_can_skip_reflections(brain_home):
    notes.save_note(ANALYSIS, VIDEO_INFO, TRANSCRIPT)
    config.REFLECTIONS_DIR.mkdir(parents=True, exist_ok=True)
    (config.REFLECTIONS_DIR / "2026-07-19-reflection.md").write_text(
        "---\ntitle: Рефлексия\ntags: []\n---\n\nтекст\n", encoding="utf-8"
    )
    assert len(notes.all_notes()) == 2
    assert len(notes.all_notes(include_reflections=False)) == 1


def test_note_date_falls_back_to_mtime(brain_home, tmp_path):
    path = tmp_path / "n.md"
    path.write_text("---\ntitle: X\ndate_added: не-дата\n---\n\nтело\n", encoding="utf-8")
    note = notes.parse_note(path)
    assert isinstance(notes.note_date(note), dt.datetime)
