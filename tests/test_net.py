"""Проверка ссылок: схемы, локальная сеть, потолок размера ответа."""
import pytest

from brain import net
from brain.net import DownloadTooLarge, UrlNotAllowed, check_url


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/feed",
        "http://export.arxiv.org/api/query?search_query=cat:cs.AI",
        "https://www.youtube.com/watch?v=abcdefghijk",
    ],
)
def test_public_http_urls_pass(url, monkeypatch):
    monkeypatch.setattr(net, "_host_is_internal", lambda host: False)
    assert check_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/x",
        "data:text/html,<script>",
        "javascript:alert(1)",
        "/etc/passwd",
        "",
        "   ",
    ],
)
def test_non_http_schemes_rejected(url):
    with pytest.raises(UrlNotAllowed):
        check_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8080/admin",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://192.168.1.1/",
        "http://10.0.0.5/secret",
        "http://169.254.169.254/latest/meta-data/",  # облачные метаданные
        "http://router.local/",
    ],
)
def test_internal_addresses_rejected(url):
    with pytest.raises(UrlNotAllowed):
        check_url(url)


def test_dns_failure_does_not_block(monkeypatch):
    import socket

    def boom(*a, **kw):
        raise socket.gaierror("no dns")

    monkeypatch.setattr(net.socket, "getaddrinfo", boom)
    # DNS может отвалиться на минуту — не повод ронять сбор источников,
    # запрос всё равно упадёт штатной сетевой ошибкой
    assert check_url("https://example.com/x")


def test_host_resolving_to_loopback_rejected(monkeypatch):
    monkeypatch.setattr(
        net.socket,
        "getaddrinfo",
        lambda *a, **kw: [(2, 1, 6, "", ("127.0.0.1", 80))],
    )
    with pytest.raises(UrlNotAllowed):
        check_url("https://evil.example.com/x")


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self, n=-1):
        return self._payload[:n] if n and n > 0 else self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_fetch_bytes_respects_size_cap(monkeypatch):
    monkeypatch.setattr(net, "_host_is_internal", lambda host: False)
    monkeypatch.setattr(net._opener, "open", lambda req, timeout=None: _FakeResponse(b"x" * 5000))
    assert net.fetch_bytes("https://example.com/small", max_bytes=10_000) == b"x" * 5000
    with pytest.raises(DownloadTooLarge):
        net.fetch_bytes("https://example.com/big", max_bytes=1000)


def test_fetch_bytes_checks_url_before_request(monkeypatch):
    def must_not_be_called(*a, **kw):
        raise AssertionError("запрос не должен уйти для file://")

    monkeypatch.setattr(net._opener, "open", must_not_be_called)
    with pytest.raises(UrlNotAllowed):
        net.fetch_bytes("file:///etc/passwd")


def test_redirect_to_internal_is_rejected():
    handler = net._CheckedRedirectHandler()
    with pytest.raises(UrlNotAllowed):
        handler.redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1/admin")


def test_looks_like_url():
    assert net.looks_like_url("https://x.com")
    assert not net.looks_like_url("@channel")
    assert not net.looks_like_url("")
