"""Подписки на YouTube-каналы: follows.json, RSS-лента, очередь queue.json."""
import json
import xml.etree.ElementTree as ET

from . import config
from .fetchers import FetchError
from .net import fetch_bytes
from .storage import write_json_atomic

_ATOM = "{http://www.w3.org/2005/Atom}"
_YT = "{http://www.youtube.com/xml/schemas/2015}"

MIN_DURATION_SEC = 3 * 60
MAX_DURATION_SEC = 4 * 3600
MAX_ADDS_PER_RUN = 5


def _load(path, default):
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return default


def _save(path, data) -> None:
    write_json_atomic(path, data)


def load_follows() -> dict:
    data = _load(config.FOLLOWS_PATH, {})
    data.setdefault("channels", [])
    data.setdefault("seen", [])
    return data


def save_follows(data: dict) -> None:
    _save(config.FOLLOWS_PATH, data)


def load_queue() -> list:
    return _load(config.QUEUE_PATH, [])


def save_queue(queue: list) -> None:
    _save(config.QUEUE_PATH, queue)


def resolve_channel(url_or_id: str) -> dict:
    """Ссылка на канал → {channel_id, title, url}."""
    if url_or_id.startswith("UC") and len(url_or_id) == 24:
        channel_id = url_or_id
        url = f"https://www.youtube.com/channel/{channel_id}"
        entries = fetch_feed(channel_id)
        title = entries[0]["channel_title"] if entries else channel_id
        return {"channel_id": channel_id, "title": title, "url": url}

    import yt_dlp

    from .fetchers import ydl_opts

    opts = ydl_opts(extract_flat=True, playlist_items="0")
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url_or_id, download=False)
    except yt_dlp.utils.DownloadError as e:
        raise FetchError(f"Не удалось открыть канал {url_or_id}: {e}") from e
    channel_id = info.get("channel_id") or info.get("id")
    if not channel_id or not channel_id.startswith("UC"):
        raise FetchError(f"Не удалось определить channel_id для {url_or_id}.")
    return {
        "channel_id": channel_id,
        "title": info.get("channel") or info.get("title") or channel_id,
        "url": info.get("channel_url") or f"https://www.youtube.com/channel/{channel_id}",
    }


def fetch_feed(channel_id: str) -> list[dict]:
    """Последние видео канала: сначала пробуем RSS, при отказе — yt-dlp."""
    try:
        return _fetch_feed_rss(channel_id)
    except FetchError:
        return _fetch_feed_ytdlp(channel_id)


def _fetch_feed_ytdlp(channel_id: str, limit: int = 15) -> list[dict]:
    """Свежие видео канала через yt-dlp (вкладка /videos, новые сверху)."""
    import yt_dlp

    from .fetchers import ydl_opts

    url = f"https://www.youtube.com/channel/{channel_id}/videos"
    opts = ydl_opts(extract_flat=True, playlist_items=f"1-{limit}")
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as e:
        raise FetchError(f"Не удалось получить список видео канала {channel_id}: {e}") from e
    channel_title = info.get("channel") or info.get("title") or channel_id
    entries = []
    for e in info.get("entries") or []:
        vid = e.get("id")
        if not vid:
            continue
        entries.append(
            {
                "video_id": vid,
                "title": e.get("title") or "",
                "published": "",
                "duration": e.get("duration"),
                "url": f"https://www.youtube.com/watch?v={vid}",
                "channel_title": channel_title,
            }
        )
    if not entries:
        raise FetchError(f"Канал {channel_id}: список видео пуст или недоступен.")
    return entries


def _fetch_feed_rss(channel_id: str) -> list[dict]:
    """Последние видео канала из RSS (без ключей API)."""
    url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    try:
        xml_data = fetch_bytes(url, timeout=30)
    except Exception as e:
        raise FetchError(f"Не удалось получить RSS канала {channel_id}: {e}") from e
    # YouTube иногда отдаёт HTML-заглушку вместо ленты: разбор должен уронить
    # только этот путь (дальше сработает фолбэк на yt-dlp), а не весь brain daily.
    try:
        root = ET.fromstring(xml_data)
    except ET.ParseError as e:
        raise FetchError(f"RSS канала {channel_id} не разобрался как XML: {e}") from e
    channel_title = ""
    title_el = root.find(f"{_ATOM}title")
    if title_el is not None:
        channel_title = title_el.text or ""
    entries = []
    for entry in root.findall(f"{_ATOM}entry"):
        vid = entry.findtext(f"{_YT}videoId")
        if not vid:
            continue
        entries.append(
            {
                "video_id": vid,
                "title": entry.findtext(f"{_ATOM}title") or "",
                "published": entry.findtext(f"{_ATOM}published") or "",
                "url": f"https://www.youtube.com/watch?v={vid}",
                "channel_title": channel_title,
            }
        )
    return entries


def follow(url_or_id: str) -> dict:
    """Подписаться. Все текущие видео, кроме самого свежего, помечаются просмотренными."""
    channel = resolve_channel(url_or_id)
    data = load_follows()
    if any(c["channel_id"] == channel["channel_id"] for c in data["channels"]):
        print(f"Уже подписаны на: {channel['title']}")
        return channel
    entries = fetch_feed(channel["channel_id"])
    seen = set(data["seen"])
    # Свежайшее видео оставляем «новым», чтобы следующий daily его подхватил
    for e in entries[1:]:
        seen.add(e["video_id"])
    data["seen"] = sorted(seen)
    data["channels"].append(channel)
    save_follows(data)
    return channel


def unfollow(query: str) -> dict | None:
    data = load_follows()
    q = query.lower().strip()
    for i, c in enumerate(data["channels"]):
        if q in (c["channel_id"].lower(), c["url"].lower()) or q in c["title"].lower():
            removed = data["channels"].pop(i)
            save_follows(data)
            return removed
    return None


def new_candidates() -> list[dict]:
    """Новые видео со всех подписок (не просмотренные и не добавленные в базу)."""
    from .indexer import url_exists

    data = load_follows()
    seen = set(data["seen"])
    candidates = []
    for channel in data["channels"]:
        try:
            entries = fetch_feed(channel["channel_id"])
        except FetchError as e:
            print(f"  Пропускаю канал {channel['title']}: {e}")
            continue
        for e in entries:
            if e["video_id"] in seen or url_exists(e["url"]):
                continue
            e["channel"] = channel["title"]
            candidates.append(e)
    candidates.sort(key=lambda e: e.get("published", ""), reverse=True)
    return candidates


def mark_seen(video_ids: list[str]) -> None:
    data = load_follows()
    seen = set(data["seen"])
    seen.update(video_ids)
    data["seen"] = sorted(seen)
    save_follows(data)
