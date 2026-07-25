"""Пути, модели и загрузка ключа API из ~/brain/.env."""
import os
from pathlib import Path

from dotenv import load_dotenv

os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")

BRAIN_DIR = Path(os.environ.get("BRAIN_HOME", str(Path.home() / "brain")))
VAULT_DIR = BRAIN_DIR / "vault"
REFLECTIONS_DIR = VAULT_DIR / "reflections"
DIGEST_DIR = BRAIN_DIR / "digest"
DREAMS_DIR = BRAIN_DIR / "dreams"
LOGS_DIR = BRAIN_DIR / ".logs"
DB_PATH = BRAIN_DIR / "index.db"
PROFILE_PATH = BRAIN_DIR / "profile.md"
STATE_PATH = BRAIN_DIR / ".state.json"
ENV_PATH = BRAIN_DIR / ".env"

SETTINGS_PATH = BRAIN_DIR / "settings.json"
FOLLOWS_PATH = BRAIN_DIR / "follows.json"
QUEUE_PATH = BRAIN_DIR / "queue.json"
TOPICS_PATH = BRAIN_DIR / "topics.json"
SEEN_PATH = BRAIN_DIR / "seen.json"
SUGGESTIONS_PATH = BRAIN_DIR / "suggestions.md"
COOKIES_PATH = BRAIN_DIR / ".yt-cookies.txt"
WATCHLIST_PATH = BRAIN_DIR / "watchlist.json"
PREFERENCES_PATH = BRAIN_DIR / "preferences.json"
SOURCES_PATH = BRAIN_DIR / "sources.json"

MAX_ADDS_PER_DAY = 8  # суммарный дневной лимит автодобавлений (подписки + разведчик + статьи)

# Двухуровневый интеллект:
# FAST — массовое (батч-оценка кандидатов, разбор транскриптов и статей в заметки, map-reduce сжатие);
# SMART — мыслительное (дайджест-синтез, идеи, reflect, dream, chat/ask, посты).
MODEL_FAST = "claude-sonnet-4-6"
MODEL_SMART = "claude-fable-5"
CLAUDE_MODEL = MODEL_FAST  # старое имя — совместимость

# Цены $/1M токенов (вход, выход) — для учёта расхода в /status и brain model
MODEL_PRICES = {
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-fable-5": (10.0, 50.0),
}

EMBED_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"
WHISPER_MODEL = "medium"

# Ключ хранится в ~/brain/.env — системной переменной окружения нет,
# поэтому обязательно подгружаем .env перед созданием клиента.
load_dotenv(ENV_PATH)


def ensure_dirs() -> None:
    for d in (VAULT_DIR, REFLECTIONS_DIR, DIGEST_DIR, DREAMS_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)


SUPPORTED_LANGUAGES = ("ru", "en")


def _load_settings() -> dict:
    import json

    if SETTINGS_PATH.exists():
        try:
            return json.loads(SETTINGS_PATH.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save_settings(settings: dict) -> None:
    from .storage import write_json_atomic

    write_json_atomic(SETTINGS_PATH, settings)


def get_output_language() -> str:
    lang = _load_settings().get("output_language", "ru")
    return lang if lang in SUPPORTED_LANGUAGES else "ru"


def set_output_language(lang: str) -> None:
    if lang not in SUPPORTED_LANGUAGES:
        raise SystemExit(f"Неизвестный язык: {lang}. Доступны: {', '.join(SUPPORTED_LANGUAGES)}")
    settings = _load_settings()
    settings["output_language"] = lang
    _save_settings(settings)


VOICE_REPLY_MODES = ("text", "voice")  # voice = текст + голосовое сообщение


def get_voice_reply_mode() -> str:
    mode = _load_settings().get("voice_reply_mode", "voice")
    return mode if mode in VOICE_REPLY_MODES else "voice"


def set_voice_reply_mode(mode: str) -> None:
    if mode not in VOICE_REPLY_MODES:
        raise SystemExit(f"voice_reply_mode должен быть одним из: {', '.join(VOICE_REPLY_MODES)}")
    settings = _load_settings()
    settings["voice_reply_mode"] = mode
    _save_settings(settings)


def get_cookiefile() -> str | None:
    """Файл куки YouTube-аккаунта, если пользователь подключил аккаунт (brain youtube connect)."""
    if _load_settings().get("youtube_account") and COOKIES_PATH.exists():
        return str(COOKIES_PATH)
    return None


def set_youtube_account(enabled: bool) -> None:
    settings = _load_settings()
    settings["youtube_account"] = enabled
    _save_settings(settings)


def require_api_key() -> str:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit(
            "Ошибка: не найден ANTHROPIC_API_KEY.\n"
            f"Добавьте строку ANTHROPIC_API_KEY=sk-ant-... в файл {ENV_PATH}"
        )
    return key
