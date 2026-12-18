"""NEW_POOL profile: a pool that just got liquidity is bought on order flow, sold at a fixed target, and rug signs are refused."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.agents.risk import classify_dex_profile, new_pool_entry_signal
from app.db.models import Position
from app.schemas.agents import Candidate
from app.schemas.config import SnipeProfile, TradingConfig, strategy_params
from tests.conftest import GOOD, FakeToken


def fresh_pool(mint: str = GOOD, symbol: str = "FRESH", **kw) -> FakeToken:
    """A Raydium pool 4 minutes old: LP burnt, authorities off, spread holders, buyers ahead of sellers, sells going through."""
    args = dict(dex_id="raydium", age_minutes=4, liquidity=12_000, mcap=60_000, buys_m5=40, sells_m5=12, chg_m5=8,
                buys_h1=40, sells_h1=12, vol_m5=6_000, vol_h1=6_000, holders=180, lp_locked=100,
                top_holders=[6, 4, 3, 3, 2, 2, 2, 1, 1, 1], listed=False, new_pool=True)
    args.update(kw)
    return FakeToken(mint, symbol, **args)


async def enable(supervisor, **extra) -> None:
    await supervisor.svc.config.update_trading({"strategy": "SNIPE", "snipe_profiles": ["NEW_POOL"], **extra}, "test")


async def positions(db) -> list[Position]:
    async with db.session() as s:
        return list((await s.execute(select(Position))).scalars())


@pytest.mark.asyncio
async def test_new_pool_is_found_bought_and_sold_at_the_target(supervisor, market, db):
    await enable(supervisor)
    tok = market.add(fresh_pool())
    res = await supervisor.scan_cycle()
    assert res["entries"] == 1, res
    [pos] = await positions(db)
    assert pos.profile == SnipeProfile.NEW_POOL.value and pos.strategy == "SNIPE"
    assert abs(pos.take_profit_price_usd / pos.entry_price_usd - 1.25) < 0.01  # +25% default target
    tok.price *= 1.3
    assert (await supervisor.monitor_cycle())["exits"] == 1
    [pos] = await positions(db)
    assert pos.status == "CLOSED" and pos.exit_reason == "TAKE_PROFIT" and pos.realized_pnl_usd > 0


@pytest.mark.asyncio
async def test_take_profit_is_whatever_you_set(supervisor, market, db):
    await enable(supervisor, new_pool_take_profit_pct=40)
    market.add(fresh_pool())
    await supervisor.scan_cycle()
    [pos] = await positions(db)
    assert abs(pos.take_profit_price_usd / pos.entry_price_usd - 1.40) < 0.01


@pytest.mark.asyncio
async def test_liquidity_pulled_after_entry_exits_immediately(supervisor, market, db):
    await enable(supervisor)
    tok = market.add(fresh_pool())
    await supervisor.scan_cycle()
    tok.liquidity = 4_000  # LP pulled: rug in progress
    assert (await supervisor.monitor_cycle())["exits"] == 1
    [pos] = await positions(db)
    assert pos.exit_reason == "LIQUIDITY_DROP"


@pytest.mark.parametrize("bad, why", [
    ({"lp_locked": 0}, "LP"),
    ({"mint_authority": "SomeAuthority"}, "mint authority"),
    ({"freeze_authority": "SomeAuthority"}, "freeze"),
    ({"sells_m5": 0}, "sells"),
    ({"liquidity": 2_000}, "liquidity"),
    ({"top_holders": [30, 10, 5, 5, 3, 2, 2, 1, 1, 1]}, "top-10"),
    ({"chg_m5": 120}, "too late"),
    ({"age_minutes": 0.3}, "min old"),
])
@pytest.mark.asyncio
async def test_rug_signs_are_refused(supervisor, market, db, bad, why):
    await enable(supervisor)
    market.add(fresh_pool(**bad))
    res = await supervisor.scan_cycle()
    assert res["entries"] == 0 and await positions(db) == []
    from app.db.models import SystemLog

    async with db.session() as s:
        msgs = " | ".join(r.message for r in (await s.execute(select(SystemLog).where(SystemLog.event.in_(
            ("snipe_reject", "snipe_no_signal"))))).scalars())
    assert why in msgs, msgs


@pytest.mark.asyncio
async def test_switched_off_the_new_pool_feed_is_not_queried(supervisor, market, db):
    await supervisor.svc.config.update_trading({"strategy": "SNIPE", "snipe_profiles": ["PUMP_FUN_EARLY_LAUNCH"]}, "test")
    market.add(fresh_pool())
    assert (await supervisor.scan_cycle())["entries"] == 0
    assert not any("new_pools" in c for c in market.calls)  # feed not even queried while the profile is off


def test_classification_and_exit_params():
    from datetime import UTC, datetime, timedelta

    from app.schemas.agents import MarketData

    cfg = TradingConfig(strategy="SNIPE", snipe_profiles=["NEW_POOL", "DEX_SCALPING"])
    now = datetime.now(UTC)

    def cand(dex: str, minutes: float) -> Candidate:
        md = MarketData(source="t", fetched_at=now, price_usd=1.0, pair_created_at=now - timedelta(minutes=minutes), dex_id=dex,
                        buys_m5=20, sells_m5=5, price_change_m5=5, liquidity_usd=9_000)
        return Candidate(mint="m", market=md, discovery_source="new_pool")

    assert classify_dex_profile(cand("raydium", 5), cfg)[0] == SnipeProfile.NEW_POOL
    assert classify_dex_profile(cand("raydium", 200), cfg)[0] == SnipeProfile.DEX_SCALPING
    assert classify_dex_profile(cand("orca", 5), cfg)[0] != SnipeProfile.NEW_POOL
    assert new_pool_entry_signal(cand("raydium", 5), cfg)[0]
    sp = strategy_params(cfg, "SNIPE", SnipeProfile.NEW_POOL)
    assert (sp["take_profit_pct"], sp["stop_loss_pct"], sp["max_hold_minutes"]) == (25.0, 12.0, 10.0)


def test_all_four_profiles_enabled_together_each_owns_its_tokens():
    """Phase 2: the four SNIPE profiles run side by side; each candidate is routed to exactly one profile with its own exits."""
    from datetime import UTC, datetime, timedelta

    from app.schemas.agents import MarketData

    cfg = TradingConfig(strategy="SNIPE")
    assert {p.value for p in cfg.snipe_profiles} == {"PUMP_FUN_EARLY_LAUNCH", "PUMPSWAP_DEX", "NEW_POOL", "DEX_SCALPING"}
    now = datetime.now(UTC)

    def cand(dex: str, minutes: float, source: str = "dexscreener") -> Candidate:
        md = MarketData(source="t", fetched_at=now, price_usd=1.0, pair_created_at=now - timedelta(minutes=minutes), dex_id=dex)
        return Candidate(mint="m", market=md, discovery_source=source)

    assert classify_dex_profile(cand("pumpfun", 3), cfg)[0] is None  # bonding curve: the on-chain launch pipeline owns it
    assert classify_dex_profile(cand("meteora", 5), cfg)[0] == SnipeProfile.NEW_POOL
    assert classify_dex_profile(cand("pumpswap", 120, "pumpportal_migrate"), cfg)[0] == SnipeProfile.PUMPSWAP_DEX
    assert classify_dex_profile(cand("raydium", 600), cfg)[0] == SnipeProfile.DEX_SCALPING
    exits = {p: strategy_params(cfg, "SNIPE", p) for p in SnipeProfile}
    assert exits[SnipeProfile.NEW_POOL]["take_profit_pct"] == cfg.new_pool_take_profit_pct
    assert exits[SnipeProfile.DEX_SCALPING]["take_profit_pct"] == cfg.take_profit_pct
    assert exits[SnipeProfile.PUMPSWAP_DEX]["take_profit_pct"] == cfg.snipe_take_profit_pct
    assert exits[SnipeProfile.PUMP_FUN_EARLY_LAUNCH]["min_liquidity_usd"] == 0.0
    # one shared SNIPE budget on top: open positions / exposure are global across the profiles
    assert len({e["max_open_positions"] for e in exits.values()}) == 1 and len({e["max_exposure_pct"] for e in exits.values()}) == 1
