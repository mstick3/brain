"""Получение метаданных, субтитров (YouTube) и локальное распознавание (Whisper)."""
import re
import sys
import tempfile
from pathlib import Path

from . import config

_YT_ID_PATTERNS = [
    r"(?:youtube\.com/watch\?(?:.*&)?v=)([\w-]{11})",
    r"(?:youtu\.be/)([\w-]{11})",
    r"(?:youtube\.com/shorts/)([\w-]{11})",
    r"(?:youtube\.com/live/)([\w-]{11})",
    r"(?:youtube\.com/embed/)([\w-]{11})",
]


class FetchError(Exception):
    """Понятная пользователю ошибка получения видео."""


def ydl_opts(**extra) -> dict:
    """Базовые опции yt-dlp; добавляет куки YouTube-аккаунта, если он подключён."""
    opts = {"quiet": True, "no_warnings": True}
    cookiefile = config.get_cookiefile()
    if cookiefile:
        opts["cookiefile"] = cookiefile
    opts.update(extra)
    return opts


def youtube_video_id(url: str) -> str | None:
    for pat in _YT_ID_PATTERNS:
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None


def check_media_url(url: str) -> str:
    """Единая проверка ссылки на видео/аудио: только http(s), не в локальную сеть.

    Ссылки приходят из Telegram, из --file, из очереди подписок и от разведчика,
    а дальше идут в yt-dlp, который умеет открывать и локальные пути."""
    from .net import UrlNotAllowed, check_url

    try:
        return check_url(url, what="Ссылка на видео")
    except UrlNotAllowed as e:
        raise FetchError(str(e)) from e


def get_video_info(url: str) -> dict:
    """Метаданные через yt-dlp: title, channel, duration."""
    import yt_dlp

    url = check_media_url(url)

    # ignore_no_formats_error: для метаданных форматы не нужны, а YouTube иногда
    # не отдаёт их залогиненным клиентам («Requested format is not available»)
    opts = ydl_opts(skip_download=True, noplaylist=True, ignore_no_formats_error=True)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as e:
        msg = str(e)
        if "Private video" in msg or "unavailable" in msg.lower():
            raise FetchError(f"Видео недоступно (удалено, приватное или регион заблокирован): {url}") from e
        raise FetchError(f"Не удалось получить информацию о видео {url}: {msg}") from e
    return {
        "id": info.get("id"),
        "title": info.get("title") or "Без названия",
        "channel": info.get("channel") or info.get("uploader") or "Неизвестный канал",
        "duration": info.get("duration"),
        "url": info.get("webpage_url") or url,
        "description": (info.get("description") or "")[:1500],
        "upload_date": info.get("upload_date") or "",
    }


def fetch_youtube_transcript(video_id: str) -> tuple[str, str, list[tuple[float, str]]] | None:
    """Субтитры YouTube. Возвращает (язык, текст_с_таймкодами, сегменты) или None, если субтитров нет."""
    from youtube_transcript_api import YouTubeTranscriptApi
    from youtube_transcript_api._errors import (
        NoTranscriptFound,
        TranscriptsDisabled,
        VideoUnavailable,
    )

    from .utils import segments_to_text

    api = YouTubeTranscriptApi()
    try:
        transcript_list = api.list(video_id)
    except TranscriptsDisabled:
        return None
    except VideoUnavailable as e:
        raise FetchError(f"Видео недоступно: https://youtu.be/{video_id}") from e
    except Exception:
        return None

    transcript = None
    try:
        transcript = transcript_list.find_transcript(["ru", "en"])
    except NoTranscriptFound:
        for t in transcript_list:
            transcript = t
            break
    if transcript is None:
        return None

    try:
        fetched = transcript.fetch()
    except Exception:
        return None

    segments = [(s.start, s.text) for s in fetched]
    if not segments:
        return None
    text = segments_to_text(segments)
    return transcript.language_code.split("-")[0], text, segments


def download_audio(url: str, out_dir: Path) -> Path:
    """Скачивает аудиодорожку через yt-dlp."""
    import yt_dlp

    opts = ydl_opts(
        noplaylist=True,
        format="bestaudio/best",
        outtmpl=str(out_dir / "audio.%(ext)s"),
    )
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except yt_dlp.utils.DownloadError as e:
        raise FetchError(f"Не удалось скачать аудио из {url}: {e}") from e
    files = sorted(out_dir.glob("audio.*"))
    if not files:
        raise FetchError(f"Аудио не скачалось из {url} (файл не найден).")
    return files[0]


def whisper_transcribe(audio_path: Path) -> tuple[str, str]:
    """Локальное распознавание через faster-whisper. Возвращает (язык, текст_с_таймкодами)."""
    from faster_whisper import WhisperModel

    from .utils import segments_to_text

    print(
        f"  Распознаю аудио локально (faster-whisper, модель {config.WHISPER_MODEL}). "
        "При первом запуске скачается модель ~1.5 ГБ — это нормально, подождите...",
        flush=True,
    )
    model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8")
    segments_iter, info = model.transcribe(str(audio_path), vad_filter=True)
    segments = []
    for seg in segments_iter:
        segments.append((seg.start, seg.text))
        print(f"\r  ...распознано {int(seg.end)} сек", end="", flush=True)
    print()
    if not segments:
        raise FetchError("Whisper не смог распознать речь в этом видео (пустой результат).")
    return info.language, segments_to_text(segments)


def get_transcript(url: str, force_whisper: bool = False) -> dict:
    """Главная точка входа: метаданные + транскрипт (субтитры или Whisper)."""
    info = get_video_info(url)
    video_id = youtube_video_id(info["url"]) or youtube_video_id(url)

    if not force_whisper and video_id:
        try:
            result = fetch_youtube_transcript(video_id)
        except FetchError:
            raise
        except Exception:
            result = None
        if result:
            lang, text, _segments = result
            info.update({"language": lang, "transcript": text, "source": "subtitles"})
            return info
        print("  Субтитров нет — переключаюсь на локальное распознавание (Whisper).", flush=True)
    elif not force_whisper and not video_id:
        print("  Это не YouTube — скачиваю аудио и распознаю локально (Whisper).", flush=True)

    with tempfile.TemporaryDirectory() as tmp:
        audio = download_audio(info["url"], Path(tmp))
        lang, text = whisper_transcribe(audio)
    info.update({"language": lang, "transcript": text, "source": "whisper"})
    return info
