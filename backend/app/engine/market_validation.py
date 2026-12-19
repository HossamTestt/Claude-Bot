"""Cross-check market data between sources (Phase 3).

Sources compared, when present:
- DexScreener pair data (what the bot trades on),
- GeckoTerminal new-pool data stored in the discovery queue,
- the on-chain event (block time of the pool-creation / migration transaction, curve or graduation state),
- a Jupiter round-trip quote (whether a sell can actually be executed, and what it costs).

Nothing missing is ever filled with zero: a field with one source is "single_source", with none "missing".
The result is stored on the discovery-queue row and summarised in the status; the round-trip check is also an entry gate.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

TOLERANCE = {"price_usd": 0.10, "liquidity_usd": 0.25, "volume_h1_usd": 0.50, "txns_h1": 0.50}
POOL_AGE_TOLERANCE_S = 600


def _div(a: float, b: float) -> float | None:
    hi = max(abs(a), abs(b))
    return None if hi == 0 else abs(a - b) / hi


def compare(field: str, values: dict[str, float | int | None]) -> dict[str, Any]:
    have = {k: v for k, v in values.items() if v is not None}
    if not have:
        return {"status": "missing", "values": values}
    if len(have) == 1:
        return {"status": "single_source", "values": values}
    (ka, a), (kb, b) = list(have.items())[:2]
    d = _div(float(a), float(b))
    tol = TOLERANCE.get(field, 0.25)
    return {"status": "consistent" if d is not None and d <= tol else "divergent", "values": values,
            "divergence_pct": None if d is None else round(d * 100, 2), "tolerance_pct": tol * 100}


def _aware(t: datetime | None) -> datetime | None:
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=UTC))


def validate(md: Any, row: Any | None, now: datetime | None = None) -> dict[str, Any]:
    """`md`: DexScreener MarketData. `row`: DiscoveredToken (GeckoTerminal / chain data) or None."""
    now = now or datetime.now(UTC)
    gecko = row is not None and "new_pool" in (row.sources or [])
    chain = row is not None and any(str(s).startswith("chain_") for s in (row.sources or []))
    dex_txns = None if md.buys_h1 is None or md.sells_h1 is None else md.buys_h1 + md.sells_h1
    out: dict[str, Any] = {
        "at": now.isoformat(),
        "sources": ["dexscreener"] + (["geckoterminal"] if gecko else []) + (["chain"] if chain else []),
        "price_usd": compare("price_usd", {"dexscreener": md.price_usd, "geckoterminal": row.price_usd if gecko else None}),
        "liquidity_usd": compare("liquidity_usd", {"dexscreener": md.liquidity_usd, "geckoterminal": row.liquidity_usd if gecko else None}),
        "volume_h1_usd": compare("volume_h1_usd", {"dexscreener": md.volume_h1, "geckoterminal": row.volume_h1_usd if gecko else None}),
        "txns_h1": compare("txns_h1", {"dexscreener": dex_txns, "geckoterminal": row.txns_h1 if gecko else None}),
    }
    dex_created = _aware(md.pair_created_at)
    ref = _aware(row.pair_created_at) if row is not None else None
    if dex_created is None and ref is None:
        out["pool_age"] = {"status": "missing"}
    elif dex_created is None or ref is None:
        out["pool_age"] = {"status": "single_source", "dexscreener": dex_created.isoformat() if dex_created else None,
                           "reference": ref.isoformat() if ref else None}
    else:
        gap = abs((dex_created - ref).total_seconds())
        out["pool_age"] = {"status": "consistent" if gap <= POOL_AGE_TOLERANCE_S else "divergent", "gap_seconds": round(gap),
                           "reference": "chain" if chain else "geckoterminal"}
    # bonding-curve state: DexScreener reports the curve as dex "pumpfun"; the queue knows curve / graduation from the chain or PumpPortal
    on_curve_dex = (md.dex_id or "").lower() == "pumpfun"
    if row is None or row.bonding_status is None:
        out["bonding_curve"] = {"status": "single_source", "dexscreener_on_curve": on_curve_dex}
    else:
        queue_on_curve = row.bonding_status == "CURVE" and not row.graduated
        out["bonding_curve"] = {"status": "consistent" if queue_on_curve == on_curve_dex else "divergent",
                                "dexscreener_on_curve": on_curve_dex, "queue_on_curve": queue_on_curve}
    checks = [v for k, v in out.items() if isinstance(v, dict) and "status" in v]
    out["divergent"] = sorted(k for k, v in out.items() if isinstance(v, dict) and v.get("status") == "divergent")
    out["missing"] = sorted(k for k, v in out.items() if isinstance(v, dict) and v.get("status") == "missing")
    out["cross_checked"] = sum(1 for v in checks if v["status"] in ("consistent", "divergent"))
    return out


def round_trip(size_sol_lamports: int, buy_out_raw: int | None, sell_out_lamports: int | None) -> dict[str, Any]:
    """Executable exit check from a Jupiter buy quote followed by a sell quote of the bought amount."""
    if buy_out_raw is None or buy_out_raw <= 0:
        return {"status": "no_buy_route", "executable_sell": None}
    if sell_out_lamports is None or sell_out_lamports <= 0:
        return {"status": "no_sell_route", "executable_sell": False}
    cost = (1 - sell_out_lamports / size_sol_lamports) * 100 if size_sol_lamports > 0 else None
    return {"status": "ok", "executable_sell": True, "round_trip_cost_pct": None if cost is None else round(cost, 2)}


__all__ = ["compare", "round_trip", "validate"]
