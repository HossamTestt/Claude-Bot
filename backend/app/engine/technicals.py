"""Technical Analysis engine: Support/Resistance, RSI(14), EMA(9/21), and Bounce Prediction."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class Candle:
    t: int
    o: float
    h: float
    l: float
    c: float
    v: float

    def to_dict(self) -> dict[str, Any]:
        return {"t": self.t, "o": self.o, "h": self.h, "l": self.l, "c": self.c, "v": self.v}


def ema(values: list[float], period: int) -> list[float | None]:
    if not values or period <= 0 or len(values) < period:
        return [None] * len(values)
    out: list[float | None] = [None] * (period - 1)
    sma = sum(values[:period]) / period
    out.append(sma)
    k = 2.0 / (period + 1)
    prev = sma
    for v in values[period:]:
        prev = v * k + prev * (1.0 - k)
        out.append(prev)
    return out


def rsi(closes: list[float], period: int = 14) -> float | None:
    if len(closes) < period + 1:
        return None
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def _cluster_levels(levels: list[float], tol_pct: float = 0.03) -> list[float]:
    if not levels:
        return []
    sorted_lv = sorted(levels)
    clusters: list[list[float]] = [[sorted_lv[0]]]
    for lv in sorted_lv[1:]:
        if abs(lv - clusters[-1][-1]) / max(clusters[-1][-1], 1e-12) <= tol_pct:
            clusters[-1].append(lv)
        else:
            clusters.append([lv])
    return [sum(c) / len(c) for c in clusters]


def support_resistance(candles: list[Candle], current_price: float) -> tuple[list[float], list[float]]:
    """Detect pivot-based Support (< price) and Resistance (> price) levels."""
    if len(candles) < 3 or current_price <= 0:
        return [], []
    lows: list[float] = []
    highs: list[float] = []
    for i in range(1, len(candles) - 1):
        if candles[i].l <= candles[i - 1].l and candles[i].l <= candles[i + 1].l:
            lows.append(candles[i].l)
        if candles[i].h >= candles[i - 1].h and candles[i].h >= candles[i + 1].h:
            highs.append(candles[i].h)
    lows.append(min(c.l for c in candles))
    highs.append(max(c.h for c in candles))

    all_levels = _cluster_levels(lows + highs, tol_pct=0.03)
    supports = sorted([lv for lv in all_levels if lv < current_price * 0.995], reverse=True)[:3]
    resistances = sorted([lv for lv in all_levels if lv > current_price * 1.005])[:3]
    return supports, resistances


def analyze_technicals(
    candles: list[Candle],
    current_price: float,
    buys_m5: int | None = None,
    sells_m5: int | None = None,
) -> dict[str, Any]:
    """Compute TradingView-style technical indicators + bounce/reversal verdict."""
    if current_price <= 0 or len(candles) < 5:
        return {
            "signal": "INSUFFICIENT_DATA",
            "bounce_score": 50.0,
            "rsi_14": None,
            "ema_9": None,
            "ema_21": None,
            "supports": [],
            "resistances": [],
            "nearest_support": None,
            "nearest_resistance": None,
            "dist_to_support_pct": None,
            "dist_to_resistance_pct": None,
            "summary": "Not enough candle history yet (< 5 candles).",
            "candles": [c.to_dict() for c in candles[-48:]],
        }

    closes = [c.c for c in candles]
    ema9_list = ema(closes, 9)
    ema21_list = ema(closes, 21)
    ema9 = ema9_list[-1]
    ema21 = ema21_list[-1]
    rsi14 = rsi(closes, 14) if len(closes) >= 15 else rsi(closes, max(5, len(closes) - 1))
    supports, resistances = support_resistance(candles, current_price)
    nearest_sup = supports[0] if supports else None
    nearest_res = resistances[0] if resistances else None
    dist_sup = ((current_price - nearest_sup) / nearest_sup * 100) if nearest_sup else None
    dist_res = ((nearest_res - current_price) / current_price * 100) if nearest_res else None

    score = 50.0
    reasons: list[str] = []

    # Trend / EMA
    if ema9 is not None and ema21 is not None:
        if current_price > ema9 > ema21:
            score += 18
            reasons.append("Bullish EMA9 > EMA21 uptrend")
        elif current_price > ema9 and ema9 <= ema21:
            score += 8
            reasons.append("Price reclaiming EMA9")
        elif current_price < ema9 < ema21:
            score -= 18
            reasons.append("Bearish EMA9 < EMA21 downtrend")

    # RSI
    if rsi14 is not None:
        if 30 <= rsi14 <= 48:
            score += 15
            reasons.append(f"RSI {rsi14:.0f} in bounce zone")
        elif 48 < rsi14 <= 66:
            score += 10
            reasons.append(f"RSI {rsi14:.0f} healthy momentum")
        elif rsi14 > 75:
            score -= 18
            reasons.append(f"RSI {rsi14:.0f} overbought")
        elif rsi14 < 25:
            score -= 5
            reasons.append(f"RSI {rsi14:.0f} deeply oversold (wait for green candle)")

    # Support / Resistance proximity
    if dist_sup is not None and dist_sup <= 8.0:
        score += 14
        reasons.append(f"Near support (+{dist_sup:.1f}%)")
    if dist_res is not None and dist_res <= 3.5:
        score -= 15
        reasons.append(f"Right under resistance ({dist_res:.1f}% away)")

    # Last candle + order flow bounce
    last = candles[-1]
    green_candle = last.c > last.o
    if green_candle:
        score += 6
    if buys_m5 is not None and sells_m5 is not None and buys_m5 > sells_m5 * 1.2:
        score += 8
        reasons.append(f"Buy pressure {buys_m5}v{sells_m5}")

    score = max(0.0, min(100.0, round(score, 1)))
    if dist_res is not None and dist_res <= 3.5 and (rsi14 or 50) >= 68:
        signal = "AT_RESISTANCE"
    elif (dist_sup is not None and dist_sup <= 8.0 and green_candle) or (score >= 65 and (rsi14 or 50) <= 55):
        signal = "BULLISH_BOUNCE"
    elif score >= 62 and ema9 is not None and ema21 is not None and ema9 > ema21:
        signal = "UPTREND"
    elif score <= 40:
        signal = "DOWNTREND"
    else:
        signal = "NEUTRAL"

    recent_high = max(c.h for c in candles[-30:])
    return {
        "signal": signal,
        "bounce_score": score,
        "recent_high": recent_high,
        "pullback_from_high_pct": round((recent_high - current_price) / recent_high * 100, 2) if recent_high > 0 else None,
        "rsi_14": rsi14,
        "ema_9": ema9,
        "ema_21": ema21,
        "supports": supports,
        "resistances": resistances,
        "nearest_support": nearest_sup,
        "nearest_resistance": nearest_res,
        "dist_to_support_pct": round(dist_sup, 2) if dist_sup is not None else None,
        "dist_to_resistance_pct": round(dist_res, 2) if dist_res is not None else None,
        "summary": "; ".join(reasons) if reasons else "Neutral technical structure",
        "candles": [c.to_dict() for c in candles[-48:]],
    }
