"""Строки CLI следуют языку вывода (brain lang ru|en)."""
import pytest

from brain import config
from brain.messages import MESSAGES, t


def test_every_key_has_both_languages():
    for key, variants in MESSAGES.items():
        assert set(variants) == {"ru", "en"}, key
        assert all(v.strip() for v in variants.values()), key


def test_placeholders_match_across_languages():
    """Если в русской строке есть {path}, он обязан быть и в английской."""
    import re

    for key, variants in MESSAGES.items():
        fields = {lang: set(re.findall(r"\{(\w+)\}", text)) for lang, text in variants.items()}
        assert fields["ru"] == fields["en"], key


def test_default_is_russian(brain_home):
    assert t("fetching_transcript") == "  Получаю транскрипт..."
    assert t("total_notes", count=3) == "Всего: 3"


def test_english_after_switch(brain_home):
    config.set_output_language("en")
    assert t("fetching_transcript") == "  Fetching transcript..."
    assert t("total_notes", count=3) == "Total: 3"
    assert t("done_note", path="~/brain/vault/note.md") == "  Done: ~/brain/vault/note.md"


def test_transcript_ready_formats_both_languages(brain_home):
    ru = t("transcript_ready", source=t("source_subtitles"), language="en")
    assert ru == "  Транскрипт получен (субтитры YouTube, язык: en). Анализирую через Claude..."
    config.set_output_language("en")
    en = t("transcript_ready", source=t("source_subtitles"), language="en")
    assert en == "  Transcript ready (YouTube subtitles, language: en). Analyzing with Claude..."


def test_unknown_key_fails_loudly(brain_home):
    with pytest.raises(KeyError):
        t("no_such_message")


def test_ask_prompt_citation_follows_language():
    """«brain lang en» должен давать и английские ссылки на источники, а не «(из видео …)»."""
    from brain import tasks

    for lang in ("ru", "en"):
        prompt = tasks.ASK_SYSTEM.format(
            lang_line=tasks._LANG_LINE[lang], cite_line=tasks._CITE_LINE[lang]
        )
        assert "{cite_line}" not in prompt
        assert "{lang_line}" not in prompt
    assert "из видео" in tasks._CITE_LINE["ru"]
    assert "from the video" in tasks._CITE_LINE["en"]
    assert "из видео" not in tasks._CITE_LINE["en"]
