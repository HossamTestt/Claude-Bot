"""SNIPE ("snatch & run"): real tokens only, TA-confirmed entries, quick exits, disciplined re-entry."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.agents.risk import PositionView, RiskManager, snipe_entry_signal, snipe_reentry_block
from app.db.models import Position, Token
from app.schemas.config import TradingConfig
from tests.conftest import BAD, GOOD, FakeToken, make_candidate, uptrend_closes

# STANDARD rejects this (top-10 45% > 35%, largest holder 15% > 12%, LP lock 10%) — SNIPE accepts:
# it is still a real token (3000 holders, 1400 txns/h with 36% sellers, $120k/h volume on $200k liquidity).
RISKY = dict(top_holders=[15, 8, 6, 5, 4, 3, 2, 1, 1, 0.5], lp_locked=10, chg_m5=4, buys_m5=80, sells_m5=30)


def risky(mint: str = GOOD, symbol: str = "RISKY", **kw) -> FakeToken:
    args = {**RISKY, **kw}
    t = FakeToken(mint, symbol, **args)
    if t.closes is None:
        t.closes = uptrend_closes(t.price)
    return t


async def _snipe(supervisor) -> None:
    await supervisor.svc.config.update_trading({"strategy": "SNIPE"}, "test")


async def _allow_reprocess(db) -> None:
    async with db.session() as s:
        await s.execute(update(Token).values(last_processed_at=datetime.now(UTC) - timedelta(hours=1)))


async def _age_last_close(db, minutes: float) -> None:
    async with db.session() as s:
        await s.execute(update(Position).where(Position.status == "CLOSED")
                        .values(closed_at=datetime.now(UTC) - timedelta(minutes=minutes)))


@pytest.mark.asyncio
async def test_standard_skips_but_snipe_enters_real_risky_token(supervisor, market, db):
    market.add(risky())
    assert (await supervisor.scan_cycle())["entries"] == 0  # STANDARD: holder concentration → reject

    await _snipe(supervisor)
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 1
    async with db.session() as s:
        pos = (await s.execute(select(Position))).scalars().one()
        assert pos.strategy == "SNIPE"
        assert pos.cost_usd == pytest.approx(50.0)  # 5% of $10k capped at snipe_max_position_usd $50
        assert pos.take_profit_price_usd == pytest.approx(pos.entry_price_usd * 1.10)
        assert pos.stop_loss_price_usd == pytest.approx(pos.entry_price_usd * 0.94)


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [
    dict(freeze_authority="Freeze111"),                      # cannot exit: frozen
    dict(liquidity=20_000, vol_h1=600_000),                  # 30x turnover: wash trading
    dict(buys_h1=900, sells_h1=60),                          # 6% sellers: one-sided flow
    dict(buys_h1=40, sells_h1=20),                           # 60 txns/h: not real activity
    dict(holders=40),                                        # almost no holders
    dict(top_holders=[35, 5, 5, 3, 2, 2, 1, 1, 1, 1]),       # one wallet owns 35%
    dict(age_minutes=2),                                     # brand-new pair
    dict(mint_authority="Mint111"),                          # supply can be inflated
])
async def test_snipe_refuses_fake_or_unexitable_tokens(supervisor, market, bad):
    await _snipe(supervisor)
    market.add(risky(BAD, "FAKE", **bad))
    summary = await supervisor.scan_cycle()
    assert summary["entries"] == 0 and summary["rejected"] == 1


@pytest.mark.asyncio
async def test_snipe_needs_a_chart_setup_not_just_flow(supervisor, market):
    await _snipe(supervisor)
    t = risky()
    t.closes = None  # no candle history → no technical confirmation
    market.add(t)
    summary = await supervisor.scan_cycle()
    assert summary["passed"] == 1 and summary["entries"] == 0


@pytest.mark.asyncio
async def test_take_profit_then_disciplined_reentry(supervisor, market, db):
    await _snipe(supervisor)
    tok = market.add(risky())
    await supervisor.scan_cycle()
    tok.price *= 1.12
    assert (await supervisor.monitor_cycle())["exits"] == 1
    async with db.session() as s:
        pos = (await s.execute(select(Position))).scalars().one()
        assert pos.exit_reason == "TAKE_PROFIT" and pos.realized_pnl_usd > 0

    tok.closes = uptrend_closes(tok.price)  # a fresh setup at the new price
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 0  # win cooldown (5 min) still running
    await _age_last_close(db, 6)
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 1  # new setup → second trade on the same token


@pytest.mark.asyncio
async def test_after_a_loss_waits_longer(supervisor, market, db):
    await _snipe(supervisor)
    tok = market.add(risky())
    await supervisor.scan_cycle()
    tok.price *= 0.9
    assert (await supervisor.monitor_cycle())["exits"] == 1  # stop loss
    tok.closes = uptrend_closes(tok.price)
    await _age_last_close(db, 10)
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 0  # loss cooldown is 30 min
    await _age_last_close(db, 31)
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 1


def test_reentry_cap_per_token():
    cfg = TradingConfig()
    now = datetime.now(UTC)
    wins = [(now - timedelta(minutes=60 * i + 30), 1.0) for i in range(4)]
    assert "max 4" in snipe_reentry_block(wins, cfg, now)
    assert snipe_reentry_block(wins[:2], cfg, now) is None


def test_snipe_exits_after_max_hold_and_standard_positions_keep_their_rules():
    cfg = TradingConfig(strategy="SNIPE")
    opened = datetime.now(UTC) - timedelta(minutes=11)
    base = dict(id=1, entry_price=1.0, high_water=1.0, stop_loss_price=0.94, take_profit_price=1.1,
                trailing_active=False, trailing_stop_price=None, opened_at=opened)
    assert RiskManager.evaluate_position(PositionView(**base, strategy="SNIPE"), 1.01, cfg).exit_reason == "MAX_HOLD"
    assert RiskManager.evaluate_position(PositionView(**base, strategy="STANDARD"), 1.01, cfg).exit_reason is None


def test_entry_signal_rules():
    cfg = TradingConfig()
    c = make_candidate(market={"buys_m5": 40, "sells_m5": 20, "price_change_m5": 5})
    up = {"signal": "UPTREND", "bounce_score": 80, "rsi_14": 60, "dist_to_resistance_pct": None, "ema_9": 2, "ema_21": 1}
    assert snipe_entry_signal(c, cfg, up)[0]
    assert not snipe_entry_signal(c, cfg, {**up, "rsi_14": 80})[0]                    # overbought
    assert not snipe_entry_signal(c, cfg, {**up, "dist_to_resistance_pct": 2})[0]     # no room to target
    assert not snipe_entry_signal(c, cfg, {**up, "signal": "DOWNTREND"})[0]
    assert not snipe_entry_signal(c, cfg, None)[0]                                    # no chart
    dip = make_candidate(market={"buys_m5": 40, "sells_m5": 20, "price_change_m5": -2})
    assert snipe_entry_signal(dip, cfg, {**up, "signal": "BULLISH_BOUNCE"})[0]        # bounce off support
    assert not snipe_entry_signal(dip, cfg, up)[0]                                    # falling, no bounce setup
    vertical = make_candidate(market={"buys_m5": 40, "sells_m5": 20, "price_change_m5": 60})
    assert not snipe_entry_signal(vertical, cfg, up)[0]
