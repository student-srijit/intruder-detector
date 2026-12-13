"""Alerts via Telegram bot (free). Falls back to console if no token is configured.

Setup: talk to @BotFather -> /newbot -> copy token.  Send any message to your bot, then open
https://api.telegram.org/bot<TOKEN>/getUpdates  and copy  message.chat.id.
Set env vars TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.
"""
from __future__ import annotations

import os
import threading
import time

import requests

ICON = {"high": "🚨", "medium": "⚠️", "low": "ℹ️"}



def _say(line: str):
    """Console print that never raises (a cp1252 Windows console cannot show emoji; that must not drop the alert)."""
    try:
        print(line)
    except UnicodeEncodeError:
        print(line.encode("ascii", "replace").decode())

class Alerter:
    def __init__(self, min_interval: float = 1.2):
        self.token = os.environ.get("TELEGRAM_BOT_TOKEN")
        self.chat = os.environ.get("TELEGRAM_CHAT_ID")
        self.telegram = bool(self.token and self.chat)
        self.min_interval = min_interval     # Telegram throttles a chat to ~1 msg/s; a burst would get dropped
        self._last_send = 0.0
        self._lock = threading.Lock()        # worker thread (alerts) + monitor thread (camera notices) both send
        print(f"[alerts] telegram {'ON' if self.telegram else 'OFF (console only)'}")

    def _throttle(self):
        wait = self.min_interval - (time.time() - self._last_send)
        if wait > 0:
            time.sleep(wait)
        self._last_send = time.time()

    def send(self, ev, snapshot_path: str | None):
        level = ev.ai_threat or ev.severity
        cam = getattr(ev, "camera", "")
        text = (f"{ICON.get(level, '⚠️')} {ev.type.replace('_', ' ').upper()}  [{level}]\n"
                f"{ev.details}\n"
                f"Time: {ev.ts:%Y-%m-%d %H:%M:%S}" + (f"\nCamera: {cam}" if cam else "")
                + (f"\nZone: {ev.zone}" if ev.zone else ""))
        if ev.ai_description:
            text += f"\nAI: {ev.ai_description}"
        _say(f"[ALERT] {text.replace(chr(10), ' | ')}")
        self._post(text, snapshot_path)

    def notify(self, text: str):
        """Plain system message (camera offline / back online, startup, shutdown)."""
        _say(f"[NOTICE] {text}")
        self._post(text, None)

    def send_file(self, path: str, caption: str, kind: str = "document"):
        """Telegram document (PDF report) or video (evidence clip). Bots may upload up to 50 MB."""
        _say(f"[FILE] {caption}")
        if not self.telegram or not path or not os.path.isfile(path) or os.path.getsize(path) > 49_000_000:
            return
        with self._lock:
            self._throttle()
        method, field = ("sendVideo", "video") if kind == "video" else ("sendDocument", "document")
        try:
            with open(path, "rb") as f:
                requests.post(f"https://api.telegram.org/bot{self.token}/{method}", timeout=120,
                              data={"chat_id": self.chat, "caption": caption[:1000]}, files={field: f})
        except Exception as e:  # noqa: BLE001
            print(f"[alerts] telegram file failed: {e.__class__.__name__}")

    def _post(self, text: str, snapshot_path: str | None):
        if not self.telegram:
            return
        with self._lock:
            self._throttle()
        base = f"https://api.telegram.org/bot{self.token}"
        try:
            if snapshot_path and os.path.exists(snapshot_path):
                with open(snapshot_path, "rb") as f:
                    requests.post(f"{base}/sendPhoto", timeout=20,
                                  data={"chat_id": self.chat, "caption": text[:1000]},
                                  files={"photo": f})
            else:
                requests.post(f"{base}/sendMessage", timeout=20,
                              data={"chat_id": self.chat, "text": text})
        except Exception as e:  # noqa: BLE001
            print(f"[alerts] telegram failed: {e.__class__.__name__}")
