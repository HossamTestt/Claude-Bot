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
