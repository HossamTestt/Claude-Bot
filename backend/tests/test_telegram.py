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
        if method in ("sendMessage", "editMessageText"):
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


def buttons(m: dict) -> dict[str, str]:
    return {b["callback_data"]: b["text"] for row in m["reply_markup"]["inline_keyboard"] for b in row}


@pytest.mark.asyncio
async def test_set_shortcuts_respect_limits_and_confirm_risky_changes(tg, supervisor):
    bot, fake = tg
    before = supervisor.cfg.snipe_max_position_usd
    await bot.handle_update(msg(OWNER, "/set amount 20"))  # bigger trades: needs a tap
    assert supervisor.cfg.snipe_max_position_usd == before and "sv:snipe_max_position_usd:20" in buttons(fake.sent[-1])
    await bot.handle_update(cb("sv:snipe_max_position_usd:20"))
    assert supervisor.cfg.snipe_max_position_usd == 20
    await bot.handle_update(msg(OWNER, "/set amount 12"))  # smaller trades: applied at once
    assert supervisor.cfg.snipe_max_position_usd == 12
    await bot.handle_update(msg(OWNER, "/set top10 30"))
    assert supervisor.cfg.early_max_top10_pct == 30 and supervisor.cfg.snipe_max_top10_holder_pct == 30
    await bot.handle_update(msg(OWNER, "/set top10 45"))
    assert supervisor.cfg.snipe_max_top10_holder_pct == 30
    await bot.handle_update(msg(OWNER, "/set top10 45 yes"))
    assert supervisor.cfg.snipe_max_top10_holder_pct == 45
    await bot.handle_update(msg(OWNER, "/set holders 150"))
    assert supervisor.cfg.snipe_min_holders == 150 and isinstance(supervisor.cfg.snipe_min_holders, int)
    await bot.handle_update(msg(OWNER, "/set pct 80"))  # one coin must not be able to take 80% of the account
    assert supervisor.cfg.snipe_position_pct != 80 and "بين" in fake.sent[-1]["text"]
    await bot.handle_update(cb("sv:snipe_position_pct:80"))  # a forged confirmation is limited too
    assert supervisor.cfg.snipe_position_pct != 80
    await bot.handle_update(msg(OWNER, "/set nonsense 1"))
    assert "إعداد مش معروف" in fake.sent[-1]["text"]
    for attempt in (msg(OWNER, "/set mode live"), cb("sp:mode:LIVE"), cb("sv:mode:LIVE")):
        await bot.handle_update(attempt)
    assert supervisor.cfg.mode.value == "PAPER"  # settings can never switch LIVE on


@pytest.mark.asyncio
async def test_every_dashboard_setting_is_reachable_by_tapping(tg):
    from app.schemas import settings_catalog as cat

    bot, fake = tg
    await bot.handle_update(msg(OWNER, "/settings"))
    todo, seen, keys = [d for d in buttons(fake.sent[-1]) if d.startswith("sc:")], set(), set()
    while todo:
        d = todo.pop()
        if d in seen:
            continue
        seen.add(d)
        await bot.handle_update(cb(d))
        m = fake.sent[-1]
        assert m["message_id"] == 7  # edited in place, no new message
        for b in buttons(m):
            assert len(b.encode()) <= 64
            if b.startswith("sc:"):
                todo.append(b)
            elif b.startswith(("ss:", "sp:")):
                keys.add(b.split(":")[1])
    assert keys == set(cat.BY_KEY)
    for k in keys:
        _text, kb = bot.setting_screen(k)
        assert all(len(data.encode()) <= 64 for row in kb for _, data in row)


@pytest.mark.asyncio
async def test_buttons_steps_switches_choices_and_typed_values(tg, supervisor):
    bot, fake = tg
    c = lambda: supervisor.cfg  # noqa: E731
    await bot.handle_update(cb("ss:snipe_take_profit_pct"))
    up = next(d for d, t in buttons(fake.sent[-1]).items() if t.startswith("➕ "))
    tp = c().snipe_take_profit_pct
    await bot.handle_update(cb(up))
    assert c().snipe_take_profit_pct == tp + 5
    # risky switch: asks first
    await bot.handle_update(cb("sp:mood_gate_enabled:off"))
    assert c().mood_gate_enabled and "sv:mood_gate_enabled:off" in buttons(fake.sent[-1])
    await bot.handle_update(cb("sv:mood_gate_enabled:off"))
    assert not c().mood_gate_enabled
    # profiles and mode
    had = "DEX_SCALPING" in [str(p) for p in c().snipe_profiles]
    await bot.handle_update(cb("sm:snipe_profiles:DEX_SCALPING"))
    assert ("DEX_SCALPING" in [str(p) for p in c().snipe_profiles]) != had
    await bot.handle_update(cb("sp:mode:APPROVAL"))
    assert c().mode.value == "APPROVAL"
    # typed value: a bad one is refused and the bot keeps waiting, then nested settings work
    await bot.handle_update(cb("si:filters.max_token_age_hours"))
    await bot.handle_update(msg(OWNER, "abc"))
    assert "رقم" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "48"))
    assert c().filters.max_token_age_hours == 48 and c().filters.min_liquidity_usd > 0
    # a cross-field rule of the config is reported, not crashed on
    await bot.handle_update(msg(OWNER, "/set snipe_min_m5_change_pct 400"))
    assert "اترفضت" in fake.sent[-1]["text"]


@pytest.mark.asyncio
async def test_preset_needs_a_preview_and_returns_to_paper(tg, supervisor):
    bot, fake = tg
    await bot.handle_update(cb("sp:mode:APPROVAL"))
    await bot.handle_update(cb("sr:1"))
    assert supervisor.cfg.mode.value == "APPROVAL" and "sr:1:y" in buttons(fake.sent[-1])
    await bot.handle_update(cb("sr:1:y"))
    assert supervisor.cfg.mode.value == "PAPER" and supervisor.cfg.snipe_min_holders == 100


@pytest.mark.asyncio
async def test_approve_a_trade_from_telegram(tg, supervisor, market):
    bot, fake = tg
    await supervisor.svc.config.update_trading({"strategy": "SNIPE", "mode": "APPROVAL"}, "test")
    market.add(risky(GOOD, "RISKY"))
    await supervisor.scan_cycle()
    _text, kb = next(x for x in iter(bot.queue.get_nowait, None) if x[1])
    yes = kb[0][0][1]
    await bot.handle_update(cb(yes, chat=STRANGER))
    await bot.handle_update(msg(OWNER, "/proposals"))
    assert yes in buttons(fake.sent[-1])
    await bot.handle_update(cb(yes))
    assert "اتنفذت" in fake.sent[-1]["text"]
    await bot.handle_update(cb(yes))  # a second tap cannot buy twice
    assert "EXECUTED" in fake.sent[-1]["text"]


@pytest.mark.asyncio
async def test_stranger_cannot_change_settings(tg, supervisor):
    bot, _ = tg
    before = supervisor.cfg.snipe_max_position_usd
    await bot.handle_update(cb("sv:snipe_max_position_usd:400", chat=STRANGER))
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


@pytest.mark.asyncio
async def test_stopbuy_and_blacklist_commands(tg):
    bot, fake = tg
    await bot.handle_update(msg(OWNER, "/stopbuy"))
    assert bot.sup.svc.risk.halted and "/resume" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "/resume"))
    assert not bot.sup.svc.risk.halted
    await bot.handle_update(msg(OWNER, f"/block dev {GOOD} rugger"))
    assert bot.sup.svc.config.blacklist["devs"] == {GOOD: "rugger"}
    await bot.handle_update(msg(OWNER, "/blocked"))
    assert GOOD in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, f"/unblock {GOOD}"))
    assert bot.sup.svc.config.blacklist["devs"] == {}
    await bot.handle_update(msg(STRANGER, "/stopbuy"))
    assert not bot.sup.svc.risk.halted


@pytest.mark.asyncio
async def test_basic_mode_screens_and_commands(tg):
    bot, fake = tg
    cfg = bot.sup.svc.config
    await cfg.update_trading({"settings_mode": "BASIC"}, "test")
    await bot.handle_update(msg(OWNER, "/settings"))
    buttons = [b["callback_data"] for row in fake.sent[-1]["reply_markup"]["inline_keyboard"] for b in row]
    assert "ss:basic_buy_sol" in buttons and "ss:settings_mode" in buttons and "sc:safety" not in buttons
    await bot.handle_update(msg(OWNER, "/set basic_take_profit_pct 40"))
    assert bot.sup.cfg.snipe_take_profit_pct == 40
    await bot.handle_update(msg(OWNER, "/set tp 60"))  # an Advanced setting would silently do nothing
    assert "المتقدم" in fake.sent[-1]["text"] and cfg.trading.snipe_take_profit_pct != 60
    await bot.handle_update(msg(OWNER, "/standard"))
    assert cfg.trading.basic_mode == "TRADE" and bot.sup.cfg.strategy == "STANDARD"


@pytest.mark.asyncio
async def test_take_profit_levels_from_telegram(tg):
    bot, fake = tg
    await bot.handle_update(msg(OWNER, "/set tp_levels 50:25, 100:50"))
    assert bot.sup.cfg.tp_levels == "50:25, 100:50"
    await bot.handle_update(msg(OWNER, "/set tp_levels 100:50, 50:25"))
    assert "50:25, 100:50" in fake.sent[-1]["text"] and bot.sup.cfg.tp_levels == "50:25, 100:50"
    await bot.handle_update(msg(OWNER, "/set tp_levels off"))
    assert bot.sup.cfg.tp_levels == ""
