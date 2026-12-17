"""Unit tests for technical analysis (Support/Resistance, RSI, EMA, Bounce prediction)."""
from __future__ import annotations

from app.engine.technicals import Candle, analyze_technicals, ema, rsi


def test_ema_and_rsi() -> None:
    vals = [float(i) for i in range(1, 25)]
    e9 = ema(vals, 9)
    assert e9[7] is None
    assert e9[8] is not None
    assert e9[-1] is not None and e9[-1] > 18.0
    r = rsi(vals, 14)
    assert r == 100.0


def test_support_resistance_and_bullish_bounce() -> None:
    # Build a series that drops to ~1.00 (support), bounces to ~1.30 (resistance), pulls back to ~1.03 and prints green candle
    closes = [1.20, 1.15, 1.05, 1.00, 1.08, 1.18, 1.28, 1.30, 1.22, 1.12, 1.04, 1.01, 1.05]
    candles = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c
        h = max(o, c) * 1.02
        l = min(o, c) * 0.98
        candles.append(Candle(t=1000 + i * 60, o=o, h=h, l=l, c=c, v=1000.0))

    ta = analyze_technicals(candles, current_price=1.05, buys_m5=20, sells_m5=5)
    assert ta["rsi_14"] is not None
    assert len(ta["supports"]) >= 1
    assert len(ta["resistances"]) >= 1
    assert ta["nearest_support"] is not None and ta["nearest_support"] < 1.05
    assert ta["nearest_resistance"] is not None and ta["nearest_resistance"] > 1.05
    assert ta["signal"] in ("BULLISH_BOUNCE", "UPTREND", "NEUTRAL")
    assert ta["bounce_score"] >= 60.0
