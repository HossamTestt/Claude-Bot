"""DexScreener adapter (public API, no key). Verified endpoints 2026-12-17:
GET /token-profiles/latest/v1, GET /token-boosts/latest/v1, GET /tokens/v1/{chain}/{a,b,...} (≤30)."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.integrations.http import HttpClient, IntegrationError
from app.schemas.agents import MarketData

SOL_MINT = "So11111111111111111111111111111111111111112"
STABLE_QUOTES = {"SOL", "WSOL", "USDC", "USDT"}


def _f(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _i(v: Any) -> int | None:
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


def parse_pair(pair: dict[str, Any], fetched_at: datetime | None = None) -> MarketData:
    txns = pair.get("txns") or {}
    vol = pair.get("volume") or {}
    chg = pair.get("priceChange") or {}
    created = pair.get("pairCreatedAt")
    return MarketData(
        source="dexscreener",
        fetched_at=fetched_at or datetime.now(UTC),
        price_usd=_f(pair.get("priceUsd")),
        liquidity_usd=_f((pair.get("liquidity") or {}).get("usd")),
        market_cap_usd=_f(pair.get("marketCap")),
        fdv_usd=_f(pair.get("fdv")),
        volume_m5=_f(vol.get("m5")),
        volume_h1=_f(vol.get("h1")),
        volume_h24=_f(vol.get("h24")),
        buys_m5=_i((txns.get("m5") or {}).get("buys")),
        sells_m5=_i((txns.get("m5") or {}).get("sells")),
        buys_h1=_i((txns.get("h1") or {}).get("buys")),
        sells_h1=_i((txns.get("h1") or {}).get("sells")),
        buys_h24=_i((txns.get("h24") or {}).get("buys")),
        sells_h24=_i((txns.get("h24") or {}).get("sells")),
        price_change_m5=_f(chg.get("m5")),
        price_change_h1=_f(chg.get("h1")),
        price_change_h24=_f(chg.get("h24")),
        pair_created_at=datetime.fromtimestamp(created / 1000, UTC) if isinstance(created, (int, float)) else None,
        pair_address=pair.get("pairAddress"),
        dex_id=pair.get("dexId"),
        quote_symbol=(pair.get("quoteToken") or {}).get("symbol"),
        socials=_links(pair.get("info") or {}),
    )


def _links(info: dict[str, Any]) -> list[str]:
    """Website and social links of a pair, http(s) only, without duplicates."""
    urls = [x.get("url") for x in (*(info.get("websites") or []), *(info.get("socials") or [])) if isinstance(x, dict)]
    return list(dict.fromkeys(u for u in urls if isinstance(u, str) and u.startswith(("https://", "http://"))))[:6]


class DexScreenerClient:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    async def latest_solana_mints(self) -> list[tuple[str, str]]:
        """Return (mint, source) for Hot/top-boosted, latest boosts, and latest profiles on Solana, de-duplicated."""
        out: dict[str, str] = {}
        sources = (
            ("/token-boosts/top/v1", "dexscreener_hot"),
            ("/token-boosts/latest/v1", "dexscreener_boosts"),
            ("/token-profiles/latest/v1", "dexscreener_profiles"),
        )
        for path, src in sources:
            try:
                data = await self.http.get(path)
            except IntegrationError as exc:
                if path == "/token-boosts/top/v1" and exc.status == 404:
                    data = []
                else:
                    raise
            for item in data or []:
                if item.get("chainId") == "solana" and item.get("tokenAddress"):
                    out.setdefault(item["tokenAddress"], src)
        return list(out.items())

    async def pairs_for_mints(self, mints: list[str]) -> dict[str, dict[str, Any]]:
        """Best (highest-liquidity, SOL/stable-quoted) pair per mint where mint is the base token."""
        best: dict[str, dict[str, Any]] = {}
        for i in range(0, len(mints), 30):
            chunk = mints[i : i + 30]
            data = await self.http.get(f"/tokens/v1/solana/{','.join(chunk)}")
            for pair in data or []:
                base = (pair.get("baseToken") or {}).get("address")
                quote_sym = ((pair.get("quoteToken") or {}).get("symbol") or "").upper()
                if base not in chunk or quote_sym not in STABLE_QUOTES:
                    continue
                liq = _f((pair.get("liquidity") or {}).get("usd")) or 0
                cur = best.get(base)
                if cur is None or liq > (_f((cur.get("liquidity") or {}).get("usd")) or 0):
                    best[base] = pair
        return best
