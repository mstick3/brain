"""Разбор лент источников, HTML→текст, свежесть и защита загрузки."""
import datetime as dt

import pytest

from brain import sources

RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel>
  <title>Блог</title>
  <item>
    <title>Как мы строили агента</title>
    <link>https://blog.example.com/agent</link>
    <pubDate>Tue, 21 Jul 2026 10:00:00 +0000</pubDate>
    <description>Кратко о том, что получилось</description>
  </item>
  <item>
    <title>Второй пост</title>
    <link>https://blog.example.com/second</link>
    <pubDate>Mon, 20 Jul 2026 10:00:00 +0000</pubDate>
    <description>Ещё текст</description>
  </item>
</channel></rss>"""

ATOM = """<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom-лента</title>
  <entry>
    <title>Заголовок Atom</title>
    <link href="https://example.com/atom-post"/>
    <published>2026-07-21T10:00:00Z</published>
    <summary>Описание</summary>
  </entry>
</feed>"""


def test_parse_rss():
    entries = sources.parse_feed(RSS.encode())
    assert [e["title"] for e in entries] == ["Как мы строили агента", "Второй пост"]
    assert entries[0]["url"] == "https://blog.example.com/agent"
    assert entries[0]["summary"] == "Кратко о том, что получилось"


def test_parse_atom_link_href():
    entries = sources.parse_feed(ATOM.encode())
    assert len(entries) == 1
    assert entries[0]["url"] == "https://example.com/atom-post"
    assert entries[0]["published"].startswith("2026-07-21")


def test_parse_feed_skips_entries_without_title_or_link():
    xml = """<rss><channel><item><title>Без ссылки</title></item>
    <item><link>https://x.com/a</link></item></channel></rss>"""
    assert sources.parse_feed(xml.encode()) == []


def test_parse_feed_raises_on_html_stub():
    import xml.etree.ElementTree as ET

    with pytest.raises(ET.ParseError):
        sources.parse_feed(b'<html><head><meta charset="utf-8"><body>503 Service Unavailable')


def test_html_to_text_drops_scripts_and_tags():
    html = """<html><head><style>.a{color:red}</style></head>
    <body><script>alert(1)</script><h1>Заголовок</h1><p>Первый абзац</p>
    <p>Второй&nbsp;абзац &amp; хвост</p></body></html>"""
    text = sources.html_to_text(html)
    assert "alert(1)" not in text
    assert "color:red" not in text
    assert "Заголовок" in text
    assert "Второй\xa0абзац & хвост" in text


def test_parse_date_formats():
    assert sources._parse_date("2026-07-21T10:00:00Z") == dt.date(2026, 7, 21)
    assert sources._parse_date("Tue, 21 Jul 2026 10:00:00 +0000") == dt.date(2026, 7, 21)
    assert sources._parse_date("вчера") is None


def test_fresh_window():
    today = dt.date.today().isoformat()
    old = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    assert sources._fresh(today, 7)
    assert not sources._fresh(old, 7)
    assert sources._fresh("непонятно", 7)  # дату не разобрали — решает оценщик


def test_http_get_rejects_file_scheme():
    from brain.net import UrlNotAllowed

    # ссылка из чужой ленты не должна давать читать локальные файлы
    with pytest.raises(UrlNotAllowed):
        sources._http_get("file:///etc/passwd")


def test_http_get_passes_user_agent_and_cap(monkeypatch):
    seen = {}

    def fake_fetch(url, timeout, **kwargs):
        seen.update({"url": url, "timeout": timeout, **kwargs})
        return b"ok"

    monkeypatch.setattr(sources, "fetch_bytes", fake_fetch)
    assert sources._http_get("https://example.com/x", timeout=7) == b"ok"
    assert seen["headers"]["User-Agent"] == sources.USER_AGENT
    assert seen["timeout"] == 7
    assert "max_bytes" not in seen  # потолок по умолчанию — из net

    sources._http_get("https://example.com/audio.mp3", timeout=300, max_bytes=123)
    assert seen["max_bytes"] == 123


def test_load_sources_creates_defaults(brain_home):
    data = sources.load_sources()
    assert data["arxiv"]["enabled"] is True
    assert brain_home.joinpath("sources.json").exists()


def test_load_sources_survives_corrupted_file(brain_home):
    brain_home.joinpath("sources.json").write_text("{обрезанный", encoding="utf-8")
    data = sources.load_sources()
    assert "blogs" in data and data["blogs"]


def test_save_and_load_sources_roundtrip(brain_home):
    data = sources.load_sources()
    data["podcasts"].append({"name": "Подкаст", "url": "https://pod.example.com/rss"})
    sources.save_sources(data)
    assert sources.load_sources()["podcasts"][0]["name"] == "Подкаст"
