"""Phase 3: paper performance analysis (executable vs theoretical, groupings, sample-size honesty) and rejection analysis."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.db.models import Order, Position, SystemLog, Token
from app.engine.performance import analysis, assess, group_stats, normalise_reason, wilson
from tests.test_api import H, client  # noqa: F401 - fixture


def test_small_samples_never_get_a_profitability_verdict():
    assert assess([1.0] * 29)["verdict"] == "insufficient_sample"
    assert assess([1.0, 1.2, 0.8] * 10)["verdict"] == "positive_expectancy_supported"
    assert assess([3.0, -2.9] * 20)["verdict"] == "not_distinguishable_from_zero"
    lo, hi = wilson(3, 10)
    assert lo < 0.3 < hi


def test_group_stats_separate_gross_net_fees_slippage_and_theoretical():
    trades = [
        {"net_usd": 2.0, "gross_usd": 2.1, "fees_usd": 0.1, "slippage_usd": 0.05, "theoretical_usd": 2.4, "hold_minutes": 10},
        {"net_usd": -1.0, "gross_usd": -0.9, "fees_usd": 0.1, "slippage_usd": 0.05, "theoretical_usd": None, "hold_minutes": 20},
        {"net_usd": -2.0, "gross_usd": -1.9, "fees_usd": 0.1, "slippage_usd": 0.05, "theoretical_usd": -1.5, "hold_minutes": 30},
    ]
    g = group_stats(trades)
    assert (g["trades"], g["wins"], g["losses"]) == (3, 1, 2)
    assert g["net_pnl_usd"] == pytest.approx(-1.0) and g["gross_pnl_usd"] == pytest.approx(-0.7) and g["fees_usd"] == pytest.approx(0.3)
    assert g["profit_factor"] == pytest.approx(2 / 3, abs=1e-4) and g["max_drawdown_usd"] == pytest.approx(3.0)
    assert g["avg_hold_minutes"] == 20.0
    assert g["theoretical"] == {"trades_with_mid_prices": 2, "pnl_usd": 0.9, "executable_pnl_same_trades_usd": 0.0}
    assert g["assessment"]["verdict"] == "insufficient_sample"


def test_reasons_are_grouped_without_their_numbers():
    assert normalise_reason("liquidity $9,347 < $25,000 (exit would move the price too much)") == \
        "liquidity # < # (exit would move the price too much)"
    assert normalise_reason("only 3 txns in 1h (< 40)") == normalise_reason("only 7 txns in 1h (< 40)")


async def _seed(db) -> None:
    now = datetime.now(UTC)
    async with db.session() as s:
        t = Token(mint="M1", symbol="ONE", pair_created_at=now - timedelta(hours=3))
        s.add(t)
        await s.flush()
        for i, (pnl, reason, prof, liq) in enumerate([(1.5, "TAKE_PROFIT", "PUMPSWAP_DEX", 30_000), (-1.0, "STOP_LOSS", "PUMPSWAP_DEX", 30_000),
                                                       (-0.5, "TRAILING_STOP", "NEW_POOL", 8_000)]):
            p = Position(token_id=t.id, mode="PAPER", status="CLOSED", qty_raw="1000000", decimals=6, entry_price_usd=1.0, cost_usd=10,
                         entry_fees_usd=0.02, exit_fees_usd=0.02, high_water_price_usd=1.1, stop_loss_price_usd=0.9, realized_pnl_usd=pnl,
                         exit_reason=reason, strategy="SNIPE", profile=prof, entry_liquidity_usd=liq, exit_price_usd=1.0 + pnl / 10,
                         created_at=now - timedelta(minutes=60 - i * 10), closed_at=now - timedelta(minutes=55 - i * 10))
            s.add(p)
            await s.flush()
            for side, mid, fill in (("BUY", 1.0, 1.01), ("SELL", 1.0 + pnl / 10, 1.0 + pnl / 10 - 0.01)):
                s.add(Order(idempotency_key=f"k{i}{side}", position_id=p.id, token_id=t.id, side=side, mode="PAPER", status="FILLED",
                            input_mint="a", output_mint="b", in_amount_raw="1", slippage_bps=300, fill_price_usd=fill,
                            mid_price_usd=mid if i < 2 else None, slippage_cost_usd=0.01, fee_usd=0.02))
        s.add(SystemLog(level="INFO", agent="FILTER", event="snipe_reject", message="x",
                        data={"profile": "DEX_SCALPING", "reasons": ["liquidity $9,347 < $25,000 (exit would move the price too much)"]}))
        await s.commit()


@pytest.mark.asyncio
async def test_analysis_groups_by_profile_age_liquidity_entry_and_exit(db):
    await _seed(db)
    async with db.session() as s:
        a = await analysis(s)
    assert a["overall"]["trades"] == 3 and a["overall"]["assessment"]["verdict"] == "insufficient_sample"
    assert set(a["by_profile"]) == {"PUMPSWAP_DEX", "NEW_POOL"} and a["by_profile"]["PUMPSWAP_DEX"]["trades"] == 2
    assert set(a["by_liquidity"]) == {"$25k-100k", "<$10k"} and set(a["by_token_age"]) == {"1-6h"}
    assert a["by_entry"]["first_entry"]["trades"] == 1 and a["by_entry"]["reentry"]["trades"] == 2  # same token traded again
    assert a["overall"]["theoretical"]["trades_with_mid_prices"] == 2  # the third trade has no mid price: no theoretical result
    assert a["by_exit_reason"]["TRAILING_STOP"]["trades"] == 1 and a["post_exit"][0]["snapshots_after_exit"] == 0
    rej = a["rejections"]["profiles"]["DEX_SCALPING"]
    assert rej["rejected"] == 1 and rej["top_reasons"][0][0].startswith("liquidity # < #")


@pytest.mark.asyncio
async def test_api_exposes_discovery_health_and_performance_analysis(client):  # noqa: F811
    r = await client.get("/api/v1/discovery/health", headers=H)
    assert r.status_code == 200
    body = r.json()
    assert {"sources", "backlog", "coverage_note", "market_validation"} <= set(body) and "Not every Solana token" in body["coverage_note"]
    assert "?" not in body["chain_ws"]["url_host"]  # never the query string (provider keys live there)
    r = await client.get("/api/v1/performance/analysis?days=3", headers=H)
    assert r.status_code == 200 and r.json()["min_sample"] == 30
    assert (await client.get("/api/v1/performance/analysis?mode=X", headers=H)).status_code == 400
