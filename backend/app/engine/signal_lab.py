"""Signal lab: follow the price after EVERY entry signal (bought or not) and replay the exit rules on it.

This gives evidence much faster than trades alone and works while trading is halted. Each finished signal has two results:
- baseline: buy at the signal, exits with the scalp v2 rules switched off
- current:  the entry timing and exits of the settings in force (no result when the timing would not have bought)
Both use the same code as the real monitor (RiskManager.evaluate_position). Prices are displayed prices, so a fixed
ROUND_TRIP_COST_PCT is charged; failed swaps, rejected quotes and liquidity exits are not modelled. Signals whose price feed
broke off (often a rug) are counted as incomplete, never as a result. Nothing here trades or changes a setting.
"""
from __future__ import annotations

import math
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.agents.risk import PositionView, RiskManager
from app.db.models import SignalOutcome
from app.db.session import Database
from app.engine import entry_timing
from app.engine.performance import MIN_SAMPLE
from app.schemas.config import Strategy, TradingConfig, exit_rules

TRACK_MINUTES = 35
MAX_GAP_S = 150  # a longer hole in the prices makes the replay meaningless
MAX_ACTIVE = 100  # two Jupiter price calls per cycle at most
ROUND_TRIP_COST_PCT = 3.0  # about the typical entry + exit impact of the recorded paper trades
NEW_RULES_OFF: dict[str, Any] = {"entry_confirm_enabled": False, "tp_levels": "", "partial_tp_trigger_pct": 0.0, "breakeven_trigger_pct": 0.0,
                                 "stall_exit_minutes": 0.0}


def replay(path: list[list[float]], cfg: TradingConfig, profile: str | None) -> dict[str, Any] | None:
    """path = [[seconds since the signal, price], ...]. Net result in % of the position, or None when nothing is bought."""
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    half = ROUND_TRIP_COST_PCT / 200
    start = 0
    if cfg.entry_confirm_enabled:
        armed = entry_timing.ArmedEntry.start(path[0][1], t0)
        for i, (sec, px) in enumerate(path[1:], 1):
            stage, _ = entry_timing.step(armed, px, t0 + timedelta(seconds=sec), cfg, profile)
            if stage == "GO":
                start = i
                break
            if stage == "DROP":
                return None
        else:
            return None
    sp = exit_rules(cfg, Strategy.SNIPE, profile)
    entry = path[start][1] * (1 + half)
    v = PositionView(id=0, entry_price=entry, high_water=entry,
                     stop_loss_price=entry * (1 - sp["stop_loss_pct"] / 100) if sp.get("stop_loss_enabled", True) else 0.0,
                     take_profit_price=entry * (1 + sp["target"] / 100) if sp["target"] else None, exits=sp, trailing_active=False, trailing_stop_price=None,
                     opened_at=t0 + timedelta(seconds=path[start][0]), strategy=Strategy.SNIPE.value, profile=profile)
    left, got, reason, px = 1.0, 0.0, "END_OF_DATA", entry
    for sec, mid in path[start + 1:]:
        px = mid * (1 - half)
        u = RiskManager.evaluate_position(v, px, cfg, t0 + timedelta(seconds=sec))
        v.high_water, v.trailing_active, v.trailing_stop_price, v.stop_loss_price = u.high_water, u.trailing_active, u.trailing_stop_price, u.stop_loss_price
        if u.exit_reason:
            reason = u.exit_reason
            break
        if u.sell_share:
            share = left * u.sell_share
            got, left, v.tp_done = got + share * px, left - share, u.tp_done
            v.stop_loss_price = max(v.stop_loss_price, entry)
    net = ((got + left * px) / entry - 1) * 100
    return {"net_pct": round(net, 2), "exit": reason, "peak_pct": round((v.high_water / entry - 1) * 100, 2)}


def summarise(results: list[float]) -> dict[str, Any]:
    n = len(results)
    out: dict[str, Any] = {"n": n, "win_rate": round(sum(x > 0 for x in results) / n, 4) if n else None,
                           "mean_pct": round(statistics.fmean(results), 2) if n else None, "ci95_pct": None, "verdict": "insufficient_sample"}
    if n >= MIN_SAMPLE:
        m, half = statistics.fmean(results), 1.96 * statistics.stdev(results) / math.sqrt(n)
        out["ci95_pct"] = [round(m - half, 2), round(m + half, 2)]
        out["verdict"] = "positive" if m - half > 0 else "negative" if m + half < 0 else "unclear"
    return out


class SignalLab:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def record(self, mint: str, symbol: str | None, profile: str, price: float | None, now: datetime | None = None) -> None:
        """One open observation per coin: repeated signals on the same move are the same evidence."""
        if not price or price <= 0:
            return
        async with self.db.session() as s:
            active = list((await s.execute(select(SignalOutcome.mint).where(SignalOutcome.status == "ACTIVE"))).scalars())
            if mint not in active and len(active) < MAX_ACTIVE:
                s.add(SignalOutcome(mint=mint, symbol=symbol, profile=profile, status="ACTIVE", entered=False, path=[[0, price]],
                                    created_at=now or datetime.now(UTC)))

    async def mark_entered(self, mint: str) -> None:
        async with self.db.session() as s:
            row = (await s.execute(select(SignalOutcome).where(SignalOutcome.mint == mint, SignalOutcome.status == "ACTIVE"))).scalars().first()
            if row is not None:
                row.entered = True

    async def cycle(self, jupiter: Any, cfg: TradingConfig, now: datetime | None = None) -> int:
        async with self.db.session() as s:
            mints = list((await s.execute(select(SignalOutcome.mint).where(SignalOutcome.status == "ACTIVE"))).scalars())
        if not mints:
            return 0
        prices = await jupiter.prices(sorted(set(mints)))  # outside the session: SQLite has one writer
        now = now or datetime.now(UTC)
        async with self.db.session() as s:
            for r in (await s.execute(select(SignalOutcome).where(SignalOutcome.status == "ACTIVE"))).scalars():
                created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=UTC)
                sec = round((now - created).total_seconds(), 1)
                path = list(r.path)
                if sec - path[-1][0] > MAX_GAP_S:
                    r.status, r.finished_at = "INCOMPLETE", now
                    continue
                px = prices.get(r.mint)
                if px:
                    path.append([sec, float(px["usdPrice"])])
                    r.path = path
                if sec >= TRACK_MINUTES * 60:
                    r.baseline = replay(path, cfg.model_copy(update=NEW_RULES_OFF), r.profile)
                    r.current = replay(path, cfg, r.profile)
                    r.status, r.finished_at = "DONE", now
        return len(mints)

    async def report(self, since: datetime | None = None) -> dict[str, Any]:
        async with self.db.session() as s:
            q = select(SignalOutcome)
            if since is not None:
                q = q.where(SignalOutcome.created_at >= since)
            rows = list((await s.execute(q)).scalars())
        done = [r for r in rows if r.status == "DONE"]

        def group(rs: list[SignalOutcome]) -> dict[str, Any]:
            return {"signals": len(rs), "entered": sum(r.entered for r in rs),
                    "baseline": summarise([r.baseline["net_pct"] for r in rs if r.baseline]),
                    "current": summarise([r.current["net_pct"] for r in rs if r.current])}

        return {"min_sample": MIN_SAMPLE, "cost_pct": ROUND_TRIP_COST_PCT, "track_minutes": TRACK_MINUTES,
                "active": sum(r.status == "ACTIVE" for r in rows), "incomplete": sum(r.status == "INCOMPLETE" for r in rows),
                "overall": group(done), "by_profile": {p: group([r for r in done if r.profile == p]) for p in sorted({r.profile for r in done})}}


__all__ = ["SignalLab", "replay", "summarise"]
