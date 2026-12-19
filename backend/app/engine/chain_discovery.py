"""Persist on-chain discovery hits first, then resolve them into discovery-queue events.

Flow: LogsSubscriber hit -> `ChainEventStore.record` (row RECEIVED, deduplicated by signature/adapter/instruction)
-> `process_pending` fetches the transaction (rate limited), reads the mint / pool -> RESOLVED + DiscoveryQueue.upsert,
or REJECTED (with the reason), or FAILED after `max_attempts`. RECEIVED rows left by a crash are processed after the restart.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.db.models import ChainEvent, DiscoveredToken
from app.db.session import Database
from app.engine.discovery import DiscoveryEvent, DiscoveryQueue
from app.engine.discovery_health import DiscoveryHealth
from app.integrations.solana_logs import ADAPTERS_BY_NAME, LogHit, resolve_from_transaction


class _RateGate:
    def __init__(self, rate: float) -> None:
        self.rate, self.next_at = max(rate, 0.05), 0.0

    async def wait(self) -> None:
        now = time.monotonic()
        if now < self.next_at:
            await asyncio.sleep(self.next_at - now)
        self.next_at = max(now, self.next_at) + 1.0 / self.rate


class ChainEventStore:
    def __init__(self, db: Database, rpc: Any, queue: DiscoveryQueue, health: DiscoveryHealth, rps: float = 2.0, max_attempts: int = 6) -> None:
        self.db, self.rpc, self.queue, self.health = db, rpc, queue, health
        self.gate, self.max_attempts = _RateGate(rps), max_attempts
        self.cooldown_until = 0.0
        self.stats: dict[str, int] = {"recorded": 0, "duplicates": 0, "resolved": 0, "rejected": 0, "failed": 0, "rate_limited": 0}

    def _src(self, adapter: str) -> Any:
        return self.health.source(f"chain:{adapter}", "websocket")

    async def record(self, hits: list[LogHit]) -> int:
        """Store hits (before any processing). Returns how many were new."""
        if not hits:
            return 0
        new = 0
        async with self.db.session() as s:
            sigs = list({h.signature for h in hits})
            existing = {(r.signature, r.adapter, r.instruction) for r in (await s.execute(
                select(ChainEvent.signature, ChainEvent.adapter, ChainEvent.instruction).where(ChainEvent.signature.in_(sigs)))).all()}
            for h in hits:
                key = (h.signature, h.adapter, h.instruction)
                if key in existing:
                    self.stats["duplicates"] += 1
                    self._src(h.adapter).duplicates += 1
                    continue
                existing.add(key)
                s.add(ChainEvent(signature=h.signature, adapter=h.adapter, instruction=h.instruction, slot=h.slot, received_at=h.received_at,
                                 status="RECEIVED", attempts=0))
                new += 1
            try:
                await s.commit()
            except IntegrityError:  # a concurrent insert of the same key: fall back to one by one
                await s.rollback()
                new = 0
                for h in hits:
                    try:
                        async with self.db.session() as s2:
                            s2.add(ChainEvent(signature=h.signature, adapter=h.adapter, instruction=h.instruction, slot=h.slot,
                                              received_at=h.received_at, status="RECEIVED", attempts=0))
                            await s2.commit()
                            new += 1
                    except IntegrityError:
                        self.stats["duplicates"] += 1
        self.stats["recorded"] += new
        return new

    async def process_pending(self, limit: int = 20, now: datetime | None = None) -> dict[str, int]:
        out = {"resolved": 0, "rejected": 0, "failed": 0, "waiting": 0, "rate_limited": 0}
        if time.monotonic() < self.cooldown_until:
            return out
        async with self.db.session() as s:
            rows = list((await s.execute(select(ChainEvent).where(ChainEvent.status == "RECEIVED").order_by(ChainEvent.received_at).limit(limit))).scalars())
        for row in rows:
            adapter = ADAPTERS_BY_NAME.get(row.adapter)
            if adapter is None or row.instruction not in adapter.events:
                await self._finish(row.id, "REJECTED", error="unknown adapter/instruction")
                out["rejected"] += 1
                continue
            await self.gate.wait()
            try:
                tx = await self.rpc.get_transaction(row.signature)
            except Exception as e:  # noqa: BLE001
                txt = str(e)
                limited = "rate limit" in txt.lower() or "429" in txt
                self._src(row.adapter).error(f"getTransaction: {txt[:150]}", rate_limited=limited)
                if limited:
                    self.stats["rate_limited"] += 1
                    out["rate_limited"] += 1
                    self.cooldown_until = time.monotonic() + 10  # back off, keep the row RECEIVED
                    break
                tx = None
            if tx is None:
                if row.attempts + 1 >= self.max_attempts:
                    await self._finish(row.id, "FAILED", error="transaction not available", bump=True)
                    self.stats["failed"] += 1
                    out["failed"] += 1
                else:
                    await self._bump(row.id)
                    out["waiting"] += 1
                continue
            res = resolve_from_transaction(tx, adapter, row.instruction)
            src = self._src(row.adapter)
            if res.mint is None:
                await self._finish(row.id, "REJECTED", error=res.reason, block_time=res.block_time, bump=True)
                src.rejected += 1
                self.stats["rejected"] += 1
                out["rejected"] += 1
                continue
            spec = adapter.events[row.instruction]
            ev = DiscoveryEvent(mint=res.mint, source=adapter.source(spec), seen_at=row.received_at if row.received_at.tzinfo else row.received_at.replace(tzinfo=UTC),
                                pool_address=res.pool, dex_id=adapter.dex_id,
                                pair_created_at=res.block_time if spec.kind in ("pool", "graduation") else None,
                                bonding_status=spec.bonding_status, graduated=spec.graduated)
            await self.queue.upsert([ev])
            await self._finish(row.id, "RESOLVED", mint=res.mint, pool=res.pool, block_time=res.block_time, bump=True)
            src.processed += 1
            self.stats["resolved"] += 1
            out["resolved"] += 1
        return out

    async def _bump(self, row_id: int) -> None:
        async with self.db.session() as s:
            r = await s.get(ChainEvent, row_id)
            if r is not None:
                r.attempts += 1
                await s.commit()

    async def _finish(self, row_id: int, status: str, error: str | None = None, mint: str | None = None, pool: str | None = None,
                      block_time: datetime | None = None, bump: bool = False) -> None:
        async with self.db.session() as s:
            r = await s.get(ChainEvent, row_id)
            if r is None:
                return
            r.status, r.error, r.processed_at = status, error, datetime.now(UTC)
            r.mint, r.pool_address, r.block_time = mint or r.mint, pool or r.pool_address, block_time or r.block_time
            if bump:
                r.attempts += 1
            await s.commit()

    async def backlog(self) -> dict[str, int]:
        async with self.db.session() as s:
            chain = (await s.execute(select(func.count()).select_from(ChainEvent).where(ChainEvent.status == "RECEIVED"))).scalar_one()
            pending = (await s.execute(select(func.count()).select_from(DiscoveredToken).where(DiscoveredToken.status == "PENDING"))).scalar_one()
        self.health.backlog.update({"chain_events_unprocessed": int(chain), "discovery_queue_pending": int(pending)})
        return dict(self.health.backlog)

    async def prune(self, now: datetime, keep_hours: float = 48) -> int:
        cut = now - timedelta(hours=keep_hours)
        async with self.db.session() as s:
            res = await s.execute(delete(ChainEvent).where(ChainEvent.status != "RECEIVED", ChainEvent.received_at < cut))
            await s.commit()
            return int(res.rowcount or 0)

    async def summary(self, since: datetime) -> dict[str, Any]:
        async with self.db.session() as s:
            rows = (await s.execute(select(ChainEvent.adapter, ChainEvent.instruction, ChainEvent.status, func.count())
                                    .where(ChainEvent.received_at >= since).group_by(ChainEvent.adapter, ChainEvent.instruction, ChainEvent.status))).all()
        out: dict[str, dict[str, int]] = {}
        for a, i, st, n in rows:
            out.setdefault(f"{a}:{i}", {})[st] = int(n)
        return out


__all__ = ["ChainEventStore"]
