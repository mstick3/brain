"""Двусторонний Telegram-бот Brain: проактивный советник с меню, голосом и петлёй предпочтений.

Запуск: brain telegram listen (launchd com.brain.telegram держит процесс живым).
Отвечает ТОЛЬКО владельцу (TELEGRAM_CHAT_ID из .env).

После правок этого файла процесс нужно перезапустить:
launchctl kickstart -k gui/$(id -u)/com.brain.telegram
"""
import datetime as dt
import json
import os
import re
import threading
import urllib.parse
import urllib.request
import uuid

from . import config
from .storage import write_text_atomic
from .telegram import MENU_KEYBOARD, _api, _log, send_message

URL_RE = re.compile(r"https?://\S+")
POLL_TIMEOUT = 50
HISTORY_LIMIT = 8  # последних сообщений диалога для контекста (~4 хода)
PENDING_MAX = 60  # сколько несогласованных реакций (идеи/посты) держим в памяти

_history: list[dict] = []
_questions: list[str] = []
_pending: dict[str, dict] = {}  # short_id -> {"kind": "idea"|"post", "title": ...} — для 👍/👎

MENU_BUTTONS = ("📊 Дайджест", "💡 Идеи", "💬 Спросить", "✍️ Пост", "🌙 Dream", "📋 День")

HELP_TEXT = """Brain-бот. Кнопки внизу — то, чем пользуешься часто:
📊 Дайджест · 💡 Идеи (что построить) · 💬 Спросить · ✍️ Пост · 🌙 Dream · 📋 День (план дня)

Кинь ссылку на YouTube — добавлю в базу и пришлю выжимку.
Пришли голосовое — расшифрую локально и отвечу (текстом и голосом, если включено).
«сделано 2» — закрыть задачу №2 из плана дня.

Редкие команды — текстом:
/tasks — задачи и бэклог
/status — состояние базы, расход API, режим голоса
/lang ru|en — язык ответов
/reflect — выжимка последней рефлексии
/voice — переключить голос ответов (текст / текст+голос)
/menu — показать это меню и вернуть кнопки
/help — эта справка"""

MENU_TEXT = """Меню внизу — часто используемое. Реже нужное — командой:

/status /lang ru|en /reflect /voice /help"""


def _offset_path():
    return config.BRAIN_DIR / ".tg_offset"


def _load_offset() -> int | None:
    try:
        return int(_offset_path().read_text().strip())
    except (OSError, ValueError):
        return None


def _save_offset(offset: int) -> None:
    write_text_atomic(_offset_path(), str(offset))


def _get_updates(offset: int | None) -> list[dict]:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    params = {"timeout": POLL_TIMEOUT}
    if offset is not None:
        params["offset"] = offset
    url = f"https://api.telegram.org/bot{token}/getUpdates?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=POLL_TIMEOUT + 20) as resp:
        data = json.loads(resp.read())
    return data.get("result", []) if data.get("ok") else []


def _reply_to(chat_id, text: str) -> None:
    """Ответ в произвольный чат (для чужаков); владельцу — через send_message."""
    try:
        _api("sendMessage", {"chat_id": chat_id, "text": text})
    except Exception as e:
        _log(f"не смог ответить в чат {chat_id}: {e}")


def _remember_pending(item: dict) -> str:
    short_id = uuid.uuid4().hex[:10]
    _pending[short_id] = item
    if len(_pending) > PENDING_MAX:
        for k in list(_pending)[: len(_pending) - PENDING_MAX]:
            del _pending[k]
    return short_id


def _speak_if_enabled(text: str) -> None:
    """Синтезирует и шлёт голосовую версию ответа, если включён режим text+voice. Best-effort."""
    if config.get_voice_reply_mode() != "voice":
        return
    try:
        from .speech import synthesize_speech
        from .telegram import send_voice

        path = synthesize_speech(text, config.get_output_language())
        if path is None:
            return
        try:
            send_voice(path)
        finally:
            path.unlink(missing_ok=True)
            path.parent.rmdir()
    except Exception as e:
        _log(f"озвучка ответа: {type(e).__name__}: {e}")


def _extract_theses(note_path, limit: int = 3) -> list[str]:
    from .notes import parse_note

    note = parse_note(note_path)
    if not note:
        return []
    m = re.search(r"## Ключевые тезисы\s*(.*?)(?=\n## )", note["body"], re.DOTALL)
    if not m:
        return []
    theses = re.findall(r"^- (.+)$", m.group(1), re.MULTILINE)
    return theses[:limit]


def _do_add(urls: list[str]) -> None:
    """Фоновая обработка ссылок: конвейер brain add + мини-выжимка в ответ."""
    from .fetchers import FetchError
    from .ingest import add_video
    from .notes import parse_note
    from .tasks import read_profile

    profile = read_profile()
    for url in urls:
        try:
            note_path = add_video(url, profile)
            if note_path is None:
                send_message(f"Это видео уже есть в базе: {url}")
                continue
            note = parse_note(note_path)
            title = note["meta"].get("title") if note else note_path.stem
            theses = "\n".join(f"• {t}" for t in _extract_theses(note_path))
            send_message(
                f"✅ Добавлено: **{title}**\n\nГлавные тезисы:\n{theses}\n\n"
                f"Полная заметка в базе: vault/{note_path.name}"
            )
        except FetchError as e:
            send_message(f"⚠️ Не получилось добавить {url}\n{e}")
        except Exception as e:
            _log(f"add {url}: {type(e).__name__}: {e}")
            send_message(f"⚠️ Неожиданная ошибка на {url}: {type(e).__name__}: {e}")


def _do_build_ideas() -> None:
    """💡 Идеи — режим «Создавать»: конкретные предложения через профильный фильтр, с 👍/👎."""
    from .tasks import build_ideas
    from .telegram import send_with_inline

    try:
        result = build_ideas()
    except RuntimeError as e:
        send_message(f"⚠️ Не удалось построить идеи: {e}")
        return
    except Exception as e:
        send_message(f"⚠️ Не удалось построить идеи: {type(e).__name__}: {e}")
        return
    if not result["suggestions"]:
        send_message(
            "Нет свежих материалов за 30 дней, чтобы предложить что построить. "
            "Кинь пару видео или ссылок — и попробуем снова."
        )
        return
    if result.get("foundation_warning"):
        send_message(f"⚠️ {result['foundation_warning']}")
    for s in result["suggestions"]:
        short_id = _remember_pending({"kind": "idea", "title": s["title"]})
        tag = "🔴 must-have" if s["verdict"] == "must-have" else "⚪ nice-to-have"
        text = (
            f"💡 **{s['title']}**\n{tag} · ~{s['effort_days']} дн · усиливает: {s['project']}\n\n"
            f"Что сделать: {s['action']}\n\n"
            f"Откуда: {s['source']}\n"
            f"Почему тебе: {s['why']}"
        )
        buttons = [
            [
                {"text": "👍", "callback_data": f"idea:yes:{short_id}"},
                {"text": "👎", "callback_data": f"idea:no:{short_id}"},
            ]
        ]
        send_with_inline(text, buttons)


def _do_post_new() -> None:
    """✍️ Пост — новый черновик (не путать с правками реплаем на существующий)."""
    from .post import format_draft, generate_post
    from .telegram import send_with_inline

    try:
        draft = generate_post()
    except RuntimeError as e:
        send_message(f"⚠️ Не удалось сгенерировать пост: {e}")
        return
    except Exception as e:
        send_message(f"⚠️ Не удалось сгенерировать пост: {type(e).__name__}: {e}")
        return
    short_id = _remember_pending({"kind": "post", "title": draft["topic"]})
    buttons = [
        [
            {"text": "👍", "callback_data": f"post:yes:{short_id}"},
            {"text": "👎", "callback_data": f"post:no:{short_id}"},
        ]
    ]
    send_with_inline(format_draft(draft), buttons)


def _do_dream() -> None:
    """🌙 Dream по кнопке — тот же код, что и еженедельный launchd-запуск (dream.run_dream)."""
    from .dream import run_dream

    try:
        run_dream()
    except RuntimeError as e:
        send_message(f"⚠️ Не удалось построить сон: {e}")
    except Exception as e:
        send_message(f"⚠️ Не удалось построить сон: {type(e).__name__}: {e}")


def _do_day() -> None:
    """📋 День — план дня от секретаря (тот же код, что утренний авто-план)."""
    from .day import run_day

    try:
        run_day()
    except RuntimeError as e:
        send_message(f"⚠️ Не удалось составить план: {e}")
    except Exception as e:
        send_message(f"⚠️ Не удалось составить план: {type(e).__name__}: {e}")


def _do_task_done(n: int) -> None:
    from .day import close_task, load_tasks

    text = close_task(n)
    if text is None:
        send_message(f"Активной задачи №{n} нет — глянь список: /tasks")
        return
    left = len(load_tasks()["active"])
    send_message(f"✅ Закрыто: {text}\nОсталось активных: {left}")


def _do_radar_comment(n: int) -> None:
    """Реплай на радар «напиши коммент по теме N» → 2 варианта комментария."""
    from .radar import write_comment

    try:
        topic, result = write_comment(n)
    except RuntimeError as e:
        send_message(f"⚠️ Не удалось написать комментарий: {e}")
        return
    except Exception as e:
        send_message(f"⚠️ Не удалось написать комментарий: {type(e).__name__}: {e}")
        return
    if topic is None:
        send_message(f"Темы №{n} в последнем радаре нет — проверь номер.")
        return
    send_message(
        f"💬 Комментарий по теме: {topic['title']}\n\n"
        f"Вариант 1 (прямой, через опыт):\n\n{result['comment_1']}\n\n"
        f"— — —\n\n"
        f"Вариант 2 (вопрос/дополнение):\n\n{result['comment_2']}"
    )


def _do_chat(text: str) -> None:
    from .analyze import call_claude_messages
    from .chat import CHAT_SYSTEM_EN, CHAT_SYSTEM_RU, _context_block
    from .tasks import read_profile

    lang = config.get_output_language()
    system = (CHAT_SYSTEM_EN if lang == "en" else CHAT_SYSTEM_RU) + (
        f"\n\n<профиль>\n{read_profile()}\n</профиль>"
    )
    context = _context_block(text, _questions)
    user_content = f"<фрагменты_базы>\n{context}\n</фрагменты_базы>\n\nСообщение: {text}"
    messages = _history[-HISTORY_LIMIT:] + [{"role": "user", "content": user_content}]
    try:
        answer = call_claude_messages(system, messages, model=config.MODEL_SMART)
    except Exception as e:
        send_message(f"⚠️ Ошибка запроса к Claude: {type(e).__name__}: {e}")
        return
    _history.append({"role": "user", "content": text})
    _history.append({"role": "assistant", "content": answer})
    del _history[:-HISTORY_LIMIT]
    _questions.append(text)
    del _questions[:-4]
    send_message(answer)
    _speak_if_enabled(answer)


def _do_voice(file_id: str) -> None:
    """Голосовое от владельца: скачать → распознать локально (faster-whisper) → обычный пайплайн."""
    from .speech import transcribe_voice
    from .telegram import download_file

    try:
        audio_path = download_file(file_id, suffix=".oga")
    except Exception as e:
        send_message(f"⚠️ Не смог скачать голосовое: {type(e).__name__}: {e}")
        return
    try:
        lang, text = transcribe_voice(audio_path)
    except Exception as e:
        send_message(f"⚠️ Whisper не справился с голосовым: {type(e).__name__}: {e}")
        return
    finally:
        audio_path.unlink(missing_ok=True)
    send_message(f"🎤 Распознал ({lang}): «{text}»")
    _handle_message(text)


def _cmd_digest() -> None:
    digests = sorted(config.DIGEST_DIR.glob("*.md"))
    if not digests:
        send_message("Дайджестов ещё нет.")
        return
    send_message(digests[-1].read_text(encoding="utf-8"))


def _cmd_reflect() -> None:
    from .tasks import _load_state

    lr = _load_state().get("last_reflect")
    if not lr:
        send_message("Рефлексий ещё нет — запусти brain reflect.")
        return
    try:
        md = open(lr["path"], encoding="utf-8").read()
        m = re.search(r"## Практические выводы\s*(.*?)(?=\n## |\Z)", md, re.DOTALL)
        conclusions = m.group(1).strip() if m else ""
    except OSError:
        conclusions = ""
    send_message(
        f"🧠 Рефлексия от {lr['date']}: {lr.get('headline', '')}\n\n"
        f"Практические выводы:\n{conclusions}\n\nПолный файл: {lr['path']}"
    )


def _cmd_status() -> None:
    from .discover import load_watchlist
    from .feeds import load_follows, load_queue
    from .notes import all_notes, is_reflection
    from .tasks import _load_state, adds_today

    from .analyze import day_cost_usd

    notes = all_notes()
    reflections = sum(1 for n in notes if is_reflection(n))
    state = _load_state()
    by_day = state.get("api_usage_by_day", {})
    today = dt.date.today().isoformat()
    usage_today = by_day.get(today)
    cost_line = ""
    if usage_today:
        cost = day_cost_usd(usage_today)
        week_cost = sum(day_cost_usd(r) for r in by_day.values())
        model_lines = ""
        for model, rec in (usage_today.get("models") or {}).items():
            pin, pout = config.MODEL_PRICES.get(model, config.MODEL_PRICES[config.MODEL_FAST])
            mcost = rec["in"] * pin / 1e6 + rec["out"] * pout / 1e6
            short = "Sonnet (FAST)" if model == config.MODEL_FAST else "Fable (SMART)" if model == config.MODEL_SMART else model
            model_lines += f"\n  · {short}: ~${mcost:.2f} ({rec['in']:,} in / {rec['out']:,} out)"
        cost_line = (
            f"\nРасход API сегодня: ~${cost:.2f}{model_lines}"
            f"\nЗа последние {len(by_day)} дн: ~${week_cost:.2f}"
        )
    voice_mode = "текст + голос" if config.get_voice_reply_mode() == "voice" else "только текст"
    send_message(
        f"📊 Состояние Brain:\n"
        f"Заметок в базе: {len(notes) - reflections} (+ {reflections} рефлексий)\n"
        f"В очереди на добавление: {len(load_queue())}\n"
        f"Автодобавлено сегодня: {adds_today()} из {config.MAX_ADDS_PER_DAY}\n"
        f"Подписок: {len(load_follows()['channels'])}; в watchlist: {len(load_watchlist())}\n"
        f"Голос ответов: {voice_mode} (/voice — переключить)"
        + cost_line
    )


def _cmd_lang(arg: str) -> None:
    arg = arg.strip().lower()
    if arg not in config.SUPPORTED_LANGUAGES:
        send_message(f"Текущий язык: {config.get_output_language()}. Использование: /lang ru|en")
        return
    config.set_output_language(arg)
    send_message("Ok, switching to English." if arg == "en" else "Ок, отвечаю по-русски.")


def _cmd_voice(arg: str) -> None:
    arg = arg.strip().lower()
    if arg in ("on", "voice", "текст+голос"):
        config.set_voice_reply_mode("voice")
    elif arg in ("off", "text", "только текст"):
        config.set_voice_reply_mode("text")
    elif arg:
        send_message("Использование: /voice on|off (или без аргумента — переключить).")
        return
    else:
        new_mode = "text" if config.get_voice_reply_mode() == "voice" else "voice"
        config.set_voice_reply_mode(new_mode)
    mode = config.get_voice_reply_mode()
    send_message(
        "🔊 Отвечаю текстом и голосовым сообщением." if mode == "voice" else "🔇 Отвечаю только текстом."
    )


def _cmd_menu() -> None:
    send_message(MENU_TEXT, reply_markup=MENU_KEYBOARD)


def _do_post_edit(edits: str) -> None:
    """Правки к последнему черновику поста (реплай на сообщение с черновиком)."""
    from .post import format_draft, revise_post

    try:
        draft = revise_post(edits)
    except Exception as e:
        send_message(f"⚠️ Не удалось применить правки: {type(e).__name__}: {e}")
        return
    if draft is None:
        send_message("Черновика в памяти нет — сгенерируй новый: ✍️ Пост.")
        return
    send_message(format_draft(draft, revised=True))


def _handle_callback(cq: dict, owner: str) -> None:
    from .telegram import answer_callback_query, clear_inline_keyboard

    cq_id = cq.get("id", "")
    message = cq.get("message") or {}
    chat_id = str((message.get("chat") or {}).get("id", ""))
    message_id = message.get("message_id")
    data = cq.get("data", "")
    if chat_id != owner:
        answer_callback_query(cq_id, "")
        return

    parts = data.split(":", 2)
    if len(parts) != 3:
        answer_callback_query(cq_id, "")
        return
    kind, action, ident = parts
    _log(f"кнопка: {data}")

    if kind in ("idea", "post"):
        from .prefs import record

        item = _pending.pop(ident, None)
        liked = action == "yes"
        title = item["title"] if item else "(неизвестно — бот перезапускался с момента отправки)"
        record(kind, title, liked)
        clear_inline_keyboard(chat_id, message_id)
        answer_callback_query(cq_id, "Учту 👍" if liked else "Понял, реже так 👎")
        return

    if kind == "dream":
        clear_inline_keyboard(chat_id, message_id)
        if action == "apply":
            from .dream import apply_dream

            try:
                backup = apply_dream(date=ident)
                answer_callback_query(cq_id, "Применено ✅")
                send_message(f"✅ Профиль обновлён по сну от {ident}.\nБэкап старой версии: {backup}")
            except SystemExit as e:
                answer_callback_query(cq_id, "Не вышло")
                send_message(f"⚠️ {e}")
            except Exception as e:
                answer_callback_query(cq_id, "Ошибка")
                send_message(f"⚠️ Не удалось применить сон: {type(e).__name__}: {e}")
        else:
            answer_callback_query(cq_id, "Пропущено")
        return

    answer_callback_query(cq_id, "")


def _handle_message(text: str, reply_to_text: str = "") -> None:
    text = text.strip()
    if "Черновик поста" in reply_to_text or "Исправленный черновик" in reply_to_text:
        send_message("Применяю правки к черновику...")
        threading.Thread(target=_do_post_edit, args=(text,), daemon=True).start()
        return
    if "Темы для комментариев" in reply_to_text:
        m = re.search(r"тем[еуы]\s*№?\s*(\d)", text.lower()) or re.search(r"\b(\d)\b", text)
        if m:
            send_message("Пишу варианты комментария...")
            threading.Thread(target=_do_radar_comment, args=(int(m.group(1)),), daemon=True).start()
        else:
            send_message("Не понял номер темы. Напиши, например: «напиши коммент по теме 2».")
        return

    if text == "📊 Дайджест":
        _cmd_digest()
        return
    if text == "💡 Идеи":
        send_message("Строю идеи через твой профильный фильтр, минуту...")
        threading.Thread(target=_do_build_ideas, daemon=True).start()
        return
    if text == "💬 Спросить":
        send_message("Слушаю — какой вопрос? (можно и голосовым)")
        return
    if text == "✍️ Пост":
        send_message("Готовлю черновик поста...")
        threading.Thread(target=_do_post_new, daemon=True).start()
        return
    if text == "🌙 Dream":
        send_message("Анализирую последние материалы для сна, минуту...")
        threading.Thread(target=_do_dream, daemon=True).start()
        return
    if text == "📋 День":
        send_message("Составляю план дня...")
        threading.Thread(target=_do_day, daemon=True).start()
        return

    m = re.match(r"^сделано\s*№?\s*(\d+)\s*$", text.lower())
    if m:
        _do_task_done(int(m.group(1)))
        return

    if text.startswith("/"):
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd == "/digest":
            _cmd_digest()
        elif cmd == "/tasks":
            from .day import format_tasks

            send_message(format_tasks())
        elif cmd == "/day":
            send_message("Составляю план дня...")
            threading.Thread(target=_do_day, daemon=True).start()
        elif cmd == "/ideas":
            send_message("Строю идеи через твой профильный фильтр, минуту...")
            threading.Thread(target=_do_build_ideas, daemon=True).start()
        elif cmd == "/reflect":
            _cmd_reflect()
        elif cmd == "/status":
            _cmd_status()
        elif cmd == "/lang":
            _cmd_lang(arg)
        elif cmd == "/voice":
            _cmd_voice(arg)
        elif cmd == "/menu":
            _cmd_menu()
        elif cmd in ("/start", "/help"):
            send_message(HELP_TEXT, reply_markup=MENU_KEYBOARD)
        else:
            send_message(f"Не знаю команду {cmd}. /help — список команд.")
        return

    urls = [u.rstrip('.,)!?»"') for u in URL_RE.findall(text)]
    if urls:
        plural = "видео" if len(urls) == 1 else f"{len(urls)} видео"
        send_message(f"Принял, обрабатываю {plural}… Это займёт несколько минут, пришлю выжимку.")
        threading.Thread(target=_do_add, args=(urls,), daemon=True).start()
        return

    _do_chat(text)


def run_bot() -> None:
    if not os.environ.get("TELEGRAM_BOT_TOKEN") or not os.environ.get("TELEGRAM_CHAT_ID"):
        raise SystemExit("Нужны TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID в ~/brain/.env")
    owner = str(os.environ["TELEGRAM_CHAT_ID"])
    offset = _load_offset()
    if offset is None:
        # первый запуск: пропускаем накопившийся бэклог, чтобы не отвечать на старые сообщения
        try:
            backlog = _get_updates(None)
            offset = backlog[-1]["update_id"] + 1 if backlog else 0
        except Exception:
            offset = 0
        _save_offset(offset)
    _log(f"бот запущен (offset={offset})")

    import time

    while True:
        try:
            updates = _get_updates(offset)
        except Exception as e:
            _log(f"getUpdates: {type(e).__name__}: {e} — пауза 15 сек")
            time.sleep(15)
            continue
        for upd in updates:
            offset = upd["update_id"] + 1
            _save_offset(offset)

            if "callback_query" in upd:
                try:
                    _handle_callback(upd["callback_query"], owner)
                except Exception as e:
                    _log(f"обработка кнопки: {type(e).__name__}: {e}")
                continue

            msg = upd.get("message") or upd.get("edited_message") or {}
            chat_id = str((msg.get("chat") or {}).get("id", ""))
            if not chat_id:
                continue
            if chat_id != owner:
                _log(f"чужой чат {chat_id}: игнорирую")
                _reply_to(chat_id, "Это личный бот, извини.")
                continue

            voice = msg.get("voice")
            if voice:
                _log("входящее: голосовое сообщение")
                threading.Thread(target=_do_voice, args=(voice["file_id"],), daemon=True).start()
                continue

            text = msg.get("text") or ""
            if not text:
                continue
            reply_to_text = (msg.get("reply_to_message") or {}).get("text", "")
            _log(f"входящее: {text[:120]}" + (" (реплай)" if reply_to_text else ""))
            try:
                _handle_message(text, reply_to_text)
            except Exception as e:
                _log(f"обработка «{text[:60]}»: {type(e).__name__}: {e}")
                send_message(f"⚠️ Что-то пошло не так: {type(e).__name__}: {e}")
