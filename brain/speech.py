"""Голос: локальная расшифровка входящих голосовых (faster-whisper) и синтез ответа
(macOS `say` → ffmpeg в opus/ogg для Telegram sendVoice). Никаких внешних сервисов.
"""
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from . import config

TTS_VOICE = {"ru": "Milena", "en": "Samantha"}
MAX_SPEECH_CHARS = 1200  # длинные ответы озвучиваем усечённо — голосовая заметка не читалка


def transcribe_voice(audio_path: Path) -> tuple[str, str]:
    """Локальное распознавание короткого голосового через faster-whisper. Возвращает (язык, текст)."""
    from faster_whisper import WhisperModel

    model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8")
    segments, info = model.transcribe(str(audio_path), vad_filter=True)
    text = " ".join(seg.text.strip() for seg in segments).strip()
    if not text:
        raise RuntimeError("Whisper не распознал речь в этом голосовом (пустой результат).")
    return info.language, text


def clean_for_speech(text: str) -> str:
    """Убирает markdown/HTML-разметку и ссылки перед синтезом — иначе `say` читает звёздочки и URL вслух."""
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    text = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n{2,}", ". ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def synthesize_speech(text: str, lang: str) -> Path | None:
    """Синтез речи в ogg/opus (готово для Telegram sendVoice). None, если TTS недоступен или нечего озвучивать.

    Никогда не бросает исключений — озвучка необязательна, текстовый ответ уже отправлен отдельно."""
    if not shutil.which("say") or not shutil.which("ffmpeg"):
        return None
    spoken = clean_for_speech(text)[:MAX_SPEECH_CHARS]
    if not spoken:
        return None
    voice = TTS_VOICE.get(lang, TTS_VOICE["ru"])
    tmp_dir = Path(tempfile.mkdtemp(prefix="brain-tts-"))
    aiff = tmp_dir / "speech.aiff"
    ogg = tmp_dir / f"{uuid.uuid4().hex}.ogg"
    try:
        subprocess.run(
            ["say", "-v", voice, "-o", str(aiff), spoken], check=True, capture_output=True, timeout=60
        )
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(aiff), "-c:a", "libopus", "-b:a", "32k", "-ar", "48000", str(ogg)],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return ogg
    except Exception:
        return None
    finally:
        aiff.unlink(missing_ok=True)
