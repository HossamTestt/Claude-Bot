"""Persistent discovery queue (Phase 2).

Every source (PumpPortal launch/migration stream, GeckoTerminal new pools, DexScreener boosts/profiles, your picks) reports
tokens as DiscoveryEvent. The queue deduplicates by mint, remembers every source that reported a token, and survives
restarts, so a launch seen a minute before a crash is still observed afterwards and a graduated pool is not forgotten.

The queue only says WHAT to look at. Whether a token is traded is decided later by the profile filters, security checks,
scoring and the risk manager, all of which run on fresh data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.db.models import DiscoveredToken
from app.db.session import Database

ACTIVE = ("PENDING", "TRACKING", "EVALUATED")
LAUNCH_SOURCES = ("pumpportal_create", "chain_pump_launch")
DEX_SOURCES = ("pumpportal_migrate", "new_pool", "chain_pump_graduation", "chain_pumpswap_pool", "chain_meteora_damm2_pool",
               "chain_meteora_dbc_graduation")


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _iso(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return _aware(v)
    if not v:
        return None
    try:
        return _aware(datetime.fromisoformat(str(v).replace("Z", "+00:00")))
    except ValueError:
        return None


@dataclass
class DiscoveryEvent:
    mint: str
    source: str
    seen_at: datetime
    symbol: str | None = None
    name: str | None = None
    pool_address: str | None = None
    dex_id: str | None = None
    pair_created_at: datetime | None = None
    bonding_status: str | None = None  # CURVE | COMPLETE
    graduated: bool = False
    creator: str | None = None
    price_usd: float | None = None
    liquidity_usd: float | None = None
    volume_h1_usd: float | None = None
    txns_h1: int | None = None


def from_pumpportal(ev: dict[str, Any]) -> DiscoveryEvent | None:
    """A normalised PumpPortal event (integrations/pumpportal.parse_pumpportal_event)."""
    mint = ev.get("mint")
    if not mint:
        return None
    migrate = ev.get("tx_type") == "migrate"
    return DiscoveryEvent(mint=mint, source=ev.get("source") or ("pumpportal_migrate" if migrate else "pumpportal_create"),
                          seen_at=_iso(ev.get("received_at")) or datetime.now(UTC), symbol=ev.get("symbol"), name=ev.get("name"),
                          dex_id=None if not migrate else (ev.get("pool") or None),
                          bonding_status="COMPLETE" if migrate else "CURVE", graduated=migrate,
                          creator=None if migrate else ev.get("trader"))


class DiscoveryQueue:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.stats: dict[str, Any] = {"new": 0, "duplicates": 0, "by_source": {}}

    async def upsert(self, events: list[DiscoveryEvent]) -> int:
        """Insert unseen mints, merge new information into known ones. Returns how many were new."""
        if not events:
            return 0
        for attempt in range(3):
            try:
                new, dups = await self._upsert_once(events)
                break
            except IntegrityError:  # another loop inserted one of these mints meanwhile: read again and merge
                if attempt == 2:
                    raise
        src = self.stats["by_source"]
        for ev in events:
            src[ev.source] = src.get(ev.source, 0) + 1
        self.stats["new"] += new
        self.stats["duplicates"] += dups
        return new

    async def _upsert_once(self, events: list[DiscoveryEvent]) -> tuple[int, int]:
        merged: dict[str, DiscoveryEvent] = {}
        for ev in events:  # the same mint twice in one batch: keep the first, merge the rest below
            merged.setdefault(ev.mint, ev)
        new = dups = 0
        async with self.db.session() as s:
            rows = {r.mint: r for r in (await s.execute(select(DiscoveredToken).where(DiscoveredToken.mint.in_(list(merged))))).scalars()}
            for ev in events:
                row = rows.get(ev.mint)
                if row is None:
                    row = DiscoveredToken(mint=ev.mint, source=ev.source, sources=[ev.source], symbol=ev.symbol, name=ev.name,
                                          pool_address=ev.pool_address, dex_id=ev.dex_id, discovered_at=ev.seen_at, last_seen_at=ev.seen_at,
                                          pair_created_at=ev.pair_created_at, bonding_status=ev.bonding_status, graduated=ev.graduated,
                                          creator=ev.creator, price_usd=ev.price_usd, liquidity_usd=ev.liquidity_usd,
                                          volume_h1_usd=ev.volume_h1_usd, txns_h1=ev.txns_h1, status="PENDING", attempts=0, evaluations=0)
                    s.add(row)
                    rows[ev.mint] = row
                    new += 1
                    continue
                dups += 1
                if ev.source not in (row.sources or []):
                    row.sources = [*(row.sources or []), ev.source]
                row.last_seen_at = max(_aware(row.last_seen_at) or ev.seen_at, ev.seen_at)
                for attr in ("symbol", "name", "pool_address", "dex_id", "pair_created_at", "creator"):
                    if getattr(row, attr) is None and getattr(ev, attr) is not None:
                        setattr(row, attr, getattr(ev, attr))
                for attr in ("price_usd", "liquidity_usd", "volume_h1_usd", "txns_h1"):  # latest market numbers win
                    if getattr(ev, attr) is not None:
                        setattr(row, attr, getattr(ev, attr))
                if ev.graduated and not row.graduated:  # migration detected: a different profile now owns the token
                    row.graduated, row.bonding_status = True, "COMPLETE"
                    if row.status in ("DONE", "EXPIRED"):
                        row.status, row.note = "PENDING", "graduated from the bonding curve"
                elif ev.bonding_status and not row.bonding_status:
                    row.bonding_status = ev.bonding_status
        return new, dups

    async def rows(self, mints: list[str]) -> dict[str, DiscoveredToken]:
        if not mints:
            return {}
        async with self.db.session() as s:
            return {r.mint: r for r in (await s.execute(select(DiscoveredToken).where(DiscoveredToken.mint.in_(mints)))).scalars()}

    async def save_validation(self, results: dict[str, dict[str, Any]]) -> None:
        if not results:
            return
        async with self.db.session() as s:
            for r in (await s.execute(select(DiscoveredToken).where(DiscoveredToken.mint.in_(list(results))))).scalars():
                r.validation = {**(r.validation or {}), **results[r.mint]}
            await s.commit()

    async def launches(self, now: datetime, max_age_minutes: float, limit: int) -> list[DiscoveredToken]:
        """Bonding-curve launches still worth observing (restores the launch tracker after a restart)."""
        cut = now - timedelta(minutes=max_age_minutes)
        async with self.db.session() as s:
            q = (select(DiscoveredToken).where(DiscoveredToken.source.in_(LAUNCH_SOURCES), DiscoveredToken.status.in_(("PENDING", "TRACKING")),
                                               DiscoveredToken.graduated.is_(False), DiscoveredToken.discovered_at >= cut)
                 .order_by(DiscoveredToken.discovered_at.desc()).limit(limit))
            return list((await s.execute(q)).scalars())

    async def dex_backlog(self, now: datetime, max_age_minutes: float, limit: int) -> list[str]:
        """Graduated tokens / new pools not evaluated yet (a restart does not lose them)."""
        cut = now - timedelta(minutes=max_age_minutes)
        async with self.db.session() as s:
            q = (select(DiscoveredToken.mint)
                 .where(DiscoveredToken.status == "PENDING", DiscoveredToken.last_seen_at >= cut, DiscoveredToken.attempts < 3,
                        (DiscoveredToken.graduated.is_(True)) | (DiscoveredToken.source.in_(DEX_SOURCES)))
                 .order_by(DiscoveredToken.last_seen_at.desc()).limit(limit))
            return list((await s.execute(q)).scalars())

    async def save_launch_state(self, states: list[dict[str, Any]]) -> None:
        """Persist the launch tracker (snapshot, evaluation time, attempts, done) so an observation survives a restart."""
        if not states:
            return
        async with self.db.session() as s:
            rows = {r.mint: r for r in (await s.execute(select(DiscoveredToken).where(DiscoveredToken.mint.in_([x["mint"] for x in states])))).scalars()}
            for st in states:
                row = rows.get(st["mint"])
                if row is None:
                    continue
                row.snapshot_price_sol, row.snapshot_at = st.get("snapshot_price_sol"), st.get("snapshot_at")
                row.last_eval_at, row.evaluations, row.attempts = st.get("last_eval_at"), st.get("evaluations", 0), st.get("attempts", 0)
                if st.get("done"):
                    row.status, row.note = "DONE", (st.get("note") or row.note)
                elif row.status == "PENDING" and st.get("snapshot_at"):
                    row.status = "TRACKING"

    async def no_market_data(self, mints: list[str]) -> None:
        """Offered again but no DEX market data yet: count it; after 3 tries it leaves the backlog (a new event revives it)."""
        if not mints:
            return
        async with self.db.session() as s:
            await s.execute(update(DiscoveredToken).where(DiscoveredToken.mint.in_(mints), DiscoveredToken.status == "PENDING")
                            .values(attempts=DiscoveredToken.attempts + 1, note="no DEX market data yet"))

    async def mark(self, mints: list[str], status: str, note: str | None = None, now: datetime | None = None) -> None:
        if not mints:
            return
        now = now or datetime.now(UTC)
        async with self.db.session() as s:
            values: dict[str, Any] = {"status": status, "last_eval_at": now}
            if note:
                values["note"] = note[:500]
            await s.execute(update(DiscoveredToken).where(DiscoveredToken.mint.in_(mints), DiscoveredToken.status.in_(ACTIVE)).values(**values))

    async def expire(self, now: datetime, max_age_minutes: float) -> int:
        cut = now - timedelta(minutes=max_age_minutes)
        async with self.db.session() as s:
            res = await s.execute(update(DiscoveredToken).where(DiscoveredToken.status.in_(ACTIVE), DiscoveredToken.last_seen_at < cut)
                                  .values(status="EXPIRED"))
            return int(res.rowcount or 0)

    async def summary(self) -> dict[str, Any]:
        from sqlalchemy import func

        async with self.db.session() as s:
            rows = (await s.execute(select(DiscoveredToken.status, func.count()).group_by(DiscoveredToken.status))).all()
        return {"by_status": {k: int(v) for k, v in rows}, **self.stats}
