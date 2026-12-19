"""Paper performance and strategy analysis (Phase 3), computed from the database (so it persists across restarts).

Two views of every closed trade:
- executable (simulated): what the paper fills actually produced, net of fees and slippage (realized_pnl_usd),
- theoretical: the same quantity bought and sold at the displayed (mid) prices with no costs. Only trades whose entry and exit
  orders both recorded a mid price have a theoretical result (older trades did not record it).

A group with fewer than MIN_SAMPLE trades gets no conclusion. With enough trades, a positive expectancy is only reported when the
95% confidence interval of the mean net result per trade is entirely above zero. Nothing here changes any parameter.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.db.models import LifecycleEvent, MarketSnapshot, Order, Position, SystemLog, Token

MIN_SAMPLE = 30
AGE_BUCKETS = ((10, "<10m"), (60, "10-60m"), (360, "1-6h"), (1440, "6-24h"))
LIQ_BUCKETS = ((10_000, "<$10k"), (25_000, "$10k-25k"), (100_000, "$25k-100k"))


def _aware(t: datetime | None) -> datetime | None:
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=UTC))


def age_bucket(minutes: float | None) -> str:
    if minutes is None:
        return "unknown"
    for cap, name in AGE_BUCKETS:
        if minutes < cap:
            return name
    return ">24h"


def liq_bucket(usd: float | None) -> str:
    if usd is None:
        return "unknown"
    for cap, name in LIQ_BUCKETS:
        if usd < cap:
            return name
    return ">=$100k"


def wilson(wins: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = wins / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(c - h, 4), round(c + h, 4)


def assess(net: list[float]) -> dict[str, Any]:
    n = len(net)
    if n < MIN_SAMPLE:
        return {"verdict": "insufficient_sample", "detail": f"{n} trades (< {MIN_SAMPLE}): no conclusion about profitability"}
    mean, sd = statistics.fmean(net), statistics.stdev(net)
    half = 1.96 * sd / math.sqrt(n)
    lo, hi = mean - half, mean + half
    if lo > 0:
        verdict = "positive_expectancy_supported"
    elif hi < 0:
        verdict = "negative_expectancy_supported"
    else:
        verdict = "not_distinguishable_from_zero"
    return {"verdict": verdict, "mean_net_usd": round(mean, 4), "ci95_usd": [round(lo, 4), round(hi, 4)], "n": n}


def group_stats(trades: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(trades)
    net = [t["net_usd"] for t in trades]
    wins = sum(1 for x in net if x > 0)
    gw, gl = sum(x for x in net if x > 0), -sum(x for x in net if x <= 0)
    peak = cur = dd = 0.0
    for x in net:
        cur += x
        peak = max(peak, cur)
        dd = max(dd, peak - cur)
    theo = [t["theoretical_usd"] for t in trades if t["theoretical_usd"] is not None]
    holds = [t["hold_minutes"] for t in trades if t["hold_minutes"] is not None]
    return {
        "trades": n, "wins": wins, "losses": n - wins,
        "win_rate": round(wins / n, 4) if n else None, "win_rate_ci95": wilson(wins, n),
        "gross_pnl_usd": round(sum(t["gross_usd"] for t in trades), 4),
        "net_pnl_usd": round(sum(net), 4),
        "fees_usd": round(sum(t["fees_usd"] for t in trades), 4),
        "slippage_usd": round(sum(t["slippage_usd"] for t in trades), 4),
        "avg_hold_minutes": round(statistics.fmean(holds), 1) if holds else None,
        "max_drawdown_usd": round(dd, 4),
        "profit_factor": round(gw / gl, 4) if gl > 0 else None,
        "expectancy_usd": round(statistics.fmean(net), 4) if n else None,
        "theoretical": {"trades_with_mid_prices": len(theo), "pnl_usd": round(sum(theo), 4) if theo else None,
                        "executable_pnl_same_trades_usd": round(sum(t["net_usd"] for t in trades if t["theoretical_usd"] is not None), 4) if theo else None},
        "assessment": assess(net),
    }


def _by(trades: list[dict[str, Any]], key: str) -> dict[str, Any]:
    g: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in trades:
        g[str(t[key])].append(t)
    return {k: group_stats(v) for k, v in sorted(g.items())}


async def trade_records(s: Any, mode: str = "PAPER") -> list[dict[str, Any]]:
    closed = list((await s.execute(select(Position).where(Position.mode == mode, Position.status == "CLOSED").order_by(Position.closed_at))).scalars())
    if not closed:
        return []
    ids = [p.id for p in closed]
    orders = list((await s.execute(select(Order).where(Order.position_id.in_(ids), Order.status == "FILLED"))).scalars())
    by_pos: dict[int, list[Order]] = defaultdict(list)
    for o in orders:
        by_pos[o.position_id].append(o)
    token_ids = {p.token_id for p in closed}
    tokens = {t.id: t for t in (await s.execute(select(Token).where(Token.id.in_(token_ids)))).scalars()}
    first_seen: dict[int, datetime] = {}
    out = []
    for p in sorted(closed, key=lambda x: _aware(x.created_at) or datetime.min.replace(tzinfo=UTC)):
        if p.realized_pnl_usd is None:  # never counted as a zero result
            continue
        opened, closed_at = _aware(p.created_at), _aware(p.closed_at)
        tok = tokens.get(p.token_id)
        created = _aware(tok.pair_created_at) if tok else None
        reentry = p.token_id in first_seen
        first_seen.setdefault(p.token_id, opened)
        os_ = by_pos.get(p.id, [])
        buy = next((o for o in os_ if o.side == "BUY"), None)
        sells = [o for o in os_ if o.side == "SELL"]  # two when a partial profit was taken
        theo = None
        if buy and sells and buy.mid_price_usd and all(o.mid_price_usd for o in sells):
            theo = sum(int(o.in_amount_raw) / 10**p.decimals * (o.mid_price_usd - buy.mid_price_usd) for o in sells)
        fees = (p.entry_fees_usd or 0.0) + (p.exit_fees_usd or 0.0)
        net = p.realized_pnl_usd
        out.append({
            "id": p.id, "symbol": tok.symbol if tok else None, "profile": p.profile or (p.strategy or "STANDARD"),
            "exit_reason": p.exit_reason or "UNKNOWN", "entry": "reentry" if reentry else "first_entry",
            "token_age": age_bucket((opened - created).total_seconds() / 60 if opened and created else None),
            "liquidity": liq_bucket(p.entry_liquidity_usd),
            "net_usd": net, "gross_usd": net + fees, "fees_usd": fees,
            "slippage_usd": sum(o.slippage_cost_usd or 0.0 for o in os_),
            "theoretical_usd": theo,
            "hold_minutes": (closed_at - opened).total_seconds() / 60 if opened and closed_at else None,
            "exit_price_usd": p.exit_price_usd, "token_id": p.token_id, "closed_at": closed_at,
        })
    return sorted(out, key=lambda t: t["closed_at"] or datetime.min.replace(tzinfo=UTC))


async def post_exit_moves(s: Any, trades: list[dict[str, Any]], minutes: int = 60) -> list[dict[str, Any]]:
    """How far the price ran after each trailing-stop / take-profit exit (from stored market snapshots)."""
    out = []
    for t in trades:
        if t["exit_reason"] not in ("TRAILING_STOP", "TAKE_PROFIT") or not t["exit_price_usd"] or t["closed_at"] is None:
            continue
        end = t["closed_at"] + timedelta(minutes=minutes)
        prices = [r for (r,) in (await s.execute(select(MarketSnapshot.price_usd).where(
            MarketSnapshot.token_id == t["token_id"], MarketSnapshot.created_at > t["closed_at"], MarketSnapshot.created_at <= end,
            MarketSnapshot.price_usd.is_not(None)))).all()]
        out.append({"id": t["id"], "exit_reason": t["exit_reason"], "snapshots_after_exit": len(prices),
                    "max_run_after_exit_pct": round((max(prices) / t["exit_price_usd"] - 1) * 100, 2) if prices else None})
    return out


_NUM = re.compile(r"\$?-?\d[\d,]*(?:\.\d+)?(?:x|%|s|m|h)?")


def normalise_reason(r: str) -> str:
    return _NUM.sub("#", str(r)).strip()[:120]


async def rejection_analysis(s: Any, since: datetime) -> dict[str, Any]:
    rows = (await s.execute(select(SystemLog.data).where(SystemLog.event == "snipe_reject", SystemLog.created_at >= since))).all()
    per: dict[str, Counter[str]] = defaultdict(Counter)
    totals: Counter[str] = Counter()
    for (d,) in rows:
        d = d or {}
        prof = d.get("profile") or "no_profile"
        totals[prof] += 1
        for r in d.get("reasons") or []:
            per[prof][normalise_reason(r)] += 1
    passed = (await s.execute(select(LifecycleEvent.detail).where(LifecycleEvent.to_state == "FILTER_PASSED", LifecycleEvent.created_at >= since))).all()
    passed_by: Counter[str] = Counter(str((d or {}).get("profile") or "STANDARD") for (d,) in passed)
    profiles = sorted(set(totals) | set(passed_by))
    return {
        "since": since.isoformat(),
        "profiles": {p: {"rejected": totals[p], "passed_filters": passed_by[p],
                         "rejection_rate": round(totals[p] / (totals[p] + passed_by[p]), 4) if (totals[p] + passed_by[p]) else None,
                         "top_reasons": per[p].most_common(8)} for p in profiles},
        "top_reasons_overall": sum(per.values(), Counter()).most_common(12),
    }


async def analysis(s: Any, mode: str = "PAPER", since: datetime | None = None) -> dict[str, Any]:
    trades = await trade_records(s, mode)
    since = since or datetime.now(UTC) - timedelta(days=7)
    return {
        "mode": mode,
        "min_sample": MIN_SAMPLE,
        "overall": group_stats(trades),
        "by_profile": _by(trades, "profile"),
        "by_token_age": _by(trades, "token_age"),
        "by_liquidity": _by(trades, "liquidity"),
        "by_entry": _by(trades, "entry"),
        "by_exit_reason": _by(trades, "exit_reason"),
        "post_exit": await post_exit_moves(s, trades),
        "rejections": await rejection_analysis(s, since),
        "note": "Paper results. A group needs at least 30 trades before any conclusion; parameters are never changed automatically.",
    }


__all__ = ["analysis", "assess", "group_stats", "normalise_reason", "rejection_analysis", "trade_records", "wilson"]
