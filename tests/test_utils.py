"""Слаги, таймкоды, чанкование, сборка абзацев из сегментов."""
from brain.utils import chunk_text, fmt_duration, fmt_timecode, segments_to_text, slugify


def test_slugify_translit_ru():
    assert slugify("Как работают ИИ-агенты") == "kak-rabotayut-ii-agenty"


def test_slugify_strips_punctuation_and_case():
    assert slugify("AI Agents: What's Next?! (2026)") == "ai-agents-what-s-next-2026"


def test_slugify_limits_length_on_word_boundary():
    slug = slugify("слово " * 40, max_len=30)
    assert len(slug) <= 30
    assert not slug.endswith("-")


def test_slugify_never_empty():
    assert slugify("!!!???") == "video"
    assert slugify("") == "video"


def test_fmt_timecode():
    assert fmt_timecode(0) == "00:00"
    assert fmt_timecode(75) == "01:15"
    assert fmt_timecode(3661) == "1:01:01"


def test_fmt_duration_empty_for_missing():
    assert fmt_duration(None) == ""
    assert fmt_duration(0) == ""
    assert fmt_duration(125) == "02:05"


def test_chunk_text_short_stays_whole():
    assert chunk_text("короткий текст") == ["короткий текст"]
    assert chunk_text("   ") == []


def test_chunk_text_splits_with_overlap_and_keeps_content():
    text = ". ".join(f"предложение номер {i}" for i in range(400))
    chunks = chunk_text(text, target_chars=500, overlap=100)
    assert len(chunks) > 1
    assert all(len(c) <= 500 for c in chunks)
    # ничего не потеряли: каждое предложение встречается хотя бы в одном куске
    joined = " ".join(chunks)
    assert "предложение номер 0" in joined
    assert "предложение номер 399" in joined


def test_chunk_text_terminates_on_text_without_separators():
    chunks = chunk_text("а" * 5000, target_chars=1000, overlap=200)
    assert len(chunks) >= 5
    assert "".join(chunks).count("а") >= 5000


def test_segments_to_text_groups_into_paragraphs_with_timecodes():
    segments = [(0.0, "первый кусок"), (5.0, "второй кусок"), (65.0, "третий кусок")]
    text = segments_to_text(segments, para_chars=20)
    assert text.startswith("[00:00] первый кусок второй кусок")
    assert "[01:05] третий кусок" in text


def test_segments_to_text_skips_empty():
    assert segments_to_text([(0.0, "   "), (1.0, "\n")]) == ""
