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

# Young, vertical, no chart: every advanced profile waits or refuses this one. It is a real coin with two-way trading.
HOT = dict(age_minutes=2, chg_m5=60, closes=None, dex_id="pumpswap", mcap=50_000)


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
    market.add(FakeToken(GOOD, "HOT", **HOT))
    await supervisor.svc.config.update_trading({"strategy": "SNIPE"}, "test")
    assert (await supervisor.scan_cycle())["entries"] == 0  # advanced Snipe: too young / too vertical / no chart

    await _style(supervisor, "SNATCH")
    async with db.session() as s:
        await s.execute(update(Token).values(last_processed_at=datetime.now(UTC) - timedelta(hours=1)))
    assert (await supervisor.scan_cycle())["entries"] == 1
    pos = (await _positions(db))[0]
    assert pos.cost_usd == pytest.approx(20.0)
    assert pos.take_profit_price_usd == pytest.approx(pos.entry_price_usd * 1.25)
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
    market.add(FakeToken(GOOD, "HOT", **HOT))  # $50k
    assert (await supervisor.scan_cycle())["entries"] == 0


@pytest.mark.asyncio
async def test_again_after_a_win_never_after_a_loss(supervisor, market, db):
    market.add(FakeToken(GOOD, "HOT", **HOT))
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
    assert rules["tp_levels"] == [] and rules["target"] == 25 and rules["stop_loss_enabled"] is False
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
    assert "شغال ✅" in bot.simple_screen("captain")[0]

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
    assert datas[:5] == ["ss:captain_min_holders", "ss:captain_min_market_cap_usd", "ss:captain_max_market_cap_usd",
                         "ss:captain_buy_usd", "sp:captain_stop_loss_enabled:off"]
    assert "st:captain:on" in datas
    await bot.handle_update(cb("sp:captain_stop_loss_enabled:off"))
    assert bot.sup.saved_cfg.captain_stop_loss_enabled  # switching a protection off asks first
    await bot.handle_update(cb("sv:captain_stop_loss_enabled:off"))
    assert not bot.sup.saved_cfg.captain_stop_loss_enabled
    _, back = bot.setting_screen("captain_buy_usd")
    assert ("⬅️ رجوع", "st:captain") in back[-1]

    _, kb = bot.simple_screen("snatch")
    assert "ss:snatch_take_profit_pct" in [d for row in kb for _, d in row]
    for name in ("captain", "snatch"):
        text, kb = bot.simple_screen(name)
        left = [t for t in (text, *(b for row in kb for b, _ in row)) if re.search("[\u0600-\u06ff]", to_english(t))]
        assert not left
