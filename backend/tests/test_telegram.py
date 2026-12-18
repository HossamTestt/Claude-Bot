"""Telegram bot: access control, commands, alerts. Telegram's API is mocked — no network."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest
import pytest_asyncio

from app.integrations.telegram import TelegramBot, parse_chat_ids
from tests.conftest import GOOD
from tests.test_snipe import risky

OWNER = 111
STRANGER = 999
TOKEN = "123456:SECRET-TOKEN"


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        method = req.url.path.rsplit("/", 1)[1]
        body = json.loads(req.content or b"{}")
        if method == "sendMessage":
            self.sent.append(body)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}})
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "grok_test_bot"}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def texts(self, chat: int) -> list[str]:
        return [m["text"] for m in self.sent if m["chat_id"] == chat]


@pytest_asyncio.fixture
async def tg(supervisor):
    fake = FakeTelegram()
    bot = TelegramBot(TOKEN, {OWNER}, supervisor, transport=httpx.MockTransport(fake.handler))
    supervisor.notifier = bot
    yield bot, fake
    supervisor.notifier = None
    await bot.stop()


def msg(chat: int, text: str) -> dict:
    return {"update_id": 1, "message": {"chat": {"id": chat}, "text": text}}


@pytest.mark.asyncio
async def test_stranger_only_gets_their_chat_id(tg):
    bot, fake = tg
    await bot.handle_update(msg(STRANGER, "/status"))
    [text] = fake.texts(STRANGER)
    assert str(STRANGER) in text and "TELEGRAM_ALLOWED_CHAT_IDS" in text
    assert "$" not in text  # no balance or trading data leaked


@pytest.mark.asyncio
async def test_status_and_menu(tg):
    bot, fake = tg
    await bot.handle_update(msg(OWNER, "/status"))
    m = fake.sent[-1]
    assert "PAPER" in m["text"] and "$10,000.00" in m["text"]
    assert m["reply_markup"]["inline_keyboard"]


@pytest.mark.asyncio
async def test_strategy_and_demo_from_buttons(tg, supervisor):
    bot, fake = tg
    await bot.handle_update({"update_id": 2, "callback_query": {"id": "q", "data": "snipe", "message": {"chat": {"id": OWNER}}}})
    assert supervisor.cfg.strategy.value == "SNIPE"
    await bot.handle_update({"update_id": 3, "callback_query": {"id": "q", "data": "demo_start:300:6", "message": {"chat": {"id": OWNER}}}})
    assert supervisor.demo["phase"] == "RUNNING" and supervisor.demo["starting_balance_usd"] == 300
    await bot.handle_update(msg(OWNER, "/demo"))
    assert "$300.00" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "/demo_start abc"))
    assert "الصيغة" in fake.sent[-1]["text"]


@pytest.mark.asyncio
async def test_stranger_buttons_are_ignored(tg, supervisor):
    bot, fake = tg
    await bot.handle_update({"update_id": 4, "callback_query": {"id": "q", "data": "kill_yes", "message": {"chat": {"id": STRANGER}}}})
    assert not supervisor.svc.risk.halted and fake.texts(STRANGER) == []


@pytest.mark.asyncio
async def test_kill_needs_confirmation(tg, supervisor):
    bot, fake = tg
    await bot.handle_update(msg(OWNER, "/kill"))
    assert not supervisor.svc.risk.halted
    await bot.handle_update({"update_id": 5, "callback_query": {"id": "q", "data": "kill_yes", "message": {"chat": {"id": OWNER}}}})
    assert supervisor.svc.risk.halted
    await bot.handle_update(msg(OWNER, "/resume"))
    assert not supervisor.svc.risk.halted


@pytest.mark.asyncio
async def test_trade_alerts_are_sent(tg, supervisor, market):
    bot, fake = tg
    bot.start()
    await supervisor.svc.config.update_trading({"strategy": "SNIPE"}, "test")
    tok = market.add(risky(GOOD, "RISKY"))
    await supervisor.scan_cycle()
    tok.price *= 1.12
    await supervisor.monitor_cycle()
    for _ in range(50):
        if len(fake.texts(OWNER)) >= 2:
            break
        await asyncio.sleep(0.02)
    alerts = [t for t in fake.texts(OWNER) if "RISKY" in t]
    assert any("شراء" in t and "MOMENTUM" in t for t in alerts)
    assert any("بيع" in t and "هدف الربح" in t for t in alerts)


def test_token_never_leaks_into_errors():
    bot = TelegramBot(TOKEN, {OWNER}, supervisor=None)  # type: ignore[arg-type]
    assert TOKEN not in bot._clean(f"Client error for url https://api.telegram.org/bot{TOKEN}/getUpdates")


def test_parse_chat_ids():
    assert parse_chat_ids("111, -100222;abc,") == {111, -100222}
