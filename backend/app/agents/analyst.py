"""AGENT 03 — ANALYST: explainable 0–100 opportunity scoring.

Each factor is scored 0..100 from real data or marked unavailable (None). The final score is a
weighted mean over *available* factors; confidence = share of configured weight that had data.
Thresholds are initial configurable values, not validated trading signals.
"""
from __future__ import annotations

import math
from typing import Any

from app.agents.base import BaseAgent
from app.schemas.agents import AnalysisReport, Candidate, FactorScore, SecurityReport, Tier
from app.schemas.config import TradingConfig

Factor = tuple[str, float | None, Any, str]


def _clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def _log_band(x: float, lo: float, hi: float) -> float:
    """log10 scale: x<=lo → 0, x>=hi → 100."""
    if x <= 0:
        return 0.0
    return _clamp((math.log10(x) - math.log10(lo)) / (math.log10(hi) - math.log10(lo)) * 100)


def _momentum(chg_h1: float) -> float:
    # sweet spot +10%..+80%; negative → low; parabolic (>300%) heavily discounted
    if chg_h1 <= -20:
        return 0
    if chg_h1 < 0:
        return _clamp(30 + chg_h1 * 1.5)  # -20..0 → 0..30
    if chg_h1 <= 10:
        return 30 + chg_h1 * 4  # 30..70
    if chg_h1 <= 80:
        return 70 + (chg_h1 - 10) * (30 / 70)  # 70..100
    if chg_h1 <= 300:
        return 100 - (chg_h1 - 80) * (40 / 220)  # 100..60
    return _clamp(60 - (chg_h1 - 300) / 10, 20, 60)


def score_factors(c: Candidate, sec: SecurityReport, holder_history: list[int] | None = None) -> list[Factor]:
    m = c.market
    out: list[Factor] = []

    # 1 momentum
    if m.price_change_h1 is None:
        out.append(("momentum", None, None, "1h price change unavailable"))
    else:
        s = _momentum(m.price_change_h1)
        if m.price_change_m5 is not None and m.price_change_m5 < -10:
            s *= 0.6
        out.append(("momentum", s, {"h1_pct": m.price_change_h1, "m5_pct": m.price_change_m5}, "Rewards steady gains, discounts dumps and parabolic spikes"))

    # 2 volume growth: m5 pace vs 1h average pace, plus turnover vs liquidity
    if m.volume_m5 is None or not m.volume_h1:
        out.append(("volume_growth", None, None, "volume windows unavailable"))
    else:
        accel = m.volume_m5 / (m.volume_h1 / 12)
        s = _clamp(accel / 3 * 100)  # 3x pace → 100
        out.append(("volume_growth", s, {"m5_vs_h1_pace": round(accel, 2)}, "5-minute volume pace relative to 1h average"))

    # 3 liquidity
    if m.liquidity_usd is None:
        out.append(("liquidity", None, None, "liquidity unavailable"))
    else:
        out.append(("liquidity", _log_band(m.liquidity_usd, 10_000, 500_000), {"usd": m.liquidity_usd}, "log scale $10k→0 … $500k→100"))

    # 4 market cap: preference band $100k–$10M
    mc = m.market_cap_usd or m.fdv_usd
    if mc is None:
        out.append(("market_cap", None, None, "market cap unavailable"))
    else:
        if mc < 100_000:
            s = _log_band(mc, 10_000, 100_000) * 0.7
        elif mc <= 10_000_000:
            s = 100.0
        else:
            s = _clamp(100 - _log_band(mc, 10_000_000, 1_000_000_000))
        out.append(("market_cap", s, {"usd": mc}, "preference band $100k–$10M"))

    # 5 buy pressure
    if m.buys_h1 is None or m.sells_h1 is None or (m.buys_h1 + m.sells_h1) == 0:
        out.append(("buy_pressure", None, None, "buy/sell counts unavailable"))
    else:
        r_h1 = m.buys_h1 / (m.buys_h1 + m.sells_h1)
        r_m5 = (m.buys_m5 / (m.buys_m5 + m.sells_m5)) if m.buys_m5 is not None and m.sells_m5 and (m.buys_m5 + m.sells_m5) else r_h1
        r = 0.6 * r_h1 + 0.4 * r_m5
        out.append(("buy_pressure", _clamp((r - 0.4) / 0.25 * 100), {"buy_ratio_h1": round(r_h1, 3), "buy_ratio_m5": round(r_m5, 3)}, "buy share of txns: 40%→0, 65%→100"))

    # 6 trade activity (proxy — DexScreener does not expose unique buyers)
    if m.buys_h1 is None or m.sells_h1 is None:
        out.append(("trade_activity", None, None, "transaction counts unavailable"))
    else:
        n = m.buys_h1 + m.sells_h1
        out.append(("trade_activity", _log_band(n, 50, 5_000), {"txns_h1": n}, "PROXY for unique buyers (txn count, not unique wallets)"))

    # 7 holder distribution (from FILTER, pools excluded)
    if sec.top10_holder_pct is None:
        out.append(("holder_distribution", None, None, "holder distribution unavailable"))
    else:
        s = _clamp(100 - (sec.top10_holder_pct - 10) * (100 / 30))  # ≤10% → 100, ≥40% → 0
        if sec.holder_count is not None and sec.holder_count < 200:
            s *= 0.7
        out.append(("holder_distribution", s, {"top10_pct": sec.top10_holder_pct, "holders": sec.holder_count}, "lower concentration is better"))

    # 8 holder growth — needs ≥2 observations over time
    hh = [h for h in (holder_history or []) if h]
    if len(hh) < 2:
        out.append(("holder_growth", None, None, "needs ≥2 holder-count observations (accumulates across scans)"))
    else:
        g = (hh[-1] - hh[0]) / max(hh[0], 1) * 100
        out.append(("holder_growth", _clamp(50 + g * 2.5), {"growth_pct": round(g, 2), "observations": len(hh)}, "holder count change across observations"))

    # 9 volatility (lower is better for risk; extreme 5m swings penalised)
    if m.price_change_m5 is None:
        out.append(("volatility", None, None, "5m change unavailable"))
    else:
        out.append(("volatility", _clamp(100 - abs(m.price_change_m5) * 4), {"abs_m5_pct": abs(m.price_change_m5)}, "|5m move| 0%→100, ≥25%→0"))

    # 10 token age: prefer 30 min – 48 h
    age = c.age_minutes
    if age is None:
        out.append(("token_age", None, None, "pair age unavailable"))
    else:
        if age < 30:
            s = age / 30 * 60
        elif age <= 48 * 60:
            s = 100
        else:
            s = _clamp(100 - (age - 48 * 60) / (12 * 24 * 60) * 100, 20, 100)
        out.append(("token_age", s, {"minutes": round(age, 1)}, "preference 30min–48h"))

    # 11 smart wallets — no reliable data source integrated
    out.append(("smart_wallets", None, None, "no reliable smart-wallet data source configured"))
    return out


def tier_for(score: float, cfg: TradingConfig) -> Tier:
    if score >= cfg.high_priority_score:
        return Tier.HIGH_PRIORITY
    if score >= cfg.min_score:
        return Tier.OPPORTUNITY
    if score >= cfg.watchlist_score:
        return Tier.WATCHLIST
    return Tier.REJECT


def analyse(c: Candidate, sec: SecurityReport, cfg: TradingConfig, holder_history: list[int] | None = None) -> AnalysisReport:
    weights = cfg.weights.model_dump()
    raw = score_factors(c, sec, holder_history)
    factors: list[FactorScore] = []
    total_w = sum(weights.values()) or 1.0
    avail_w = 0.0
    acc = 0.0
    warnings: list[str] = []
    for name, s, value, note in raw:
        w = float(weights.get(name, 0))
        factors.append(FactorScore(name=name, score=None if s is None else round(s, 2), weight=w, value=value, note=note))
        if s is None:
            if w > 0:
                warnings.append(f"{name}: data unavailable ({note}) — excluded, weights renormalised")
            continue
        avail_w += w
        acc += s * w
    score = round(acc / avail_w, 2) if avail_w else 0.0
    confidence = round(avail_w / total_w, 3)
    if confidence < cfg.min_confidence:
        warnings.append(f"confidence {confidence:.2f} below minimum {cfg.min_confidence:.2f} — not eligible for execution")
    warnings.append("trade_activity uses transaction count as a proxy; unique-buyer data is not available from the configured sources")
    tier = tier_for(score, cfg)
    ranked = sorted((f for f in factors if f.score is not None and f.weight > 0), key=lambda f: f.score or 0)
    weak = ", ".join(f"{f.name} {f.score:.0f}" for f in ranked[:2])
    strong = ", ".join(f"{f.name} {f.score:.0f}" for f in ranked[-2:][::-1])
    explanation = (f"Score {score:.1f}/100 ({tier.value}) from {sum(1 for f in factors if f.score is not None)} of "
                   f"{len(factors)} factors, confidence {confidence:.0%}. Strongest: {strong or 'n/a'}. Weakest: {weak or 'n/a'}.")
    return AnalysisReport(mint=c.mint, score=score, tier=tier, confidence=confidence, factors=factors,
                          explanation=explanation, warnings=warnings)


class AnalystAgent(BaseAgent):
    name = "ANALYST"
    code = "03"
    role = "Opportunity scoring (0–100)"

    def __init__(self, advisor=None, logger=None) -> None:  # noqa: ANN001
        super().__init__(logger)
        self.advisor = advisor

    async def analyse(self, c: Candidate, sec: SecurityReport, cfg: TradingConfig, holder_history: list[int] | None = None) -> AnalysisReport:
        async with self.task("analyse", items_in=1) as ctx:
            rep = analyse(c, sec, cfg, holder_history)
            # Optional AI advisory review — veto-only, only for tradeable tiers.
            if self.advisor and rep.tier in (Tier.OPPORTUNITY, Tier.HIGH_PRIORITY):
                facts = {
                    "score": rep.score, "confidence": rep.confidence,
                    "factors": {f.name: {"score": f.score, "value": f.value} for f in rep.factors},
                    "security_facts": sec.verified_facts, "risk_indicators_count": len(sec.risk_indicators),
                    "market": c.market.model_dump(exclude={"pair_address", "dex_id", "source", "fetched_at", "pair_created_at"}),
                    "age_minutes": c.age_minutes,
                }
                review = await self.advisor.review(facts)
                rep.ai_review = review
                if review.get("status") == "ok" and review.get("veto"):
                    rep.warnings.append("AI advisor vetoed: " + "; ".join(review.get("concerns") or [])[:300])
                    rep.tier = Tier.WATCHLIST
                    rep.explanation += " AI advisor veto → downgraded to WATCHLIST."
            ctx["items_out"] = 1
            return rep
