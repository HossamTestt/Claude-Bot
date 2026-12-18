"""GeckoTerminal public API client for Solana pool OHLCV candles (no API key required)."""
from __future__ import annotations

from typing import Any

from app.engine.technicals import Candle
from app.integrations.http import HttpClient


class GeckoTerminalClient:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    async def ohlcv(self, pair_address: str, timeframe: str = "minute", aggregate: int = 1, limit: int = 60) -> list[Candle]:
        """Fetch OHLCV candles sorted oldest -> newest."""
        if not pair_address:
            return []
        data: dict[str, Any] = await self.http.get(
            f"/api/v2/networks/solana/pools/{pair_address}/ohlcv/{timeframe}",
            params={"aggregate": aggregate, "limit": limit},
        )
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
        return candles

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
