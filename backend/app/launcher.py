"""Starts the bot from Telegram while it is off.

Runs in the background from Windows login (install-launcher.ps1). While the backend is down it listens on the same
Telegram bot and offers a start button, which runs start-bot.ps1 with the current settings. While the backend is up it
does nothing: Telegram allows one listener per bot, and the backend is that listener.
It can only start the bot. It never changes settings, so it cannot enable LIVE trading.

Run:  .venv\\Scripts\\pythonw.exe -m app.launcher   (from the backend folder; log in launcher.log)
"""
from __future__ import annotations

import logging
import socket
import subprocess
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings
from app.integrations.telegram import API, parse_chat_ids

log = logging.getLogger("launcher")

BACKEND = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND.parent / "start-bot.ps1"
START_LOG = BACKEND / "launcher-start.log"
LOCK_PORT = 47821  # held while running, so a second launcher exits
POLL_SECONDS = 10
MAX_AGE_SECONDS = 300  # a start request sent while the computer was off must not start the bot hours later
START_WORDS = {"/startbot", "startbot", "start bot", "شغل البوت", "شغّل البوت"}
KEYBOARD = {"inline_keyboard": [[{"text": "▶️ شغّل البوت · Start bot", "callback_data": "startbot"}]]}


def backend_up() -> bool:
    with socket.socket() as s:
        s.settimeout(2)
        return s.connect_ex(("127.0.0.1", 8000)) == 0


def run_start_script() -> str | None:
    """Run start-bot.ps1 and wait until the backend answers. Returns None, or why it failed."""
    # Output goes to a file, not a pipe: the bot's own windows outlive the script. No stdin = keep the current preset.
    with START_LOG.open("wb") as out:
        try:
            code = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT)],
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, timeout=900,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
        except subprocess.TimeoutExpired:
            return "start-bot.ps1 did not finish in 15 minutes"
    if code != 0:
        return START_LOG.read_text("utf-8", errors="replace").strip()[-1200:] or f"start-bot.ps1 exit code {code}"
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if backend_up():
            return None
        time.sleep(2)
    return "The backend did not answer within 2 minutes. Look at the 'GROK BOT backend' window."


class Launcher:
    def __init__(self, token: str, chats: set[int], users: set[int], transport: httpx.BaseTransport | None = None,
                 start: Any = run_start_script) -> None:
        self.token, self.chats, self.users, self.start = token, chats, users, start
        self.client = httpx.Client(base_url=f"{API}/bot{token}/", timeout=POLL_SECONDS + 15, transport=transport)
        self.offset = 0

    def clean(self, text: Any) -> str:
        return str(text).replace(self.token, "<token>")

    def call(self, method: str, **payload: Any) -> Any:
        body = self.client.post(method, json=payload).json()
        if not body.get("ok"):
            raise RuntimeError(f"telegram {method} failed: {body.get('description')}")
        return body.get("result")

    def send(self, chat_id: int, text: str, button: bool = True) -> None:
        self.call("sendMessage", chat_id=chat_id, text=text[:4000], **({"reply_markup": KEYBOARD} if button else {}))

    def announce(self) -> None:
        self.call("setMyCommands", commands=[{"command": "startbot", "description": "شغّل البوت · Start the bot"}])
        for chat_id in self.chats:
            try:
                self.send(chat_id, "⚪️ الجهاز شغال والبوت مقفول.\nThe computer is on and the bot is off.")
            except RuntimeError as e:  # one unreachable chat must not hide the button from the others
                log.warning("announce: %s", self.clean(e))

    def authorized(self, chat_id: int, user_id: int) -> bool:
        """Same rule as TelegramBot.authorized."""
        return chat_id in self.chats and bool(user_id) and (user_id == chat_id or user_id in self.users)

    def poll(self) -> None:
        for u in self.call("getUpdates", offset=self.offset, timeout=POLL_SECONDS, allowed_updates=["message", "callback_query"]):
            self.offset = int(u["update_id"]) + 1
            if self.handle(u):
                return  # the backend is the listener now; it reads the rest

    def handle(self, u: dict[str, Any]) -> bool:
        """Returns True when the bot was started."""
        cq = u.get("callback_query")
        msg = (cq.get("message") if cq else u.get("message")) or {}
        chat_id = int((msg.get("chat") or {}).get("id", 0))
        user_id = int(((cq or msg).get("from") or {}).get("id", 0))
        if not self.authorized(chat_id, user_id):
            return False
        if cq:
            wanted = cq.get("data") == "startbot"
            try:
                self.call("answerCallbackQuery", callback_query_id=cq["id"])
                fresh = True
            except RuntimeError:  # Telegram refuses to answer an old button press
                fresh = False
        else:
            wanted = " ".join((msg.get("text") or "").lower().split()) in START_WORDS
            fresh = time.time() - int(msg.get("date", 0)) <= MAX_AGE_SECONDS
        if not wanted:
            self.send(chat_id, "⚪️ البوت مقفول، الأمر ده ماتنفذش. شغّله الأول:\nThe bot is off, so nothing was done. Start it first:")
            return False
        if not fresh:
            self.send(chat_id, "الطلب ده قديم (الجهاز كان مقفول). لو لسه عايز تشغّل البوت دوس تاني:\nThat request is old. Tap again if you still want to start the bot:")
            return False
        self.send(chat_id, "⏳ بشغّل البوت بنفس الإعدادات الحالية… دقيقة أو اتنين.\nStarting the bot with the current settings, a minute or two.", button=False)
        # Confirm this update first, or the backend would receive it again.
        self.call("getUpdates", offset=self.offset, timeout=0, limit=1)
        log.info("start requested")
        error = self.start()
        if error is None:
            log.info("bot started")
            return True  # the backend sends its own "running" message with the menu
        log.error("start failed: %s", self.clean(error))
        self.send(chat_id, f"❌ البوت ماشتغلش · The bot did not start:\n{self.clean(error)}")
        return False

    def run(self) -> None:
        announced = False
        while True:
            try:
                if backend_up():
                    announced = False
                    time.sleep(5)
                    continue
                if not announced:
                    self.announce()
                    announced = True
                self.poll()
            except Exception as e:  # no network yet, Telegram down, or the backend's listener is still closing
                log.warning("%s: %s", type(e).__name__, self.clean(e))
                time.sleep(10)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[
        RotatingFileHandler(BACKEND / "launcher.log", maxBytes=500_000, backupCount=1, encoding="utf-8")])
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines contain the token
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        log.info("another launcher is already running")
        return
    st = get_settings()
    token, chats = st.telegram_bot_token.get_secret_value(), parse_chat_ids(st.telegram_allowed_chat_ids)
    if not token or not chats:
        log.error("TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_CHAT_IDS must be set in backend/.env")
        return
    log.info("launcher ready")
    Launcher(token, chats, parse_chat_ids(st.telegram_allowed_user_ids)).run()


if __name__ == "__main__":
    main()
