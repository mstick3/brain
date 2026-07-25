"""Общая настройка тестов.

Главное правило: тесты НИКОГДА не трогают реальный ~/brain. Перед импортом
любого модуля brain подменяем BRAIN_HOME на временную папку — config читает
эту переменную на этапе импорта, поэтому подмена должна случиться раньше.
"""
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="brain-tests-")
os.environ["BRAIN_HOME"] = _TMP
# Ключей в тестах нет и быть не должно: сюда не ходит ни один сетевой вызов.
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("TELEGRAM_BOT_TOKEN", None)
os.environ.pop("TELEGRAM_CHAT_ID", None)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from brain import config  # noqa: E402


def test_brain_home_is_isolated():
    """Страховка: если изоляция сломается, упадёт этот тест, а не данные."""
    assert config.BRAIN_DIR == Path(_TMP)
    assert config.BRAIN_DIR != Path.home() / "brain"


@pytest.fixture()
def brain_home(tmp_path, monkeypatch):
    """Свежая папка BRAIN_HOME на один тест: пути config переставлены на неё."""
    base = config.BRAIN_DIR
    for name in (
        "BRAIN_DIR", "VAULT_DIR", "REFLECTIONS_DIR", "DIGEST_DIR", "DREAMS_DIR", "LOGS_DIR",
        "DB_PATH", "PROFILE_PATH", "STATE_PATH", "ENV_PATH", "SETTINGS_PATH", "FOLLOWS_PATH",
        "QUEUE_PATH", "TOPICS_PATH", "SEEN_PATH", "SUGGESTIONS_PATH", "COOKIES_PATH",
        "WATCHLIST_PATH", "PREFERENCES_PATH", "SOURCES_PATH",
    ):
        old = getattr(config, name)
        new = tmp_path if name == "BRAIN_DIR" else tmp_path / Path(old).relative_to(base)
        monkeypatch.setattr(config, name, new)
    return tmp_path
