"""Scalp v2: confirmed entries, real-price check, risk sizing, partial profit, break-even stop, stalled exit, signal lab."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.agents.risk import PositionView, RiskManager
from app.db.models import ConfigEntry, Order, PaperAccount, SignalOutcome
from app.engine import entry_timing, signal_lab
from app.engine.config_store import ConfigStore
from app.engine.portfolio import open_pnl
from app.schemas.config import SCALP_V2, SnipeProfile, TradingConfig
from tests.conftest import GOOD
from tests.test_snipe import _allow_reprocess, _positions, _snipe, risky

NOW = datetime(2026, 12, 20, tzinfo=UTC)
CFG = TradingConfig(strategy="SNIPE", **SCALP_V2)
P = SnipeProfile.PUMPSWAP_DEX


# ---------------------------------------------------------------- entry timing
def steps(prices, profile=P, gap=10):
    a = entry_timing.ArmedEntry.start(prices[0], NOW)
    return [entry_timing.step(a, p, NOW + timedelta(seconds=gap * (i + 1)), CFG, profile)[0] for i, p in enumerate(prices[1:])]


def test_entry_waits_for_a_dip_that_turns_up():
    assert steps([100, 103, 101, 101.5]) == ["WAIT", "WAIT", "GO"]  # spike, 1.9% dip, turn


def test_entry_never_buys_a_spike_or_a_falling_coin():
    assert steps([100, 103, 106, 109]) == ["WAIT"] * 3
    assert steps([100, 99, 98, 97]) == ["WAIT"] * 3
    assert steps([100, 90])[-1] == "DROP"
    assert steps([100, 101], gap=200) == ["DROP"]


def test_scalping_only_needs_the_bounce_to_hold():
    assert steps([100, 100.2], SnipeProfile.DEX_SCALPING) == ["GO"]
    assert steps([100, 99.5, 99.8], SnipeProfile.DEX_SCALPING) == ["WAIT", "GO"]


@pytest.mark.asyncio
async def test_bot_buys_the_dip_not_the_signal(supervisor, market, db):
    await _snipe(supervisor, entry_confirm_enabled=True)
    tok = market.add(risky())
    assert (await supervisor.scan_cycle())["entries"] == 0 and GOOD in supervisor.armed
    start = tok.price
    tok.price = start * 0.98
    assert (await supervisor.scan_cycle())["entries"] == 0  # still falling; re-checked although it was just processed
    tok.price = start * 0.985
    assert (await supervisor.scan_cycle())["entries"] == 1
    assert len(await _positions(db)) == 1 and not supervisor.armed


# ---------------------------------------------------------------- real price vs displayed price
@pytest.mark.asyncio
@pytest.mark.parametrize("impact", [-0.10, 0.08])
async def test_quote_far_from_the_displayed_price_is_refused_both_ways(supervisor, market, db, impact):
    # the safety gate would refuse the 8% case first: widened so that the broker's own check is what is tested
    await _snipe(supervisor, max_quote_deviation_pct=5, snipe_require_exit_route=False, safety_max_round_trip_loss_pct=25)
    market.add(risky())
    market.quote_impact = impact
    assert (await supervisor.scan_cycle())["entries"] == 0
    market.quote_impact = 0.003
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 1


# ---------------------------------------------------------------- sizing
@pytest.mark.asyncio
async def test_risk_per_trade_caps_the_size(supervisor, market, db):
    await _snipe(supervisor, snipe_max_position_usd=500, snipe_position_pct=50, max_position_usd=500)
    market.add(risky())
    equity = supervisor.cfg.paper_starting_balance_usd
    await supervisor.svc.config.update_trading({"risk_per_trade_pct": 0.1}, "test")
    assert (await supervisor.scan_cycle())["entries"] == 1
    p = (await _positions(db))[0]
    stop_pct = (1 - p.stop_loss_price_usd / p.entry_price_usd) * 100
    assert p.cost_usd * stop_pct / 100 <= equity * 0.1 / 100 * 1.05


# ---------------------------------------------------------------- exits
def view(**kw):
    return PositionView(**{**dict(id=1, entry_price=100, high_water=100, stop_loss_price=90, take_profit_price=130, trailing_active=False,
                                  trailing_stop_price=None, opened_at=NOW, strategy="SNIPE", profile=P.value), **kw})


def test_stop_moves_to_break_even_and_never_back():
    cfg = CFG.model_copy(update={"snipe_trailing_activation_pct": 50})
    u = RiskManager.evaluate_position(view(), 109, cfg, NOW)
    assert u.stop_loss_price == pytest.approx(100.5) and u.exit_reason is None
    u = RiskManager.evaluate_position(view(high_water=109, stop_loss_price=u.stop_loss_price), 100, cfg, NOW)
    assert u.exit_reason == "BREAKEVEN_STOP"


def test_flat_trade_is_left_early_but_a_winner_is_not():
    late = NOW + timedelta(minutes=7)
    assert RiskManager.evaluate_position(view(high_water=101), 100.5, CFG, late).exit_reason == "STALLED"
    assert RiskManager.evaluate_position(view(high_water=105), 104, CFG, late).exit_reason is None


def test_everything_stays_off_by_default():
    u = RiskManager.evaluate_position(view(), 107, TradingConfig(strategy="SNIPE"), NOW + timedelta(minutes=7))
    assert (u.exit_reason, u.partial, u.stop_loss_price) == (None, False, 90)


@pytest.mark.asyncio
async def test_partial_profit_books_cash_once_and_the_total_adds_up(supervisor, market, db):
    await _snipe(supervisor, partial_tp_trigger_pct=8, snipe_trailing_activation_pct=40, snipe_take_profit_pct=50)
    tok = market.add(risky())
    async with db.session() as s:
        acc = (await s.execute(select(PaperAccount))).scalars().first()
        before = acc.cash_usd if acc else supervisor.cfg.paper_starting_balance_usd
    await supervisor.scan_cycle()
    full = int((await _positions(db))[0].qty_raw)
    tok.price *= 1.12
    await supervisor.monitor_cycle()
    await supervisor.monitor_cycle()  # must not sell a second part
    p = (await _positions(db))[0]
    assert p.status == "OPEN" and int(p.qty_raw) == full - full // 2
    assert p.partial_proceeds_usd > 0 and p.stop_loss_price_usd >= p.entry_price_usd and open_pnl(p) > 0
    tok.price *= 0.8
    assert (await supervisor.monitor_cycle())["exits"] == 1
    p = (await _positions(db))[0]
    async with db.session() as s:
        cash = (await s.execute(select(PaperAccount))).scalars().one().cash_usd
        sells = list((await s.execute(select(Order).where(Order.side == "SELL"))).scalars())
    assert p.status == "CLOSED" and p.exit_reason == "BREAKEVEN_STOP" and len(sells) == 2
    assert cash - before == pytest.approx(p.realized_pnl_usd, abs=1e-6)  # account and trade agree


# ---------------------------------------------------------------- saved settings
@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "on"), [("PAPER", True), ("APPROVAL", False)])
async def test_migration_switches_rules_on_in_paper_only(db, mode, on):
    async with db.session() as s:
        s.add(ConfigEntry(key="trading", value=TradingConfig(mode=mode, paper_execution_delay_ms=300).model_dump(mode="json"), updated_by="user"))
    store = ConfigStore(db)
    await store.load()
    t = store.trading
    assert t.entry_confirm_enabled is on and t.monitor_interval_seconds == (4 if on else 10)
    assert t.paper_execution_delay_ms == 300  # the user's own value


# ---------------------------------------------------------------- chart budget
@pytest.mark.asyncio
async def test_charts_are_cached(services, market):
    services.gecko.cache_ttl_s = 30
    tok = market.add(risky())
    for _ in range(3):
        assert await services.gecko.ohlcv(f"pair-{tok.mint[:10]}")
    assert sum("ohlcv" in c for c in market.calls) == 1


# ---------------------------------------------------------------- signal lab
def test_replay_compares_old_and_new_rules():
    spike_then_dump = [[0, 100], [15, 101], [30, 99], [45, 92], [60, 80], [75, 75]]
    old = signal_lab.replay(spike_then_dump, CFG.model_copy(update=signal_lab.NEW_RULES_OFF), P.value)
    assert old["exit"] == "STOP_LOSS" and old["net_pct"] < -10
    assert signal_lab.replay(spike_then_dump, CFG, P.value) is None  # never turned up: not bought
    flat = signal_lab.replay([[0, 100], [15, 100]], CFG.model_copy(update=signal_lab.NEW_RULES_OFF), P.value)
    assert flat["net_pct"] == pytest.approx(-3, abs=0.1)  # costs are charged


def test_no_verdict_before_30_samples():
    assert signal_lab.summarise([5.0] * 29)["verdict"] == "insufficient_sample"
    assert signal_lab.summarise([5.0, 6.0] * 15)["verdict"] == "positive"


@pytest.mark.asyncio
async def test_lab_follows_signals_even_while_halted(supervisor, market, db):
    await _snipe(supervisor)
    await supervisor.kill_switch("test", emergency=False)
    market.add(risky())
    for _ in range(2):  # the same move twice: one observation
        assert (await supervisor.scan_cycle())["entries"] == 0
        await _allow_reprocess(db)
    start = datetime.now(UTC)
    for m in range(1, 37):
        await supervisor.lab.cycle(supervisor.svc.jupiter, supervisor.cfg, start + timedelta(minutes=m))
    async with db.session() as s:
        row = (await s.execute(select(SignalOutcome))).scalars().one()
    assert row.status == "DONE" and row.baseline["exit"] == "MAX_HOLD"
    rep = await supervisor.lab.report()
    assert rep["overall"]["signals"] == 1 and rep["overall"]["baseline"]["verdict"] == "insufficient_sample"


@pytest.mark.asyncio
async def test_scan_records_the_signal_and_marks_it_bought(supervisor, market, db):
    await _snipe(supervisor)
    market.add(risky())
    await supervisor.scan_cycle()
    async with db.session() as s:
        row = (await s.execute(select(SignalOutcome))).scalars().one()
    assert row.entered and row.profile == P.value
    assert len(await _positions(db)) == 1


