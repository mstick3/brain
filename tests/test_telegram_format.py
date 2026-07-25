"""Форматирование для Telegram: нарезка по лимиту 4096 и Markdown → HTML."""
from brain.telegram import MAX_LEN, _md_to_html, _split


def test_short_text_is_one_chunk():
    assert _split("привет") == ["привет"]


def test_long_text_split_within_limit():
    text = "\n".join(f"строка {i} " + "х" * 100 for i in range(200))
    chunks = _split(text)
    assert len(chunks) > 1
    assert all(len(c) <= MAX_LEN for c in chunks)


def test_split_keeps_all_lines():
    text = "\n".join(f"пункт {i}" for i in range(500))
    chunks = _split(text)
    joined = "\n".join(chunks)
    for i in (0, 250, 499):
        assert f"пункт {i}" in joined


def test_split_handles_line_without_breaks():
    """Абзац без переносов длиннее лимита раньше терялся хвостом — теперь режется целиком."""
    text = "".join(str(i % 10) for i in range(12000))
    chunks = _split(text)
    assert len(chunks) > 1
    assert all(len(c) <= MAX_LEN for c in chunks)
    assert "".join(chunks) == text


def test_split_keeps_tail_after_long_line():
    text = "я" * 9000 + "\nхвост важен"
    assert "хвост важен" in "".join(_split(text))


def test_md_to_html_escapes_html_from_notes():
    # заголовок статьи может содержать <, & — иначе Telegram отвергнет разметку
    assert _md_to_html("C++ <template> & co") == "C++ &lt;template&gt; &amp; co"


def test_md_to_html_bold_italic_code_links():
    assert _md_to_html("**жирный**") == "<b>жирный</b>"
    assert _md_to_html("*курсив*") == "<i>курсив</i>"
    assert _md_to_html("`код`") == "<code>код</code>"
    assert _md_to_html("[текст](https://x.com/a)") == '<a href="https://x.com/a">текст</a>'


def test_md_to_html_headers_become_bold():
    assert _md_to_html("## Идеи дня") == "<b>Идеи дня</b>"


def test_md_to_html_keeps_list_markers():
    # маркер списка не должен превратиться в курсив
    assert _md_to_html("* пункт списка") == "* пункт списка"
    assert _md_to_html("- пункт") == "- пункт"
