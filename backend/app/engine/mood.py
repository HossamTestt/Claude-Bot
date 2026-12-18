"""Market mood: how the memecoins the Scout sees are doing right now (a breadth check on the whole scan).

Idea borrowed from equity breadth/exposure tooling: before judging one coin, ask whether the market around it
is giving money back. When most scanned coins are falling, a good-looking setup is more likely to be dragged
down with them, so the bot keeps its cash (no new entries) until the mood recovers. Open positions are not
touched. The mood only ever blocks entries; it never loosens a per-token check.
"""
from __future__ import annotations

import statistics
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from app.schemas.config import TradingConfig


class Mood(StrEnum):
    HOT = "HOT"
    NORMAL = "NORMAL"
    COLD = "COLD"
    UNKNOWN = "UNKNOWN"  # not enough coins with a 1h change yet: no market-level gate, per-token checks still apply


@dataclass
class MoodReading:
    mood: Mood
    breadth_pct: float | None  # share of scanned coins that are up over the last hour
    median_h1_pct: float | None  # the typical coin's 1h change
    sample: int
    at: datetime
    reason: str
    changes: list[float] = field(default_factory=list)  # latest scan's 1h changes, for the dashboard strip

    def to_dict(self) -> dict:
        return {"mood": self.mood.value, "breadth_pct": self.breadth_pct, "median_h1_pct": self.median_h1_pct, "sample": self.sample,
                "at": self.at.isoformat(), "reason": self.reason, "changes": [round(x, 1) for x in self.changes[:80]]}


class MarketMood:
    """Rolling window over the last few scans (one scan alone is too small and too noisy)."""

    def __init__(self, scans: int = 4) -> None:
        self.window: deque[list[float]] = deque(maxlen=scans)
        self.reading = MoodReading(Mood.UNKNOWN, None, None, 0, datetime.now(UTC), "no scan yet")

    def update(self, changes_h1: list[float | None], cfg: TradingConfig, now: datetime | None = None) -> MoodReading:
        now = now or datetime.now(UTC)
        latest = [float(x) for x in changes_h1 if x is not None]
        self.window.append(latest)
        fresh = read_mood([x for scan in self.window for x in scan], cfg, now, latest)
        prev = self.reading
        if fresh.mood == Mood.UNKNOWN and prev.mood != Mood.UNKNOWN and (now - prev.at).total_seconds() < 600:
            return prev  # one thin scan doesn't erase a reading from the last 10 minutes
        self.reading = fresh
        return self.reading


def read_mood(changes: list[float], cfg: TradingConfig, now: datetime, latest: list[float] | None = None) -> MoodReading:
    n = len(changes)
    if n < cfg.mood_min_sample:
        return MoodReading(Mood.UNKNOWN, None, None, n, now, f"only {n} coins with a 1h change (< {cfg.mood_min_sample})", latest or [])
    breadth = sum(1 for x in changes if x > 0) / n * 100
    med = statistics.median(changes)
    if breadth < cfg.mood_cold_breadth_pct and med <= cfg.mood_cold_median_h1_pct:
        mood, why = Mood.COLD, f"only {breadth:.0f}% of {n} coins are up this hour, typical coin {med:+.1f}%"
    elif breadth >= cfg.mood_hot_breadth_pct and med >= cfg.mood_hot_median_h1_pct:
        mood, why = Mood.HOT, f"{breadth:.0f}% of {n} coins are up this hour, typical coin {med:+.1f}%"
    else:
        mood, why = Mood.NORMAL, f"{breadth:.0f}% of {n} coins are up this hour, typical coin {med:+.1f}%"
    return MoodReading(mood, round(breadth, 1), round(med, 2), n, now, why, latest or [])
