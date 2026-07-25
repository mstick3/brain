"""settings.json: язык вывода, режим голоса, куки YouTube."""
import json

import pytest

from brain import config, prefs


def test_default_language_is_ru(brain_home):
    assert config.get_output_language() == "ru"


def test_switch_language(brain_home):
    config.set_output_language("en")
    assert config.get_output_language() == "en"
    config.set_output_language("ru")
    assert config.get_output_language() == "ru"


def test_unknown_language_rejected(brain_home):
    with pytest.raises(SystemExit):
        config.set_output_language("de")


def test_corrupted_settings_fall_back_to_defaults(brain_home):
    (brain_home / "settings.json").write_text("{обрыв файла", encoding="utf-8")
    assert config.get_output_language() == "ru"
    assert config.get_voice_reply_mode() == "voice"


def test_voice_mode_roundtrip(brain_home):
    assert config.get_voice_reply_mode() == "voice"
    config.set_voice_reply_mode("text")
    assert config.get_voice_reply_mode() == "text"
    with pytest.raises(SystemExit):
        config.set_voice_reply_mode("шёпотом")


def test_settings_writes_do_not_lose_other_keys(brain_home):
    config.set_output_language("en")
    config.set_voice_reply_mode("text")
    config.set_youtube_account(True)
    saved = json.loads((brain_home / "settings.json").read_text())
    assert saved == {"output_language": "en", "voice_reply_mode": "text", "youtube_account": True}


def test_cookiefile_only_when_connected_and_file_exists(brain_home):
    assert config.get_cookiefile() is None
    config.set_youtube_account(True)
    assert config.get_cookiefile() is None  # флаг есть, файла нет
    (brain_home / ".yt-cookies.txt").write_text("# cookies", encoding="utf-8")
    assert config.get_cookiefile() == str(brain_home / ".yt-cookies.txt")


def test_prefs_records_and_trims(brain_home):
    for i in range(prefs.MAX_KEEP + 5):
        prefs.record("idea", f"идея {i}", liked=True)
    prefs.record("post", "пост", liked=False)
    data = json.loads((brain_home / "preferences.json").read_text())
    assert len(data["liked"]) == prefs.MAX_KEEP
    assert data["liked"][-1]["title"] == f"идея {prefs.MAX_KEEP + 4}"
    assert data["disliked"][0]["kind"] == "post"
