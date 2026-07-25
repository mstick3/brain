"""Доставка в Telegram простыми HTTP-запросами (без сторонних библиотек)."""
import datetime as dt
import json
import os
import tempfile
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from . import config

MAX_LEN = 4096
_CHUNK = 3900  # запас под нумерацию «[1/3]\n»

MENU_KEYBOARD = {
    "keyboard": [
        ["📊 Дайджест", "💡 Идеи"],
        ["💬 Спросить", "✍️ Пост"],
        ["🌙 Dream", "📋 День"],
    ],
    "resize_keyboard": True,
}


def _log(msg: str) -> None:
    config.ensure_dirs()
    with (config.LOGS_DIR / "telegram.log").open("a", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now().isoformat(timespec='seconds')} {msg}\n")


def is_configured() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def _api(method: str, payload: dict) -> dict:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    url = f"https://api.telegram.org/bot{token}/{method}"
    # reply_markup (и любое другое dict/list-поле) Telegram ждёт как JSON-строку внутри form-urlencoded
    encoded = {
        k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
        for k, v in payload.items()
    }
    data = urllib.parse.urlencode(encoded).encode()
    with urllib.request.urlopen(url, data=data, timeout=30) as resp:
        return json.loads(resp.read())


def _api_multipart(method: str, fields: dict, file_field: str, file_path: Path, mime: str) -> dict:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    url = f"https://api.telegram.org/bot{token}/{method}"
    boundary = uuid.uuid4().hex
    body = bytearray()
    for k, v in fields.items():
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    body += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
        f'filename="{Path(file_path).name}"\r\nContent-Type: {mime}\r\n\r\n'
    ).encode()
    body += Path(file_path).read_bytes()
    body += f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        url, data=bytes(body), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read())


def _split(text: str) -> list[str]:
    """Режет длинный текст на куски ≤4096 по границам строк."""
    if len(text) <= MAX_LEN:
        return [text]
    chunks, current = [], ""
    for line in text.split("\n"):
        while len(line) > _CHUNK:  # сверхдлинная строка без переносов
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:_CHUNK])
            line = line[_CHUNK:]  # остаток строки уходит в следующий кусок, а не пропадает
        if len(current) + len(line) + 1 > _CHUNK:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current.strip():
        chunks.append(current)
    return [c for c in chunks if c.strip()]


def _md_to_html(text: str) -> str:
    """Markdown дайджеста → HTML-разметка Telegram (жирный/курсив/ссылки/заголовки)."""
    import html
    import re

    text = html.escape(text, quote=False)
    # заголовки ## ... → жирная строка
    text = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", text, flags=re.MULTILINE)
    # ссылки [текст](url)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2">\1</a>', text)
    # **жирный** (до курсива!)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.DOTALL)
    # *курсив* — только внутри строки, не трогаем маркеры списков
    text = re.sub(r"(?<!\w)\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\w)", r"<i>\1</i>", text)
    # `код`
    text = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)
    return text


def send_message(text: str, reply_markup: dict | None = None) -> bool:
    """Отправляет текст (при необходимости несколькими сообщениями с нумерацией).

    Markdown конвертируется в HTML-разметку Telegram; если Telegram отвергает
    разметку — кусок уходит простым текстом. reply_markup (если задан) вешается
    на последний кусок. Никогда не бросает исключений."""
    if not is_configured():
        _log("не настроен (нет TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID) — пропускаю отправку")
        return False
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    chunks = _split(text)
    total = len(chunks)
    try:
        for i, chunk in enumerate(chunks, 1):
            prefix = f"[{i}/{total}]\n" if total > 1 else ""
            payload = {"chat_id": chat_id, "text": prefix + _md_to_html(chunk), "parse_mode": "HTML"}
            if reply_markup is not None and i == total:
                payload["reply_markup"] = reply_markup
            result = _api("sendMessage", payload)
            if not result.get("ok"):
                _log(f"HTML-вариант не ok ({result.get('description', '')}) — шлю простым текстом")
                payload = {"chat_id": chat_id, "text": prefix + chunk}
                if reply_markup is not None and i == total:
                    payload["reply_markup"] = reply_markup
                result = _api("sendMessage", payload)
                if not result.get("ok"):
                    _log(f"sendMessage не ok: {result}")
                    return False
        return True
    except Exception as e:
        _log(f"ошибка отправки: {type(e).__name__}: {e}")
        return False


def send_with_inline(text: str, buttons: list[list[dict]]) -> bool:
    """Как send_message, но вешает inline-кнопки (👍/👎, Применить/Пропустить) на последний кусок.

    Пост-черновик (RU+EN) может выйти за 4096 символов — режем так же, как send_message,
    а не отправляем только первый кусок. Никогда не бросает исключений."""
    if not is_configured():
        _log("не настроен — пропускаю отправку с кнопками")
        return False
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    chunks = _split(text)
    total = len(chunks)
    try:
        for i, chunk in enumerate(chunks, 1):
            prefix = f"[{i}/{total}]\n" if total > 1 else ""
            payload = {"chat_id": chat_id, "text": prefix + _md_to_html(chunk), "parse_mode": "HTML"}
            if i == total:
                payload["reply_markup"] = {"inline_keyboard": buttons}
            result = _api("sendMessage", payload)
            if not result.get("ok"):
                _log(f"HTML-вариант с кнопками не ok ({result.get('description', '')}) — шлю простым текстом")
                payload = {"chat_id": chat_id, "text": prefix + chunk}
                if i == total:
                    payload["reply_markup"] = {"inline_keyboard": buttons}
                result = _api("sendMessage", payload)
                if not result.get("ok"):
                    _log(f"sendMessage (с кнопками) не ok: {result}")
                    return False
        return True
    except Exception as e:
        _log(f"ошибка отправки с кнопками: {type(e).__name__}: {e}")
        return False


def answer_callback_query(callback_id: str, text: str = "") -> None:
    """Гасит «часики» на нажатой inline-кнопке и показывает всплывающий тост. Best-effort."""
    try:
        _api("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:200]})
    except Exception as e:
        _log(f"answerCallbackQuery: {type(e).__name__}: {e}")


def clear_inline_keyboard(chat_id, message_id) -> None:
    """Убирает кнопки под сообщением после реакции — чтобы нельзя было нажать дважды. Best-effort."""
    try:
        _api(
            "editMessageReplyMarkup",
            {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}},
        )
    except Exception as e:
        _log(f"editMessageReplyMarkup: {type(e).__name__}: {e}")


def send_voice(path: Path, caption: str = "") -> bool:
    """Отправляет ogg/opus как голосовое сообщение (не файл-вложение). Never raises."""
    if not is_configured():
        return False
    try:
        fields = {"chat_id": os.environ["TELEGRAM_CHAT_ID"]}
        if caption:
            fields["caption"] = caption[:1024]
        result = _api_multipart("sendVoice", fields, "voice", path, "audio/ogg")
        if not result.get("ok"):
            _log(f"sendVoice не ok: {result}")
            return False
        return True
    except Exception as e:
        _log(f"ошибка отправки голоса: {type(e).__name__}: {e}")
        return False


def download_file(file_id: str, suffix: str = "") -> Path:
    """Скачивает файл Telegram (например, входящее голосовое) во временный файл. Бросает исключения."""
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    meta = _api("getFile", {"file_id": file_id})
    if not meta.get("ok"):
        raise RuntimeError(f"getFile не ok: {meta}")
    file_path = meta["result"]["file_path"]
    url = f"https://api.telegram.org/file/bot{token}/{file_path}"
    fd, tmp_name = tempfile.mkstemp(suffix=suffix or Path(file_path).suffix)
    os.close(fd)
    tmp = Path(tmp_name)
    with urllib.request.urlopen(url, timeout=60) as resp:
        tmp.write_bytes(resp.read())
    return tmp
