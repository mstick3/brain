"""Вспомогательные функции: слаги, таймкоды, чанкование."""
import re

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def slugify(text: str, max_len: int = 60) -> str:
    text = text.lower()
    text = "".join(_TRANSLIT.get(ch, ch) for ch in text)
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    if len(text) > max_len:
        text = text[:max_len].rsplit("-", 1)[0]
    return text or "video"


def fmt_timecode(seconds: float) -> str:
    seconds = int(seconds)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_duration(seconds) -> str:
    if not seconds:
        return ""
    return fmt_timecode(float(seconds))


def chunk_text(text: str, target_chars: int = 1800, overlap: int = 250) -> list[str]:
    """Режет текст на куски ~500 токенов (~1800 символов) с перекрытием."""
    text = text.strip()
    if len(text) <= target_chars:
        return [text] if text else []
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + target_chars, len(text))
        if end < len(text):
            window_start = start + target_chars // 2
            cut = max(
                text.rfind("\n", window_start, end),
                text.rfind(". ", window_start, end),
            )
            if cut > start:
                end = cut + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def segments_to_text(segments: list[tuple[float, str]], para_chars: int = 300) -> str:
    """Собирает сегменты (start_sec, text) в абзацы с таймкодами."""
    lines = []
    buf: list[str] = []
    buf_start = 0.0
    for start, txt in segments:
        txt = re.sub(r"\s+", " ", txt).strip()
        if not txt:
            continue
        if not buf:
            buf_start = start
        buf.append(txt)
        if sum(len(t) for t in buf) >= para_chars:
            lines.append(f"[{fmt_timecode(buf_start)}] " + " ".join(buf))
            buf = []
    if buf:
        lines.append(f"[{fmt_timecode(buf_start)}] " + " ".join(buf))
    return "\n".join(lines)
