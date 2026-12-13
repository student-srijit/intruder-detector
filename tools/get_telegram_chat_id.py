"""Find your Telegram chat id and save it into .env.

1. Open your bot in Telegram and send it any message (e.g. /start).
2. python tools/get_telegram_chat_id.py          # reads TELEGRAM_BOT_TOKEN from .env, writes TELEGRAM_CHAT_ID
3. python tools/get_telegram_chat_id.py --test   # also sends a test message to confirm alerts reach you
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import requests  # noqa: E402

from intruder.config import load_dotenv  # noqa: E402

ENV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".env")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true", help="send a test message after saving")
    a = ap.parse_args()
    load_dotenv()
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set (put it in .env)")
    r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20).json()
    if not r.get("ok"):
        raise SystemExit(f"Telegram rejected the token: {r}")
    chats = {}
    for u in r.get("result", []):
        m = u.get("message") or u.get("channel_post") or {}
        c = m.get("chat")
        if c:
            chats[c["id"]] = c.get("title") or c.get("first_name") or c.get("username") or str(c["id"])
    if not chats:
        raise SystemExit("No messages found. Open your bot in Telegram, send it /start, then run this again.")
    chat_id, name = list(chats.items())[-1]
    if len(chats) > 1:
        print("several chats found:", chats, "-> using the most recent")
    text = open(ENV, encoding="utf-8").read() if os.path.exists(ENV) else ""
    if re.search(r"^TELEGRAM_CHAT_ID=.*$", text, re.M):
        text = re.sub(r"^TELEGRAM_CHAT_ID=.*$", f"TELEGRAM_CHAT_ID={chat_id}", text, flags=re.M)
    else:
        text += f"\nTELEGRAM_CHAT_ID={chat_id}\n"
    with open(ENV, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"saved TELEGRAM_CHAT_ID={chat_id} ({name}) to .env")
    if a.test:
        ok = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=20,
                           data={"chat_id": chat_id, "text": "✅ Intruder detector can reach you here."}).json()
        print("test message:", "sent" if ok.get("ok") else ok)


if __name__ == "__main__":
    main()
