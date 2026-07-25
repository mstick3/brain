"""Личные детали для промптов живут в profile.md, а не в коде.

Код открытый, профиль — личный файл (`~/brain/profile.md`, он в .gitignore).
Промпты берут отсюда необязательные разделы: раздел есть — подставляем его текст,
раздела нет — промпт остаётся общим, и модель выводит нужное из профиля, который
и так прикладывается к каждому запросу.

Разделы, которые понимает код (все необязательные):
- «## Мой угол» — личный угол для тем радара и комментариев;
- «## Приоритет сейчас» — что считать приоритетом №1 в плане дня.
"""
import re

from . import config


def section(title: str) -> str:
    """Текст раздела «## <title>» из профиля без заголовка. Нет раздела — пустая строка."""
    try:
        profile = config.PROFILE_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(
        rf"^##\s+{re.escape(title)}\s*\n(.*?)(?=\n##\s|\Z)",
        profile,
        re.DOTALL | re.MULTILINE,
    )
    return m.group(1).strip() if m else ""


def line(title: str, prefix: str, fallback: str = "") -> str:
    """Готовая строка для промпта: «prefix: <текст раздела>» либо fallback."""
    text = " ".join(section(title).split())
    return f"{prefix}: {text}" if text else fallback
