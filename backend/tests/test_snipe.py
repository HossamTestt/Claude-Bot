"""SNIPE ("snatch & run"): trades tokens the standard filter rejects, but never ones it can't exit."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.agents.risk import PositionView, RiskManager, snipe_momentum
from app.db.models import Position
from app.schemas.config import TradingConfig
from tests.conftest import BAD, GOOD, FakeToken, make_candidate

# concentrated holders + LP not locked → STANDARD rejects/reviews, SNIPE may still trade it
RISKY = dict(top_holders=[30, 10, 5, 3, 2, 2, 1, 1, 1, 1], lp_locked=10, chg_m5=4, buys_m5=80, sells_m5=30)


async def _snipe(supervisor) -> None:
    await supervisor.svc.config.update_trading({"strategy": "SNIPE"}, "test")


@pytest.mark.asyncio
async def test_standard_skips_but_snipe_enters_risky_token(supervisor, market, db):
    market.add(FakeToken(GOOD, "RISKY", **RISKY))
    assert (await supervisor.scan_cycle())["entries"] == 0  # STANDARD: holder concentration → reject

    await _snipe(supervisor)
    async with db.session() as s:  # let the token be re-processed right away
        from app.db.models import Token
        for t in (await s.execute(select(Token))).scalars():
            t.last_processed_at = datetime.now(UTC) - timedelta(hours=1)
    summary = await supervisor.scan_cycle()
    assert summary["entries"] == 1
    async with db.session() as s:
        pos = (await s.execute(select(Position))).scalars().one()
        assert pos.strategy == "SNIPE"
        assert pos.cost_usd == pytest.approx(50.0)  # 5% of $10k capped at snipe_max_position_usd $50
        assert pos.take_profit_price_usd == pytest.approx(pos.entry_price_usd * 1.10)
        assert pos.stop_loss_price_usd == pytest.approx(pos.entry_price_usd * 0.94)


@pytest.mark.asyncio
async def test_snipe_never_buys_what_it_cannot_sell(supervisor, market, db):
    await _snipe(supervisor)
    market.add(FakeToken(BAD, "FROZEN", freeze_authority="Freeze111", **RISKY))
    summary = await supervisor.scan_cycle()
    assert summary["entries"] == 0 and summary["rejected"] == 1


@pytest.mark.asyncio
async def test_snipe_needs_live_momentum(supervisor, market):
    await _snipe(supervisor)
    market.add(FakeToken(GOOD, "SLEEPY", top_holders=[30, 10, 5, 3, 2, 2, 1, 1, 1, 1], buys_m5=5, sells_m5=20, chg_m5=-3))
    summary = await supervisor.scan_cycle()
    assert summary["passed"] == 1 and summary["entries"] == 0


@pytest.mark.asyncio
async def test_snipe_takes_quick_profit(supervisor, market, db):
    await _snipe(supervisor)
    tok = market.add(FakeToken(GOOD, "RISKY", **RISKY))
    await supervisor.scan_cycle()
    tok.price *= 1.12
    res = await supervisor.monitor_cycle()
    assert res["exits"] == 1
    async with db.session() as s:
        pos = (await s.execute(select(Position))).scalars().one()
        assert pos.status == "CLOSED" and pos.exit_reason == "TAKE_PROFIT" and pos.realized_pnl_usd > 0


def test_snipe_exits_after_max_hold_and_standard_positions_keep_their_rules():
    cfg = TradingConfig(strategy="SNIPE")
    opened = datetime.now(UTC) - timedelta(minutes=11)
    base = dict(id=1, entry_price=1.0, high_water=1.0, stop_loss_price=0.94, take_profit_price=1.1,
                trailing_active=False, trailing_stop_price=None, opened_at=opened)
    assert RiskManager.evaluate_position(PositionView(**base, strategy="SNIPE"), 1.01, cfg).exit_reason == "MAX_HOLD"
    # a STANDARD position opened before the switch still uses the 240-minute hold
    assert RiskManager.evaluate_position(PositionView(**base, strategy="STANDARD"), 1.01, cfg).exit_reason is None


def test_snipe_momentum_rules():
    cfg = TradingConfig()
    ok, _ = snipe_momentum(make_candidate(market={"buys_m5": 40, "sells_m5": 20, "price_change_m5": 5}), cfg)
    assert ok
    ok, why = snipe_momentum(make_candidate(market={"buys_m5": 40, "sells_m5": 20, "price_change_m5": 80}), cfg)
    assert not ok and "vertical" in why
    ok, _ = snipe_momentum(make_candidate(market={"buys_m5": 40, "sells_m5": 40, "price_change_m5": 5}), cfg)
    assert not ok
