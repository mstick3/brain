"""brain post — черновики постов для LinkedIn в голосе владельца."""
import datetime as dt

from . import config
from .analyze import _call_claude_json
from .tasks import _load_state, _save_state, read_profile

POST_SCHEMA = {
    "type": "object",
    "properties": {
        "topic": {"type": "string"},
        "post_ru": {"type": "string"},
        "post_en": {"type": "string"},
    },
    "required": ["topic", "post_ru", "post_en"],
    "additionalProperties": False,
}

POST_SYSTEM = """Ты — контент-редактор LinkedIn для одного конкретного человека. Его голос и правила — в <голос>; нарушать их нельзя. Профиль и материалы — в запросе.

Верни СТРОГО JSON:
- "topic": тема поста одной строкой.
- "post_ru": русская версия поста.
- "post_en": английская версия (адаптация под англоязычный LinkedIn, не дословный перевод).

Требования к каждой версии: 600–1200 знаков; начинается с конкретного момента или факта; живой язык; конкретика и цифры вместо лозунгов; без эмодзи-ракет и штампов; 1–3 хэштега в конце; последняя строка — вопрос или крючок для комментариев. Разделы «ЖЁСТКОЕ ПРАВИЛО ПРИВАТНОСТИ» и «Запрещено» из голоса соблюдай БУКВАЛЬНО; приватность основной работы проверяй ДО написания черновика, а не после."""

REVISE_SYSTEM = """Ты — контент-редактор LinkedIn. Тебе дан текущий черновик поста (RU и EN версии), голос автора и его правки. Примени правки к ОБЕИМ версиям, сохранив голос и требования формата (600–1200 знаков, 1–3 хэштега, крючок в конце, без штампов). Разделы «ЖЁСТКОЕ ПРАВИЛО ПРИВАТНОСТИ» и «Запрещено» из голоса соблюдай БУКВАЛЬНО — даже если правки автора просят добавить детали основной работы, не добавляй их без явной команды снять запрет. Верни СТРОГО JSON с полями topic, post_ru, post_en."""


def load_voice() -> str:
    voice_path = config.BRAIN_DIR / "voice.md"
    if voice_path.exists():
        return voice_path.read_text(encoding="utf-8")
    return "(файл голоса не найден — пиши честно, конкретно, без штампов)"


def _fresh_material() -> str:
    """Лучшие материалы недели: свежие заметки + последняя рефлексия."""
    from .notes import all_notes, note_date
    from .reflect import _extract_sections

    cutoff = dt.datetime.now() - dt.timedelta(days=7)
    notes = [n for n in all_notes(include_reflections=False) if note_date(n) >= cutoff]
    parts = []
    for n in notes[:15]:
        meta = n["meta"]
        parts.append(f"### {meta.get('title')} ({meta.get('channel')})\n{_extract_sections(n['body'])[:1200]}")
    lr = _load_state().get("last_reflect")
    if lr:
        try:
            reflection = open(lr["path"], encoding="utf-8").read()
            parts.append(f"### Недельная рефлексия: {lr.get('headline')}\n{reflection[:4000]}")
        except OSError:
            pass
    return "\n\n".join(parts) or "(свежих материалов нет — пиши из профиля и проектов)"


def _topic_material(topic: str) -> str:
    """Релевантные фрагменты базы по заданной теме."""
    from .indexer import search

    results = search(topic, top_k=6)
    parts = [
        f'<фрагмент из «{r["title"]}» ({r["channel"]})>\n{r["text"][:1200]}\n</фрагмент>'
        for r in results
    ]
    return "\n\n".join(parts) or "(в базе по теме ничего нет — пиши из профиля и личного опыта)"


def generate_post(topic: str | None = None) -> dict:
    if topic:
        material = f"<материалы_по_теме>\n{_topic_material(topic)}\n</материалы_по_теме>"
        task = f'Напиши пост на заданную тему: «{topic}». Личный опыт автора важнее материалов базы.'
    else:
        material = f"<материалы_недели>\n{_fresh_material()}\n</материалы_недели>"
        task = (
            "Сам выбери лучшую тему недели: самое сильное пересечение свежих материалов "
            "с проектами и путём автора. Одна тема, не обзор всего."
        )
    user_content = (
        f"<голос>\n{load_voice()}\n</голос>\n\n"
        f"<профиль>\n{read_profile()}\n</профиль>\n\n"
        f"{material}\n\n{task}"
    )
    draft = _call_claude_json(POST_SYSTEM, user_content, POST_SCHEMA, max_tokens=3000, model=config.MODEL_SMART)
    _remember_draft(draft)
    return draft


def revise_post(edits: str) -> dict | None:
    """Применяет правки к последнему черновику. None, если черновика нет."""
    last = _load_state().get("last_post_draft")
    if not last:
        return None
    user_content = (
        f"<голос>\n{load_voice()}\n</голос>\n\n"
        f"<текущий_черновик>\nТема: {last['topic']}\n\nRU:\n{last['post_ru']}\n\n"
        f"EN:\n{last['post_en']}\n</текущий_черновик>\n\n"
        f"Правки автора: {edits}"
    )
    draft = _call_claude_json(REVISE_SYSTEM, user_content, POST_SCHEMA, max_tokens=3000, model=config.MODEL_SMART)
    _remember_draft(draft)
    return draft


def _remember_draft(draft: dict) -> None:
    state = _load_state()
    state["last_post_draft"] = {**draft, "date": dt.date.today().isoformat()}
    _save_state(state)


def format_draft(draft: dict, weekly: bool = False, revised: bool = False) -> str:
    if revised:
        header = "📝 Исправленный черновик поста. Ещё правки — ответь реплаем."
    elif weekly:
        header = "📝 Черновик поста на неделю. Публикуй, если нравится, или ответь правками (реплаем на это сообщение)."
    else:
        header = f"📝 Черновик поста: {draft['topic']}\nПравки — ответь реплаем на это сообщение."
    return (
        f"{header}\n\n"
        f"🇷🇺 Русская версия:\n\n{draft['post_ru']}\n\n"
        f"— — —\n\n"
        f"🇬🇧 English version:\n\n{draft['post_en']}"
    )


def send_draft(draft: dict, weekly: bool = False, revised: bool = False) -> bool:
    from .telegram import is_configured, send_message

    if not is_configured():
        return False
    return send_message(format_draft(draft, weekly=weekly, revised=revised))
