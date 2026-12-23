"""Telegram launcher: who may start the bot, and when. Telegram's API is mocked; nothing is started."""
from __future__ import annotations

import json
import time

import httpx
import pytest

from app.launcher import Launcher

OWNER, STRANGER, GROUP = 111, 999, -500


class Fake:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.updates: list[dict] = []
        self.old_button = False

    def handler(self, req: httpx.Request) -> httpx.Response:
        method = req.url.path.rsplit("/", 1)[1]
        body = json.loads(req.content or b"{}")
        self.calls.append((method, body))
        if method == "getUpdates":
            return httpx.Response(200, json={"ok": True, "result": [u for u in self.updates if u["update_id"] >= body["offset"]]})
        if method == "answerCallbackQuery" and self.old_button:
            return httpx.Response(400, json={"ok": False, "description": "query is too old"})
        return httpx.Response(200, json={"ok": True, "result": True})

    def sent(self) -> list[dict]:
        return [b for m, b in self.calls if m == "sendMessage"]


@pytest.fixture
def rig():
    fake, starts = Fake(), []

    def start():
        starts.append(list(fake.calls))
        return None

    return Launcher("1:SECRET", {OWNER, GROUP}, set(), httpx.MockTransport(fake.handler), start), fake, starts


def msg(text: str, chat: int = OWNER, user: int = OWNER, age: int = 0, uid: int = 7) -> dict:
    return {"update_id": uid, "message": {"chat": {"id": chat}, "from": {"id": user}, "text": text, "date": int(time.time()) - age}}


def press(data: str = "startbot", user: int = OWNER) -> dict:
    return {"update_id": 7, "callback_query": {"id": "q", "data": data, "from": {"id": user}, "message": {"chat": {"id": OWNER}, "date": 0}}}


@pytest.mark.parametrize("update", [msg("/startbot"), msg("Start  bot"), msg("شغل البوت"), press()])
def test_owner_starts_it_once_and_the_update_is_confirmed_first(rig, update):
    bot, fake, starts = rig
    fake.updates = [update, msg("/startbot", uid=8)]
    bot.poll()
    assert len(starts) == 1
    assert starts[0][-1][0] == "getUpdates" and starts[0][-1][1]["offset"] == 8


@pytest.mark.parametrize("update", [msg("/startbot", STRANGER, STRANGER), msg("/startbot", GROUP, STRANGER), press(user=STRANGER)])
def test_others_get_nothing(rig, update):
    bot, fake, starts = rig
    assert bot.handle(update) is False
    assert not starts and not fake.calls


@pytest.mark.parametrize("text", ["/start", "/buy abc 20", "hello"])
def test_other_messages_only_show_the_button(rig, text):
    bot, fake, starts = rig
    bot.handle(msg(text))
    assert not starts and "reply_markup" in fake.sent()[0]


def test_old_requests_do_not_start_it(rig):
    bot, fake, starts = rig
    bot.handle(msg("/startbot", age=3600))
    fake.old_button = True
    bot.handle(press())
    assert not starts and len(fake.sent()) == 2


def test_failure_is_reported_without_the_token(rig):
    bot, fake, _ = rig
    bot.start = lambda: "build failed 1:SECRET"
    assert bot.handle(msg("/startbot")) is False
    assert "build failed <token>" in fake.sent()[-1]["text"]
