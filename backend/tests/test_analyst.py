from __future__ import annotations

import pytest

from app.agents.analyst import AnalystAgent, analyse
from app.schemas.agents import SecurityReport, Tier, Verdict
from app.schemas.config import TradingConfig
from tests.conftest import make_candidate

CFG = TradingConfig()
SEC = SecurityReport(mint="m", verdict=Verdict.PASS, top10_holder_pct=15, holder_count=3000)


def test_strong_token_scores_as_opportunity_and_is_explainable():
    r = analyse(make_candidate(), SEC, CFG)
    assert 80 <= r.score <= 100
    assert r.tier in (Tier.OPPORTUNITY, Tier.HIGH_PRIORITY)
    assert all(f.score is None or 0 <= f.score <= 100 for f in r.factors)
    names = {f.name for f in r.factors}
    assert {"momentum", "liquidity", "buy_pressure", "holder_distribution", "smart_wallets"} <= names
    assert "Score" in r.explanation and "Strongest" in r.explanation


def test_missing_data_renormalises_and_lowers_confidence_with_warnings():
    c = make_candidate(market={"price_change_h1": None, "volume_m5": None, "buys_h1": None, "sells_h1": None})
    r = analyse(c, SecurityReport(mint="m", verdict=Verdict.PASS), CFG)
    assert r.confidence < 0.6
    assert any("below minimum" in w for w in r.warnings)
    assert any(w.startswith("momentum: data unavailable") for w in r.warnings)
    unavailable = {f.name for f in r.factors if f.score is None}
    assert {"momentum", "volume_growth", "buy_pressure", "trade_activity", "holder_distribution"} <= unavailable


def test_weak_token_rejected():
    c = make_candidate(market={"price_change_h1": -30, "buys_h1": 100, "sells_h1": 400, "buys_m5": 5, "sells_m5": 30,
                               "volume_m5": 100, "liquidity_usd": 12_000})
    r = analyse(c, SecurityReport(mint="m", verdict=Verdict.PASS, top10_holder_pct=38, holder_count=150), CFG)
    assert r.tier == Tier.REJECT and r.score < 70


def test_parabolic_move_scores_lower_momentum_than_steady():
    steady = analyse(make_candidate(market={"price_change_h1": 40}), SEC, CFG)
    parabolic = analyse(make_candidate(market={"price_change_h1": 900}), SEC, CFG)
    m = lambda r: next(f.score for f in r.factors if f.name == "momentum")  # noqa: E731
    assert m(parabolic) < m(steady)


def test_thresholds_are_configurable():
    r_default = analyse(make_candidate(), SEC, CFG)
    strict = CFG.model_copy(update={"min_score": 99, "high_priority_score": 100, "watchlist_score": 50})
    assert analyse(make_candidate(), SEC, strict).tier == Tier.WATCHLIST
    assert r_default.tier != Tier.WATCHLIST


def test_holder_growth_needs_history():
    r1 = analyse(make_candidate(), SEC, CFG, holder_history=[1000])
    r2 = analyse(make_candidate(), SEC, CFG, holder_history=[1000, 1200])
    hg = lambda r: next(f for f in r.factors if f.name == "holder_growth")  # noqa: E731
    assert hg(r1).score is None and hg(r2).score == 100


class _Advisor:
    def __init__(self, out):
        self.out = out
        self.facts = None

    async def review(self, facts):
        self.facts = facts
        return self.out


@pytest.mark.asyncio
async def test_ai_advisor_can_only_veto():
    veto = _Advisor({"status": "ok", "veto": True, "concerns": ["liquidity thin vs volume"], "summary": "x"})
    r = await AnalystAgent(advisor=veto).analyse(make_candidate(), SEC, CFG)
    assert r.tier == Tier.WATCHLIST and any("vetoed" in w for w in r.warnings)
    # facts must not contain token name/symbol (prompt-injection surface)
    assert "GOOD" not in str(veto.facts)

    ok = _Advisor({"status": "ok", "veto": False, "concerns": [], "summary": "fine"})
    base = analyse(make_candidate(), SEC, CFG)
    r2 = await AnalystAgent(advisor=ok).analyse(make_candidate(), SEC, CFG)
    assert r2.score == base.score and r2.tier == base.tier  # never raised

    down = _Advisor({"status": "unavailable", "error": "connection error"})
    r3 = await AnalystAgent(advisor=down).analyse(make_candidate(), SEC, CFG)
    assert r3.tier == base.tier and r3.ai_review["status"] == "unavailable"
