"""Unit tests for scalping dip + bounce momentum re-entry logic."""
from __future__ import annotations

from datetime import UTC, datetime

from app.agents.supervisor import is_scalp_bounce_ready
from app.schemas.agents import Candidate, MarketData
from app.schemas.config import TradingConfig


def _cand(price: float, buys_m5: int, sells_m5: int, chg_m5: float) -> Candidate:
    return Candidate(
        mint="ScalpMint1111111111111111111111111111111111",
        symbol="SCALP",
        name="ScalpToken",
        discovery_source="dexscreener",
        market=MarketData(
            source="dexscreener",
            fetched_at=datetime.now(UTC),
            price_usd=price,
            buys_m5=buys_m5,
            sells_m5=sells_m5,
            price_change_m5=chg_m5,
        ),
    )


def test_scalp_bounce_requires_dip_and_buy_pressure() -> None:
    cfg = TradingConfig(scalp_pullback_pct=10.0, scalp_min_buys_m5=8, scalp_min_buy_ratio=1.25)
    ref = 0.00265  # e.g. 265k mcap equivalent

    # Not dipped enough (only -5%)
    ok, msg = is_scalp_bounce_ready(_cand(0.00252, buys_m5=20, sells_m5=5, chg_m5=3.0), ref, cfg)
    assert not ok
    assert "pullback" in msg

    # Dipped to 220k (-17%), but still falling (negative m5)
    ok, msg = is_scalp_bounce_ready(_cand(0.00220, buys_m5=15, sells_m5=6, chg_m5=-2.0), ref, cfg)
    assert not ok
    assert "momentum" in msg

    # Dipped to 220k (-17%), but weak buy/sell ratio
    ok, msg = is_scalp_bounce_ready(_cand(0.00220, buys_m5=10, sells_m5=10, chg_m5=1.5), ref, cfg)
    assert not ok
    assert "buy/sell" in msg

    # Dipped to 220k (-17%) + strong buying pressure + positive bounce
    ok, msg = is_scalp_bounce_ready(_cand(0.00220, buys_m5=18, sells_m5=6, chg_m5=4.2), ref, cfg)
    assert ok
    assert "scalp bounce" in msg
