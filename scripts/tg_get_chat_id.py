"""Ждёт нажатия Start в боте и сохраняет TELEGRAM_CHAT_ID в ~/brain/.env."""
import json
import os
import sys
import time
import urllib.request

from brain import config  # noqa: F401 — загружает .env

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ATTEMPTS = 20  # раз в 30 секунд, до 10 минут


def get_updates() -> list:
    url = f"https://api.telegram.org/bot{TOKEN}/getUpdates"
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read()).get("result", [])


for attempt in range(1, ATTEMPTS + 1):
    try:
        updates = get_updates()
    except Exception as e:
        print(f"попытка {attempt}: ошибка запроса {e}", flush=True)
        updates = []
    for upd in reversed(updates):
        msg = upd.get("message") or {}
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id:
            env_path = config.ENV_PATH
            content = env_path.read_text()
            if "TELEGRAM_CHAT_ID" not in content:
                with env_path.open("a") as f:
                    f.write(f"TELEGRAM_CHAT_ID={chat_id}\n")
            print(f"CHAT_ID_FOUND: {chat_id} (пользователь: {chat.get('first_name', '?')} @{chat.get('username', '?')})")
            sys.exit(0)
    print(f"попытка {attempt}/{ATTEMPTS}: Start ещё не нажат, жду 30 сек...", flush=True)
    time.sleep(30)

print("CHAT_ID_NOT_FOUND: Start так и не нажат за 10 минут.")
sys.exit(1)
