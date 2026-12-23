"""Snipe, sell, then scalp the same coin; and fresh pools that are looked at again when they are old enough."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.db.models import Position, Token, TokenClaim
from app.engine.sources import claim, claim_issue
from app.schemas.config import SnipeProfile, Source
from tests.conftest import GOOD, pullback_bounce_closes
from tests.test_new_pool import enable, fresh_pool, positions
from tests.test_snipe import _age_last_close, _allow_reprocess

SCALP = {"scalp_dex_min_liquidity_usd": 10_000, "snipe_min_holders": 50, "snipe_min_txns_h1": 20, "snipe_min_volume_h1_usd": 1_000}


async def sniped_and_sold(supervisor, market, db, **extra):
    await enable(supervisor, **SCALP, **extra)
    tok = market.add(fresh_pool())
    assert (await supervisor.scan_cycle())["entries"] == 1
    tok.price *= 1.3
    assert (await supervisor.monitor_cycle())["exits"] == 1
    await _age_last_close(db, 6)  # past the cooldown after a win
    await _allow_reprocess(db)
    return tok


@pytest.mark.asyncio
async def test_a_sniped_pool_is_scalped_after_a_pullback(supervisor, market, db):
    tok = await sniped_and_sold(supervisor, market, db)
    tok.price *= 0.9
    tok.closes = pullback_bounce_closes(tok.price)
    res = await supervisor.scan_cycle()
    assert res["entries"] == 1, res
    first, second = sorted(await positions(db), key=lambda p: p.id)
    assert (first.profile, second.profile) == (SnipeProfile.NEW_POOL.value, SnipeProfile.DEX_SCALPING.value)


@pytest.mark.parametrize("extra, price, pool", [
    ({"scalp_enabled": False}, 0.9, {}),
    ({}, 1.02, {}),  # still climbing: no chasing
    ({}, 0.9, {"lp_locked": 100, "freeze_authority": "SomeAuthority"}),  # no longer safe
])
@pytest.mark.asyncio
async def test_no_scalp_when_off_chasing_or_unsafe(supervisor, market, db, extra, price, pool):
    tok = await sniped_and_sold(supervisor, market, db, **extra)
    tok.price *= price
    tok.closes = pullback_bounce_closes(tok.price)
    for k, v in pool.items():
        setattr(tok, k, v)
    supervisor.svc.filter.__dict__.get("_cache", {}).clear()
    assert (await supervisor.scan_cycle())["entries"] == 0


@pytest.mark.asyncio
async def test_a_sold_launch_may_be_scalped_on_its_dex_pool_only_after_it_is_closed(db):
    async with db.session() as s:
        tok = Token(mint=GOOD)
        s.add(tok)
        await s.flush()
        await claim(s, tok.id, "PAPER", Source.PUMPFUN, None)
        assert await claim_issue(s, tok.id, "PAPER", Source.DEX, None)
        pos = Position(token_id=tok.id, mode="PAPER", status="OPEN", qty_raw="1", decimals=6, entry_price_usd=1, cost_usd=1,
                       entry_fees_usd=0, high_water_price_usd=1, stop_loss_price_usd=0.9, strategy="SNIPE", source="pumpfun")
        s.add(pos)
        await s.flush()
        assert await claim_issue(s, tok.id, "PAPER", Source.DEX, None)
        pos.status = "CLOSED"
        await s.flush()
        assert await claim_issue(s, tok.id, "PAPER", Source.DEX, None) is None
        assert await claim_issue(s, tok.id, "PAPER", Source.TELEGRAM, None)
        assert (await s.get(TokenClaim, (tok.id, "PAPER"))).source == "pumpfun"


@pytest.mark.asyncio
async def test_a_too_young_pool_is_bought_when_it_is_old_enough(supervisor, market, db):
    await enable(supervisor, new_pool_min_age_minutes=7, new_pool_max_age_minutes=60)
    tok = market.add(fresh_pool())  # 4 minutes old
    assert (await supervisor.scan_cycle())["entries"] == 0 and GOOD in supervisor.pool_watch
    assert supervisor._pools_due(supervisor.cfg, datetime.now(UTC)) == []
    tok.age_minutes, tok.new_pool = 8, False  # discovery no longer offers it
    supervisor.pool_watch[GOOD] -= timedelta(minutes=4)
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 1
    supervisor.pool_watch[GOOD] = datetime.now(UTC) - timedelta(minutes=61)
    assert supervisor._pools_due(supervisor.cfg, datetime.now(UTC)) == [] and not supervisor.pool_watch
