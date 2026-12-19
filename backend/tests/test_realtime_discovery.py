"""Phase 3: on-chain discovery (logsSubscribe), event persistence, source health/alerts, market data validation, exit-route gate.

Transaction fixtures reproduce the structure of real mainnet transactions fetched on 2026-12-18 (same programs, same account
positions, same Anchor discriminators); the network itself is never called here.
"""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import base58
import pytest
from sqlalchemy import select

from app.db.models import ChainEvent, DiscoveredToken, RiskEvent
from app.engine import market_validation as mv
from app.engine.chain_discovery import ChainEventStore
from app.engine.discovery import LAUNCH_SOURCES, DiscoveryQueue
from app.engine.discovery_health import DiscoveryHealth
from app.integrations.solana_logs import (ADAPTERS_BY_NAME, LogHit, LogsSubscriber, anchor_discriminator, own_instructions,
                                          resolve_from_transaction)
from app.schemas.agents import MarketData
from tests.conftest import GOOD

PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMPSWAP = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
DAMM2 = "cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG"
WSOL = "So11111111111111111111111111111111111111112"
MINT = "DUxV8gaHcCv3TgXg9dSc1NDKSA8tcWAj4cptrF66pump"  # a real CreateV2 mint seen live


def ix(program: str, name: str, accounts: list[str]) -> dict:
    return {"programId": program, "accounts": accounts, "data": base58.b58encode(anchor_discriminator(name) + b"\x01" * 16).decode()}


def tx(outer: list[dict], inner: list[dict] | None = None, mints: list[str] | None = None, err=None, nfts: list[str] | None = None) -> dict:
    bal = [{"mint": m, "owner": "x", "uiTokenAmount": {"decimals": 6}} for m in mints or []]
    bal += [{"mint": m, "owner": "x", "uiTokenAmount": {"decimals": 0, "amount": "1"}} for m in nfts or []]
    return {"blockTime": 1797612290, "meta": {"err": err, "innerInstructions": [{"index": 0, "instructions": inner or []}],
                                              "postTokenBalances": bal},
            "transaction": {"message": {"instructions": outer}}}


def accs(n: int, **at: str) -> list[str]:
    a = [f"Acc{i:02d}xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx" for i in range(n)]
    for k, v in at.items():
        a[int(k[1:])] = v
    return a


# ---------------------------------------------------------------- parsing
def test_discriminators_match_the_ones_seen_on_mainnet():
    assert anchor_discriminator("CreateV2").hex() == "d6904cec5f8b31b4"
    assert anchor_discriminator("InitializeV2").hex() == "4399af27da102620"
    assert anchor_discriminator("InitializeWithToken2022").hex() == "25be7ede2c9aab11"


def test_log_lines_are_attributed_to_the_program_that_wrote_them():
    logs = [f"Program {PUMP} invoke [1]", "Program log: Instruction: MigrateV2",
            f"Program {PUMPSWAP} invoke [2]", "Program log: Instruction: CreatePool", f"Program {PUMPSWAP} success",
            "Program log: Instruction: Buy", f"Program {PUMP} success"]
    assert own_instructions(logs, PUMP) == ["MigrateV2", "Buy"]
    assert own_instructions(logs, PUMPSWAP) == ["CreatePool"]  # not reported by the pump subscription


def test_resolve_pump_create_migrate_and_pumpswap_pool():
    pump, swap = ADAPTERS_BY_NAME["pump"], ADAPTERS_BY_NAME["pumpswap"]
    r = resolve_from_transaction(tx([ix(PUMP, "CreateV2", accs(16, a0=MINT, a2="Curve111"))], mints=[MINT]), pump, "CreateV2")
    assert (r.mint, r.curve) == (MINT, "Curve111") and r.block_time is not None
    # CPI: create_v2 called by a wrapper program shows up in the inner instructions
    r = resolve_from_transaction(tx([], inner=[ix(PUMP, "CreateV2", accs(19, a0=MINT))], mints=[MINT]), pump, "CreateV2")
    assert r.mint == MINT
    r = resolve_from_transaction(tx([ix(PUMP, "MigrateV2", accs(29, a2=MINT, a3=WSOL, a10="Pool111"))], mints=[MINT, WSOL]), pump, "MigrateV2")
    assert (r.mint, r.pool) == (MINT, "Pool111")
    r = resolve_from_transaction(tx([], inner=[ix(PUMPSWAP, "CreatePool", accs(18, a0="Pool111", a3=MINT, a4=WSOL))], mints=[MINT, WSOL]), swap, "CreatePool")
    assert (r.mint, r.pool) == (MINT, "Pool111")
    # a pool created as SOL/token (base = WSOL) - seen live: the token is the quote mint
    r = resolve_from_transaction(tx([ix(PUMPSWAP, "CreatePool", accs(18, a0="Pool222", a3=WSOL, a4=MINT))], mints=[WSOL, MINT]), swap, "CreatePool")
    assert (r.mint, r.pool) == (MINT, "Pool222")


def test_meteora_position_nft_is_not_mistaken_for_the_token():
    damm, dbc = ADAPTERS_BY_NAME["meteora_damm2"], ADAPTERS_BY_NAME["meteora_dbc"]
    # live shape: token + WSOL + the LP position NFT (decimals 0, amount 1) all appear in the instruction and the balances
    t = tx([ix(DAMM2, "InitializePoolWithDynamicConfig", accs(21, a1="PosNft111", a9=MINT, a10=WSOL))], mints=[MINT, WSOL], nfts=["PosNft111"])
    assert resolve_from_transaction(t, damm, "InitializePoolWithDynamicConfig").mint == MINT
    m = tx([ix("dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN", "MigrationDammV2", accs(28, a5="PosNft111", a13=MINT, a14=WSOL))],
           mints=[MINT, WSOL], nfts=["PosNft111"])
    assert resolve_from_transaction(m, dbc, "MigrationDammV2").mint == MINT


def test_resolve_refuses_instead_of_guessing():
    pump, damm = ADAPTERS_BY_NAME["pump"], ADAPTERS_BY_NAME["meteora_damm2"]
    assert resolve_from_transaction(tx([ix(PUMP, "CreateV2", accs(16, a0=MINT))], err={"x": 1}), pump, "CreateV2").reason == "transaction failed"
    wrong = resolve_from_transaction(tx([ix(PUMP, "Buy", accs(16, a0=MINT))], mints=[MINT]), pump, "CreateV2")
    assert wrong.mint is None and "discriminator" in wrong.reason
    swapped = resolve_from_transaction(tx([ix(PUMP, "MigrateV2", accs(29, a2=WSOL, a3=WSOL))], mints=[WSOL]), pump, "MigrateV2")
    assert swapped.mint is None and "quote" in swapped.reason
    one = resolve_from_transaction(tx([ix(DAMM2, "InitializePool", accs(22, a8=MINT, a9=WSOL))], mints=[MINT, WSOL]), damm, "InitializePool")
    assert one.mint == MINT  # generic: the single non-quote mint
    two = resolve_from_transaction(tx([ix(DAMM2, "InitializePool", accs(22, a8=MINT, a9="Other1111"))], mints=[MINT, "Other1111"]), damm, "InitializePool")
    assert two.mint is None and "2 candidate" in two.reason


# ---------------------------------------------------------------- WebSocket subscriber
def notif(sub: int, sig: str, logs: list[str], err=None) -> str:
    return json.dumps({"jsonrpc": "2.0", "method": "logsNotification",
                       "params": {"subscription": sub, "result": {"context": {"slot": 5}, "value": {"signature": sig, "err": err, "logs": logs}}}})


class FakeWS:
    def __init__(self, script):
        self.script, self.sent = script, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def send(self, m):
        self.sent.append(json.loads(m))

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        while len(self.sent) < len(ADAPTERS_BY_NAME):
            await asyncio.sleep(0)
        for item in self.script(self.sent):
            yield item


CREATE_LOGS = [f"Program {PUMP} invoke [1]", "Program log: Instruction: CreateV2", f"Program {PUMP} success"]


@pytest.mark.asyncio
async def test_subscriber_subscribes_one_program_each_dedups_and_reconnects():
    health, hits = DiscoveryHealth(alert_after_seconds=0), []

    async def on_hit(batch):
        hits.extend(batch)

    def session(sent):
        assert all(len(m["params"][0]["mentions"]) == 1 for m in sent)  # the node accepts one pubkey per filter
        yield json.dumps({"jsonrpc": "2.0", "result": 11, "id": 1})  # pump confirmed
        yield json.dumps({"jsonrpc": "2.0", "error": {"code": -32602, "message": "rate limit"}, "id": 2})
        yield notif(11, "SIG1", CREATE_LOGS)
        yield notif(11, "SIG1", CREATE_LOGS)  # duplicate delivery
        yield notif(11, "SIG2", CREATE_LOGS, err={"InstructionError": [0, 1]})  # failed tx: ignored
        yield notif(11, "SIG3", [f"Program {PUMP} invoke [1]", "Program log: Instruction: Buy", f"Program {PUMP} success"])

    sessions = []

    def connect(url):
        sessions.append(url)
        return FakeWS(session)

    sub = LogsSubscriber("wss://example.invalid/?api-key=SECRET", health, on_hit, connect=connect, max_backoff=0.01)
    await sub.run(max_sessions=2)
    assert len(sessions) == 2  # dropped by the server -> reconnected
    assert [h.signature for h in hits] == ["SIG1"]  # the second session's SIG1 is a duplicate too
    pump = health.sources["chain:pump"]
    assert pump.duplicates == 3 and pump.reconnects == 1 and pump.events_total == 8
    assert health.sources["chain:pumpswap"].rate_limit_errors == 2  # subscription refused twice
    assert "SECRET" not in (pump.last_error or "")


# ---------------------------------------------------------------- persistence + resolution
class FakeRpc:
    def __init__(self, txs=None, raise_=None):
        self.txs, self.raise_, self.calls = txs or {}, raise_, 0

    async def get_transaction(self, sig):
        self.calls += 1
        if self.raise_:
            raise self.raise_
        return self.txs.get(sig)


def hit(sig: str, adapter="pump", instr="CreateV2") -> LogHit:
    return LogHit(adapter, instr, sig, 1, datetime.now(UTC))


@pytest.mark.asyncio
async def test_events_are_stored_before_processing_and_survive_a_restart(db):
    health, queue = DiscoveryHealth(), DiscoveryQueue(db)
    store = ChainEventStore(db, FakeRpc(), queue, health, rps=1000)
    assert await store.record([hit("A"), hit("A"), hit("B")]) == 2  # stored, deduplicated
    assert await store.record([hit("A")]) == 0
    async with db.session() as s:
        assert [r.status for r in (await s.execute(select(ChainEvent))).scalars()] == ["RECEIVED", "RECEIVED"]
    # "restart": a new store with a working RPC processes what the old one left
    txs = {"A": tx([ix(PUMP, "CreateV2", accs(16, a0=MINT))], mints=[MINT]), "B": tx([ix(PUMP, "Buy", accs(16))])}
    store2 = ChainEventStore(db, FakeRpc(txs), queue, health, rps=1000)
    out = await store2.process_pending()
    assert out["resolved"] == 1 and out["rejected"] == 1
    async with db.session() as s:
        row = (await s.execute(select(DiscoveredToken).where(DiscoveredToken.mint == MINT))).scalar_one()
        evs = {e.signature: e for e in (await s.execute(select(ChainEvent))).scalars()}
    assert row.source == "chain_pump_launch" and row.source in LAUNCH_SOURCES and row.bonding_status == "CURVE"
    assert evs["A"].status == "RESOLVED" and evs["B"].status == "REJECTED" and "discriminator" in evs["B"].error
    assert health.sources["chain:pump"].processed == 1 and health.sources["chain:pump"].rejected == 1


@pytest.mark.asyncio
async def test_rate_limits_back_off_and_unavailable_transactions_fail_after_retries(db):
    from app.integrations.solana_rpc import RpcError

    health, queue = DiscoveryHealth(), DiscoveryQueue(db)
    limited = ChainEventStore(db, FakeRpc(raise_=RpcError("getTransaction: all RPC endpoints failed: ['rate limited: 429']")), queue, health, rps=1000)
    await limited.record([hit("C")])
    out = await limited.process_pending()
    assert out["rate_limited"] == 1 and health.sources["chain:pump"].rate_limit_errors == 1
    assert (await limited.process_pending())["rate_limited"] == 0  # cooling down: no call at all
    async with db.session() as s:
        assert (await s.execute(select(ChainEvent.status))).scalar_one() == "RECEIVED"  # kept for later
    gone = ChainEventStore(db, FakeRpc(), queue, health, rps=1000, max_attempts=2)
    await gone.process_pending()
    await gone.process_pending()
    async with db.session() as s:
        assert (await s.execute(select(ChainEvent.status))).scalar_one() == "FAILED"


@pytest.mark.asyncio
async def test_a_launch_found_on_chain_reaches_the_launch_tracker(supervisor, db):
    from app.engine.discovery import DiscoveryEvent

    await supervisor.svc.config.update_trading({"strategy": "SNIPE"}, "test")
    await supervisor.launch_cycle()  # first cycle (restore) done
    await supervisor.svc.scout.queue.upsert([DiscoveryEvent(mint=MINT, source="chain_pump_launch", seen_at=datetime.now(UTC), bonding_status="CURVE")])
    await supervisor.launch_cycle()
    assert MINT in supervisor.launches.launches


# ---------------------------------------------------------------- health + alerts
def test_health_alerts_once_per_outage_and_once_when_restored():
    h = DiscoveryHealth(alert_after_seconds=60, poll_stale_minutes=10)
    ws = h.source("chain:pump", "websocket")
    t0 = datetime(2026, 12, 19, tzinfo=UTC)
    ws.on_connect(t0)
    ws.event(t0, n=3)
    assert ws.events_per_minute(t0) == 3 and h.alerts(t0) == []
    ws.on_disconnect("closed", now=t0 + timedelta(seconds=10))
    assert h.alerts(t0 + timedelta(seconds=30)) == []  # not yet: short drops are normal
    down = h.alerts(t0 + timedelta(seconds=80))
    assert [a["state"] for a in down] == ["down"] and h.alerts(t0 + timedelta(seconds=90)) == []
    ws.on_connect(t0 + timedelta(seconds=100))
    assert [a["state"] for a in h.alerts(t0 + timedelta(seconds=101))] == ["restored"] and ws.reconnects == 1
    poll = h.source("geckoterminal_new_pools", "poll")
    poll.success(t0)
    assert h.alerts(t0 + timedelta(minutes=5)) == []
    assert [a["source"] for a in h.alerts(t0 + timedelta(minutes=11))] == ["geckoterminal_new_pools"]  # stale poll source


@pytest.mark.asyncio
async def test_a_disconnected_source_raises_a_risk_event_and_a_notification(supervisor, db):
    sent = []
    supervisor.notifier = type("N", (), {"notify": lambda self, t: sent.append(t)})()
    src = supervisor.svc.discovery_health.source("chain:pump", "websocket")
    supervisor.svc.discovery_health.alert_after = timedelta(0)
    src.on_connect()
    src.on_disconnect("ConnectionClosedError: 1002")
    await supervisor.discovery_watch(datetime.now(UTC))
    async with db.session() as s:
        ev = (await s.execute(select(RiskEvent).where(RiskEvent.kind == "DISCOVERY_SOURCE_DOWN"))).scalar_one()
    assert "chain:pump" in ev.message and any("chain:pump" in t for t in sent)
    status = supervisor.status()["discovery_health"]
    assert "chain:pump" in status["down"] and "chain_events_unprocessed" in status["backlog"]


# ---------------------------------------------------------------- market data validation
def md(**kw) -> MarketData:
    base = dict(source="dexscreener", fetched_at=datetime.now(UTC), price_usd=1.0, liquidity_usd=50_000, volume_h1=10_000, buys_h1=60,
                sells_h1=40, pair_created_at=datetime.now(UTC) - timedelta(minutes=30), dex_id="pumpswap")
    base.update(kw)
    return MarketData(**base)


def test_validation_compares_sources_and_never_turns_missing_into_zero():
    now = datetime.now(UTC)
    row = DiscoveredToken(mint=GOOD, source="new_pool", sources=["new_pool", "chain_pumpswap_pool"], price_usd=1.5, liquidity_usd=None,
                          volume_h1_usd=11_000, txns_h1=95, pair_created_at=now - timedelta(minutes=31), bonding_status="CURVE", graduated=False)
    v = mv.validate(md(), row, now)
    assert v["price_usd"]["status"] == "divergent" and v["price_usd"]["divergence_pct"] == pytest.approx(33.33, abs=0.01)
    assert v["liquidity_usd"]["status"] == "single_source" and v["liquidity_usd"]["values"]["geckoterminal"] is None
    assert v["volume_h1_usd"]["status"] == "consistent" and v["txns_h1"]["status"] == "consistent"
    assert v["pool_age"] == {"status": "consistent", "gap_seconds": 60, "reference": "chain"}
    assert v["bonding_curve"]["status"] == "divergent"  # queue says curve, DexScreener says a DEX pool
    nothing = mv.validate(md(price_usd=None, liquidity_usd=None, volume_h1=None, buys_h1=None, pair_created_at=None), None, now)
    assert nothing["price_usd"]["status"] == "missing" and nothing["txns_h1"]["status"] == "missing" and nothing["pool_age"]["status"] == "missing"
    assert mv.round_trip(1_000_000, 500, None) == {"status": "no_sell_route", "executable_sell": False}
    assert mv.round_trip(1_000_000, 500, 940_000)["round_trip_cost_pct"] == pytest.approx(6.0)


@pytest.mark.asyncio
async def test_dex_entry_needs_an_executable_sell_route(supervisor, market, db):
    from tests.test_snipe import _snipe, risky

    market.add(risky())
    market.no_sell_route.add(GOOD)
    await _snipe(supervisor)
    assert (await supervisor.scan_cycle())["entries"] == 0
    async with db.session() as s:
        row = (await s.execute(select(DiscoveredToken).where(DiscoveredToken.mint == GOOD))).scalar_one_or_none()
    assert row is not None and row.validation["exit_route"]["status"] == "no_sell_route"
    assert row.validation["market"]["price_usd"]["status"] in ("single_source", "consistent")


@pytest.mark.asyncio
async def test_dex_entry_with_a_sell_route_records_its_round_trip_cost(supervisor, market, db):
    from tests.test_snipe import _snipe, risky

    market.add(risky())
    await _snipe(supervisor)
    assert (await supervisor.scan_cycle())["entries"] == 1
    async with db.session() as s:
        row = (await s.execute(select(DiscoveredToken).where(DiscoveredToken.mint == GOOD))).scalar_one()
    assert row.validation["exit_route"]["executable_sell"] is True and 0 < row.validation["exit_route"]["round_trip_cost_pct"] < 2
