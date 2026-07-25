"""Проверка ссылок и безопасное скачивание.

Brain ходит по ссылкам, которые пришли не от владельца: RSS-ленты блогов,
Hacker News, Reddit, подкасты, выдача разведчика. Такая ссылка может указывать
на file:// (чтение локального файла), на адрес внутренней сети (роутер, локальный
сервис) или отдавать бесконечный поток. Всё, что скачано, уходит в промпт Claude
и в заметку vault, поэтому фильтруем на входе.

Правила: только http/https, никакой локальной/приватной сети, потолок размера
ответа. Редиректы проверяются по тем же правилам (иначе внешний хост увёл бы
запрос на 127.0.0.1 через 302).
"""
import ipaddress
import socket
import urllib.parse
import urllib.request

ALLOWED_SCHEMES = ("http", "https")
MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024  # страницы и ленты
MAX_AUDIO_BYTES = 400 * 1024 * 1024  # эпизод подкаста
DEFAULT_USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) brain-personal-agent/1.0"


class UrlNotAllowed(ValueError):
    """Ссылка не прошла проверку (схема, хост или размер)."""


class DownloadTooLarge(ValueError):
    """Ответ больше разрешённого потолка."""


def looks_like_url(text: str) -> bool:
    return "://" in (text or "")


def _host_is_internal(host: str) -> bool:
    """Локальный/приватный адрес? Литерал IP проверяем сразу, имя — резолвим.

    Если DNS не ответил, пропускаем: запрос всё равно упадёт штатной сетевой
    ошибкой, а ронять сбор источников из-за временного DNS не хочется.
    """
    host = host.strip("[]").rstrip(".").lower()
    if not host or host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return True
    try:
        return _ip_is_internal(ipaddress.ip_address(host))
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        try:
            if _ip_is_internal(ipaddress.ip_address(info[4][0])):
                return True
        except ValueError:
            continue
    return False


def _ip_is_internal(ip) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def check_url(url: str, *, what: str = "Ссылка") -> str:
    """Возвращает нормализованную ссылку или бросает UrlNotAllowed."""
    url = (url or "").strip()
    if not url:
        raise UrlNotAllowed(f"{what} пустая.")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise UrlNotAllowed(
            f"{what} должна начинаться с http:// или https:// (получено: {url[:80]})."
        )
    if not parsed.hostname:
        raise UrlNotAllowed(f"{what} без адреса хоста: {url[:80]}")
    if _host_is_internal(parsed.hostname):
        raise UrlNotAllowed(
            f"{what} ведёт в локальную сеть ({parsed.hostname}) — такие адреса Brain не открывает."
        )
    return url


class _CheckedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Редирект тоже проверяем: 302 на file:// или на 127.0.0.1 не пройдёт."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, what="Редирект")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_CheckedRedirectHandler)


def fetch_bytes(
    url: str,
    timeout: int = 20,
    *,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    headers: dict | None = None,
) -> bytes:
    """GET с проверкой ссылки и потолком размера ответа."""
    url = check_url(url)
    req = urllib.request.Request(url, headers=headers or {"User-Agent": DEFAULT_USER_AGENT})
    with _opener.open(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise DownloadTooLarge(
            f"Ответ больше {max_bytes // (1024 * 1024)} МБ — прерываю скачивание: {url[:80]}"
        )
    return data
