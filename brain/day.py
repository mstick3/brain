"""brain day — «секретарь»: план дня, задачи (~/brain/tasks.md), черновики документов.

Дисциплинирует, а не подгоняет: один главный результат дня, блоки вместо адреналина,
идеи «10-го этажа» при недостроенном фундаменте — в бэклог, а не в план.
"""
import datetime as dt
import re
from pathlib import Path

from . import config, persona
from .analyze import _call_claude_json, call_claude_text
from .storage import write_text_atomic
from .tasks import _load_state, _save_state, read_profile

TASKS_PATH = config.BRAIN_DIR / "tasks.md"

# Какие разделы профиля нужны плану дня (весь профиль не шлём — экономия)
# Совпадение по началу заголовка: «## Цели на год (до лета 2027)» тоже подходит
DAY_PROFILE_SECTIONS = (
    "## Мои проекты",
    "## Цели на год",
    "## Слабости и над чем работаю",
    "## Время и ограничения",
)

ACTIVE_RE = re.compile(r"^- \[ \] (.+?) \(добавлена (\d{4}-\d{2}-\d{2})\)\s*$")

DAY_SCHEMA = {
    "type": "object",
    "properties": {
        "main_result": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "estimate_min": {"type": "integer"},
            },
            "required": ["text", "estimate_min"],
            "additionalProperties": False,
        },
        "tasks": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "estimate_min": {"type": "integer"},
                    "project": {"type": "string"},
                },
                "required": ["text", "estimate_min", "project"],
                "additionalProperties": False,
            },
        },
        "backlog": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "idea": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["idea", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["main_result", "tasks", "backlog"],
    "additionalProperties": False,
}

DAY_SYSTEM = """Ты — секретарь владельца (выдержки из профиля приложены). Твоя роль — ДИСЦИПЛИНИРОВАТЬ, а не подгонять. Его слепые зоны перечислены в приложенном разделе профиля «Слабости и над чем работаю» — держи их в голове и защищай его от них.

Тебе даны: свежий дайджест (его «Идеи дня» превращай в конкретные шаги), незакрытые задачи прошлых дней (с числом дней в висении), цели и проекты из профиля. Приоритет №1 определи по разделу «Мои проекты»: главный проект и его ближайшая цель.[[PRIORITY]]

Верни СТРОГО JSON, ровно с этими тремя полями верхнего уровня и РОВНО такими именами вложенных полей, без переименований и без дополнительных полей:
- "main_result": объект {"text": строка, "estimate_min": целое}. ОДИН главный результат дня — самое важное для текущего приоритета. "text" формулируй как ЗАКОНЧЕННОЕ ДЕЙСТВИЕ с проверяемым результатом («отправить X», «дописать и проверить Y»), а не тему («поработать над Z»). "estimate_min" — честная оценка в минутах (помни: он переоценивает скорость — закладывай реалистично).
- "tasks": массив из 2-3 объектов {"text": строка, "estimate_min": целое, "project": строка}. Второстепенные задачи по проектам, каждая — конкретный шаг ≤ 60-90 минут; "project" — название проекта из раздела «Мои проекты» профиля, либо «контент», либо «другое». Незакрытую висящую задачу ВКЛЮЧАЙ сюда, только если она всё ещё актуальна и влезает в день; не дублируй задачи, которые уже висят в списке (они и так перенесутся).
- "backlog": массив объектов {"idea": строка, "reason": строка} — идеи из дайджеста, которые тянут на «10-й этаж» при недостроенном фундаменте (новые направления, масштабирование, экосистемы, пока главный проект не выпущен), с честной причиной, почему сегодня им не место. Пустой массив [], если таких нет.

Правила: суммарно план ≤ 4-5 часов (у него утро до работы + вечер); не выдумывай задачи ради количества; пиши по-русски, коротко и конкретно."""


def day_system() -> str:
    """Промпт плана дня. Личную конкретику (приоритет) подставляем из профиля."""
    priority = persona.line(
        "Приоритет сейчас", " Владелец явно указал текущий приоритет", fallback=""
    )
    return DAY_SYSTEM.replace("[[PRIORITY]]", priority)


# ---------- tasks.md ----------

def _ensure_tasks_file() -> None:
    if not TASKS_PATH.exists():
        write_text_atomic(
            TASKS_PATH, "# Задачи Brain\n\n## Активные\n\n## Бэклог (10-й этаж)\n\n## Сделано\n"
        )


def load_tasks() -> dict:
    """{active: [{text, added}], backlog: [строки], done: [строки]}."""
    _ensure_tasks_file()
    text = TASKS_PATH.read_text(encoding="utf-8")
    sections = {"active": [], "backlog": [], "done": []}
    current = None
    for line in text.splitlines():
        if line.startswith("## Активные"):
            current = "active"
        elif line.startswith("## Бэклог"):
            current = "backlog"
        elif line.startswith("## Сделано"):
            current = "done"
        elif current == "active":
            m = ACTIVE_RE.match(line)
            if m:
                sections["active"].append({"text": m.group(1), "added": m.group(2)})
        elif current in ("backlog", "done") and line.startswith("- "):
            sections[current].append(line[2:])
    return sections


def save_tasks(data: dict) -> None:
    lines = ["# Задачи Brain", "", "## Активные", ""]
    for t in data["active"]:
        text = clean_task_text(t["text"])
        if text:
            lines.append(f"- [ ] {text} (добавлена {t['added']})")
    lines += ["", "## Бэклог (10-й этаж)", ""]
    lines += [f"- {clean_task_text(b, max_len=500)}" for b in data["backlog"] if clean_task_text(b)]
    lines += ["", "## Сделано", ""]
    # старое сделанное подрезаем
    lines += [f"- {clean_task_text(d, max_len=400)}" for d in data["done"][-60:] if clean_task_text(d)]
    write_text_atomic(TASKS_PATH, "\n".join(lines) + "\n")


def days_open(added: str) -> int:
    try:
        return (dt.date.today() - dt.date.fromisoformat(added)).days
    except ValueError:
        return 0


def clean_task_text(text: str, max_len: int = 300) -> str:
    """Одна строка без переносов: формат tasks.md построчный, и задача с переносом
    (из голосового сообщения или от модели) при следующем чтении просто исчезает."""
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if len(text) > max_len:
        text = text[:max_len].rstrip() + "…"
    return text


def add_task(text: str) -> None:
    text = clean_task_text(text)
    if not text:
        return
    data = load_tasks()
    if any(t["text"].lower() == text.lower() for t in data["active"]):
        return
    data["active"].append({"text": text, "added": dt.date.today().isoformat()})
    save_tasks(data)


def close_task(n: int) -> str | None:
    """Закрывает активную задачу №n (1-based). Возвращает её текст или None."""
    data = load_tasks()
    if not (1 <= n <= len(data["active"])):
        return None
    task = data["active"].pop(n - 1)
    data["done"].append(f"[x] {task['text']} (закрыта {dt.date.today().isoformat()})")
    save_tasks(data)
    return task["text"]


def format_tasks() -> str:
    data = load_tasks()
    if not data["active"] and not data["backlog"]:
        return "Список задач пуст. Добавить: brain task \"текст\""
    lines = ["📋 Задачи:"]
    for i, t in enumerate(data["active"], 1):
        age = days_open(t["added"])
        age_note = f" — висит {age} дн" if age >= 2 else ""
        lines.append(f"{i}. {t['text']}{age_note}")
    if data["backlog"]:
        lines.append("\n📦 Бэклог (10-й этаж):")
        lines.extend(f"- {b}" for b in data["backlog"][-8:])
    lines.append("\nЗакрыть: реплай «сделано N». Добавить: brain task \"текст\"")
    return "\n".join(lines)


# ---------- План дня ----------

def _profile_slice() -> str:
    profile = read_profile()
    parts = []
    for section in DAY_PROFILE_SECTIONS:
        m = re.search(rf"^{re.escape(section)}.*?\n(.*?)(?=\n## |\Z)", profile, re.DOTALL | re.MULTILINE)
        if m:
            parts.append(f"{section}\n{m.group(1).strip()}")
    return "\n\n".join(parts)


def _fresh_digest() -> str:
    digests = sorted(config.DIGEST_DIR.glob("*.md"))
    if not digests:
        return "(дайджеста нет)"
    latest = digests[-1]
    if (dt.date.today() - dt.date.fromisoformat(latest.stem)).days > 1:
        return "(свежего дайджеста нет)"
    return latest.read_text(encoding="utf-8")[:9000]


def _open_tasks_block(data: dict) -> str:
    if not data["active"]:
        return "(незакрытых задач нет)"
    lines = []
    for t in data["active"]:
        age = days_open(t["added"])
        lines.append(f"- {t['text']}" + (f" (висит {age} дн)" if age >= 1 else " (добавлена сегодня)"))
    return "\n".join(lines)


def format_day_plan(plan: dict, carried: list[dict]) -> str:
    mr = plan["main_result"]
    lines = [
        f"📋 План дня ({dt.date.today().strftime('%d.%m')})",
        "",
        f"🥇 1. Главный результат: {mr['text']} (~{mr['estimate_min']} мин)",
    ]
    n = 2
    for t in plan["tasks"]:
        lines.append(f"{n}. {t['text']} (~{t['estimate_min']} мин) [{t['project']}]")
        n += 1
    if carried:
        lines.append("\nПеренесено с прошлых дней:")
        for t in carried:
            age = days_open(t["added"])
            lines.append(f"{n}. {t['text']}" + (f" — висит {age} дн" if age >= 2 else ""))
            n += 1
    if plan["backlog"]:
        lines.append("\n📦 В бэклог (не сегодня):")
        for b in plan["backlog"]:
            lines.append(f"- {b['idea']} — {b['reason']}")
    lines.append("\nРаботай блоками: один главный результат — и стоп.")
    lines.append("Закрыть задачу: реплай «сделано N».")
    return "\n".join(lines)


MEMORY_REMINDER = (
    "🧠 Первое число месяца — пора обновить мой профиль свежей памятью.\n\n"
    "1. Выгрузи чаты Claude: Settings → Privacy → Export data (архив придёт на почту).\n"
    "2. Когда архив скачан, дай мне в Claude Code команду:\n\n"
    "«Дистиллируй экспорт Claude из ~/Downloads/<имя-архива>.zip: только мои сообщения, "
    "map-reduce через MODEL_FAST, факты обо мне — и вплети в profile.md без дублей, "
    "как делал с экспортом ChatGPT. Бэкап профиля обязателен.»"
)


def run_day(send: bool = True) -> dict:
    """Строит план дня, обновляет tasks.md, шлёт в Telegram. Возвращает план."""
    data = load_tasks()
    carried_before = list(data["active"])  # что уже висело до сегодняшнего плана

    user_content = (
        f"<профиль_выдержки>\n{_profile_slice()}\n</профиль_выдержки>\n\n"
        f"<незакрытые_задачи>\n{_open_tasks_block(data)}\n</незакрытые_задачи>\n\n"
        f"<свежий_дайджест>\n{_fresh_digest()}\n</свежий_дайджест>\n\n"
        f"Сегодня {dt.date.today().isoformat()}. Составь план дня."
    )
    plan = _call_claude_json(day_system(), user_content, DAY_SCHEMA, max_tokens=3000, model=config.MODEL_SMART)

    # tasks.md: новые задачи плана — в начало активных (нумерация совпадает с сообщением)
    new_tasks = [{"text": plan["main_result"]["text"], "added": dt.date.today().isoformat()}]
    for t in plan["tasks"]:
        new_tasks.append({"text": t["text"], "added": dt.date.today().isoformat()})
    existing_lower = {t["text"].lower() for t in carried_before}
    new_tasks = [t for t in new_tasks if t["text"].lower() not in existing_lower]
    data["active"] = new_tasks + carried_before
    for b in plan["backlog"]:
        entry = f"{b['idea']} — {b['reason']} ({dt.date.today().isoformat()})"
        if entry not in data["backlog"]:
            data["backlog"].append(entry)
    save_tasks(data)

    state = _load_state()
    state["last_day_plan"] = {"date": dt.date.today().isoformat(), "main": plan["main_result"]["text"]}
    _save_state(state)

    if send:
        try:
            from .telegram import is_configured, send_message

            if is_configured():
                send_message(format_day_plan(plan, carried_before))
                if dt.date.today().day == 1:
                    send_message(MEMORY_REMINDER)
        except Exception as e:
            print(f"План дня: отправка в Telegram не удалась: {type(e).__name__}: {e}")
    return plan


# ---------- Черновики документов ----------

LEGAL_RE = re.compile(
    r"договор|соглашен|контракт|\bnda\b|\bip\b|интеллектуальн|юридич|устав|оферт|лиценз",
    re.IGNORECASE,
)

DRAFT_SYSTEM = """Ты — секретарь владельца (профиль приложен). Готовишь черновики: письма, сообщения (в т.ч. руководству), структуры документов, планы. Пиши на языке, уместном для адресата (рабочий язык владельца и языки, которыми он владеет, — в разделе профиля «Кто я»): местному адресату — на его языке с переводом на родной язык владельца ниже; международное — по-английски с переводом; личное — на родном.

Правила:
- Честный, конкретный тон без канцелярита и штампов.
- ПРИВАТНОСТЬ: в текстах наружу — никаких деталей основной работы (название компании, метрики, внутренние цифры), если владелец сам явно не попросил включить конкретику для внутреннего письма.
- Если запрос ЮРИДИЧЕСКИЙ (договор, соглашение, IP, лицензия и т.п.): выдай ТОЛЬКО структуру документа с пояснениями по разделам, начни ответ строкой «⚠️ ЧЕРНОВИК-СТРУКТУРА. Обязательно проверить с юристом — это не юридическая консультация.» Никогда не давай юридических гарантий и не пиши финальные формулировки юридических условий.
- Заверши 1-2 короткими вопросами, если для чистовика не хватает данных."""


def make_draft(request: str) -> str:
    is_legal = bool(LEGAL_RE.search(request))
    user_content = (
        f"<профиль>\n{read_profile()}\n</профиль>\n\n"
        f"Запрос: {request}"
        + ("\n\n(Запрос распознан как юридический — только структура с пометкой.)" if is_legal else "")
    )
    draft = call_claude_text(DRAFT_SYSTEM, user_content, max_tokens=3000, model=config.MODEL_SMART)
    if is_legal and "⚠️" not in draft:
        draft = "⚠️ ЧЕРНОВИК-СТРУКТУРА. Обязательно проверить с юристом — это не юридическая консультация.\n\n" + draft
    return draft
