"""Second look before a SNIPE buy: do not buy the spike.

Of the first 28 paper trades, 18 never got 5% above their entry: the signal fired near a local top. With
entry_confirm_enabled a signal only ARMS the coin. It is re-evaluated (all filters, fresh data) on the next scans and bought
once the price has dipped entry_pullback_pct from its high and turned up again. DEX_SCALPING already buys a dip, so it only
has to hold its price at the second look. No entry in time, or a fall of half the stop distance: the setup is dropped.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.schemas.config import SnipeProfile, Strategy, TradingConfig, strategy_params

TURN_UP_PCT = 0.3  # bounce off the low that counts as "turned up"


@dataclass
class ArmedEntry:
    ref: float  # price at the signal
    armed_at: datetime
    peak: float
    low: float  # lowest price since the peak
    last: float

    @classmethod
    def start(cls, price: float, now: datetime) -> ArmedEntry:
        return cls(ref=price, armed_at=now, peak=price, low=price, last=price)


def step(a: ArmedEntry, price: float, now: datetime, cfg: TradingConfig, profile: SnipeProfile | str | None) -> tuple[str, str]:
    """Feed the next price. Returns (GO | WAIT | DROP, reason)."""
    prev, a.last = a.last, price
    if price > a.peak:
        a.peak = a.low = price
    a.low = min(a.low, price)
    max_fall = strategy_params(cfg, Strategy.SNIPE, profile)["stop_loss_pct"] / 2
    if price <= a.ref * (1 - max_fall / 100):
        return "DROP", f"fell {(1 - price / a.ref) * 100:.1f}% after the signal"
    waited = (now - a.armed_at).total_seconds()
    if waited > cfg.entry_confirm_seconds:
        return "DROP", f"no clean entry within {cfg.entry_confirm_seconds}s"
    if profile == SnipeProfile.DEX_SCALPING:
        return ("GO", "bounce held at the second look") if price >= prev else ("WAIT", "bounce not holding yet")
    dip = (a.peak - a.low) / a.peak * 100
    if dip >= cfg.entry_pullback_pct and price >= a.low * (1 + TURN_UP_PCT / 100):
        return "GO", f"dipped {dip:.1f}% from the high and turned up"
    return "WAIT", f"waiting for a {cfg.entry_pullback_pct:g}% dip and a turn up (dip so far {dip:.1f}%)"


__all__ = ["ArmedEntry", "step"]
