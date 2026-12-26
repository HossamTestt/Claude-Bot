"""The two simple ways to trade (الكابتن معتمد / انتش واجري): any coin that is not a scam, has buyers AND sellers, and is
inside the holder / market-cap limits is bought, with no chart signal, profile, market mood or loss-streak breaker."""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.agents.risk import PortfolioState, RiskManager
from app.db.models import Position, SystemLog, Token
from app.integrations.telegram_en import to_english
from app.schemas.config import TradingConfig, exit_rules, strategy_params
from tests.conftest import BAD, GOOD, FakeToken
from tests.test_telegram import OWNER, cb, msg, tg  # noqa: F401

# Twenty minutes old, vertical, no chart: every advanced profile waits or refuses this one. It is a real coin with two-way trading.
HOT = dict(age_minutes=20, chg_m5=60, closes=None, dex_id="pumpswap", mcap=50_000)
# The same coin on its way down: what انتش واجري hunts (bought at -5% in 5 minutes or lower).
DIP = {**HOT, "chg_m5": -8}


async def _style(supervisor, style: str, **extra) -> None:
    await supervisor.svc.config.update_trading({"strategy": "SNIPE", "simple_style": style, **extra}, "test")


async def _positions(db) -> list[Position]:
    async with db.session() as s:
        return list((await s.execute(select(Position).order_by(Position.id))).scalars())


async def _close_last(db, pnl: float, minutes_ago: float) -> None:
    async with db.session() as s:
        await s.execute(update(Position).values(status="CLOSED", realized_pnl_usd=pnl, exit_reason="STOP_LOSS" if pnl < 0 else "TAKE_PROFIT",
                                                closed_at=datetime.now(UTC) - timedelta(minutes=minutes_ago)))
        await s.execute(update(Token).values(last_processed_at=datetime.now(UTC) - timedelta(hours=1)))


@pytest.mark.asyncio
async def test_snatch_buys_a_coin_the_advanced_rules_skip(supervisor, market, db):
    market.add(FakeToken(GOOD, "DIP", **DIP))
    await supervisor.svc.config.update_trading({"strategy": "SNIPE"}, "test")
    assert (await supervisor.scan_cycle())["entries"] == 0  # advanced Snipe: too young / too vertical / no chart

    await _style(supervisor, "SNATCH")
    async with db.session() as s:
        await s.execute(update(Token).values(last_processed_at=datetime.now(UTC) - timedelta(hours=1)))
    assert (await supervisor.scan_cycle())["entries"] == 1
    pos = (await _positions(db))[0]
    assert pos.cost_usd == pytest.approx(20.0)
    assert pos.take_profit_price_usd == pytest.approx(pos.entry_price_usd * 1.30)
    assert not pos.stop_loss_price_usd  # snatch: stop-loss off by default
    assert pos.exit_params["max_hold_minutes"] == 60 and pos.exit_params["stall_exit_minutes"] == 0


@pytest.mark.asyncio
async def test_captain_size_and_exits(supervisor, market, db):
    market.add(FakeToken(GOOD, "HOT", **HOT))
    await _style(supervisor, "CAPTAIN")
    assert (await supervisor.scan_cycle())["entries"] == 1
    pos = (await _positions(db))[0]
    assert pos.cost_usd == pytest.approx(50.0)
    assert pos.take_profit_price_usd == pytest.approx(pos.entry_price_usd * 3.0)
    assert pos.stop_loss_price_usd == pytest.approx(pos.entry_price_usd * 0.70)
    assert pos.exit_params["trailing_activation_pct"] == 100 and pos.exit_params["trailing_distance_pct"] == 25


@pytest.mark.asyncio
@pytest.mark.parametrize(("bad", "why"), [
    (dict(mint_authority="Mint111"), "mint authority"),
    (dict(freeze_authority="Freeze111"), "freeze authority"),
    (dict(sells_h1=0, sells_m5=0), "no two-way trading"),
    (dict(holders=100), "holders"),
    (dict(mcap=5_000), "market cap"),
    # the rug guards (the Dec 2026 rugs: a creator with past rugs, a pool minutes old, thin liquidity, insiders)
    (dict(risks=[{"name": "Creator history of rugged tokens", "level": "danger", "description": "Creator has a history of rugging tokens."}]),
     "Creator history of rugged tokens"),
    (dict(liquidity=6_000), "liquidity $6,000 < $10,000"),
    (dict(age_minutes=4), "pool only 4 min old"),
    (dict(insider_pct=54), "insider wallet groups hold up to 54%"),
])
async def test_simple_refuses_scams_and_coins_outside_the_limits(supervisor, market, db, bad, why):
    await _style(supervisor, "CAPTAIN")
    market.add(FakeToken(BAD, "BAD", **{**HOT, **bad}))
    summary = await supervisor.scan_cycle()
    assert summary["entries"] == 0 and summary["rejected"] == 1
    async with db.session() as s:
        logs = list((await s.execute(select(SystemLog.message).where(SystemLog.event == "snipe_reject"))).scalars())
    assert len(logs) == 1 and "CAPTAIN" in logs[0] and why in logs[0]


@pytest.mark.asyncio
async def test_max_market_cap(supervisor, market):
    await _style(supervisor, "SNATCH", snatch_max_market_cap_usd=40_000)
    market.add(FakeToken(GOOD, "DIP", **DIP))  # $50k
    assert (await supervisor.scan_cycle())["entries"] == 0


@pytest.mark.asyncio
async def test_again_after_a_win_never_after_a_loss(supervisor, market, db):
    market.add(FakeToken(GOOD, "DIP", **DIP))
    await _style(supervisor, "SNATCH")
    assert (await supervisor.scan_cycle())["entries"] == 1
    await _close_last(db, -5.0, minutes_ago=120)
    assert (await supervisor.scan_cycle())["entries"] == 0  # lost on it: not within a day

    await _close_last(db, +5.0, minutes_ago=10)
    assert (await supervisor.scan_cycle())["entries"] == 1  # won on it: again


def test_only_the_daily_loss_in_dollars_stops_a_simple_style():
    cfg = TradingConfig(strategy="SNIPE", simple_style="CAPTAIN")
    pf = PortfolioState(equity_usd=800, cash_usd=800, exposure_usd=0, open_positions=0, day_start_equity_usd=1000, trades_today=500,
                        consecutive_losses=30, pnl_today_usd=-90)
    assert RiskManager().check_circuit_breakers(pf, cfg) is None  # 20% drawdown, 30 losses in a row: still buying
    pf.pnl_today_usd = -100
    assert "Daily loss $100" in RiskManager().check_circuit_breakers(pf, cfg)
    advanced = TradingConfig(strategy="SNIPE")
    assert RiskManager().check_circuit_breakers(pf, advanced) is not None


def test_simple_style_needs_snipe_and_ignores_take_profit_levels():
    cfg = TradingConfig(strategy="SNIPE", simple_style="SNATCH", tp_levels="50:25")
    rules = exit_rules(cfg)
    assert rules["tp_levels"] == [] and rules["target"] == 30 and rules["stop_loss_enabled"] is False
    standard = TradingConfig(strategy="STANDARD", simple_style="SNATCH")
    assert strategy_params(standard)["take_profit_pct"] == standard.take_profit_pct  # Standard picked: the detailed settings decide


# ---------------------------------------------------------------- Telegram
@pytest.mark.asyncio
async def test_home_menu_and_starting_a_simple_style(tg):  # noqa: F811
    bot, fake = tg
    await bot.handle_update(msg(OWNER, "/menu"))
    datas = [b["callback_data"] for row in fake.sent[-1]["reply_markup"]["inline_keyboard"] for b in row]
    assert datas[:3] == ["st:captain", "st:snatch", "adv"]
    assert "newpool:toggle" not in datas and "demo" not in datas  # the detailed buttons live in the advanced folder

    await bot.handle_update(cb("st:captain:on"))
    c = bot.sup.saved_cfg
    assert c.simple_style == "CAPTAIN" and c.strategy == "SNIPE" and c.sources.pumpfun.enabled and c.sources.dex.enabled
    assert "🟢 شغال" in bot.simple_screen("captain")[0]

    await bot.handle_update(msg(OWNER, "/menu"))
    assert "🧢 الكابتن معتمد ✅" in str(fake.sent[-1]["reply_markup"])

    await bot.handle_update(cb("st:snatch:on"))
    assert bot.sup.saved_cfg.simple_style == "SNATCH"
    await bot.handle_update(msg(OWNER, "/standard"))  # advanced strategy takes over
    assert bot.sup.saved_cfg.simple_style == "OFF"


@pytest.mark.asyncio
async def test_simple_screen_settings(tg):  # noqa: F811
    bot, _ = tg
    text, kb = bot.simple_screen("captain")
    datas = [d for row in kb for _, d in row]
    assert datas[:12] == ["ss:captain_min_holders", "ss:captain_min_buys_h1", "ss:captain_min_buy_ratio", "ss:captain_min_market_cap_usd",
                         "ss:captain_max_market_cap_usd", "ss:captain_min_liquidity_usd", "ss:captain_min_age_minutes",
                         "ss:captain_max_age_hours", "sp:captain_require_socials:on", "ss:captain_buy_usd", "ss:captain_take_profit_pct",
                         "sp:captain_stop_loss_enabled:off"]
    _, back = bot.setting_screen("captain_take_profit_pct")
    assert ("⬅️ رجوع", "st:captain") in back[-1]
    buttons = [b for row in kb for b, _ in row]
    assert "💧 أقل سيولة: $10,000" in buttons and "⏳ أقل عمر: 15 د" in buttons and "⌛ أقصى عمر: مفيش حد" in buttons
    assert "st:captain:on" in datas
    await bot.handle_update(cb("sp:captain_stop_loss_enabled:off"))
    assert bot.sup.saved_cfg.captain_stop_loss_enabled  # switching a protection off asks first
    await bot.handle_update(cb("sv:captain_stop_loss_enabled:off"))
    assert not bot.sup.saved_cfg.captain_stop_loss_enabled
    _, back = bot.setting_screen("captain_buy_usd")
    assert ("⬅️ رجوع", "st:captain") in back[-1]

    _, kb = bot.simple_screen("snatch")
    assert {"ss:snatch_take_profit_pct", "ss:snatch_buy_dip_pct", "ss:snatch_min_holders"} <= {d for row in kb for _, d in row}
    for name in ("captain", "snatch"):
        text, kb = bot.simple_screen(name)
        left = [t for t in (text, *(b for row in kb for b, _ in row)) if re.search("[\u0600-\u06ff]", to_english(t))]
        assert not left


@pytest.mark.asyncio
@pytest.mark.parametrize(("bad", "why"), [
    (dict(chg_m5=2), "not going down"),     # rising: انتش واجري waits for the dip
    (dict(holders=40), "holders"),          # fewer than 50 holders
    (dict(sells_h1=0, sells_m5=0), "no two-way trading"),
])
async def test_snatch_hunts_dips_of_real_coins(supervisor, market, db, bad, why):
    await _style(supervisor, "SNATCH")
    market.add(FakeToken(BAD, "BAD", **{**DIP, **bad}))
    assert (await supervisor.scan_cycle())["entries"] == 0
    async with db.session() as s:
        logs = list((await s.execute(select(SystemLog.message).where(SystemLog.event == "snipe_reject"))).scalars())
    assert why in logs[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(("bad", "extra", "why"), [
    (dict(buys_h1=60, sells_h1=40), {}, "buys in 1h"),                          # not enough buyers
    (dict(buys_h1=500, sells_h1=480), {}, "not more buying than selling"),       # 1.04x < 1.2x
    ({}, {"captain_require_socials": True}, "no website or social media"),
    (dict(liquidity=30_000), {"captain_min_liquidity_usd": 50_000}, "liquidity $30,000 < $50,000"),  # the captain's own liquidity
    (dict(age_minutes=40), {"captain_min_age_minutes": 60}, "pool only 40 min old (< 60)"),            # and coin age
    (dict(age_minutes=600), {"captain_max_age_hours": 5}, "coin is 10h old (> 5h)"),
])
async def test_captain_wants_buyers_more_buying_and_maybe_socials(supervisor, market, db, bad, extra, why):
    await _style(supervisor, "CAPTAIN", **extra)
    market.add(FakeToken(BAD, "BAD", **{**HOT, **bad}))
    assert (await supervisor.scan_cycle())["entries"] == 0
    async with db.session() as s:
        logs = list((await s.execute(select(SystemLog.message).where(SystemLog.event == "snipe_reject"))).scalars())
    assert why in logs[0]


@pytest.mark.asyncio
async def test_captain_with_socials_required_buys_a_coin_that_has_them(supervisor, market):
    await _style(supervisor, "CAPTAIN", captain_require_socials=True)
    market.add(FakeToken(GOOD, "SOC", **HOT, socials=["https://good.xyz", "https://x.com/good", "https://t.me/good"]))
    assert (await supervisor.scan_cycle())["entries"] == 1


# ---------------------------------------------------------------- Telegram: coin card, buy flow, my trades, close all
@pytest.mark.asyncio
async def test_coin_card_and_buy_by_typed_amount(tg, market):  # noqa: F811
    bot, fake = tg
    market.add(FakeToken(GOOD, "CARD", socials=["https://card.xyz", "https://x.com/card"]))
    await bot.handle_update(cb("buystart"))
    assert "ابعت عقد العملة" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, GOOD))
    card = fake.sent[-2]["text"]
    for part in ("📊 الماركت كاب: $2M", "💧 السيولة: $200K", "🛒 شرا / بيع (1س): 900 / 500", "👥 Holders: 3,000", "Mint: ✅ مقفول",
                 "Freeze: ✅ مقفول", ">Website<", ">X<", "dexscreener.com/solana/", "solscan.io/token/"):
        assert part in card, part
    assert "بكام دولار" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "abc"))
    assert "رقم" in fake.sent[-1]["text"]  # still waiting for a number
    await bot.handle_update(msg(OWNER, "15"))  # above the $10 auto-trade cap: the typed amount is used as is
    assert "اتفتحت صفقة" in fake.sent[-1]["text"]
    async with bot.sup.svc.db.session() as s:
        pos = (await s.execute(select(Position))).scalars().one()
    assert pos.cost_usd == pytest.approx(15.0)
    await bot.handle_update(msg(OWNER, "20"))  # the flow is over: a number alone buys nothing
    async with bot.sup.svc.db.session() as s:
        assert len(list((await s.execute(select(Position))).scalars())) == 1


@pytest.mark.asyncio
async def test_my_trades_close_one_and_close_all(tg, market):  # noqa: F811
    bot, fake = tg
    await bot.sup.svc.config.update_trading({"max_open_positions": 5, "snipe_max_open_positions": 5, "snipe_profile_max_open": {"DEX_SCALPING": 5}}, "test")
    for mint, sym in ((GOOD, "ONE"), (BAD, "TWO")):
        market.add(FakeToken(mint, sym))
        await bot.handle_update(msg(OWNER, f"/buy {mint} 10"))
    await bot.handle_update(cb("positions"))
    m = fake.sent[-1]
    datas = [b["callback_data"] for row in m["reply_markup"]["inline_keyboard"] for b in row]
    assert "دخلت بـ $10.00" in m["text"] and "الإجمالي" in m["text"]
    ids = [d for d in datas if d.startswith("close:")]
    assert len(ids) == 2 and "closeall" in datas
    await bot.handle_update(cb(ids[0]))
    assert "اتقفلت" in fake.sent[-1]["text"]

    await bot.handle_update(cb("closeall"))
    assert "متأكد" in fake.sent[-1]["text"]  # asks first
    async with bot.sup.svc.db.session() as s:
        assert len(list((await s.execute(select(Position).where(Position.status == "OPEN"))).scalars())) == 1
    await bot.handle_update(cb("closeall:yes"))
    async with bot.sup.svc.db.session() as s:
        assert list((await s.execute(select(Position).where(Position.status == "OPEN"))).scalars()) == []
    assert not bot.sup.svc.risk.halted  # closing trades is not the emergency stop

    await bot.handle_update(msg(OWNER, "/menu"))
    datas = [b["callback_data"] for row in fake.sent[-1]["reply_markup"]["inline_keyboard"] for b in row]
    assert {"buystart", "positions", "closeall"} <= set(datas)


@pytest.mark.asyncio
async def test_captain_liquidity_and_age_are_its_own(supervisor, market):
    """The captain's liquidity / age settings do not touch انتش واجري, which keeps the shared ones."""
    await _style(supervisor, "SNATCH", captain_min_liquidity_usd=500_000, captain_max_age_hours=1)
    market.add(FakeToken(GOOD, "DIP", **DIP))  # $200k liquidity, 20 minutes old
    assert (await supervisor.scan_cycle())["entries"] == 1
