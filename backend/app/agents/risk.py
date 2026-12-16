"""AGENT 05 — RISK MANAGER: deterministic capital-protection engine.

Pure, deterministic rules. No AI input. Holds final authority to reject any trade.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.agents.base import BaseAgent
from app.schemas.agents import AnalysisReport, Candidate, RiskDecision, RiskDecisionStatus, SecurityReport, Tier, Verdict
from app.schemas.config import TradingConfig


@dataclass
class PortfolioState:
    equity_usd: float
    cash_usd: float
    exposure_usd: float  # current value of open positions
    open_positions: int
    day_start_equity_usd: float
    trades_today: int
    consecutive_losses: int
    held_mints: set[str] = field(default_factory=set)
    cooldown_mints: set[str] = field(default_factory=set)

    @property
    def daily_drawdown_pct(self) -> float:
        if self.day_start_equity_usd <= 0:
            return 0.0
        return max(0.0, (self.day_start_equity_usd - self.equity_usd) / self.day_start_equity_usd * 100)


@dataclass
class PositionView:
    id: int
    entry_price: float
    high_water: float
    stop_loss_price: float
    take_profit_price: float | None
    trailing_active: bool
    trailing_stop_price: float | None
    opened_at: datetime


@dataclass
class PositionUpdate:
    high_water: float
    trailing_active: bool
    trailing_stop_price: float | None
    exit_reason: str | None = None


class RiskManager(BaseAgent):
    name = "RISK"
    code = "05"
    role = "Deterministic capital protection"

    def __init__(self, logger=None) -> None:  # noqa: ANN001
        super().__init__(logger)
        self.halted = False
        self.halt_reason: str | None = None
        self.approved = 0
        self.rejected = 0

    # ---------------- kill switch / halts ----------------
    def halt(self, reason: str) -> None:
        self.halted = True
        self.halt_reason = reason
        self.stats.extra["halted"] = True
        self.stats.extra["halt_reason"] = reason

    def resume(self) -> None:
        self.halted = False
        self.halt_reason = None
        self.stats.extra["halted"] = False
        self.stats.extra["halt_reason"] = None

    def check_circuit_breakers(self, pf: PortfolioState, cfg: TradingConfig) -> str | None:
        """Return a halt reason if a hard daily limit has been breached."""
        if pf.daily_drawdown_pct >= cfg.max_daily_drawdown_pct:
            return f"Daily drawdown {pf.daily_drawdown_pct:.2f}% ≥ limit {cfg.max_daily_drawdown_pct:.2f}%"
        if pf.consecutive_losses >= cfg.max_consecutive_losses:
            return f"{pf.consecutive_losses} consecutive losses ≥ limit {cfg.max_consecutive_losses}"
        return None

    # ---------------- entry approval ----------------
    def approve_entry(self, cand: Candidate, sec: SecurityReport, ana: AnalysisReport, pf: PortfolioState,
                      cfg: TradingConfig, *, price_impact_pct: float | None = None, now: datetime | None = None) -> RiskDecision:
        now = now or datetime.now(UTC)
        reasons: list[str] = []
        checks: dict[str, object] = {}

        def check(name: str, ok: bool, msg: str) -> None:
            checks[name] = ok
            if not ok:
                reasons.append(msg)

        check("not_halted", not self.halted, f"Trading halted: {self.halt_reason}")
        breaker = self.check_circuit_breakers(pf, cfg)
        check("circuit_breakers", breaker is None, breaker or "")
        check("security_pass", sec.verdict == Verdict.PASS, f"Security verdict {sec.verdict.value} (only PASS is tradeable)")
        check("score", ana.score >= cfg.min_score and ana.tier in (Tier.OPPORTUNITY, Tier.HIGH_PRIORITY),
              f"Score {ana.score:.1f} / tier {ana.tier.value} below entry threshold {cfg.min_score}")
        check("confidence", ana.confidence >= cfg.min_confidence, f"Confidence {ana.confidence:.2f} < {cfg.min_confidence:.2f}")
        check("max_positions", pf.open_positions < cfg.max_open_positions, f"Open positions {pf.open_positions} ≥ max {cfg.max_open_positions}")
        check("daily_trades", pf.trades_today < cfg.max_daily_trades, f"Daily trade limit {cfg.max_daily_trades} reached")
        check("not_held", cand.mint not in pf.held_mints, "Already holding this token")
        check("cooldown", cand.mint not in pf.cooldown_mints, "Token in post-trade cooldown")
        liq = cand.market.liquidity_usd or 0
        check("min_liquidity", liq >= cfg.filters.min_liquidity_usd, f"Liquidity ${liq:,.0f} below minimum")
        stale = (now - cand.market.fetched_at).total_seconds()
        check("fresh_data", stale <= cfg.stale_data_seconds, f"Market data is stale ({stale:.0f}s old)")
        price = cand.market.price_usd
        check("price_known", bool(price and price > 0), "Price unavailable")
        if price_impact_pct is not None:
            check("price_impact", price_impact_pct <= cfg.max_price_impact_pct,
                  f"Quoted price impact {price_impact_pct:.2f}% > {cfg.max_price_impact_pct:.2f}%")

        # ---- sizing ----
        size = min(
            pf.equity_usd * cfg.max_position_pct / 100,
            cfg.max_position_usd,
            pf.cash_usd,
            liq * cfg.max_pool_share_pct / 100,
        )
        exposure_room = pf.equity_usd * cfg.max_portfolio_exposure_pct / 100 - pf.exposure_usd
        size = min(size, max(0.0, exposure_room))
        checks["size_usd"] = round(size, 2)
        checks["exposure_room_usd"] = round(exposure_room, 2)
        check("exposure", exposure_room > 1.0, f"Portfolio exposure limit {cfg.max_portfolio_exposure_pct}% reached")
        check("min_size", size >= 1.0, f"Computed position size ${size:.2f} too small (cash/limits)")

        ok = not reasons
        if ok:
            self.approved += 1
        else:
            self.rejected += 1
        self.stats.extra.update({"approved": self.approved, "rejected": self.rejected})
        self.stats.tasks_completed += 1
        self.stats.last_activity = now
        self.heartbeat()
        return RiskDecision(
            status=RiskDecisionStatus.APPROVED if ok else RiskDecisionStatus.REJECTED,
            size_usd=round(size, 2) if ok else 0.0,
            reasons=reasons,
            checks=checks,
            stop_loss_price=price * (1 - cfg.stop_loss_pct / 100) if price else None,
            take_profit_price=price * (1 + cfg.take_profit_pct / 100) if price else None,
        )

    # ---------------- exits ----------------
    @staticmethod
    def evaluate_position(p: PositionView, price: float, cfg: TradingConfig, now: datetime | None = None) -> PositionUpdate:
        """Update trailing state and decide whether to exit. Order: stop → trailing → TP → max hold."""
        now = now or datetime.now(UTC)
        hw = max(p.high_water, price)
        trailing_active = p.trailing_active or price >= p.entry_price * (1 + cfg.trailing_activation_pct / 100)
        trail_px = p.trailing_stop_price
        if trailing_active:
            candidate = hw * (1 - cfg.trailing_distance_pct / 100)
            trail_px = max(trail_px or 0.0, candidate)
        upd = PositionUpdate(high_water=hw, trailing_active=trailing_active, trailing_stop_price=trail_px)
        if price <= p.stop_loss_price:
            upd.exit_reason = "STOP_LOSS"
        elif trailing_active and trail_px is not None and price <= trail_px:
            upd.exit_reason = "TRAILING_STOP"
        elif p.take_profit_price is not None and price >= p.take_profit_price:
            upd.exit_reason = "TAKE_PROFIT"
        elif (now - p.opened_at).total_seconds() >= cfg.max_hold_minutes * 60:
            upd.exit_reason = "MAX_HOLD"
        return upd
