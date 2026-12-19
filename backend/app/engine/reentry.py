"""Re-entry engine: may we trade a token again after closing a position on it?

State is derived from the closed positions stored in the database (exit reason, exit price, peak price, liquidity and
score at entry), so it survives restarts. The rules depend on HOW the last trade ended:

- TAKE_PROFIT / winning TRAILING_STOP or MAX_HOLD: short cooldown, then wait for a real pullback from the peak
  (never re-buy above it), a confirmed bounce and renewed buying.
- STOP_LOSS / any losing exit: long cooldown, and the chart must be clearly better than a normal entry.
- MANUAL: the user closed it by hand: no automatic re-entry in the window.
- EMERGENCY / LIQUIDITY_DROP: the token (or the market) failed: no re-entry in the window.

After READY the candidate still goes through the full profile filters, security checks, scoring and risk sizing.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from app.schemas.config import TradingConfig

WIN_EXITS = {"TAKE_PROFIT", "TRAILING_STOP", "MAX_HOLD", "BREAKEVEN_STOP"}
BLOCKING_EXITS = {"MANUAL": "closed manually", "EMERGENCY": "emergency exit", "LIQUIDITY_DROP": "liquidity collapsed",
                  "EMERGENCY_CLOSE": "emergency exit"}
IGNORED_EXITS = {"DEMO_END", "DEMO_RESET"}  # bookkeeping closes, not trading decisions


class ReentryStage(StrEnum):
    READY = "READY"
    COOLDOWN = "COOLDOWN"
    WAIT_PULLBACK = "WAIT_PULLBACK"
    WAIT_BOUNCE = "WAIT_BOUNCE"
    DETERIORATED = "DETERIORATED"
    BLOCKED = "BLOCKED"


@dataclass
class ClosedTrade:
    closed_at: datetime
    exit_reason: str
    pnl_usd: float
    exit_price: float | None
    peak_price: float | None
    entry_liquidity_usd: float | None
    entry_score: float | None


@dataclass
class ReentryView:
    """What the market shows now for the token."""
    price: float | None
    liquidity_usd: float | None
    buys_m5: int | None
    sells_m5: int | None
    change_m5: float | None
    score: float | None
    ta: dict[str, Any] | None


def reentry_decision(history: list[ClosedTrade], now_view: ReentryView, cfg: TradingConfig, now: datetime) -> tuple[ReentryStage, str]:
    """history = this token's closed trades inside the re-entry window, newest first."""
    trades = [t for t in history if t.exit_reason not in IGNORED_EXITS]
    if not trades:
        return ReentryStage.READY, "first trade on this token"
    if len(trades) > cfg.scalp_max_reentries:
        return ReentryStage.BLOCKED, f"{len(trades) - 1} re-entries already (max {cfg.scalp_max_reentries})"
    last = trades[0]
    if last.exit_reason in BLOCKING_EXITS:
        return ReentryStage.BLOCKED, f"last trade ended by {BLOCKING_EXITS[last.exit_reason]}: no automatic re-entry"
    won = last.pnl_usd > 0 and last.exit_reason in WIN_EXITS
    wait = cfg.scalp_reentry_cooldown_minutes if won else cfg.snipe_loss_cooldown_minutes
    mins = (now - last.closed_at).total_seconds() / 60
    if mins < wait:
        return ReentryStage.COOLDOWN, f"last trade {'won' if won else 'lost'} ({last.exit_reason}) {mins:.0f} min ago, cooldown {wait:g} min"
    v = now_view
    if v.price is None or v.price <= 0:
        return ReentryStage.WAIT_BOUNCE, "price unavailable"
    # --- has the token deteriorated since the last entry? ---
    if last.entry_liquidity_usd and (v.liquidity_usd is None or v.liquidity_usd < cfg.reentry_min_liquidity_ratio * last.entry_liquidity_usd):
        return ReentryStage.DETERIORATED, (f"liquidity ${v.liquidity_usd or 0:,.0f} < {cfg.reentry_min_liquidity_ratio:.0%} of "
                                           f"${last.entry_liquidity_usd:,.0f} at the last entry")
    if last.entry_score is not None and v.score is not None and v.score < last.entry_score - cfg.reentry_max_score_drop:
        return ReentryStage.DETERIORATED, f"score {v.score:.0f} fell more than {cfg.reentry_max_score_drop:g} below {last.entry_score:.0f}"
    # --- pullback: after a win, wait for a dip from the peak; never buy above it ---
    extra_ta = 0.0
    if won:
        ref = max(x for x in (last.peak_price, last.exit_price) if x) if (last.peak_price or last.exit_price) else None
        if ref is None:
            return ReentryStage.WAIT_PULLBACK, "no reference price from the last trade"
        pull = (ref - v.price) / ref * 100
        if pull < cfg.scalp_pullback_pct:
            return ReentryStage.WAIT_PULLBACK, f"only {pull:+.1f}% below the last peak (needs ≥ {cfg.scalp_pullback_pct:g}% pullback, no chasing)"
        if pull > cfg.reentry_max_pullback_pct:
            return ReentryStage.DETERIORATED, f"{pull:.0f}% below the last peak (> {cfg.reentry_max_pullback_pct:g}%): breakdown, not a pullback"
        why = f"pulled back {pull:.1f}% from the last peak"
    else:
        extra_ta = cfg.reentry_stop_loss_extra_ta
        why = f"after a losing exit ({last.exit_reason}), stricter chart required"
    # --- confirmed bounce + renewed buy pressure ---
    ta = v.ta or {}
    signal, score = ta.get("signal"), float(ta.get("bounce_score") or 0)
    need = cfg.snipe_min_ta_score + extra_ta
    if signal not in ("BULLISH_BOUNCE", "UPTREND") or score < need:
        return ReentryStage.WAIT_BOUNCE, f"{why}; chart {signal or 'n/a'} {score:.0f}/100 (needs bounce/uptrend ≥ {need:g})"
    if v.change_m5 is None or v.change_m5 <= 0:
        return ReentryStage.WAIT_BOUNCE, f"{why}; 5m price not turning up yet"
    if v.change_m5 > cfg.snipe_max_m5_change_pct:
        return ReentryStage.WAIT_BOUNCE, f"{why}; 5m change {v.change_m5:+.1f}% too extended"
    buys, sells = v.buys_m5 or 0, v.sells_m5 or 0
    if buys < cfg.scalp_min_buys_m5 or buys < cfg.scalp_min_buy_ratio * max(sells, 1):
        return ReentryStage.WAIT_BOUNCE, f"{why}; buy pressure {buys}/{sells} too weak"
    return ReentryStage.READY, f"re-entry #{len(trades)}: {why}, {signal} {score:.0f}/100, {buys}/{sells} buys/sells"
