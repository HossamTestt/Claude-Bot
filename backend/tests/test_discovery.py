"""Phase 2 discovery engine: persistent, deduplicated queue that survives restarts."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.db.models import DiscoveredToken, Position
from app.engine.discovery import DiscoveryEvent, DiscoveryQueue, from_pumpportal
from app.integrations.geckoterminal import GeckoTerminalClient
from app.integrations.http import HttpClient, IntegrationHealth
from tests.test_early_launch import announce, new_launch, snipe


async def rows(db) -> dict[str, DiscoveredToken]:
    async with db.session() as s:
        return {r.mint: r for r in (await s.execute(select(DiscoveredToken))).scalars()}


@pytest.mark.asyncio
async def test_a_mint_inserted_by_another_loop_meanwhile_is_merged_not_an_error(db):
    from sqlalchemy.exc import IntegrityError

    q = DiscoveryQueue(db)
    now = datetime.now(UTC)
    orig, calls = q._upsert_once, []

    async def racing(events):  # another loop stores the same new mint between our read and our commit
        calls.append(1)
        if len(calls) == 1:
            await DiscoveryQueue(db).upsert([DiscoveryEvent("M1", "chain_pump_launch", now)])
            raise IntegrityError("INSERT INTO discovery_queue", {}, Exception("UNIQUE constraint failed: discovery_queue.mint"))
        return await orig(events)

    q._upsert_once = racing
    assert await q.upsert([DiscoveryEvent("M1", "dexscreener", now, symbol="AAA")]) == 0
    r = (await rows(db))["M1"]
    assert r.sources == ["chain_pump_launch", "dexscreener"] and r.symbol == "AAA"
    assert q.stats["duplicates"] == 1 and q.stats["by_source"] == {"dexscreener": 1}


@pytest.mark.asyncio
async def test_duplicates_are_merged_and_every_source_is_remembered(db):
    q = DiscoveryQueue(db)
    now = datetime.now(UTC)
    assert await q.upsert([DiscoveryEvent("M1", "pumpportal_create", now, symbol="AAA", creator="C1"),
                           DiscoveryEvent("M1", "dexscreener", now)]) == 1
    assert await q.upsert([DiscoveryEvent("M1", "new_pool", now, liquidity_usd=12_000, pool_address="P1")]) == 0
    r = (await rows(db))["M1"]
    assert r.source == "pumpportal_create" and r.sources == ["pumpportal_create", "dexscreener", "new_pool"]
    assert (r.symbol, r.creator, r.pool_address, r.liquidity_usd) == ("AAA", "C1", "P1", 12_000)
    assert r.volume_h1_usd is None  # never reported: stays unknown, not zero


@pytest.mark.asyncio
async def test_graduation_is_detected_and_revives_a_finished_launch(db):
    q = DiscoveryQueue(db)
    now = datetime.now(UTC)
    create = from_pumpportal({"mint": "M2", "tx_type": "create", "source": "pumpportal_create", "received_at": now.isoformat(), "trader": "C"})
    await q.upsert([create])
    await q.mark(["M2"], "DONE", "curve rejected")
    migrate = from_pumpportal({"mint": "M2", "tx_type": "migrate", "source": "pumpportal_migrate", "pool": "pump-amm",
                               "received_at": now.isoformat()})
    await q.upsert([migrate])
    r = (await rows(db))["M2"]
    assert r.graduated and r.bonding_status == "COMPLETE" and r.status == "PENDING"
    assert await q.dex_backlog(now, 60, 10) == ["M2"]  # offered to the DEX profiles


@pytest.mark.asyncio
async def test_old_entries_expire_and_backlog_gives_up_without_market_data(db):
    q = DiscoveryQueue(db)
    now = datetime.now(UTC)
    await q.upsert([DiscoveryEvent("OLD", "new_pool", now - timedelta(hours=3)), DiscoveryEvent("NEW", "new_pool", now)])
    assert await q.expire(now, 60) == 1
    for _ in range(3):
        await q.no_market_data(["NEW"])
    assert await q.dex_backlog(now, 60, 10) == []
    assert (await q.summary())["by_status"]["EXPIRED"] == 1


@pytest.mark.asyncio
async def test_geckoterminal_new_pools_parsing_and_pagination():
    """Shape copied from a live GET /api/v2/networks/solana/new_pools response (values shortened)."""
    def pool(i: int, dex: str, reserve):
        return {"id": f"solana_POOL{i}", "type": "pool",
                "attributes": {"address": f"POOL{i}", "pool_created_at": "2026-12-18T15:48:39Z", "base_token_price_usd": "0.0001",
                               "reserve_in_usd": reserve, "volume_usd": {"h1": "1234.5"},
                               "transactions": {"h1": {"buys": 40, "sells": 12, "buyers": 30, "sellers": 9}}},
                "relationships": {"base_token": {"data": {"id": f"solana_MINT{i}", "type": "token"}},
                                  "quote_token": {"data": {"id": "solana_So11111111111111111111111111111111111111112", "type": "token"}},
                                  "dex": {"data": {"id": dex, "type": "dex"}}}}

    pages = {"1": [pool(1, "pumpswap", "25000.1"), pool(2, "meteora-damm-v2", None)], "2": [pool(3, "pump-fun", "5000")], "3": []}

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": pages[req.url.params["page"]]})

    http = HttpClient("gt", "https://gt.test", IntegrationHealth("gt"), transport=httpx.MockTransport(handler))
    evs = await GeckoTerminalClient(http).new_pool_events(pages=5)
    await http.aclose()
    by = {e.mint: e for e in evs}
    assert set(by) == {"MINT1", "MINT2", "MINT3"}  # stopped at the empty page 3
    a, b, c = by["MINT1"], by["MINT2"], by["MINT3"]
    assert (a.pool_address, a.dex_id, a.graduated, a.liquidity_usd, a.volume_h1_usd, a.txns_h1) == ("POOL1", "pumpswap", True, 25000.1, 1234.5, 52)
    assert a.pair_created_at == datetime(2026, 12, 18, 15, 48, 39, tzinfo=UTC)
    assert b.liquidity_usd is None and b.dex_id == "meteora-damm-v2" and not b.graduated  # unknown reserve stays unknown
    assert c.bonding_status == "CURVE"


@pytest.mark.asyncio
async def test_scan_writes_every_source_to_the_queue(supervisor, market, db):
    from tests.test_new_pool import fresh_pool

    await snipe(supervisor, snipe_profiles=["PUMP_FUN_EARLY_LAUNCH", "NEW_POOL"])
    market.add(fresh_pool())
    la = market.add_launch(new_launch())
    announce(supervisor, la)
    await supervisor.scan_cycle()
    got = await rows(db)
    assert la.mint in got and got[la.mint].source == "pumpportal_create" and got[la.mint].bonding_status == "CURVE"
    assert any("new_pool" in (r.sources or []) for r in got.values())
    assert got[la.mint].status == "TRACKING" and got[la.mint].snapshot_at is not None  # the observation is persisted


@pytest.mark.asyncio
async def test_a_launch_observed_before_a_restart_is_still_evaluated_and_bought_after_it(services, market, db):
    from app.agents.supervisor import Supervisor

    first = Supervisor(services)
    await first.start(run_loops=False)
    await snipe(first)
    la = market.add_launch(new_launch())
    announce(first, la)
    assert (await first.scan_cycle())["entries"] == 0  # only the snapshot
    await first.stop()
    services.pumpportal._events.clear()  # the WebSocket buffer is gone after a restart
    async with db.session() as s:  # the observation window passed while the bot was down
        await s.execute(update(DiscoveredToken).where(DiscoveredToken.mint == la.mint)
                        .values(snapshot_at=datetime.now(UTC) - timedelta(seconds=61)))
    la.sol_bought = 12.0
    market.sync_launch(la)
    second = Supervisor(services)
    await second.start(run_loops=False)
    res = await second.scan_cycle()
    await second.stop()
    assert la.mint in second.launches.launches or res["entries"] == 1
    async with db.session() as s:
        pos = list((await s.execute(select(Position))).scalars())
    assert len(pos) == 1 and pos[0].profile == "PUMP_FUN_EARLY_LAUNCH"
