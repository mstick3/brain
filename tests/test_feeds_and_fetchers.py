"""Подписки (follows.json, RSS канала) и разбор ссылок на видео."""
import pytest

from brain import feeds, fetchers
from brain.fetchers import FetchError, youtube_video_id

CHANNEL_RSS = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
  <title>Канал про ИИ</title>
  <entry>
    <yt:videoId>aaaaaaaaaaa</yt:videoId>
    <title>Свежее видео</title>
    <published>2026-07-24T10:00:00+00:00</published>
  </entry>
  <entry>
    <yt:videoId>bbbbbbbbbbb</yt:videoId>
    <title>Старое видео</title>
    <published>2026-07-20T10:00:00+00:00</published>
  </entry>
</feed>"""


@pytest.mark.parametrize(
    "url,video_id",
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtube.com/watch?list=PL123&v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/live/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/embed/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ],
)
def test_youtube_video_id_forms(url, video_id):
    assert youtube_video_id(url) == video_id


def test_youtube_video_id_none_for_other_platforms():
    assert youtube_video_id("https://podcast.example.com/episode-1") is None


def test_check_media_url_blocks_local_paths():
    # yt-dlp принимает локальные пути — до него такие «ссылки» доходить не должны
    with pytest.raises(FetchError):
        fetchers.check_media_url("file:///home/user/secret.mp4")
    with pytest.raises(FetchError):
        fetchers.check_media_url("http://127.0.0.1:8000/video.mp4")


def test_check_media_url_allows_youtube():
    assert fetchers.check_media_url("https://youtu.be/dQw4w9WgXcQ")


def test_feed_rss_parsed(monkeypatch):
    monkeypatch.setattr(feeds, "fetch_bytes", lambda url, timeout=30: CHANNEL_RSS.encode())
    entries = feeds._fetch_feed_rss("UC" + "x" * 22)
    assert [e["video_id"] for e in entries] == ["aaaaaaaaaaa", "bbbbbbbbbbb"]
    assert entries[0]["url"] == "https://www.youtube.com/watch?v=aaaaaaaaaaa"
    assert entries[0]["channel_title"] == "Канал про ИИ"


def test_feed_html_stub_becomes_fetch_error(monkeypatch):
    """YouTube иногда отдаёт HTML вместо ленты: должен сработать фолбэк, а не падение daily."""
    monkeypatch.setattr(feeds, "fetch_bytes", lambda url, timeout=30: b'<html><head><meta charset="utf-8"><body>503')
    with pytest.raises(FetchError):
        feeds._fetch_feed_rss("UC" + "x" * 22)


def test_fetch_feed_falls_back_to_ytdlp(monkeypatch):
    monkeypatch.setattr(feeds, "fetch_bytes", lambda url, timeout=30: b'<html><head><meta charset="utf-8"><body>503')
    monkeypatch.setattr(
        feeds, "_fetch_feed_ytdlp", lambda channel_id, limit=15: [{"video_id": "zzz"}]
    )
    assert feeds.fetch_feed("UC" + "x" * 22) == [{"video_id": "zzz"}]


def test_follows_roundtrip_and_mark_seen(brain_home):
    feeds.save_follows({"channels": [{"channel_id": "UC1", "title": "Канал", "url": "u"}], "seen": []})
    feeds.mark_seen(["v1", "v2"])
    feeds.mark_seen(["v2", "v3"])
    data = feeds.load_follows()
    assert data["seen"] == ["v1", "v2", "v3"]  # без дублей, отсортировано
    assert data["channels"][0]["title"] == "Канал"


def test_load_follows_defaults_on_corrupted_file(brain_home):
    brain_home.joinpath("follows.json").write_text("{обрыв", encoding="utf-8")
    data = feeds.load_follows()
    assert data == {"channels": [], "seen": []}


def test_unfollow_by_title_part(brain_home):
    feeds.save_follows({
        "channels": [
            {"channel_id": "UC1", "title": "Первый канал", "url": "https://youtube.com/@first"},
            {"channel_id": "UC2", "title": "Второй канал", "url": "https://youtube.com/@second"},
        ],
        "seen": [],
    })
    removed = feeds.unfollow("первый")
    assert removed["channel_id"] == "UC1"
    assert [c["channel_id"] for c in feeds.load_follows()["channels"]] == ["UC2"]
    assert feeds.unfollow("нет такого") is None


def test_queue_roundtrip(brain_home):
    feeds.save_queue([{"url": "https://youtu.be/aaaaaaaaaaa"}])
    assert feeds.load_queue()[0]["url"] == "https://youtu.be/aaaaaaaaaaa"
