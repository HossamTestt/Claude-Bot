"""Typed input/output contracts exchanged between agents."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class MarketData(BaseModel):
    """Normalised pair/market metadata (DexScreener-shaped, source-agnostic)."""
    source: str
    fetched_at: datetime
    price_usd: float | None = None
    liquidity_usd: float | None = None
    market_cap_usd: float | None = None
    fdv_usd: float | None = None
    volume_m5: float | None = None
    volume_h1: float | None = None
    volume_h24: float | None = None
    buys_m5: int | None = None
    sells_m5: int | None = None
    buys_h1: int | None = None
    sells_h1: int | None = None
    buys_h24: int | None = None
    sells_h24: int | None = None
    price_change_m5: float | None = None
    price_change_h1: float | None = None
    price_change_h24: float | None = None
    pair_created_at: datetime | None = None
    pair_address: str | None = None
    dex_id: str | None = None
    quote_symbol: str | None = None
    socials: list[str] = Field(default_factory=list)  # the coin's website and social media links (DexScreener "info")


class Candidate(BaseModel):
    """SCOUT output."""
    mint: str
    symbol: str | None = None
    name: str | None = None
    discovery_source: str
    market: MarketData
    signals: list[str] = Field(default_factory=list)  # e.g. "volume_spike", "buyer_surge"

    @property
    def age_minutes(self) -> float | None:
        if not self.market.pair_created_at:
            return None
        return (self.market.fetched_at - self.market.pair_created_at).total_seconds() / 60


class Verdict(StrEnum):
    PASS = "PASS"
    REJECT = "REJECT"
    REVIEW = "REVIEW"


class SecurityReport(BaseModel):
    """FILTER output. Never asserts safety — only facts, indicators and gaps."""
    mint: str
    verdict: Verdict
    reasons: list[str] = Field(default_factory=list)
    risk_indicators: list[str] = Field(default_factory=list)
    verified_facts: dict[str, Any] = Field(default_factory=dict)
    unavailable: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    top10_holder_pct: float | None = None
    holder_count: int | None = None
    holders: list[tuple[str, int]] = Field(default_factory=list, exclude=True)  # RugCheck: (owner, raw amount); not stored
    disclaimer: str = "A PASS means no configured rejection rule fired on available data. It is not a safety guarantee."


class Tier(StrEnum):
    REJECT = "REJECT"
    WATCHLIST = "WATCHLIST"
    OPPORTUNITY = "OPPORTUNITY"
    HIGH_PRIORITY = "HIGH_PRIORITY"


class FactorScore(BaseModel):
    name: str
    score: float | None  # 0..100, None = unavailable
    weight: float
    value: Any = None
    note: str = ""


class AnalysisReport(BaseModel):
    """ANALYST output."""
    mint: str
    score: float
    tier: Tier
    confidence: float
    factors: list[FactorScore]
    explanation: str
    warnings: list[str] = Field(default_factory=list)
    ai_review: dict[str, Any] | None = None


class RiskDecisionStatus(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class RiskDecision(BaseModel):
    """RISK MANAGER output."""
    status: RiskDecisionStatus
    size_usd: float = 0.0
    reasons: list[str] = Field(default_factory=list)
    checks: dict[str, Any] = Field(default_factory=dict)
    stop_loss_price: float | None = None
    take_profit_price: float | None = None
    strategy: str = "STANDARD"
    profile: str | None = None


class ExitSignal(BaseModel):
    position_id: int
    reason: str  # STOP_LOSS | TAKE_PROFIT | TRAILING_STOP | MAX_HOLD | EMERGENCY | MANUAL
    price_usd: float | None


class ExecutionResult(BaseModel):
    """EXECUTOR output."""
    ok: bool
    order_id: int | None = None
    signature: str | None = None
    fill_price_usd: float | None = None
    qty_raw: int | None = None
    notional_usd: float | None = None
    fee_usd: float = 0.0
    slippage_cost_usd: float = 0.0
    price_impact_pct: float | None = None
    error: str | None = None
    duplicate: bool = False
