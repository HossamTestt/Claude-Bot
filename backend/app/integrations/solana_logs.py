"""Real-time on-chain discovery: Solana `logsSubscribe` per DEX / launchpad program.

What was verified, and how (2026-12-18):
- Program IDs: Pump.fun 6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P and PumpSwap pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA
  from the top-level "address" of the official IDLs (github.com/pump-fun/pump-public-docs, idl/pump.json, idl/pump_amm.json).
  Raydium and Meteora IDs from their official docs (see DISCOVERY_ENGINE.md).
- Subscription format: the Solana docs pages could not be read (HTTP 429), so the format was verified against the live
  mainnet endpoint: `{"method":"logsSubscribe","params":[{"mentions":[<one pubkey>]},{"commitment":"confirmed"}]}` returns
  `{"result":<subscription id>,"id":..}`; notifications are `logsNotification` with params.result.context.slot and
  params.result.value.{signature,err,logs}. A filter with TWO pubkeys is refused ("Only 1 address supported"), so one
  subscription per program is used.
- Instruction names come from each program's own log lines (Anchor's "Program log: Instruction: <Name>"), attributed to the
  program by following the "Program <id> invoke [n]" / "Program <id> success" frames (a transaction's logs mix programs).
  Only names actually observed live for pool / token creation are enabled (see ADAPTERS).
- Account positions: verified against real transactions fetched with getTransaction(jsonParsed, maxSupportedTransactionVersion 1),
  matching the instruction by its Anchor discriminator sha256("global:<snake_name>")[:8]. Pump/PumpSwap positions also match
  the official IDL account order.

What is NOT covered (no guessing): Raydium AMM v4 / CPMM / CLMM and Meteora DLMM / DAMM v1 pool creation (no creation was
observed live, so the instruction names could not be verified); there is no on-chain backfill of a disconnection gap
(GeckoTerminal/DexScreener/PumpPortal polling covers it). Not every Solana token can be discovered this way.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import random
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import base58
import websockets

from app.engine.discovery_health import DiscoveryHealth

log = logging.getLogger(__name__)

WSOL = "So11111111111111111111111111111111111111112"
QUOTE_MINTS = {WSOL, "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"}  # SOL, USDC, USDT


@dataclass(frozen=True)
class EventSpec:
    kind: str  # launch | graduation | pool
    mint_index: int | None = None  # account position of the new token's mint (None = generic: from token balances)
    alt_mint_index: int | None = None  # used when mint_index holds a quote token (e.g. a PumpSwap pool created as SOL/token)
    pool_index: int | None = None
    curve_index: int | None = None
    bonding_status: str | None = None
    graduated: bool = False
    evidence: str = ""


@dataclass(frozen=True)
class ProgramAdapter:
    name: str
    program_id: str
    dex_id: str
    events: dict[str, EventSpec]
    source_prefix: str = "chain"

    def source(self, spec: EventSpec) -> str:
        return f"chain_{self.name}_{spec.kind}"


ADAPTERS: tuple[ProgramAdapter, ...] = (
    ProgramAdapter("pump", "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P", "pumpfun", {
        "CreateV2": EventSpec("launch", mint_index=0, curve_index=2, bonding_status="CURVE", evidence="live log + tx; IDL create_v2 (summary)"),
        "Create": EventSpec("launch", mint_index=0, curve_index=2, bonding_status="CURVE", evidence="IDL create (verbatim); not seen live"),
        "MigrateV2": EventSpec("graduation", mint_index=2, pool_index=10, bonding_status="COMPLETE", graduated=True, evidence="live log + tx; IDL migrate_v2"),
        "Migrate": EventSpec("graduation", mint_index=2, pool_index=9, bonding_status="COMPLETE", graduated=True, evidence="IDL migrate (verbatim); not seen live"),
    }),
    ProgramAdapter("pumpswap", "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA", "pumpswap", {
        "CreatePool": EventSpec("pool", mint_index=3, alt_mint_index=4, pool_index=0, bonding_status="COMPLETE", graduated=True,
                                evidence="live log + txs; IDL create_pool (base_mint 3, quote_mint 4; SOL-based pools seen live)"),
    }),
    ProgramAdapter("meteora_damm2", "cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG", "meteora-damm-v2", {
        n: EventSpec("pool", evidence="live log + tx (mint from token balances)")
        for n in ("InitializePool", "InitializeCustomizablePool", "InitializePoolWithDynamicConfig")
    }),
    ProgramAdapter("meteora_dbc", "dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN", "meteora-dbc", {
        "MigrationDammV2": EventSpec("graduation", graduated=True, bonding_status="COMPLETE", evidence="live log + tx (mint from token balances)"),
    }),
    ProgramAdapter("raydium_launchlab", "LanMV9sAd7wArD4vJFi2qDdfnVhFxYSUg6eADduJ3uj", "raydium-launchlab", {
        n: EventSpec("launch", mint_index=6, bonding_status="CURVE", evidence="live log + 3 txs (account 6)")
        for n in ("InitializeV2", "InitializeWithToken2022")
    }),
)

_INVOKE = re.compile(r"^Program (\w+) invoke \[\d+\]$")
_END = re.compile(r"^Program (\w+) (?:success|failed)")


def own_instructions(logs: list[str], program_id: str) -> list[str]:
    """Anchor instruction names logged by `program_id` itself (not by programs it calls or that call it)."""
    stack: list[str] = []
    out: list[str] = []
    for line in logs or []:
        m = _INVOKE.match(line)
        if m:
            stack.append(m.group(1))
            continue
        if _END.match(line):
            if stack:
                stack.pop()
            continue
        if stack and stack[-1] == program_id and line.startswith("Program log: Instruction: "):
            out.append(line[len("Program log: Instruction: "):].strip())
    return out


def snake(name: str) -> str:
    """Anchor's instruction name from the logged CamelCase name (checked against live discriminators:
    CreateV2 -> create_v2, InitializeWithToken2022 -> initialize_with_token_2022)."""
    return re.sub(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[0-9])(?=[A-Z])", "_", name).lower()


def anchor_discriminator(instruction: str) -> bytes:
    return hashlib.sha256(f"global:{snake(instruction)}".encode()).digest()[:8]


def _decode(data: str) -> bytes:
    try:
        return base58.b58decode(data)
    except Exception:  # noqa: BLE001
        try:
            return base64.b64decode(data)
        except Exception:  # noqa: BLE001
            return b""


@dataclass
class ResolvedEvent:
    mint: str | None
    pool: str | None = None
    curve: str | None = None
    block_time: datetime | None = None
    reason: str | None = None  # why nothing usable was found


def resolve_from_transaction(tx: dict[str, Any], adapter: ProgramAdapter, instruction: str) -> ResolvedEvent:
    """Find the program's instruction (outer or CPI) by discriminator and read the accounts."""
    spec = adapter.events[instruction]
    meta = tx.get("meta") or {}
    if meta.get("err") is not None:
        return ResolvedEvent(None, reason="transaction failed")
    msg = (tx.get("transaction") or {}).get("message") or {}
    ixs = list(msg.get("instructions") or []) + [i for g in (meta.get("innerInstructions") or []) for i in g.get("instructions") or []]
    disc = anchor_discriminator(instruction)
    matches = [i for i in ixs if i.get("programId") == adapter.program_id and _decode(i.get("data") or "")[:8] == disc]
    bt = tx.get("blockTime")
    block_time = datetime.fromtimestamp(bt, UTC) if isinstance(bt, int | float) else None
    if not matches:
        return ResolvedEvent(None, block_time=block_time, reason=f"no {instruction} instruction with the expected discriminator")
    accs: list[str] = list(matches[0].get("accounts") or [])
    balances = [b for b in (meta.get("postTokenBalances") or []) if b.get("mint")]
    balance_mints = {b["mint"] for b in balances}
    nft_mints = {b["mint"] for b in balances if ((b.get("uiTokenAmount") or {}).get("decimals")) == 0}  # LP position NFTs (seen live)

    def at(i: int | None) -> str | None:
        return accs[i] if i is not None and 0 <= i < len(accs) else None

    if spec.mint_index is not None:
        mint = at(spec.mint_index)
        if mint in QUOTE_MINTS and spec.alt_mint_index is not None:
            mint = at(spec.alt_mint_index)
        if mint is None:
            return ResolvedEvent(None, block_time=block_time, reason=f"instruction has only {len(accs)} accounts")
        if mint in QUOTE_MINTS:
            return ResolvedEvent(None, block_time=block_time, reason="mint position holds a quote token (layout changed?)")
        if balance_mints and mint not in balance_mints:
            return ResolvedEvent(None, block_time=block_time, reason="mint not among the transaction's token balances (layout changed?)")
        return ResolvedEvent(mint, pool=at(spec.pool_index), curve=at(spec.curve_index), block_time=block_time)
    # generic: the non-quote mint(s) that are both instruction accounts and moved in the transaction
    cands = sorted(m for m in balance_mints if m in accs and m not in QUOTE_MINTS and m not in nft_mints)
    if len(cands) != 1:
        return ResolvedEvent(None, block_time=block_time, reason=f"{len(cands)} candidate mints (need exactly one non-quote mint)")
    return ResolvedEvent(cands[0], block_time=block_time)


@dataclass
class LogHit:
    adapter: str
    instruction: str
    signature: str
    slot: int | None
    received_at: datetime


class _Dedup:
    def __init__(self, size: int = 50_000) -> None:
        self.size, self.items = size, OrderedDict[tuple[str, str, str], None]()

    def seen(self, key: tuple[str, str, str]) -> bool:
        if key in self.items:
            self.items.move_to_end(key)
            return True
        self.items[key] = None
        if len(self.items) > self.size:
            self.items.popitem(last=False)
        return False


class LogsSubscriber:
    """One WebSocket, one logsSubscribe per adapter. Reconnects with exponential backoff and jitter.

    Each matching instruction becomes a LogHit handed to `on_hit` (which persists it BEFORE anything else happens).
    Health is reported per adapter (`chain:<name>`) into DiscoveryHealth.
    """

    def __init__(self, ws_url: str, health: DiscoveryHealth, on_hit: Callable[[list[LogHit]], Awaitable[None]],
                 adapters: tuple[ProgramAdapter, ...] = ADAPTERS, connect: Callable[..., Any] | None = None,
                 commitment: str = "confirmed", max_backoff: float = 60.0) -> None:
        self.ws_url, self.health, self.on_hit, self.adapters = ws_url, health, on_hit, adapters
        self.commitment, self.max_backoff = commitment, max_backoff
        self._connect = connect or (lambda url: websockets.connect(url, max_size=2**23, ping_interval=20, ping_timeout=20, open_timeout=15))
        self._stopping = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._dedup = _Dedup()
        self.sources = {a.name: health.source(f"chain:{a.name}", "websocket", f"logsSubscribe {a.program_id[:8]}… ({a.dex_id})") for a in adapters}
        self.messages = 0

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stopping.clear()
            self._task = asyncio.create_task(self.run(), name="solana-logs-ws")

    async def stop(self) -> None:
        self._stopping.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None

    def _down(self, err: str, rate_limited: bool = False) -> None:
        for s in self.sources.values():
            s.on_disconnect()
            s.error(err, rate_limited=rate_limited)

    async def run(self, max_sessions: int | None = None) -> None:
        backoff, sessions = 1.0, 0
        while not self._stopping.is_set() and (max_sessions is None or sessions < max_sessions):
            sessions += 1
            try:
                async with self._connect(self.ws_url) as ws:
                    await self._session(ws)
                    backoff = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                txt = f"{type(e).__name__}: {e}".replace(self.ws_url, "<ws-url>")[:200]  # the URL may carry a provider API key
                self._down(txt, rate_limited="429" in txt)
                backoff = min(self.max_backoff, backoff * (4 if "429" in txt else 2))
            if self._stopping.is_set() or (max_sessions is not None and sessions >= max_sessions):
                break
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), timeout=backoff * (0.8 + 0.4 * random.random()))

    async def _session(self, ws: Any) -> None:
        by_id: dict[int, ProgramAdapter] = {}
        for i, a in enumerate(self.adapters, start=1):
            by_id[i] = a
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": i, "method": "logsSubscribe",
                                      "params": [{"mentions": [a.program_id]}, {"commitment": self.commitment}]}))
        subs: dict[int, ProgramAdapter] = {}
        batch: list[LogHit] = []
        last_flush = time.monotonic()
        async for raw in ws:
            if self._stopping.is_set():
                break
            self.messages += 1
            try:
                m = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if "id" in m and m.get("id") in by_id:
                a = by_id[m["id"]]
                if "result" in m:
                    subs[int(m["result"])] = a
                    self.sources[a.name].on_connect()
                else:
                    err = str(m.get("error"))[:200]
                    self.sources[a.name].error(f"subscribe refused: {err}", rate_limited="429" in err or "rate" in err.lower())
                continue
            if m.get("method") != "logsNotification":
                continue
            p = m.get("params") or {}
            a = subs.get(p.get("subscription"))
            if a is None:
                continue
            res = p.get("result") or {}
            v = res.get("value") or {}
            src = self.sources[a.name]
            src.event()
            if v.get("err") is not None:
                continue
            now = datetime.now(UTC)
            for name in own_instructions(v.get("logs") or [], a.program_id):
                if name not in a.events:
                    continue
                key = (v.get("signature") or "", a.name, name)
                if self._dedup.seen(key):
                    src.duplicates += 1
                    continue
                batch.append(LogHit(a.name, name, key[0], (res.get("context") or {}).get("slot"), now))
            if batch and (len(batch) >= 20 or time.monotonic() - last_flush > 0.5):
                await self.on_hit(batch)
                batch, last_flush = [], time.monotonic()
        if batch:
            await self.on_hit(batch)
        raise ConnectionError("WebSocket closed by the server")


@dataclass
class _Bucket:
    rate: float
    capacity: float = 2.0
    tokens: float = field(default=2.0)
    at: float = field(default_factory=time.monotonic)

    async def take(self) -> None:
        while True:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.at) * self.rate)
            self.at = now
            if self.tokens >= 1:
                self.tokens -= 1
                return
            await asyncio.sleep((1 - self.tokens) / self.rate)


ADAPTERS_BY_NAME = {a.name: a for a in ADAPTERS}

__all__ = ["ADAPTERS", "ADAPTERS_BY_NAME", "EventSpec", "LogHit", "LogsSubscriber", "ProgramAdapter", "QUOTE_MINTS", "ResolvedEvent",
           "anchor_discriminator", "own_instructions", "resolve_from_transaction", "snake"]
