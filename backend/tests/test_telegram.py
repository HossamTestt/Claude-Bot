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
    return {"update_id": 1, "message": {"chat": {"id": chat}, "from": {"id": chat}, "text": text}}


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
    await bot.handle_update({"update_id": 2, "callback_query": {"id": "q", "data": "snipe", "from": {"id": OWNER}, "message": {"chat": {"id": OWNER}}}})
    assert supervisor.cfg.strategy.value == "SNIPE"
    await bot.handle_update({"update_id": 3, "callback_query": {"id": "q", "data": "demo_start:300:6", "from": {"id": OWNER}, "message": {"chat": {"id": OWNER}}}})
    assert supervisor.demo["phase"] == "RUNNING" and supervisor.demo["starting_balance_usd"] == 300
    await bot.handle_update(msg(OWNER, "/demo"))
    assert "$300.00" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "/demo_start abc"))
    assert "الصيغة" in fake.sent[-1]["text"]


@pytest.mark.asyncio
async def test_stranger_buttons_are_ignored(tg, supervisor):
    bot, fake = tg
    await bot.handle_update({"update_id": 4, "callback_query": {"id": "q", "data": "kill_yes", "from": {"id": STRANGER}, "message": {"chat": {"id": STRANGER}}}})
    assert not supervisor.svc.risk.halted and fake.texts(STRANGER) == []


@pytest.mark.asyncio
async def test_kill_needs_confirmation(tg, supervisor):
    bot, fake = tg
    await bot.handle_update(msg(OWNER, "/kill"))
    assert not supervisor.svc.risk.halted
    await bot.handle_update({"update_id": 5, "callback_query": {"id": "q", "data": "kill_yes", "from": {"id": OWNER}, "message": {"chat": {"id": OWNER}}}})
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
    tok.price *= 1.2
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


def cb(data: str, chat: int = OWNER, message_id: int = 7) -> dict:
    return {"update_id": 9, "callback_query": {"id": "q", "data": data, "from": {"id": chat}, "message": {"chat": {"id": chat}, "message_id": message_id}}}


@pytest.mark.asyncio
async def test_set_and_buttons_change_trading_settings_within_limits(tg, supervisor):
    bot, fake = tg
    await bot.handle_update(msg(OWNER, "/set amount 20"))
    assert supervisor.cfg.snipe_max_position_usd == 20
    await bot.handle_update(cb("adj:amount:+"))
    assert supervisor.cfg.snipe_max_position_usd == 25
    await bot.handle_update(msg(OWNER, "/set top10 30"))
    assert supervisor.cfg.early_max_top10_pct == 30 and supervisor.cfg.snipe_max_top10_holder_pct == 30
    await bot.handle_update(msg(OWNER, "/set holders 150"))
    assert supervisor.cfg.snipe_min_holders == 150 and isinstance(supervisor.cfg.snipe_min_holders, int)
    await bot.handle_update(msg(OWNER, "/set pct 80"))  # one coin must not be able to take 80% of the account
    assert supervisor.cfg.snipe_position_pct != 80 and "بين" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "/set nonsense 1"))
    assert "إعداد مش معروف" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "/settings"))
    assert "amount" in fake.sent[-1]["text"] and fake.sent[-1]["reply_markup"]["inline_keyboard"]
    assert supervisor.cfg.mode.value == "PAPER"  # settings can never switch LIVE on


@pytest.mark.asyncio
async def test_stranger_cannot_change_settings(tg, supervisor):
    bot, _ = tg
    before = supervisor.cfg.snipe_max_position_usd
    await bot.handle_update(cb("adj:amount:+", chat=STRANGER))
    await bot.handle_update(msg(STRANGER, "/set amount 400"))
    assert supervisor.cfg.snipe_max_position_usd == before


def test_find_mint_in_plain_text_and_links():
    assert TelegramBot.find_mint(f"https://pump.fun/coin/{GOOD}?x=1") == GOOD
    assert TelegramBot.find_mint("hello world, no address here") is None


@pytest.mark.asyncio
async def test_sending_an_address_analyses_it_and_a_tap_buys_it(tg, supervisor, market):
    bot, fake = tg
    market.add(risky(GOOD, "RISKY"))
    await bot.handle_update(msg(OWNER, GOOD))
    last = fake.sent[-1]
    assert "RISKY" in last["text"] and "الوضع" in last["text"]
    buttons = [b["callback_data"] for row in last["reply_markup"]["inline_keyboard"] for b in row]
    buy = next(b for b in buttons if b.startswith("mb:") and not b.endswith("watch"))
    await bot.handle_update(cb(buy))
    assert any("اتفتحت صفقة" in t for t in fake.texts(OWNER))
    async with supervisor.svc.db.session() as s:
        from sqlalchemy import select

        from app.db.models import Position

        [pos] = list((await s.execute(select(Position))).scalars())
    assert pos.mode == "PAPER" and pos.status == "OPEN" and pos.strategy == "SNIPE" and pos.cost_usd > 0


@pytest.mark.asyncio
async def test_manual_buy_refuses_when_halted_or_amount_too_big_or_unknown_coin(tg, supervisor, market):
    bot, fake = tg
    market.add(risky(GOOD, "RISKY"))
    await bot.handle_update(msg(OWNER, f"/buy {GOOD} 99999"))
    assert "الكاش المتاح" in fake.sent[-1]["text"]
    await supervisor.kill_switch("test", actor="test", emergency=False)
    await bot.handle_update(msg(OWNER, f"/buy {GOOD} 10"))
    assert "التداول متوقف" in fake.sent[-1]["text"]
    await supervisor.resume(actor="test")
    await bot.handle_update(msg(OWNER, "/check 11111111111111111111111111111111"))
    assert "مش لاقي العملة" in fake.sent[-1]["text"]


@pytest.mark.asyncio
async def test_new_pool_toggle_and_its_settings(tg, supervisor):
    bot, fake = tg
    await bot.handle_update(msg(OWNER, "/newpool on"))
    assert "NEW_POOL" in [str(p) for p in supervisor.cfg.snipe_profiles] and str(supervisor.cfg.strategy) == "SNIPE"
    assert "+25%" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "/set pool_tp 30"))
    assert supervisor.cfg.new_pool_take_profit_pct == 30
    await bot.handle_update(cb("newpool:toggle"))
    assert "NEW_POOL" not in [str(p) for p in supervisor.cfg.snipe_profiles]
    assert supervisor.cfg.mode.value == "PAPER"


@pytest.mark.asyncio
async def test_in_an_allowed_group_only_listed_members_can_act(supervisor):
    group, member, boss = -100123, 555, 777
    sent: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        import json as _j

        sent.append({"path": req.url.path, **_j.loads(req.content or b"{}")})
        return httpx.Response(200, json={"ok": True, "result": True})

    bot = TelegramBot("T", {group}, supervisor, transport=httpx.MockTransport(handler), allowed_user_ids={boss})
    assert not bot.authorized(group, member) and bot.authorized(group, boss) and not bot.authorized(group, 0)
    await bot.handle_update({"update_id": 1, "callback_query": {"id": "q", "data": "kill_yes", "from": {"id": member},
                                                                "message": {"chat": {"id": group}}}})
    assert not supervisor.svc.risk.halted  # a group member who is not allowed cannot press the emergency stop
    await bot.handle_update({"update_id": 2, "message": {"chat": {"id": group}, "from": {"id": member}, "text": "/status"}})
    assert not any(x.get("chat_id") == group for x in sent if x["path"].endswith("/sendMessage"))
    solo = TelegramBot("T", {group}, supervisor, transport=httpx.MockTransport(handler))
    assert not solo.authorized(group, boss)  # groups need TELEGRAM_ALLOWED_USER_IDS
    await bot.aclose() if hasattr(bot, "aclose") else None
