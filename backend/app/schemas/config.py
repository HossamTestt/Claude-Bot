"""Runtime trading configuration (persisted in DB, editable from the dashboard).

All defaults are *initial, configurable* values — not validated or optimal settings.
"""
from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TradingMode(StrEnum):
    PAPER = "PAPER"
    APPROVAL = "APPROVAL"
    LIVE = "LIVE"


class EmergencyAction(StrEnum):
    CLOSE_ALL = "CLOSE_ALL"
    HOLD = "HOLD"  # halt new entries, keep monitoring stops on existing positions


class ScoringWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")
    momentum: float = Field(15, ge=0, le=100)
    volume_growth: float = Field(12, ge=0, le=100)
    liquidity: float = Field(14, ge=0, le=100)
    market_cap: float = Field(8, ge=0, le=100)
    buy_pressure: float = Field(14, ge=0, le=100)
    trade_activity: float = Field(10, ge=0, le=100)
    holder_distribution: float = Field(12, ge=0, le=100)
    holder_growth: float = Field(5, ge=0, le=100)
    volatility: float = Field(5, ge=0, le=100)
    token_age: float = Field(5, ge=0, le=100)
    smart_wallets: float = Field(0, ge=0, le=100)  # no reliable free data source → 0 by default


class FilterRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reject_mint_authority: bool = True
    reject_freeze_authority: bool = True
    min_liquidity_usd: float = Field(15_000, ge=0)
    max_top10_holder_pct: float = Field(35, ge=0, le=100)
    max_single_holder_pct: float = Field(12, ge=0, le=100)
    min_lp_locked_pct: float = Field(80, ge=0, le=100)  # below → REVIEW
    reject_transfer_fee: bool = True
    reject_danger_risks: bool = True
    min_token_age_minutes: float = Field(10, ge=0)  # younger → REVIEW
    max_token_age_hours: float = Field(24 * 14, ge=0)  # older → REJECT (not a "new opportunity")
    review_on_insider_network: bool = True
    min_h1_sells_if_buys: int = Field(5, ge=0)  # buys but ~no sells in 1h → honeypot-like REJECT


class TradingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: TradingMode = TradingMode.PAPER
    autonomous: bool = True  # False = pipeline analyses but never opens positions

    # analyst thresholds
    min_score: float = Field(80, ge=0, le=100)
    watchlist_score: float = Field(70, ge=0, le=100)
    high_priority_score: float = Field(90, ge=0, le=100)
    min_confidence: float = Field(0.6, ge=0, le=1)
    weights: ScoringWeights = ScoringWeights()
    filters: FilterRules = FilterRules()

    # risk
    max_position_pct: float = Field(2.0, gt=0, le=100)
    max_position_usd: float = Field(250, gt=0)
    max_portfolio_exposure_pct: float = Field(10.0, gt=0, le=100)
    max_open_positions: int = Field(3, ge=0, le=50)
    stop_loss_pct: float = Field(6.0, gt=0, le=90)
    take_profit_pct: float = Field(25.0, gt=0, le=1000)
    trailing_activation_pct: float = Field(12.0, gt=0, le=1000)
    trailing_distance_pct: float = Field(6.0, gt=0, le=90)
    max_daily_drawdown_pct: float = Field(5.0, gt=0, le=100)
    max_consecutive_losses: int = Field(4, ge=1)
    max_daily_trades: int = Field(20, ge=0)
    max_slippage_bps: int = Field(300, ge=1, le=5000)
    max_price_impact_pct: float = Field(3.0, gt=0, le=50)
    max_pool_share_pct: float = Field(1.0, gt=0, le=100)  # position ≤ x% of pool liquidity
    max_hold_minutes: float = Field(240, gt=0)
    token_cooldown_minutes: float = Field(120, ge=0)
    scalp_enabled: bool = True
    scalp_pullback_pct: float = Field(10.0, ge=1.0, le=80.0)
    scalp_min_buys_m5: int = Field(8, ge=1)
    scalp_min_buy_ratio: float = Field(1.25, ge=1.0, le=10.0)
    scalp_max_reentries: int = Field(3, ge=1, le=20)
    scalp_reentry_cooldown_minutes: float = Field(1.0, ge=0.0, le=60.0)
    emergency_action: EmergencyAction = EmergencyAction.CLOSE_ALL
    min_sol_reserve: float = Field(0.05, ge=0)  # live: keep for fees

    # paper simulation
    paper_starting_balance_usd: float = Field(10_000, gt=0)
    paper_extra_slippage_bps: int = Field(50, ge=0, le=2000)
    network_fee_lamports: int = Field(105_000, ge=0)  # base + priority estimate per swap

    # scheduling
    pump_graduated_only: bool = True  # only feed graduated Pump.fun migrations (movers) into trading pipeline
    scan_interval_seconds: int = Field(10, ge=10, le=3600)
    monitor_interval_seconds: int = Field(10, ge=3, le=600)
    max_candidates_per_scan: int = Field(15, ge=1, le=100)
    reprocess_after_minutes: float = Field(30, ge=1)
    stale_data_seconds: int = Field(90, ge=10)
    proposal_ttl_seconds: int = Field(300, ge=30)

    @model_validator(mode="after")
    def _thresholds(self) -> TradingConfig:
        if not (self.watchlist_score <= self.min_score <= self.high_priority_score):
            raise ValueError("require watchlist_score <= min_score <= high_priority_score")
        if self.trailing_distance_pct >= self.trailing_activation_pct + 100:
            raise ValueError("trailing distance too large")
        return self


class ConfigPatch(BaseModel):
    """Partial update; nested dicts are merged."""
    model_config = ConfigDict(extra="forbid")
    values: dict
