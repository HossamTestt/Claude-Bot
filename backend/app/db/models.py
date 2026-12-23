"""SQLAlchemy 2.x ORM models.

USD values/prices: double precision. On-chain token amounts: exact integers (raw units, stored
as strings where they can exceed 64-bit, e.g. 1e18-supply tokens).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Token(Base, TimestampMixin):
    __tablename__ = "tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mint: Mapped[str] = mapped_column(String(64), unique=True)
    symbol: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(String(256))
    decimals: Mapped[int | None] = mapped_column(Integer)
    pair_address: Mapped[str | None] = mapped_column(String(64))
    dex_id: Mapped[str | None] = mapped_column(String(64))
    pair_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discovery_source: Mapped[str | None] = mapped_column(String(64))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class MarketSnapshot(Base, TimestampMixin):
    __tablename__ = "market_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(32))
    price_usd: Mapped[float | None] = mapped_column(Float)
    liquidity_usd: Mapped[float | None] = mapped_column(Float)
    market_cap_usd: Mapped[float | None] = mapped_column(Float)
    fdv_usd: Mapped[float | None] = mapped_column(Float)
    volume_m5: Mapped[float | None] = mapped_column(Float)
    volume_h1: Mapped[float | None] = mapped_column(Float)
    volume_h24: Mapped[float | None] = mapped_column(Float)
    buys_m5: Mapped[int | None] = mapped_column(Integer)
    sells_m5: Mapped[int | None] = mapped_column(Integer)
    buys_h1: Mapped[int | None] = mapped_column(Integer)
    sells_h1: Mapped[int | None] = mapped_column(Integer)
    buys_h24: Mapped[int | None] = mapped_column(Integer)
    sells_h24: Mapped[int | None] = mapped_column(Integer)
    price_change_m5: Mapped[float | None] = mapped_column(Float)
    price_change_h1: Mapped[float | None] = mapped_column(Float)
    price_change_h24: Mapped[float | None] = mapped_column(Float)
    holder_count: Mapped[int | None] = mapped_column(Integer)
    __table_args__ = (Index("ix_snap_token_time", "token_id", "created_at"),)


class AgentRun(Base, TimestampMixin):
    __tablename__ = "agent_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent: Mapped[str] = mapped_column(String(32), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))  # ok | error
    items_in: Mapped[int] = mapped_column(Integer, default=0)
    items_out: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)


class SecurityCheck(Base, TimestampMixin):
    __tablename__ = "security_checks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id", ondelete="CASCADE"), index=True)
    verdict: Mapped[str] = mapped_column(String(16))  # PASS | REJECT | REVIEW
    reasons: Mapped[list[Any]] = mapped_column(JSON, default=list)
    risk_indicators: Mapped[list[Any]] = mapped_column(JSON, default=list)
    verified_facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    unavailable: Mapped[list[Any]] = mapped_column(JSON, default=list)
    sources: Mapped[list[Any]] = mapped_column(JSON, default=list)


class AnalysisResult(Base, TimestampMixin):
    __tablename__ = "analysis_results"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id", ondelete="CASCADE"), index=True)
    snapshot_id: Mapped[int | None] = mapped_column(ForeignKey("market_snapshots.id", ondelete="SET NULL"), index=True)
    score: Mapped[float] = mapped_column(Float)
    tier: Mapped[str] = mapped_column(String(16))  # REJECT | WATCHLIST | OPPORTUNITY | HIGH_PRIORITY
    confidence: Mapped[float] = mapped_column(Float)
    factors: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    explanation: Mapped[str] = mapped_column(Text, default="")
    warnings: Mapped[list[Any]] = mapped_column(JSON, default=list)
    ai_review: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class Opportunity(Base, TimestampMixin):
    __tablename__ = "opportunities"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id", ondelete="CASCADE"), index=True)
    state: Mapped[str] = mapped_column(String(32), index=True)
    score: Mapped[float | None] = mapped_column(Float)
    tier: Mapped[str | None] = mapped_column(String(16))
    security_check_id: Mapped[int | None] = mapped_column(ForeignKey("security_checks.id", ondelete="SET NULL"), index=True)
    analysis_id: Mapped[int | None] = mapped_column(ForeignKey("analysis_results.id", ondelete="SET NULL"), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    token: Mapped[Token] = relationship(lazy="joined")


class LifecycleEvent(Base, TimestampMixin):
    __tablename__ = "lifecycle_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(ForeignKey("opportunities.id", ondelete="CASCADE"), index=True)
    from_state: Mapped[str | None] = mapped_column(String(32))
    to_state: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(32))
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class TradeProposal(Base, TimestampMixin):
    __tablename__ = "trade_proposals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id", ondelete="SET NULL"), index=True)
    position_id: Mapped[int | None] = mapped_column(ForeignKey("positions.id", ondelete="SET NULL"))
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id", ondelete="CASCADE"))
    side: Mapped[str] = mapped_column(String(8))  # BUY | SELL
    mode: Mapped[str] = mapped_column(String(16))
    size_usd: Mapped[float | None] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), index=True)  # PENDING|APPROVED|REJECTED|EXPIRED|EXECUTED|FAILED|RISK_REJECTED
    risk_decision: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(32))


class Order(Base, TimestampMixin):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    proposal_id: Mapped[int | None] = mapped_column(ForeignKey("trade_proposals.id", ondelete="SET NULL"))
    position_id: Mapped[int | None] = mapped_column(ForeignKey("positions.id", ondelete="SET NULL"), index=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id", ondelete="CASCADE"))
    side: Mapped[str] = mapped_column(String(8))
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24), index=True)  # PENDING|SUBMITTED|FILLED|FAILED
    input_mint: Mapped[str] = mapped_column(String(64))
    output_mint: Mapped[str] = mapped_column(String(64))
    in_amount_raw: Mapped[str] = mapped_column(String(40))
    quoted_out_raw: Mapped[str | None] = mapped_column(String(40))
    filled_out_raw: Mapped[str | None] = mapped_column(String(40))
    slippage_bps: Mapped[int] = mapped_column(Integer)
    price_impact_pct: Mapped[float | None] = mapped_column(Float)
    fill_price_usd: Mapped[float | None] = mapped_column(Float)
    notional_usd: Mapped[float | None] = mapped_column(Float)
    fee_usd: Mapped[float] = mapped_column(Float, default=0.0)
    slippage_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    quote: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # theoretical price shown by the market data at decision time (vs fill_price_usd = executable/simulated fill price)
    mid_price_usd: Mapped[float | None] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Transaction(Base, TimestampMixin):
    __tablename__ = "transactions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    signature: Mapped[str] = mapped_column(String(128), unique=True)
    status: Mapped[str] = mapped_column(String(16))  # SIMULATED|SUBMITTED|CONFIRMED|FAILED|EXPIRED
    fee_lamports: Mapped[int | None] = mapped_column(BigInteger)
    last_valid_block_height: Mapped[int | None] = mapped_column(BigInteger)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class Position(Base, TimestampMixin):
    __tablename__ = "positions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id", ondelete="CASCADE"), index=True)
    opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id", ondelete="SET NULL"))
    mode: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)  # OPEN | CLOSING | CLOSED
    qty_raw: Mapped[str] = mapped_column(String(40))
    decimals: Mapped[int] = mapped_column(Integer)
    entry_price_usd: Mapped[float] = mapped_column(Float)
    cost_usd: Mapped[float] = mapped_column(Float)
    entry_fees_usd: Mapped[float] = mapped_column(Float, default=0.0)
    last_price_usd: Mapped[float | None] = mapped_column(Float)
    last_price_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    high_water_price_usd: Mapped[float] = mapped_column(Float)
    stop_loss_price_usd: Mapped[float] = mapped_column(Float)
    take_profit_price_usd: Mapped[float | None] = mapped_column(Float)
    trailing_active: Mapped[bool] = mapped_column(Boolean, default=False)
    trailing_stop_price_usd: Mapped[float | None] = mapped_column(Float)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exit_price_usd: Mapped[float | None] = mapped_column(Float)
    proceeds_usd: Mapped[float | None] = mapped_column(Float)
    exit_fees_usd: Mapped[float] = mapped_column(Float, default=0.0)
    realized_pnl_usd: Mapped[float | None] = mapped_column(Float)
    exit_reason: Mapped[str | None] = mapped_column(String(32))
    strategy: Mapped[str] = mapped_column(String(16), default="STANDARD", server_default="STANDARD")
    profile: Mapped[str | None] = mapped_column(String(32))  # SNIPE profile the position was opened under
    source: Mapped[str | None] = mapped_column(String(16))  # schemas.config.Source
    source_ref: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # copy trading: {"wallet", "signature"} of the copied buy
    # a partial take-profit: qty_raw is what is still held; cost_usd / entry_fees_usd stay those of the whole position
    partial_proceeds_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    partial_fees_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    partial_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tp_done: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # take-profit levels already sold
    exit_params: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # exit rules fixed at entry (schemas.config.exit_rules)
    entry_liquidity_usd: Mapped[float | None] = mapped_column(Float)  # for liquidity-collapse exits and re-entry checks
    token: Mapped[Token] = relationship(lazy="joined")


class TokenClaim(Base):
    """The source that bought a coin first (engine/sources.py): no other source may buy it again in the same mode."""
    __tablename__ = "token_claims"
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id", ondelete="CASCADE"), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), primary_key=True)
    source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SignalOutcome(Base, TimestampMixin):
    """What the price did after an entry signal, bought or not (engine/signal_lab.py)."""
    __tablename__ = "signal_outcomes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mint: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str | None] = mapped_column(String(64))
    profile: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), index=True)  # ACTIVE | DONE | INCOMPLETE
    entered: Mapped[bool] = mapped_column(Boolean, default=False)
    path: Mapped[list[Any]] = mapped_column(JSON, default=list)  # [[seconds since the signal, price], ...]
    baseline: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    current: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaperAccount(Base, TimestampMixin):
    __tablename__ = "paper_accounts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    starting_balance_usd: Mapped[float] = mapped_column(Float)
    cash_usd: Mapped[float] = mapped_column(Float)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class PortfolioSnapshot(Base, TimestampMixin):
    __tablename__ = "portfolio_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), index=True)
    cash_usd: Mapped[float] = mapped_column(Float)
    positions_value_usd: Mapped[float] = mapped_column(Float)
    equity_usd: Mapped[float] = mapped_column(Float)
    realized_pnl_usd: Mapped[float] = mapped_column(Float)
    unrealized_pnl_usd: Mapped[float] = mapped_column(Float)
    open_positions: Mapped[int] = mapped_column(Integer)


class RiskEvent(Base, TimestampMixin):
    __tablename__ = "risk_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(48), index=True)
    severity: Mapped[str] = mapped_column(String(16))
    position_id: Mapped[int | None] = mapped_column(ForeignKey("positions.id", ondelete="SET NULL"))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class SystemLog(Base, TimestampMixin):
    __tablename__ = "system_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    level: Mapped[str] = mapped_column(String(10), index=True)
    agent: Mapped[str] = mapped_column(String(32), index=True)
    event: Mapped[str] = mapped_column(String(64), index=True)
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ApiIntegration(Base):
    __tablename__ = "api_integrations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)
    status: Mapped[str] = mapped_column(String(24))  # OK | DEGRADED | DOWN | UNCONFIGURED | UNKNOWN
    requires_credentials: Mapped[bool] = mapped_column(Boolean, default=False)
    configured: Mapped[bool] = mapped_column(Boolean, default=True)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_latency_ms: Mapped[int | None] = mapped_column(Integer)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)


class ConfigEntry(Base):
    __tablename__ = "config_entries"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(32))


class PerformanceMetric(Base, TimestampMixin):
    __tablename__ = "performance_metrics"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(16))
    period: Mapped[str] = mapped_column(String(16))  # e.g. 2026-12-17 or "all"
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON)
    __table_args__ = (UniqueConstraint("mode", "period", name="uq_perf_mode_period"),)


class FundTransfer(Base, TimestampMixin):
    """Ledger of real SOL moving in (DEPOSIT) or out (WITHDRAW) of the trading wallet."""
    __tablename__ = "fund_transfers"
    __table_args__ = (UniqueConstraint("signature", name="uq_fund_transfers_signature"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # DEPOSIT | WITHDRAW
    status: Mapped[str] = mapped_column(String(16), index=True)  # SUBMITTED | CONFIRMED | FAILED | EXPIRED
    amount_lamports: Mapped[int] = mapped_column(BigInteger)
    fee_lamports: Mapped[int] = mapped_column(BigInteger, default=0)
    counterparty: Mapped[str] = mapped_column(String(64))  # deposit: sender, withdraw: destination
    signature: Mapped[str | None] = mapped_column(String(100))
    actor: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)
    block_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DiscoveredToken(Base):
    """Persistent discovery queue: every token any source reported, deduplicated by mint, kept across restarts.

    status: PENDING (seen, not evaluated) | TRACKING (launch being observed) | EVALUATED | DONE (bought or rejected for good)
            | EXPIRED (too old for its profile)."""
    __tablename__ = "discovery_queue"
    __table_args__ = (UniqueConstraint("mint", name="uq_discovery_queue_mint"), Index("ix_discovery_queue_status_seen", "status", "discovered_at"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mint: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(32))  # first source that reported it
    sources: Mapped[list[Any]] = mapped_column(JSON, default=list)  # every source that reported it
    pool_address: Mapped[str | None] = mapped_column(String(64))
    dex_id: Mapped[str | None] = mapped_column(String(32))
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    pair_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bonding_status: Mapped[str | None] = mapped_column(String(16))  # CURVE | COMPLETE | None (not a Pump.fun token / unknown)
    graduated: Mapped[bool] = mapped_column(Boolean, default=False)
    creator: Mapped[str | None] = mapped_column(String(64))
    price_usd: Mapped[float | None] = mapped_column(Float)
    liquidity_usd: Mapped[float | None] = mapped_column(Float)
    volume_h1_usd: Mapped[float | None] = mapped_column(Float)
    txns_h1: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    snapshot_price_sol: Mapped[float | None] = mapped_column(Float)
    snapshot_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_eval_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evaluations: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str | None] = mapped_column(Text)
    validation: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # cross-source market data check (engine/market_validation.py)


class ChainEvent(Base):
    """An on-chain discovery event (logsSubscribe hit), stored BEFORE it is processed so nothing is lost on a crash.

    status: RECEIVED (stored, not resolved yet) | RESOLVED (mint found, queued for discovery) | REJECTED (resolved, unusable:
            reason in `error`) | FAILED (could not fetch the transaction after the retries)."""
    __tablename__ = "chain_events"
    __table_args__ = (UniqueConstraint("signature", "adapter", "instruction", name="uq_chain_event"),
                      Index("ix_chain_events_status_received", "status", "received_at"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    signature: Mapped[str] = mapped_column(String(100))
    adapter: Mapped[str] = mapped_column(String(32))
    instruction: Mapped[str] = mapped_column(String(64))
    slot: Mapped[int | None] = mapped_column(Integer)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    status: Mapped[str] = mapped_column(String(16), default="RECEIVED")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    mint: Mapped[str | None] = mapped_column(String(64), index=True)
    pool_address: Mapped[str | None] = mapped_column(String(64))
    block_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
