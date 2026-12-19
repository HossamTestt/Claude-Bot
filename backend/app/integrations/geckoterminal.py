"""GeckoTerminal public API client for Solana pool OHLCV candles (no API key required)."""
from __future__ import annotations

import time
from typing import Any

from datetime import UTC, datetime

from app.engine.discovery import DiscoveryEvent
from app.engine.technicals import Candle
from app.integrations.http import HttpClient, IntegrationError


class GeckoTerminalClient:
    def __init__(self, http: HttpClient) -> None:
        self.http = http
        self.cache_ttl_s = 30.0  # 1-minute candles: re-reading them more often adds nothing
        self._cache: dict[tuple[str, str, int, int], tuple[float, list[Candle]]] = {}
        self._blocked_until = 0.0

    async def ohlcv(self, pair_address: str, timeframe: str = "minute", aggregate: int = 1, limit: int = 60) -> list[Candle]:
        """Fetch OHLCV candles sorted oldest -> newest."""
        if not pair_address:
            return []
        key, now = (pair_address, timeframe, aggregate, limit), time.monotonic()
        hit = self._cache.get(key)
        if hit and now - hit[0] < self.cache_ttl_s:
            return hit[1]
        if now < self._blocked_until:
            raise IntegrationError("geckoterminal", "rate limited, pausing chart requests", 429)
        try:
            data: dict[str, Any] = await self.http.get(
                f"/api/v2/networks/solana/pools/{pair_address}/ohlcv/{timeframe}",
                params={"aggregate": aggregate, "limit": limit},
            )
        except IntegrationError as e:
            if e.status == 429:  # asking again right away only prolongs the block
                self._blocked_until = time.monotonic() + 30
            raise
        raw = (((data or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        candles: list[Candle] = []
        for row in raw:
            if not isinstance(row, (list, tuple)) or len(row) < 6:
                continue
            try:
                candles.append(Candle(
                    t=int(row[0]),
                    o=float(row[1]),
                    h=float(row[2]),
                    l=float(row[3]),
                    c=float(row[4]),
                    v=float(row[5]),
                ))
            except (TypeError, ValueError):
                continue
        candles.sort(key=lambda x: x.t)
        self._cache = {k: v for k, v in self._cache.items() if now - v[0] < self.cache_ttl_s}
        if candles:
            self._cache[key] = (time.monotonic(), candles)
        return candles

    async def new_pool_events(self, pages: int = 1) -> list[DiscoveryEvent]:
        """GET /api/v2/networks/solana/new_pools (newest pools on any Solana DEX: Raydium, Meteora, PumpSwap, Pump.fun curve...).

        Field names follow the live response (attributes.address, pool_created_at, base_token_price_usd, reserve_in_usd,
        volume_usd.h1, transactions.h1.buys/sells; relationships base_token/dex, ids "solana_<address>"). A missing value stays
        None: it is never read as zero. Pages are fetched one by one; a failing page stops the walk, earlier pages are kept."""
        out: list[DiscoveryEvent] = []
        now = datetime.now(UTC)
        for page in range(1, max(1, pages) + 1):
            try:
                data: dict[str, Any] = await self.http.get("/api/v2/networks/solana/new_pools", params={"page": page})
            except Exception:
                if not out:
                    raise
                break
            rows = (data or {}).get("data") or []
            for p in rows:
                rel = p.get("relationships") or {}
                base = (((rel.get("base_token") or {}).get("data") or {}).get("id") or "")
                if not base.startswith("solana_"):
                    continue
                dex = (((rel.get("dex") or {}).get("data") or {}).get("id") or "") or None
                a = p.get("attributes") or {}
                pool = a.get("address") or (str(p.get("id") or "")[len("solana_"):] if str(p.get("id") or "").startswith("solana_") else None)
                tx = ((a.get("transactions") or {}).get("h1") or {})
                buys, sells = _int(tx.get("buys")), _int(tx.get("sells"))
                curve = dex in ("pump-fun", "pumpfun")
                out.append(DiscoveryEvent(
                    mint=base[len("solana_"):], source="new_pool", seen_at=now, pool_address=pool, dex_id=dex,
                    pair_created_at=_dt(a.get("pool_created_at")), bonding_status="CURVE" if curve else None,
                    graduated=dex in ("pumpswap",), price_usd=_float(a.get("base_token_price_usd")),
                    liquidity_usd=_float(a.get("reserve_in_usd")), volume_h1_usd=_float((a.get("volume_usd") or {}).get("h1")),
                    txns_h1=(buys + sells) if buys is not None and sells is not None else None,
                ))
            if not rows:
                break
        return out

    async def new_pools(self, pages: int = 1) -> list[tuple[str, str, str | None]]:
        """Pools created most recently on Solana (any DEX): [(base mint, dex id, created_at iso)], newest first."""
        out: list[tuple[str, str, str | None]] = []
        for page in range(1, pages + 1):
            data: dict[str, Any] = await self.http.get("/api/v2/networks/solana/new_pools", params={"page": page})
            for p in (data or {}).get("data") or []:
                rel = p.get("relationships") or {}
                base = (((rel.get("base_token") or {}).get("data") or {}).get("id") or "")
                dex = (((rel.get("dex") or {}).get("data") or {}).get("id") or "")
                if base.startswith("solana_"):
                    out.append((base[len("solana_"):], dex, (p.get("attributes") or {}).get("pool_created_at")))
        return out


def _float(v: Any) -> float | None:
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _int(v: Any) -> int | None:
    f = _float(v)
    return None if f is None else int(f)


def _dt(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)
