"""Новые источники знаний: arXiv, Hacker News, RSS-блоги, Reddit, подкасты.

Единый конвейер: получение кандидатов → батч-оценка релевантности (MODEL_FAST,
с профилем) → 8+ в базу, 6-7 в suggestions.md, всё виденное — в seen.json.
Недоступный источник пропускается без падения всего сбора.

Управление: ~/brain/sources.json (brain sources / add / remove, brain podcast add).
"""
import datetime as dt
import html as html_mod
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import config
from .analyze import _call_claude_json
from .net import MAX_AUDIO_BYTES, fetch_bytes
from .storage import write_json_atomic

HTTP_TIMEOUT = 20
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) brain-personal-agent/1.0"
MAX_EVAL_BATCH = 40          # максимум кандидатов в одном батче оценки
AUTO_ADD_SCORE = 8
SUGGEST_SCORE = 6
MAX_ARTICLE_CHARS = 40_000   # потолок текста статьи, уходящего в анализ

ICONS = {"arxiv": "🔬", "hn": "💬", "blog": "📰", "reddit": "🗣", "podcast": "🎙", "video": "🎥"}

DEFAULT_SOURCES = {
    "arxiv": {"enabled": True, "categories": ["cs.AI", "cs.CL", "cs.LG"], "fresh_days": 7, "max_candidates": 20},
    "hackernews": {"enabled": True, "top": 30, "min_score": 100},
    "blogs": [
        {"name": "Anthropic News", "type": "anthropic_news", "url": "https://www.anthropic.com/news"},
        {"name": "OpenAI Blog", "type": "rss", "url": "https://openai.com/news/rss.xml"},
        {"name": "Google DeepMind", "type": "rss", "url": "https://deepmind.google/blog/rss.xml"},
        {"name": "Simon Willison", "type": "rss", "url": "https://simonwillison.net/atom/everything/"},
        {"name": "One Useful Thing (Ethan Mollick)", "type": "rss", "url": "https://www.oneusefulthing.org/feed"},
        {"name": "Latent.Space", "type": "rss", "url": "https://www.latent.space/feed"},
        {"name": "Import AI (Jack Clark)", "type": "rss", "url": "https://importai.substack.com/feed"},
    ],
    "reddit": [
        {"name": "r/MachineLearning", "url": "https://old.reddit.com/r/MachineLearning/top/.rss?t=day", "max_items": 5},
        {"name": "r/LocalLLaMA", "url": "https://old.reddit.com/r/LocalLLaMA/top/.rss?t=day", "max_items": 5},
    ],
    "podcasts": [],
}


# ---------- sources.json ----------

def load_sources() -> dict:
    if config.SOURCES_PATH.exists():
        try:
            data = json.loads(config.SOURCES_PATH.read_text())
            for key, default in DEFAULT_SOURCES.items():
                data.setdefault(key, default)
            return data
        except (json.JSONDecodeError, OSError):
            pass
    save_sources(DEFAULT_SOURCES)
    return json.loads(json.dumps(DEFAULT_SOURCES))


def save_sources(data: dict) -> None:
    write_json_atomic(config.SOURCES_PATH, data)


# ---------- HTTP и парсинг ----------

def _http_get(url: str, timeout: int = HTTP_TIMEOUT, *, max_bytes: int | None = None) -> bytes:
    """GET через net.fetch_bytes: только http(s), не в локальную сеть, с потолком размера.

    Ссылки сюда приходят из чужих лент (RSS, HN, Reddit), а скачанное уезжает
    в промпт и в заметку — поэтому фильтр на входе, а не «доверяем ленте»."""
    kwargs = {"headers": {"User-Agent": USER_AGENT}}
    if max_bytes is not None:
        kwargs["max_bytes"] = max_bytes
    return fetch_bytes(url, timeout, **kwargs)


def _http_get_text(url: str, timeout: int = HTTP_TIMEOUT) -> str:
    return _http_get(url, timeout).decode("utf-8", errors="replace")


def html_to_text(html: str) -> str:
    """Грубое HTML → текст без внешних библиотек: достаточно для анализа через LLM."""
    html = re.sub(r"<(script|style|nav|header|footer|svg)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"<br\s*/?>|</p>|</div>|</h[1-6]>|</li>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", html)
    text = html_mod.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_feed(xml_bytes: bytes) -> list[dict]:
    """Универсальный разбор RSS 2.0 / Atom → [{title, url, published, summary}]."""
    root = ET.fromstring(xml_bytes)
    entries = []
    for node in root.iter():
        if _strip_ns(node.tag) not in ("item", "entry"):
            continue
        title, url, published, summary, content = "", "", "", "", ""
        for child in node:
            tag = _strip_ns(child.tag)
            if tag == "title":
                title = (child.text or "").strip()
            elif tag == "link":
                url = (child.get("href") or child.text or "").strip() or url
            elif tag in ("pubDate", "published", "updated"):
                published = published or (child.text or "").strip()
            elif tag in ("summary", "description"):
                summary = (child.text or "").strip()
            elif tag in ("content", "encoded"):
                content = (child.text or "").strip()
        if title and url:
            entries.append({"title": title, "url": url, "published": published,
                            "summary": summary, "content": content})
    return entries


def _parse_date(raw: str) -> dt.date | None:
    raw = raw.strip()
    for parser in (
        lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00")).date(),
        lambda s: dt.datetime.strptime(s[:25].strip(), "%a, %d %b %Y %H:%M:%S").date(),
    ):
        try:
            return parser(raw)
        except (ValueError, TypeError):
            continue
    return None


def _fresh(published: str, days: int) -> bool:
    d = _parse_date(published)
    if d is None:
        return True  # дату не разобрали — пусть решает оценщик, дедуп всё равно по seen.json
    return (dt.date.today() - d).days <= days


# ---------- Кандидаты по типам источников ----------

def fetch_arxiv(cfg: dict) -> list[dict]:
    cats = "+OR+".join(f"cat:{c}" for c in cfg.get("categories", ["cs.AI"]))
    url = (
        "http://export.arxiv.org/api/query?search_query=" + cats
        + "&sortBy=submittedDate&sortOrder=descending&max_results="
        + str(cfg.get("max_candidates", 20) * 3)
    )
    entries = parse_feed(_http_get(url))
    out = []
    for e in entries:
        if not _fresh(e["published"], cfg.get("fresh_days", 7)):
            continue
        arxiv_id = e["url"].rsplit("/", 1)[-1]
        out.append({
            "id": f"src:arxiv:{arxiv_id}",
            "source_type": "arxiv",
            "title": e["title"].replace("\n", " "),
            "url": e["url"],
            "channel": "arXiv",
            "published": e["published"][:10],
            "preview": re.sub(r"\s+", " ", e["summary"])[:700],
            "arxiv_id": arxiv_id,
        })
        if len(out) >= cfg.get("max_candidates", 20):
            break
    return out


def fetch_hackernews(cfg: dict) -> list[dict]:
    ids = json.loads(_http_get("https://hacker-news.firebaseio.com/v0/topstories.json"))
    out = []
    for hn_id in ids[: cfg.get("top", 30)]:
        try:
            item = json.loads(_http_get(f"https://hacker-news.firebaseio.com/v0/item/{hn_id}.json", timeout=10))
        except Exception:
            continue
        if not item or item.get("type") != "story" or item.get("score", 0) < cfg.get("min_score", 100):
            continue
        url = item.get("url") or f"https://news.ycombinator.com/item?id={hn_id}"
        out.append({
            "id": f"src:hn:{hn_id}",
            "source_type": "hn",
            "title": item.get("title", ""),
            "url": url,
            "channel": "Hacker News",
            "published": dt.date.fromtimestamp(item.get("time", 0)).isoformat(),
            "preview": f"score {item.get('score')}, {item.get('descendants', 0)} комментариев. "
                       + re.sub(r"\s+", " ", html_to_text(item.get("text", "")))[:400],
            "hn_id": hn_id,
        })
    return out


def _fetch_anthropic_news(blog: dict) -> list[dict]:
    """У Anthropic нет RSS — берём ссылки со страницы /news; новизна через seen.json."""
    html = _http_get_text(blog["url"])
    links = sorted(set(re.findall(r'href="(/news/[a-z0-9-]+)"', html)))
    out = []
    for link in links[:12]:
        url = "https://www.anthropic.com" + link
        title = link.rsplit("/", 1)[-1].replace("-", " ").capitalize()
        out.append({
            "id": f"src:blog:{url}",
            "source_type": "blog",
            "title": f"[Anthropic] {title}",
            "url": url,
            "channel": blog["name"],
            "published": "",
            "preview": "(свежая новость Anthropic — заголовок из URL, текст будет получен при добавлении)",
        })
    return out


def fetch_blogs(blogs: list[dict], fresh_days: int = 7) -> list[dict]:
    out = []
    for blog in blogs:
        try:
            if blog.get("type") == "anthropic_news":
                out.extend(_fetch_anthropic_news(blog))
                continue
            entries = parse_feed(_http_get(blog["url"]))
            for e in entries[:10]:
                if not _fresh(e["published"], fresh_days):
                    continue
                preview_src = e["summary"] or e["content"]
                out.append({
                    "id": f"src:blog:{e['url']}",
                    "source_type": "blog",
                    "title": e["title"],
                    "url": e["url"],
                    "channel": blog["name"],
                    "published": e["published"][:25],
                    "preview": re.sub(r"\s+", " ", html_to_text(preview_src))[:600],
                    "content": e["content"],
                })
        except Exception as ex:
            print(f"  Источник «{blog.get('name', blog.get('url'))}» недоступен: {type(ex).__name__} — пропускаю.")
    return out


def fetch_reddit(subs: list[dict]) -> list[dict]:
    out = []
    for sub in subs:
        try:
            entries = parse_feed(_http_get(sub["url"]))
            for e in entries[: sub.get("max_items", 5)]:  # top-за-день уже отсортирован по рейтингу
                out.append({
                    "id": f"src:reddit:{e['url']}",
                    "source_type": "reddit",
                    "title": e["title"],
                    "url": e["url"],
                    "channel": sub["name"],
                    "published": e["published"][:10],
                    "preview": re.sub(r"\s+", " ", html_to_text(e["content"] or e["summary"]))[:600],
                    "content": e["content"],
                })
        except Exception as ex:
            print(f"  Reddit «{sub.get('name')}» недоступен: {type(ex).__name__} — пропускаю.")
    return out


def fetch_podcast_episodes(podcasts: list[dict], fresh_days: int = 7) -> list[dict]:
    out = []
    for pod in podcasts:
        try:
            xml_bytes = _http_get(pod["url"])
            root = ET.fromstring(xml_bytes)
            for node in root.iter():
                if _strip_ns(node.tag) != "item":
                    continue
                title, page_url, published, audio_url, summary = "", "", "", "", ""
                for child in node:
                    tag = _strip_ns(child.tag)
                    if tag == "title":
                        title = (child.text or "").strip()
                    elif tag == "link":
                        page_url = (child.text or "").strip()
                    elif tag == "pubDate":
                        published = (child.text or "").strip()
                    elif tag == "enclosure":
                        audio_url = child.get("url", "")
                    elif tag in ("summary", "description"):
                        summary = (child.text or "").strip()
                if not (title and audio_url) or not _fresh(published, fresh_days):
                    continue
                out.append({
                    "id": f"src:podcast:{audio_url}",
                    "source_type": "podcast",
                    "title": title,
                    "url": page_url or audio_url,
                    "channel": pod.get("name") or "Подкаст",
                    "published": published[:25],
                    "preview": re.sub(r"\s+", " ", html_to_text(summary))[:500],
                    "audio_url": audio_url,
                })
        except Exception as ex:
            print(f"  Подкаст «{pod.get('name', pod.get('url'))}» недоступен: {type(ex).__name__} — пропускаю.")
    return out


# ---------- Оценка релевантности (MODEL_FAST) ----------

EVAL_SCHEMA = {
    "type": "object",
    "properties": {
        "evaluations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "score": {"type": "integer"},
                    "reason": {"type": "string"},
                },
                "required": ["id", "score", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["evaluations"],
    "additionalProperties": False,
}

EVAL_SYSTEM = """Ты — редактор-разведчик личной базы знаний. Пользователь (профиль приложен) собирает ЦЕННЫЕ свежие материалы: научные статьи (arXiv), обсуждения Hacker News, посты инженерных блогов и Reddit, эпизоды подкастов. Оцени каждого кандидата 1-10.

ГЛАВНЫЙ критерий — релевантность его темам: ИИ и LLM-агенты (архитектура, память, инструменты), разработка продуктов с ИИ, стартапы, карьера в tech. Не по темам (политика, спорт, развлечения, крипта-спекуляции) — не выше 4.

Высокая оценка (8-10) — материал, который практик-строитель агентов и приложений реально применит или обязан знать:
- arXiv: новые методы/архитектуры/данные с практическим потенциалом, а не инкрементальный бенчмарк-фарминг.
- HN: содержательные статьи с живой дискуссией (не флейм и не новостная жвачка).
- Блоги: первоисточники от исследователей и практиков с конкретикой.
- Reddit: технические разборы, опыт запуска моделей, а не мемы и вопросы новичков.
6-7 — возможно интересно. 1-5 — мимо.
Штрафуй: кликбейт, пересказы чужого без добавленной ценности, маркетинг без содержания, слишком узкоспециальную науку без практического смысла для строителя приложений.

Поле "reason" — одна короткая строка на русском. Оцени ВСЕХ кандидатов, "id" копируй в точности. Верни строго JSON по схеме."""


def evaluate_candidates(candidates: list[dict], profile: str) -> dict[str, dict]:
    blocks = []
    for c in candidates:
        blocks.append(
            f'<кандидат id="{c["id"]}" тип="{c["source_type"]}">\n'
            f"Название: {c['title']}\nИсточник: {c['channel']}\nДата: {c.get('published', '?')}\n"
            f"Превью: {c['preview']}\n</кандидат>"
        )
    user_content = (
        f"<профиль>\n{profile}\n</профиль>\n\n"
        "<кандидаты>\n" + "\n\n".join(blocks) + "\n</кандидаты>\n\nОцени всех кандидатов."
    )
    result = _call_claude_json(EVAL_SYSTEM, user_content, EVAL_SCHEMA, max_tokens=8000)
    return {e["id"]: e for e in result.get("evaluations", [])}


# ---------- Получение полного контента и анализ в заметку ----------

ARTICLE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "theses": {"type": "array", "items": {"type": "string"}},
        "practice_now": {"type": "string"},
        "personal_ideas": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "tags", "summary", "theses", "practice_now", "personal_ideas"],
    "additionalProperties": False,
}

ARXIV_NOTE_SYSTEM = """Ты — аналитик личной базы знаний. Пользователь — практик, строит ИИ-агентов и приложения (профиль приложен), он НЕ учёный. Тебе дана научная статья arXiv (аннотация + введение).

Твоя задача — ДИСТИЛЛЯЦИЯ ДЛЯ ПРАКТИКА, а не пересказ. Верни СТРОГО JSON:
- "title": содержательное название заметки по-русски (суть открытия, не название статьи).
- "tags": 3-7 тегов латиницей в нижнем регистре через дефис (обязательно включи arxiv).
- "summary": (а) ЧТО ОТКРЫЛИ простыми словами, без жаргона — 2-4 предложения. Аналогии из его прошлой профессии и опыта (см. профиль) приветствуются, если действительно проясняют.
- "theses": 4-8 тезисов: конкретные результаты с цифрами и механизмами. Каждый тезис — «что показали и почему это работает», не «авторы исследуют...».
- "practice_now": (б)+(в) ЗАЧЕМ ЭТО ЕМУ — что меняет для строителя агентов/приложений, и МОЖНО ЛИ ПРИМЕНИТЬ УЖЕ СЕЙЧАС: если да — как конкретно (что попробовать в его проектах), если нет — чего ждать и когда. Честно: если статья практику пока ничего не даёт — так и скажи.
- "personal_ideas": 1-4 идеи лично для него (пересечение с его проектами из профиля); если реальных пересечений нет — верни пустой список, не выдумывай.
Пиши на русском. Не выдумывай факты, которых нет в тексте статьи."""

HN_NOTE_SYSTEM = """Ты — аналитик личной базы знаний (профиль пользователя приложен). Тебе дана статья с Hacker News И комментарии обсуждения. Комментарии HN часто ценнее статьи — там опыт практиков.

Верни СТРОГО JSON:
- "title": содержательное название заметки по-русски.
- "tags": 3-7 тегов латиницей через дефис (обязательно включи hackernews).
- "summary": суть статьи в 2-4 предложениях.
- "theses": сначала 3-6 ключевых тезисов статьи, затем 3-5 САМЫХ УМНЫХ МЫСЛЕЙ ИЗ КОММЕНТАРИЕВ — каждая с префиксом «[HN] »: возражения, опыт из продакшна, неочевидные следствия. Выбирай мысли, добавляющие к статье, а не пересказывающие её.
- "practice_now": что из этого пользователь может применить уже сейчас в своих проектах; если ничего — честно скажи.
- "personal_ideas": 1-4 идеи лично для него; нет пересечений — пустой список.
Пиши на русском. Не выдумывай."""

BLOG_NOTE_SYSTEM = """Ты — аналитик личной базы знаний (профиль пользователя приложен). Тебе дан пост из инженерного блога или Reddit-обсуждение.

Верни СТРОГО JSON:
- "title": содержательное название заметки по-русски.
- "tags": 3-7 тегов латиницей через дефис.
- "summary": суть в 2-4 предложениях: что автор утверждает и на чём основывается.
- "theses": 5-10 ключевых тезисов с конкретикой (цифры, названия, механизмы).
- "practice_now": что применимо уже сейчас в проектах пользователя; если ничего — честно скажи.
- "personal_ideas": 1-4 идеи лично для него; нет пересечений — пустой список.
Пиши на русском. Не выдумывай."""


def _fetch_arxiv_fulltext(cand: dict) -> str:
    """Аннотация + введение (полный PDF не нужен). HTML-версия arXiv; фолбэк — превью."""
    text = f"АННОТАЦИЯ:\n{cand['preview']}"
    for suffix in ("", "v1", "v2"):
        try:
            html = _http_get_text(f"https://arxiv.org/html/{cand['arxiv_id']}{suffix}")
            body = html_to_text(html)
            m = re.search(r"(1\.?\s*)?Introduction(.{500,12000}?)(?=\n\s*2\.?\s+[A-ZА-Я])", body, re.DOTALL)
            intro = m.group(2).strip() if m else body[:8000]
            return f"{text}\n\nВВЕДЕНИЕ:\n{intro[:10000]}"
        except Exception:
            continue
    return text


def _fetch_hn_fulltext(cand: dict) -> str:
    parts = []
    try:
        page = html_to_text(_http_get_text(cand["url"]))[:MAX_ARTICLE_CHARS // 2]
        parts.append(f"СТАТЬЯ:\n{page}")
    except Exception:
        parts.append(f"СТАТЬЯ (текст недоступен, только превью):\n{cand['preview']}")
    try:
        item = json.loads(_http_get(f"https://hacker-news.firebaseio.com/v0/item/{cand['hn_id']}.json"))
        comments = []
        for kid in (item.get("kids") or [])[:12]:
            try:
                c = json.loads(_http_get(f"https://hacker-news.firebaseio.com/v0/item/{kid}.json", timeout=10))
                ctext = html_to_text(c.get("text", ""))
                if len(ctext) > 100:
                    comments.append(f"— {ctext[:1500]}")
            except Exception:
                continue
        if comments:
            parts.append("КОММЕНТАРИИ HN:\n" + "\n\n".join(comments))
    except Exception:
        pass
    return "\n\n".join(parts)


def _fetch_page_fulltext(cand: dict) -> str:
    content = cand.get("content") or ""
    if len(html_to_text(content)) > 1500:
        return html_to_text(content)[:MAX_ARTICLE_CHARS]
    try:
        return html_to_text(_http_get_text(cand["url"]))[:MAX_ARTICLE_CHARS]
    except Exception:
        return html_to_text(content) or cand["preview"]


def build_article_note(analysis: dict, cand: dict, fulltext: str) -> str:
    import yaml

    frontmatter = {
        "title": analysis["title"],
        "channel": cand["channel"],
        "url": cand["url"],
        "date_added": dt.datetime.now().isoformat(timespec="seconds"),
        "duration": "",
        "language": "",
        "tags": analysis.get("tags", []),
        "source_type": cand["source_type"],
    }
    fm = yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False).strip()
    theses = "\n".join(f"- {t}" for t in analysis.get("theses", []))
    ideas = "\n".join(f"- {i}" for i in analysis.get("personal_ideas", [])) or "- (пересечений с профилем не найдено)"
    icon = ICONS.get(cand["source_type"], "📄")
    return f"""---
{fm}
---

## Суть

{icon} {analysis.get('summary', '')}

## Ключевые тезисы

{theses}

## Зачем мне и как применить

{analysis.get('practice_now', '')}

## Идеи и зацепки для меня

{ideas}

## Полный текст

<details>
<summary>Показать исходный текст</summary>

{fulltext}

</details>
"""


def ingest_article(cand: dict, profile: str) -> Path | None:
    """Полный контент → анализ (MODEL_FAST) → заметка → индекс. None, если url уже в базе."""
    from .indexer import index_note_path, url_exists
    from .utils import slugify

    if url_exists(cand["url"]):
        return None
    stype = cand["source_type"]
    print("  Получаю полный текст...", flush=True)
    if stype == "arxiv":
        fulltext, system = _fetch_arxiv_fulltext(cand), ARXIV_NOTE_SYSTEM
    elif stype == "hn":
        fulltext, system = _fetch_hn_fulltext(cand), HN_NOTE_SYSTEM
    else:
        fulltext, system = _fetch_page_fulltext(cand), BLOG_NOTE_SYSTEM

    user_content = (
        f"<профиль_пользователя>\n{profile}\n</профиль_пользователя>\n\n"
        f"<материал title=\"{cand['title']}\" источник=\"{cand['channel']}\" url=\"{cand['url']}\">\n"
        f"{fulltext[:MAX_ARTICLE_CHARS]}\n</материал>\n\nПроанализируй и верни JSON по схеме."
    )
    print("  Анализирую через Claude...", flush=True)
    analysis = _call_claude_json(system, user_content, ARTICLE_SCHEMA, max_tokens=4000)

    config.ensure_dirs()
    date = dt.date.today().isoformat()
    slug = slugify(analysis["title"])
    path = config.VAULT_DIR / f"{date}-{slug}.md"
    counter = 2
    while path.exists():
        path = config.VAULT_DIR / f"{date}-{slug}-{counter}.md"
        counter += 1
    path.write_text(build_article_note(analysis, cand, fulltext), encoding="utf-8")
    print("  Индексирую (эмбеддинги)...", flush=True)
    index_note_path(path)
    return path


def ingest_podcast_episode(cand: dict, profile: str) -> Path | None:
    """Эпизод подкаста: аудио → faster-whisper → анализ как у видео."""
    import tempfile

    from .analyze import analyze_transcript
    from .fetchers import whisper_transcribe
    from .indexer import index_note_path, url_exists
    from .notes import save_note

    if url_exists(cand["url"]):
        return None
    print("  Скачиваю аудио эпизода...", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        audio = Path(tmp) / "episode.mp3"
        audio.write_bytes(_http_get(cand["audio_url"], timeout=300, max_bytes=MAX_AUDIO_BYTES))
        lang, transcript = whisper_transcribe(audio)
    info = {"title": cand["title"], "channel": cand["channel"], "url": cand["url"],
            "language": lang, "duration": None}
    analysis = analyze_transcript(transcript, info, profile)
    note_path = save_note(analysis, info, transcript)
    index_note_path(note_path)
    return note_path


# ---------- Основной конвейер ----------

def _append_suggestions(items: list[dict]) -> None:
    if not items:
        return
    lines = [f"\n## {dt.date.today().isoformat()} (статьи и обсуждения)\n"]
    for it in items:
        icon = ICONS.get(it["source_type"], "📄")
        lines.append(
            f"- **{it['score']}/10** {icon} [{it['title']}]({it['url']}) — {it['channel']}: {it['reason']}\n"
        )
    header = "" if config.SUGGESTIONS_PATH.exists() else "# Предложения разведчика\n"
    with config.SUGGESTIONS_PATH.open("a", encoding="utf-8") as f:
        f.write(header + "".join(lines))


def collect_sources(profile: str) -> dict:
    """Полный цикл по всем новым источникам. Возвращает сводку для дайджеста."""
    from .discover import _load_seen, _save_seen
    from .indexer import url_exists
    from .tasks import daily_budget_left, record_adds

    config.ensure_dirs()
    src = load_sources()
    summary = {"date": dt.date.today().isoformat(), "evaluated": 0, "added": [], "suggested": []}

    candidates: list[dict] = []
    if src.get("arxiv", {}).get("enabled"):
        try:
            print("Проверяю arXiv...", flush=True)
            candidates += fetch_arxiv(src["arxiv"])
        except Exception as e:
            print(f"  arXiv недоступен: {type(e).__name__} — пропускаю.")
    if src.get("hackernews", {}).get("enabled"):
        try:
            print("Проверяю Hacker News...", flush=True)
            candidates += fetch_hackernews(src["hackernews"])
        except Exception as e:
            print(f"  Hacker News недоступен: {type(e).__name__} — пропускаю.")
    print("Проверяю блоги...", flush=True)
    candidates += fetch_blogs(src.get("blogs", []))
    print("Проверяю Reddit...", flush=True)
    candidates += fetch_reddit(src.get("reddit", []))
    if src.get("podcasts"):
        print("Проверяю подкасты...", flush=True)
        candidates += fetch_podcast_episodes(src["podcasts"])

    seen = _load_seen()
    fresh = [c for c in candidates if c["id"] not in seen and not url_exists(c["url"])]
    # дедуп по URL внутри выдачи (одна статья могла прийти из HN и из блога)
    uniq: dict[str, dict] = {}
    for c in fresh:
        uniq.setdefault(c["url"], c)
    fresh = list(uniq.values())[:MAX_EVAL_BATCH]
    print(f"Новых кандидатов из источников: {len(fresh)}")
    if not fresh:
        return summary

    print("Оцениваю релевантность (один батч-запрос, быстрая модель)...", flush=True)
    try:
        evals = evaluate_candidates(fresh, profile)
    except Exception as e:
        print(f"Оценка не удалась ({type(e).__name__}: {e}) — кандидаты останутся на завтра.")
        return summary
    summary["evaluated"] = len(fresh)

    scored = []
    for c in fresh:
        ev = evals.get(c["id"])
        if not ev:
            seen.add(c["id"])
            continue
        c["score"], c["reason"] = int(ev["score"]), ev["reason"]
        scored.append(c)
    scored.sort(key=lambda c: c["score"], reverse=True)

    budget = daily_budget_left()
    added_count = 0
    suggestions = []
    for c in scored:
        icon = ICONS.get(c["source_type"], "📄")
        label = f"{c['score']}/10 {icon} {c['title'][:80]} ({c['channel']})"
        seen.add(c["id"])
        if c["score"] >= AUTO_ADD_SCORE and added_count < budget:
            print(f"Добавляю [{label}]")
            try:
                ingest = ingest_podcast_episode if c["source_type"] == "podcast" else ingest_article
                note = ingest(c, profile)
                if note:
                    added_count += 1
                    summary["added"].append(f"{icon} {c['title']} — {c['channel']} ({c['score']}/10)")
                    print(f"  Готово: {note}")
                else:
                    print("  Уже в базе — пропускаю.")
            except Exception as e:
                print(f"  Ошибка добавления: {type(e).__name__}: {e}")
        elif c["score"] >= SUGGEST_SCORE:
            print(f"В предложения: [{label}]")
            suggestions.append(c)
        else:
            print(f"Отбрасываю: [{label}]")

    record_adds(added_count)
    _append_suggestions(suggestions)
    summary["suggested"] = [
        f"{ICONS.get(c['source_type'], '📄')} {c['title']} — {c['channel']} ({c['score']}/10)"
        for c in suggestions
    ]
    _save_seen(seen)

    from .tasks import _load_state, _save_state

    state = _load_state()
    state["last_sources"] = summary
    _save_state(state)
    print(
        f"Источники: оценено {summary['evaluated']}, добавлено {added_count}, "
        f"в предложениях {len(suggestions)}."
    )
    return summary
