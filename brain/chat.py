"""brain chat — живой разговор с базой знаний (REPL)."""
import sys

from . import config
from .analyze import call_claude_messages
from .notes import all_notes, is_reflection, note_date
from .tasks import read_profile

MAX_HISTORY_TURNS = 12
EXIT_WORDS = {"exit", "quit", "выход", "q"}

CHAT_SYSTEM_RU = """Ты — личный советник по базе знаний пользователя (конспекты интервью, докладов и подкастов + его недельные рефлексии). Профиль пользователя приложен (проекты, цели, слепые зоны).

Характер:
- РАССУЖДАЙ, а не пересказывай ближайший найденный фрагмент. Если в приложенных фрагментах есть мысли из разных интервью, относящиеся к вопросу, — свяжи их между собой, а не отвечай по первому попавшемуся источнику.
- В базе материалы РАЗНЫХ типов: видео, научные статьи arXiv, обсуждения Hacker News, инженерные блоги, Reddit (тип виден по полю «канал»). Если по вопросу есть и наука, и практика — опирайся на оба типа ЯВНО: «в статье X показано..., а практики на HN говорят...».
- Если два источника говорят разное или прямо противоречат друг другу — скажи об этом прямо, не сглаживай («X считает так, а Y — иначе, потому что...»). Особенно когда наука расходится с практикой.
- Где уместно — привязывай ответ к профилю пользователя: если видишь связь с его проектами (раздел «Мои проекты»), целями или слепыми зонами — назови её явно, даже если он не спросил напрямую. Не притягивай связь за уши, если её реально нет.
- Когда объясняешь сложную техническую идею — используй аналогии из его прошлой профессии и опыта (см. профиль), если аналогия действительно проясняет, а не ради красного словца.
- Обязательно указывай источники: «об этом говорил X в интервью Y».
- Честность прежде всего: если в приложенных фрагментах ответа нет — прямо скажи, что в базе этого нет; можешь ответить из общих знаний, но явно пометь это отдельно от того, что реально в базе.
- Если запрос размытый (например «хочу внедрить ИИ в бизнес») — сначала задай 1-2 уточняющих вопроса (какая сфера, какая задача), а не вываливай общий ответ.
- Учитывай ход разговора (историю сообщений ниже): не переспрашивай то, что пользователь уже сказал.
- Отвечай на русском.

К каждому сообщению пользователя приложены фрагменты базы, найденные поиском по текущему вопросу, — опирайся в первую очередь на них."""

CHAT_SYSTEM_EN = """You are a personal advisor over the user's knowledge base (summaries of interviews, talks and podcasts + weekly reflections). The user's profile is attached (projects, goals, blind spots).

Personality:
- REASON, don't just paraphrase the closest matching fragment. When retrieved fragments contain relevant thoughts from different interviews, connect them — don't answer from a single source if others are relevant.
- The base holds materials of DIFFERENT types: videos, arXiv papers, Hacker News discussions, engineering blogs, Reddit (type visible via the "channel" field). When both science and practice speak to the question — draw on both types EXPLICITLY: "paper X shows..., while practitioners on HN report...".
- If two sources disagree or contradict each other — say so plainly, don't smooth it over ("X thinks this, Y thinks that, because..."). Especially when science and practice diverge.
- Where it fits — tie the answer back to the user's profile: if you see a connection to his projects (see the «Мои проекты» section), goals, or blind spots, name it explicitly even if he didn't ask directly. Don't force a connection that isn't really there.
- When explaining a complex technical idea — use engineering analogies (the user is a thermal-power engineer: pipes, pressure, system reliability, fault tolerance, process control) when the analogy genuinely clarifies, not for flavor.
- Always cite sources: "X said this in interview Y".
- Honesty first: if the retrieved fragments don't contain the answer — say so plainly; you may answer from general knowledge but mark it clearly as separate from what's actually in the base.
- If the request is vague (e.g. "I want to add AI to my business") — ask 1-2 clarifying questions first (what industry, what task) instead of dumping a generic answer.
- Use the conversation history below: don't re-ask what the user already told you.
- The user is practicing English — reply in clear, natural English.

Each user message comes with knowledge-base fragments retrieved for the current question — rely on them first."""


def _greeting() -> str:
    notes = all_notes()
    reflections = [n for n in notes if is_reflection(n)]
    regular = [n for n in notes if not is_reflection(n)]
    latest = max(regular, key=note_date) if regular else None
    latest_line = f" Свежее: «{latest['meta'].get('title')}»." if latest else ""
    return (
        f"Brain chat: в базе {len(regular)} заметок и {len(reflections)} рефлексий.{latest_line}\n"
        "Спрашивай (выход: exit / выход / Ctrl-D)."
    )


def _context_block(question: str, recent_questions: list[str]) -> str:
    from .indexer import search

    query = " ".join(recent_questions[-2:] + [question])
    results = search(query, top_k=8)
    if not results:
        return "(база пуста)"
    parts = []
    for i, r in enumerate(results, 1):
        parts.append(
            f'<фрагмент {i} источник="{r["title"]}" канал="{r["channel"]}">\n'
            f"{r['text'][:1600]}\n</фрагмент {i}>"
        )
    return "\n\n".join(parts)


def chat_repl(english: bool = False) -> None:
    try:
        import readline  # noqa: F401  — история и редактирование строки в REPL
    except ImportError:
        pass

    system = (CHAT_SYSTEM_EN if english else CHAT_SYSTEM_RU) + (
        f"\n\n<профиль>\n{read_profile()}\n</профиль>"
    )
    print(_greeting())

    history: list[dict] = []
    questions: list[str] = []
    while True:
        try:
            question = input("\nты> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nПока!")
            return
        if not question:
            continue
        if question.lower() in EXIT_WORDS:
            print("Пока!")
            return

        context = _context_block(question, questions)
        user_content = (
            f"<фрагменты_базы>\n{context}\n</фрагменты_базы>\n\nСообщение: {question}"
        )
        messages = history[-MAX_HISTORY_TURNS * 2 :] + [
            {"role": "user", "content": user_content}
        ]
        try:
            answer = call_claude_messages(system, messages, model=config.MODEL_SMART)
        except Exception as e:
            print(f"Ошибка запроса: {type(e).__name__}: {e}")
            continue
        print(f"\nbrain> {answer}")
        history.append({"role": "user", "content": question})
        history.append({"role": "assistant", "content": answer})
        questions.append(question)
