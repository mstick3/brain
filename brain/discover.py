"""Разведчик: сам ищет свежие ценные видео по темам из topics.json."""
import datetime as dt
import json

from . import config
from .analyze import _call_claude_json
from .fetchers import FetchError, get_video_info
from .storage import write_json_atomic

SEARCH_PER_QUERY = 12          # сколько результатов брать из поиска на запрос
METADATA_CAP_PER_QUERY = 6     # скольким кандидатам на запрос смотреть полные метаданные
FRESH_DAYS = 7
MIN_DURATION_SEC = 10 * 60
MAX_DURATION_SEC = 4 * 3600
AUTO_ADD_SCORE = 8      # разведчик: 8+ — автодобавление
SUGGEST_SCORE = 6       # разведчик: 6-7 — в suggestions.md
FOLLOW_ADD_SCORE = 7    # подписки: в базу только 7+

EVAL_SCHEMA = {
    "type": "object",
    "properties": {
        "evaluations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "video_id": {"type": "string"},
                    "score": {"type": "integer"},
                    "reason": {"type": "string"},
                },
                "required": ["video_id", "score", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["evaluations"],
    "additionalProperties": False,
}

_EVAL_LANG = {
    "ru": "Поле \"reason\" — одна короткая строка на русском.",
    "en": 'The "reason" field must be one short line in English.',
}

EVAL_SYSTEM = """Ты — редактор-разведчик личной базы знаний. Пользователь (профиль приложен) хочет автоматически собирать самые ценные СВЕЖИЕ видео. Оцени каждого кандидата по шкале 1-10.

ГЛАВНЫЙ критерий — РЕЛЕВАНТНОСТЬ темам пользователя: ИИ и LLM-агенты, технологии, стартапы и основатели, продукты, карьера в tech.
ЖЁСТКОЕ ПРАВИЛО: видео не по этим темам (история, политика, война, спорт, развлечения, лайфстайл, здоровье и т.п.) — оценка НЕ ВЫШЕ 4, даже если гость великий, канал любимый и это первоисточник.

Высокая оценка (8-10) — только если выполняется ВСЁ:
- Релевантность темам пользователя (см. выше).
- Значимый гость или спикер: основатель, CEO, ведущий исследователь, признанный практик.
- Первоисточник: само интервью / выступление / презентация / разбор от автора, а НЕ пересказ, нарезка, реакция, компиляция или обзор чужого контента.
- Содержательность: глубокий разговор по существу, а не кликбейт, новостная жвачка или мотивационная вода.

6-7 — возможно интересно (тема релевантна, но что-то из остальных критериев проседает). 1-5 — мимо.
ВАЖНО про язык и первоисточники: язык видео — НЕ критерий; русскоязычное оригинальное интервью — такой же первоисточник, как английское. Авторский канал интервьюера, где ведущий сам беседует с гостем, — это первоисточник, а НЕ агрегатор. Агрегатор — тот, кто перезаливает или нарезает ЧУЖИЕ интервью.
Штрафуй жёстко: каналы-агрегаторы и нарезки чужих интервью, кликбейтные заголовки без содержания, перезаливы старых интервью, чистые новости, спекуляции без первоисточника.
{lang_line}
Оцени ВСЕХ кандидатов из списка. Верни строго JSON по схеме."""


def load_topics() -> list[str]:
    if config.TOPICS_PATH.exists():
        try:
            data = json.loads(config.TOPICS_PATH.read_text())
            return list(data.get("queries", []))
        except (json.JSONDecodeError, OSError):
            pass
    return []


def save_topics(queries: list[str]) -> None:
    write_json_atomic(config.TOPICS_PATH, {"queries": queries})


def load_watchlist() -> list[dict]:
    if config.WATCHLIST_PATH.exists():
        try:
            return json.loads(config.WATCHLIST_PATH.read_text()).get("channels", [])
        except (json.JSONDecodeError, OSError):
            pass
    return []


def save_watchlist(channels: list[dict]) -> None:
    write_json_atomic(config.WATCHLIST_PATH, {"channels": channels})


def _load_seen() -> set[str]:
    if config.SEEN_PATH.exists():
        try:
            return set(json.loads(config.SEEN_PATH.read_text()))
        except (json.JSONDecodeError, OSError):
            pass
    return set()


def _save_seen(seen: set[str]) -> None:
    write_json_atomic(config.SEEN_PATH, sorted(seen), indent=0)


# sp=CAISBAgDEAE — фильтр YouTube: только видео, за последнюю неделю, сортировка по дате.
# (Префикс ytsearchdate: удалён из yt-dlp в 2026 — используем поисковый URL с фильтром.)
_SEARCH_SP = "CAISBAgDEAE"


def _search_flat(query: str, limit: int = SEARCH_PER_QUERY) -> list[dict]:
    """Поиск свежих видео — плоские результаты, новые сверху."""
    import urllib.parse

    import yt_dlp

    url = (
        "https://www.youtube.com/results?search_query="
        + urllib.parse.quote_plus(query)
        + f"&sp={_SEARCH_SP}"
    )
    from .fetchers import ydl_opts

    opts = ydl_opts(extract_flat=True, playlist_items=f"1-{limit}")
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except (yt_dlp.utils.DownloadError, Exception) as e:
        print(f"  Поиск не удался ({query}): {e}")
        return []
    results = []
    for e in info.get("entries") or []:
        if not e.get("id"):
            continue
        if e.get("live_status") in ("is_live", "is_upcoming"):
            continue
        results.append(e)
    return results


def find_candidates() -> tuple[list[dict], set[str]]:
    """Возвращает (кандидаты с полными метаданными, video_id для пометки как виденные)."""
    from .indexer import url_exists

    seen = _load_seen()
    queries = load_topics()
    cutoff_date = (dt.date.today() - dt.timedelta(days=FRESH_DAYS)).strftime("%Y%m%d")

    candidates: dict[str, dict] = {}
    newly_seen: set[str] = set()

    def consider(vid: str, flat_duration, label: str, checked: int, cap: int) -> int:
        """Общая проверка одного кандидата; возвращает обновлённый checked."""
        if vid in seen or vid in newly_seen or vid in candidates:
            return checked
        if flat_duration and not (MIN_DURATION_SEC <= flat_duration <= MAX_DURATION_SEC):
            newly_seen.add(vid)
            return checked
        if checked >= cap:
            return checked
        checked += 1
        url = f"https://www.youtube.com/watch?v={vid}"
        if url_exists(url):
            newly_seen.add(vid)
            return checked
        try:
            info = get_video_info(url)
        except (FetchError, Exception):
            newly_seen.add(vid)
            return checked
        newly_seen.add(vid)
        duration = info.get("duration") or 0
        if not (MIN_DURATION_SEC <= duration <= MAX_DURATION_SEC):
            return checked
        upload_date = info.get("upload_date", "")
        if upload_date and upload_date < cutoff_date:
            return checked
        info["video_id"] = vid
        info["query"] = label
        candidates[vid] = info
        return checked

    for query in queries:
        print(f"Ищу: {query}", flush=True)
        checked = 0
        for e in _search_flat(query):
            checked = consider(e["id"], e.get("duration"), query, checked, METADATA_CAP_PER_QUERY)

    # Каналы из watchlist («на заметке»): свежие загрузки за тот же период
    watchlist = load_watchlist()
    if watchlist:
        from .feeds import _fetch_feed_ytdlp

        print(f"Сканирую watchlist ({len(watchlist)} каналов)...", flush=True)
        for ch in watchlist:
            try:
                entries = _fetch_feed_ytdlp(ch["channel_id"], limit=8)
            except FetchError:
                continue
            checked = 0
            for e in entries:
                checked = consider(
                    e["video_id"], e.get("duration"), f"watchlist:{ch['title']}", checked, 4
                )

    return list(candidates.values()), newly_seen


def evaluate_candidates(candidates: list[dict], profile: str) -> list[dict]:
    """Один батч-запрос к Claude: оценка всех кандидатов 1-10."""
    lang = config.get_output_language()
    blocks = []
    for c in candidates:
        mins = int((c.get("duration") or 0) // 60)
        desc = (c.get("description") or "").replace("\n", " ")[:500]
        blocks.append(
            f'<кандидат video_id="{c["video_id"]}">\n'
            f"Название: {c['title']}\nКанал: {c['channel']}\n"
            f"Длительность: {mins} мин\nОписание: {desc}\n</кандидат>"
        )
    user_content = (
        f"<профиль>\n{profile}\n</профиль>\n\n"
        f"<кандидаты>\n" + "\n\n".join(blocks) + "\n</кандидаты>\n\n"
        "Оцени всех кандидатов."
    )
    system = EVAL_SYSTEM.format(lang_line=_EVAL_LANG[lang])
    result = _call_claude_json(system, user_content, EVAL_SCHEMA, max_tokens=8000)
    return result.get("evaluations", [])


def _append_suggestions(items: list[dict]) -> None:
    if not items:
        return
    lines = [f"\n## {dt.date.today().isoformat()}\n"]
    for it in items:
        mins = int((it.get("duration") or 0) // 60)
        origin = " _(с подписки)_" if it.get("origin") == "follow" else ""
        lines.append(
            f"- **{it['score']}/10** [{it['title']}]({it['url']}) — {it['channel']}, "
            f"{mins} мин{origin}: {it['reason']}\n"
        )
    header = "" if config.SUGGESTIONS_PATH.exists() else "# Предложения разведчика\n\nКандидаты с оценкой 6-7 — глянь раз в неделю, стоящее добавь: `brain add <url>`\n"
    with config.SUGGESTIONS_PATH.open("a", encoding="utf-8") as f:
        f.write(header + "".join(lines))


def run_discover() -> dict:
    """Полный цикл разведчика. Возвращает сводку."""
    from .ingest import add_video
    from .tasks import _load_state, _save_state, daily_budget_left, read_profile, record_adds

    config.ensure_dirs()
    summary = {"date": dt.date.today().isoformat(), "evaluated": 0, "added": [], "suggested": []}

    candidates, newly_seen = find_candidates()
    print(f"Свежих кандидатов после фильтров: {len(candidates)}")

    if candidates:
        profile = read_profile()
        print("Оцениваю кандидатов через Claude (один батч-запрос)...", flush=True)
        evaluations = {e["video_id"]: e for e in evaluate_candidates(candidates, profile)}
        summary["evaluated"] = len(candidates)

        scored = []
        for c in candidates:
            ev = evaluations.get(c["video_id"])
            if not ev:
                continue
            c["score"] = ev["score"]
            c["reason"] = ev["reason"]
            scored.append(c)
        scored.sort(key=lambda c: c["score"], reverse=True)

        budget = daily_budget_left()
        suggestions = []
        added_count = 0
        for c in scored:
            label = f"{c['score']}/10  {c['title']} ({c['channel']})"
            if c["score"] >= AUTO_ADD_SCORE:
                if added_count < budget:
                    print(f"Добавляю [{label}]")
                    try:
                        note = add_video(c["url"], profile)
                        if note:
                            added_count += 1
                            summary["added"].append(f"{c['title']} — {c['channel']} ({c['score']}/10)")
                            print(f"  Готово: {note}")
                    except Exception as e:
                        print(f"  Ошибка добавления: {type(e).__name__}: {e}")
                else:
                    print(f"Лимит дня исчерпан, в предложения: [{label}]")
                    suggestions.append(c)
            elif c["score"] >= SUGGEST_SCORE:
                print(f"В предложения: [{label}]")
                suggestions.append(c)
            else:
                print(f"Отбрасываю: [{label}]")

        record_adds(added_count)
        _append_suggestions(suggestions)
        summary["suggested"] = [
            f"{c['title']} — {c['channel']} ({c['score']}/10)" for c in suggestions
        ]

    seen = _load_seen()
    seen.update(newly_seen)
    _save_seen(seen)

    state = _load_state()
    state["last_discover"] = summary
    _save_state(state)

    print(
        f"\nРазведка завершена: оценено {summary['evaluated']}, "
        f"добавлено {len(summary['added'])}, в предложениях {len(summary['suggested'])}."
    )
    return summary
