"""CLI: brain add / ask / ideas / daily / list / reindex."""
import argparse
import sys
from pathlib import Path


def _valid_url(url: str) -> str | None:
    """Проверяет ссылку и печатает понятную ошибку. None — ссылка не годится."""
    from .net import UrlNotAllowed, check_url

    try:
        return check_url(url)
    except UrlNotAllowed as e:
        print(f"Ошибка: {e}")
        return None


def cmd_add(args) -> int:
    from . import config
    from .fetchers import FetchError
    from .ingest import add_video
    from .tasks import read_profile

    config.require_api_key()

    urls = list(args.urls)
    if args.file:
        file_path = Path(args.file)
        if not file_path.exists():
            print(f"Ошибка: файл {file_path} не найден.")
            return 1
        urls.extend(
            line.strip()
            for line in file_path.read_text().splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
    if not urls:
        print("Укажите хотя бы одну ссылку: brain add <url> [<url>...] или brain add --file urls.txt")
        return 1

    profile = read_profile()
    failures = 0
    for i, url in enumerate(urls, 1):
        print(f"[{i}/{len(urls)}] {url}")
        try:
            note_path = add_video(url, profile, force_whisper=args.whisper)
            if note_path is None:
                print("  Уже есть в базе — пропускаю (удалите заметку из vault и выполните brain reindex, чтобы добавить заново).")
            else:
                print(f"  Готово: {note_path}")
        except FetchError as e:
            print(f"  Ошибка: {e}")
            failures += 1
        except Exception as e:
            print(f"  Неожиданная ошибка: {type(e).__name__}: {e}")
            failures += 1
    return 1 if failures == len(urls) else 0


def cmd_ask(args) -> int:
    from .tasks import ask

    print(ask(args.question))
    return 0


def cmd_ideas(args) -> int:
    from .tasks import ideas

    print(ideas(all_time=args.all))
    return 0


def cmd_daily(args) -> int:
    from .tasks import daily, send_digest_to_telegram

    if args.resend:
        from . import config

        digests = sorted(config.DIGEST_DIR.glob("*.md"))
        if not digests:
            print("Дайджестов ещё нет — нечего пересылать.")
            return 1
        latest = digests[-1]
        ok = send_digest_to_telegram(latest)
        print(f"Переслан дайджест {latest.name}." if ok else "Не удалось отправить.")
        return 0 if ok else 1

    result = daily(force=args.force)
    if result is None:
        print("Новых материалов с прошлого дайджеста нет — уведомление не отправлено.")
    else:
        print(f"Дайджест сохранён: {result}")
    return 0


def cmd_list(args) -> int:
    from .indexer import list_notes

    rows = list_notes()
    if not rows:
        print("База пуста. Добавьте первое видео: brain add <url>")
        return 0
    for r in rows:
        date = (r["date_added"] or "")[:10]
        tags = f"  [{r['tags']}]" if r["tags"] else ""
        print(f"{date}  {r['title']}  — {r['channel']}{tags}")
    print(f"\nВсего: {len(rows)}")
    return 0


def cmd_lang(args) -> int:
    from . import config

    if not args.language:
        print(f"Текущий язык вывода: {config.get_output_language()}")
        return 0
    config.set_output_language(args.language)
    name = {"ru": "русский", "en": "английский (English)"}[args.language]
    print(f"Язык вывода переключён на {name}. Транскрипты по-прежнему хранятся в оригинале.")
    return 0


def cmd_follow(args) -> int:
    from .fetchers import FetchError
    from .feeds import follow

    try:
        channel = follow(args.channel)
    except FetchError as e:
        print(f"Ошибка: {e}")
        return 1
    print(f"Подписка оформлена: {channel['title']} ({channel['channel_id']})")
    print("Свежие видео канала будут добавляться автоматически при brain daily.")
    return 0


def cmd_unfollow(args) -> int:
    from .feeds import unfollow

    removed = unfollow(args.channel)
    if removed is None:
        print(f"Канал не найден среди подписок: {args.channel} (см. brain follows)")
        return 1
    print(f"Подписка удалена: {removed['title']}")
    return 0


def cmd_follows(args) -> int:
    from .feeds import load_follows, load_queue

    data = load_follows()
    if not data["channels"]:
        print("Подписок нет. Добавьте: brain follow <ссылка на канал>")
        return 0
    for c in data["channels"]:
        print(f"- {c['title']}  ({c['url']})")
    queue = load_queue()
    print(f"\nВсего подписок: {len(data['channels'])}" + (f", в очереди видео: {len(queue)}" if queue else ""))
    return 0


def cmd_discover(args) -> int:
    from . import config
    from .discover import run_discover

    config.require_api_key()
    run_discover()
    return 0


def cmd_topics(args) -> int:
    from .discover import load_topics, save_topics

    topics = load_topics()
    if args.action == "add":
        query = " ".join((args.query or "").split())[:200]
        if not query:
            print('Укажите запрос: brain topics add "nvidia keynote"')
            return 1
        args.query = query
        if args.query in topics:
            print("Такая тема уже есть.")
            return 0
        topics.append(args.query)
        save_topics(topics)
        print(f"Тема добавлена: {args.query}")
        return 0
    if args.action == "remove":
        if not args.query:
            print('Укажите запрос (или его часть): brain topics remove "blockchain"')
            return 1
        matches = [t for t in topics if args.query.lower() in t.lower()]
        if not matches:
            print(f"Тема не найдена: {args.query}")
            return 1
        if len(matches) > 1 and args.query not in topics:
            print("Найдено несколько тем, уточните:")
            for t in matches:
                print(f"- {t}")
            return 1
        target = args.query if args.query in topics else matches[0]
        topics.remove(target)
        save_topics(topics)
        print(f"Тема удалена: {target}")
        return 0
    # показать список
    if not topics:
        print('Тем нет. Добавьте: brain topics add "AI agents interview"')
        return 0
    print("Темы разведчика (~/brain/topics.json):")
    for t in topics:
        print(f"- {t}")
    return 0


def cmd_post(args) -> int:
    from . import config
    from .post import format_draft, generate_post, send_draft

    config.require_api_key()
    topic = args.topic or None
    print("Готовлю черновик поста..." + (f" Тема: {topic}" if topic else " Тему выберу сам из материалов недели."))
    draft = generate_post(topic)
    print("\n" + format_draft(draft, weekly=args.weekly))
    if send_draft(draft, weekly=args.weekly):
        print("\n(Черновик отправлен в Telegram.)")
    return 0


def cmd_telegram(args) -> int:
    from .telegram import is_configured, send_message

    if args.action == "listen":
        from .telegram_bot import run_bot

        run_bot()
        return 0
    if args.action == "status":
        import subprocess

        result = subprocess.run(
            ["pgrep", "-f", "brain telegram listen"], capture_output=True, text=True
        )
        pids = [p for p in result.stdout.split() if p]
        if pids:
            print(f"Слушатель жив (pid {', '.join(pids)}).")
        else:
            print("Слушатель НЕ запущен. Запуск: launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.brain.telegram.plist")
        from . import config

        log = config.LOGS_DIR / "telegram.log"
        if log.exists():
            print("Последние записи лога:")
            for line in log.read_text().splitlines()[-5:]:
                print(f"  {line}")
        return 0 if pids else 1
    # test
    if not is_configured():
        print("Telegram не настроен: нужны TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID в ~/brain/.env")
        return 1
    ok = send_message("✅ Brain на связи: тестовое сообщение доставлено.")
    print("Тестовое сообщение отправлено." if ok else "Отправка не удалась (см. ~/brain/.logs/telegram.log).")
    return 0 if ok else 1


def cmd_reflect(args) -> int:
    from . import config
    from .reflect import run_reflect

    config.require_api_key()
    path = run_reflect()
    print(f"Рефлексия сохранена: {path}")
    return 0


def cmd_dream(args) -> int:
    from . import config
    from .dream import apply_dream, run_dream

    if args.apply:
        backup = apply_dream()
        print("Профиль обновлён по последнему сну (раздел «Интересы»).")
        print(f"Бэкап старого профиля: {backup}")
        return 0
    config.require_api_key()
    path = run_dream(limit=args.limit)
    print(f"Сон записан: {path}")
    print("Просмотрите предложения и примените: brain dream --apply")
    return 0


def cmd_chat(args) -> int:
    from . import config
    from .chat import chat_repl

    config.require_api_key()
    chat_repl(english=args.en)
    return 0


def cmd_watchlist(args) -> int:
    from .discover import load_watchlist

    channels = load_watchlist()
    if not channels:
        print("Watchlist пуст.")
        return 0
    for c in channels:
        print(f"- {c['title']}")
    print(f"\nВсего на заметке: {len(channels)} (разведчик сканирует их ежедневно в 12:00)")
    return 0


def cmd_youtube(args) -> int:
    from . import youtube_auth

    if args.action == "connect":
        try:
            browser = youtube_auth.connect(args.browser)
        except RuntimeError as e:
            print(f"Ошибка: {e}")
            print("Подсказка: укажите браузер явно: brain youtube connect chrome|safari|firefox|brave|edge")
            return 1
        print(f"YouTube-аккаунт подключён (куки из {browser} → ~/brain/.yt-cookies.txt).")
        print("Теперь все запросы yt-dlp идут от имени твоего аккаунта.")
        print("Если куки протухнут (YouTube их периодически меняет) — просто повтори эту команду.")
        return 0
    if args.action == "off":
        youtube_auth.disconnect()
        print("YouTube-аккаунт отключён, файл куки удалён. Работаем анонимно.")
        return 0
    st = youtube_auth.status()
    if not st["connected"]:
        print("YouTube-аккаунт не подключён (работаем анонимно).")
        print("Подключить: brain youtube connect [chrome|safari|firefox|brave|edge]")
    elif st["valid"]:
        print("YouTube-аккаунт подключён, куки рабочие.")
    else:
        print("YouTube-аккаунт подключён, но куки, похоже, протухли — повтори: brain youtube connect")
    return 0


def cmd_day(args) -> int:
    from . import config
    from .day import format_day_plan, load_tasks, run_day

    config.require_api_key()
    print("Составляю план дня...")
    carried = load_tasks()["active"]
    plan = run_day()
    print("\n" + format_day_plan(plan, carried))
    return 0


def cmd_task(args) -> int:
    from .day import add_task, clean_task_text, format_tasks

    text = clean_task_text(args.text)
    if not text:
        print('Пустая задача. Пример: brain task "дописать README"')
        return 1
    add_task(text)
    print(f"Добавлено: {text}\n")
    print(format_tasks())
    return 0


def cmd_tasks(args) -> int:
    from .day import format_tasks

    print(format_tasks())
    return 0


def cmd_draft(args) -> int:
    from . import config
    from .day import make_draft

    config.require_api_key()
    print("Готовлю черновик...")
    draft = make_draft(args.request)
    print("\n" + draft)
    try:
        from .telegram import is_configured, send_message

        if is_configured() and send_message(f"📝 Черновик по запросу «{args.request}»:\n\n{draft}"):
            print("\n(Отправлено и в Telegram.)")
    except Exception:
        pass
    return 0


def cmd_radar(args) -> int:
    from . import config
    from .radar import format_radar, run_radar

    config.require_api_key()
    print("Строю радар комментариев по свежим материалам...")
    topics = run_radar()
    print("\n" + format_radar(topics))
    print("\n(Отправлено в Telegram, если он настроен.)")
    return 0


def cmd_model(args) -> int:
    from . import config
    from .analyze import day_cost_usd
    from .tasks import _load_state

    print("Раскладка моделей Brain (двухуровневый интеллект):")
    print(f"  FAST  (массовое):      {config.MODEL_FAST}")
    print("    — батч-оценка кандидатов, разбор транскриптов и статей, map-reduce сжатие")
    print(f"  SMART (мыслительное):  {config.MODEL_SMART}")
    print("    — дайджест-синтез, идеи, reflect, dream, chat/ask, посты")
    print("\nЦены $/1M токенов (вход / выход):")
    for model, (pin, pout) in config.MODEL_PRICES.items():
        print(f"  {model}: ${pin:.0f} / ${pout:.0f}")
    by_day = _load_state().get("api_usage_by_day", {})
    if by_day:
        print("\nРасход за последние дни:")
        for day in sorted(by_day):
            rec = by_day[day]
            models = rec.get("models") or {}
            detail = ", ".join(
                f"{m.split('-')[1]}: {v['in']:,}/{v['out']:,}" for m, v in models.items()
            )
            print(f"  {day}: ~${day_cost_usd(rec):.2f}" + (f"  ({detail})" if detail else ""))
    return 0


def cmd_sources(args) -> int:
    from .sources import DEFAULT_SOURCES, load_sources, save_sources

    data = load_sources()
    if args.action == "add":
        if not args.url:
            print("Укажите RSS-URL: brain sources add <url> [--name «Имя»]")
            return 1
        url = _valid_url(args.url)
        if url is None:
            return 1
        args.url = url
        name = args.name or args.url
        data["blogs"].append({"name": name, "type": "rss", "url": args.url})
        save_sources(data)
        print(f"Источник добавлен (блог/RSS): {name}")
        return 0
    if args.action == "remove":
        if not args.url:
            print("Укажите имя или URL: brain sources remove <имя-или-url>")
            return 1
        needle = args.url.lower()
        for key in ("blogs", "reddit", "podcasts"):
            kept = [s for s in data.get(key, []) if needle not in s.get("name", "").lower() and needle not in s.get("url", "").lower()]
            if len(kept) != len(data.get(key, [])):
                data[key] = kept
                save_sources(data)
                print(f"Источник удалён из «{key}».")
                return 0
        print(f"Источник не найден: {args.url}")
        return 1
    if args.action == "run":
        from . import config
        from .tasks import read_profile

        config.require_api_key()
        from .sources import collect_sources

        collect_sources(read_profile())
        return 0
    # список
    print("Источники Brain (~/brain/sources.json):")
    ax = data.get("arxiv", {})
    print(f"  🔬 arXiv: {'вкл' if ax.get('enabled') else 'выкл'} ({', '.join(ax.get('categories', []))}, свежее за {ax.get('fresh_days', 7)} дн)")
    hn = data.get("hackernews", {})
    print(f"  💬 Hacker News: {'вкл' if hn.get('enabled') else 'выкл'} (топ-{hn.get('top', 30)}, score {hn.get('min_score', 100)}+)")
    print(f"  📰 Блоги ({len(data.get('blogs', []))}):")
    for b in data.get("blogs", []):
        print(f"     - {b['name']}")
    print(f"  🗣 Reddit ({len(data.get('reddit', []))}):")
    for r in data.get("reddit", []):
        print(f"     - {r['name']}")
    pods = data.get("podcasts", [])
    print(f"  🎙 Подкасты ({len(pods)}):")
    for p in pods:
        print(f"     - {p.get('name', p['url'])}")
    if not pods:
        print("     (нет — добавить: brain podcast add <rss-url>)")
    return 0


def cmd_podcast(args) -> int:
    from .sources import load_sources, save_sources

    data = load_sources()
    if args.action == "add":
        if not args.url:
            print("Укажите RSS-ленту подкаста: brain podcast add <rss-url> [--name «Имя»]")
            return 1
        url = _valid_url(args.url)
        if url is None:
            return 1
        args.url = url
        name = args.name or args.url
        data["podcasts"].append({"name": name, "url": args.url})
        save_sources(data)
        print(f"Подкаст добавлен: {name}. Новые эпизоды будут распознаваться через Whisper при brain daily.")
        return 0
    if args.action == "remove":
        needle = (args.url or "").lower()
        kept = [p for p in data.get("podcasts", []) if needle not in p.get("name", "").lower() and needle not in p.get("url", "").lower()]
        if len(kept) == len(data.get("podcasts", [])):
            print(f"Подкаст не найден: {args.url}")
            return 1
        data["podcasts"] = kept
        save_sources(data)
        print("Подкаст удалён.")
        return 0
    pods = data.get("podcasts", [])
    if not pods:
        print("Подкастов нет. Добавить: brain podcast add <rss-url>")
        return 0
    for p in pods:
        print(f"- {p.get('name', p['url'])}  ({p['url']})")
    return 0


def cmd_reindex(args) -> int:
    from .indexer import reindex_all

    n = reindex_all()
    print(f"Индекс пересобран: {n} заметок.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="brain",
        description="Личный агент-мозг: собирает знания из видео и подкастов.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="Добавить видео по ссылке(ам)")
    p_add.add_argument("urls", nargs="*", help="Ссылки на видео")
    p_add.add_argument("--file", help="Файл со списком ссылок (по одной на строку)")
    p_add.add_argument("--whisper", action="store_true", help="Принудительно распознать через Whisper, минуя субтитры")
    p_add.set_defaults(func=cmd_add)

    p_ask = sub.add_parser("ask", help="Задать вопрос базе знаний")
    p_ask.add_argument("question", help="Вопрос в кавычках")
    p_ask.set_defaults(func=cmd_ask)

    p_ideas = sub.add_parser("ideas", help="Идеи для моей работы по материалам за 30 дней")
    p_ideas.add_argument("--all", action="store_true", help="Использовать все материалы, не только за 30 дней")
    p_ideas.set_defaults(func=cmd_ideas)

    p_daily = sub.add_parser("daily", help="Утренний дайджест + уведомление macOS")
    p_daily.add_argument("--force", action="store_true", help="Сформировать дайджест, даже если нового нет")
    p_daily.add_argument("--resend", action="store_true", help="Только переслать последний дайджест в Telegram (без сбора)")
    p_daily.set_defaults(func=cmd_daily)

    p_list = sub.add_parser("list", help="Список всех материалов в базе")
    p_list.set_defaults(func=cmd_list)

    p_reindex = sub.add_parser("reindex", help="Пересобрать индекс из vault")
    p_reindex.set_defaults(func=cmd_reindex)

    p_lang = sub.add_parser("lang", help="Показать или переключить язык вывода (ru|en)")
    p_lang.add_argument("language", nargs="?", choices=["ru", "en"], help="Новый язык вывода")
    p_lang.set_defaults(func=cmd_lang)

    p_follow = sub.add_parser("follow", help="Подписаться на YouTube-канал (автосбор новых видео)")
    p_follow.add_argument("channel", help="Ссылка на канал или channel_id")
    p_follow.set_defaults(func=cmd_follow)

    p_unfollow = sub.add_parser("unfollow", help="Отписаться от канала")
    p_unfollow.add_argument("channel", help="Ссылка, channel_id или часть названия")
    p_unfollow.set_defaults(func=cmd_unfollow)

    p_follows = sub.add_parser("follows", help="Список подписок")
    p_follows.set_defaults(func=cmd_follows)

    p_discover = sub.add_parser("discover", help="Разведчик: найти и оценить свежие видео по темам")
    p_discover.set_defaults(func=cmd_discover)

    p_topics = sub.add_parser("topics", help="Темы разведчика: показать / add / remove")
    p_topics.add_argument("action", nargs="?", choices=["add", "remove"], help="Действие (без него — список)")
    p_topics.add_argument("query", nargs="?", help="Поисковый запрос")
    p_topics.set_defaults(func=cmd_topics)

    p_post = sub.add_parser("post", help="Черновик поста для LinkedIn (RU + EN)")
    p_post.add_argument("topic", nargs="?", help="Тема поста (без неё — лучший материал недели)")
    p_post.add_argument("--weekly", action="store_true", help="Режим еженедельного черновика (для launchd)")
    p_post.set_defaults(func=cmd_post)

    p_telegram = sub.add_parser("telegram", help="Telegram: test / listen (бот-слушатель) / status")
    p_telegram.add_argument("action", choices=["test", "listen", "status"])
    p_telegram.set_defaults(func=cmd_telegram)

    p_reflect = sub.add_parser("reflect", help="Недельная рефлексия над всей базой")
    p_reflect.set_defaults(func=cmd_reflect)

    p_dream = sub.add_parser("dream", help="Сон: анализ последних материалов и предложения по профилю интересов")
    p_dream.add_argument("--apply", action="store_true", help="Применить последний dream к профилю (с бэкапом)")
    p_dream.add_argument("--limit", type=int, default=20, help="Сколько последних заметок анализировать (по умолчанию 20)")
    p_dream.set_defaults(func=cmd_dream)

    p_chat = sub.add_parser("chat", help="Живой разговор с базой знаний (REPL)")
    p_chat.add_argument("--en", action="store_true", help="Сессия на английском (практика)")
    p_chat.set_defaults(func=cmd_chat)

    p_watchlist = sub.add_parser("watchlist", help="Каналы «на заметке» у разведчика")
    p_watchlist.set_defaults(func=cmd_watchlist)

    p_model = sub.add_parser("model", help="Раскладка моделей (FAST/SMART) и расход по дням")
    p_model.set_defaults(func=cmd_model)

    p_radar = sub.add_parser("radar", help="Радар комментариев: темы дня для LinkedIn с моим углом")
    p_radar.set_defaults(func=cmd_radar)

    p_day = sub.add_parser("day", help="Секретарь: план дня (главный результат + задачи)")
    p_day.set_defaults(func=cmd_day)

    p_task = sub.add_parser("task", help='Добавить задачу: brain task "текст"')
    p_task.add_argument("text", help="Текст задачи")
    p_task.set_defaults(func=cmd_task)

    p_tasks = sub.add_parser("tasks", help="Показать задачи и бэклог")
    p_tasks.set_defaults(func=cmd_tasks)

    p_draft = sub.add_parser("draft", help='Черновик письма/документа: brain draft "что нужно"')
    p_draft.add_argument("request", help="Что нужно подготовить")
    p_draft.set_defaults(func=cmd_draft)

    p_sources = sub.add_parser("sources", help="Источники (arXiv/HN/блоги/Reddit): список / add / remove / run")
    p_sources.add_argument("action", nargs="?", choices=["add", "remove", "run"], help="Действие (без него — список)")
    p_sources.add_argument("url", nargs="?", help="RSS-URL (add) или имя/URL (remove)")
    p_sources.add_argument("--name", help="Читаемое имя источника")
    p_sources.set_defaults(func=cmd_sources)

    p_podcast = sub.add_parser("podcast", help="Подкасты: список / add <rss-url> / remove")
    p_podcast.add_argument("action", nargs="?", choices=["add", "remove"], help="Действие (без него — список)")
    p_podcast.add_argument("url", nargs="?", help="RSS-лента подкаста")
    p_podcast.add_argument("--name", help="Читаемое имя подкаста")
    p_podcast.set_defaults(func=cmd_podcast)

    p_youtube = sub.add_parser("youtube", help="YouTube-аккаунт: status / connect [браузер] / off")
    p_youtube.add_argument("action", nargs="?", default="status", choices=["status", "connect", "off"])
    p_youtube.add_argument("browser", nargs="?", choices=["chrome", "safari", "firefox", "brave", "edge"])
    p_youtube.set_defaults(func=cmd_youtube)

    args = parser.parse_args()
    try:
        sys.exit(args.func(args))
    except KeyboardInterrupt:
        print("\nПрервано.")
        sys.exit(130)


if __name__ == "__main__":
    main()
