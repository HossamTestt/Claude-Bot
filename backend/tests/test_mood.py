"""Market mood: a cold memecoin market keeps the bot in cash; open positions are untouched."""
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.engine.mood import MarketMood, Mood, read_mood
from app.schemas.config import TradingConfig
from tests.conftest import FakeToken
from tests.test_snipe import _positions, risky

CFG = TradingConfig()
NOW = datetime.now(UTC)


def test_mood_reading_thresholds():
    assert read_mood([5.0] * 10, CFG, NOW).mood == Mood.UNKNOWN  # too few coins to judge the market
    cold = read_mood([-20.0] * 25 + [10.0] * 7, CFG, NOW)
    assert cold.mood == Mood.COLD and cold.breadth_pct == pytest.approx(21.9, abs=0.1)
    assert read_mood([-20.0] * 25 + [10.0] * 15, CFG, NOW).mood == Mood.NORMAL  # 37% up
    assert read_mood([-1.0] * 25 + [10.0] * 7, CFG, NOW).mood == Mood.NORMAL  # few up, but barely down: not cold
    assert read_mood([12.0] * 20 + [-3.0] * 12, CFG, NOW).mood == Mood.HOT


def test_mood_uses_a_rolling_window():
    m = MarketMood(scans=3)
    for _ in range(3):
        m.update([-20.0] * 10 + [5.0] * 2, CFG)
    assert m.reading.mood == Mood.COLD and m.reading.sample == 36
    for _ in range(3):
        m.update([8.0] * 12, CFG)
    assert m.reading.mood == Mood.HOT  # the old cold scans rolled out


@pytest.mark.asyncio
async def test_cold_market_blocks_new_entries_until_it_recovers(supervisor, market, db):
    await supervisor.svc.config.update_trading({"strategy": "SNIPE", "mood_min_sample": 10}, "test")
    for i in range(14):  # the rest of the market is bleeding
        market.add(FakeToken(f"Dump{i:02d}" + "1" * 36, f"D{i}", chg_h1=-30, liquidity=2_000))
    market.add(risky())
    assert (await supervisor.scan_cycle())["entries"] == 0
    assert supervisor.status()["market_mood"]["mood"] == "COLD"
    assert await _positions(db) == []

    await supervisor.svc.config.update_trading({"mood_gate_enabled": False}, "test")
    from tests.test_snipe import _allow_reprocess
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 1  # same coin, gate off → the per-token rules decide


def test_trade_review_groups_by_profile_and_exit():
    from datetime import timedelta

    from app.api.routes import trade_review
    from app.db.models import Position

    def pos(profile, reason, pnl, mins):
        p = Position(profile=profile, strategy="SNIPE", exit_reason=reason, realized_pnl_usd=pnl, cost_usd=10.0)
        p.created_at, p.closed_at = NOW, NOW + timedelta(minutes=mins)
        return p
    r = trade_review([pos("PUMPSWAP_DEX", "TAKE_PROFIT", 1.5, 4), pos("PUMPSWAP_DEX", "STOP_LOSS", -1.0, 10),
                      pos("DEX_SCALPING", "TAKE_PROFIT", 2.0, 20), pos("DEX_SCALPING", "DEMO_END", 0.1, 1)])
    ps = {x["name"]: x for x in r["by_profile"]}
    assert ps["PUMPSWAP_DEX"]["trades"] == 2 and ps["PUMPSWAP_DEX"]["win_rate"] == 0.5
    assert ps["PUMPSWAP_DEX"]["avg_pnl_pct"] == pytest.approx(2.5) and ps["PUMPSWAP_DEX"]["avg_hold_minutes"] == 7
    assert ps["DEX_SCALPING"]["trades"] == 1  # demo bookkeeping close ignored
    assert [(x["name"], x["trades"]) for x in r["by_source"]] == [("unknown", len(r["by_exit"]) and sum(x["trades"] for x in r["by_exit"]))]
    assert {x["name"] for x in r["by_exit"]} == {"TAKE_PROFIT", "STOP_LOSS"}


def test_one_thin_scan_keeps_the_last_reading():
    m = MarketMood(scans=1)
    m.update([-20.0] * 30 + [5.0] * 2, CFG)
    assert m.reading.mood == Mood.COLD
    m.update([3.0], CFG)
    assert m.reading.mood == Mood.COLD


@pytest.mark.asyncio
async def test_resume_restarts_the_loss_streak(supervisor, market, db):
    await supervisor.svc.config.update_trading({"strategy": "SNIPE", "mood_gate_enabled": False}, "test")
    tok = market.add(risky())
    await supervisor.scan_cycle()
    tok.price *= 0.8
    await supervisor.monitor_cycle()  # a stop-loss
    pf, _ = await supervisor._portfolio("PAPER")
    assert pf.consecutive_losses == 1
    await supervisor.resume()  # you resume: old losses no longer count toward the next halt
    pf, _ = await supervisor._portfolio("PAPER")
    assert pf.consecutive_losses == 0
