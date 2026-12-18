"""AGENT 05 — RISK MANAGER: deterministic capital-protection engine.

Pure, deterministic rules. No AI input. Holds final authority to reject any trade.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.agents.base import BaseAgent
from app.schemas.agents import AnalysisReport, Candidate, RiskDecision, RiskDecisionStatus, SecurityReport, Tier, Verdict
from app.schemas.config import Strategy, TradingConfig, strategy_params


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


def snipe_exit_blockers(cand: Candidate, sec: SecurityReport, cfg: TradingConfig) -> list[str]:
    """SNIPE refuses only tokens it may not be able to sell. Everything else (score, holders, LP, age,
    mint authority) is accepted on purpose: the plan is to be out within minutes."""
    f = sec.verified_facts or {}
    m = cand.market
    out: list[str] = []
    if f.get("freeze_authority"):
        out.append("freeze authority active (your tokens could be frozen)")
    elif "freeze_authority" not in f:
        out.append("freeze authority could not be verified")
    if (f.get("transfer_fee_pct") or 0) > 0:
        out.append(f"transfer fee {f['transfer_fee_pct']}% (sell tax)")
    if f.get("restrictive_extensions"):
        out.append(f"restrictive Token-2022 extensions: {', '.join(f['restrictive_extensions'])}")
    if f.get("rugcheck_rugged"):
        out.append("RugCheck flags token as rugged")
    if m.buys_h1 is not None and m.sells_h1 is not None and m.buys_h1 >= 20 and m.sells_h1 < cfg.filters.min_h1_sells_if_buys:
        out.append(f"honeypot-like flow: {m.buys_h1} buys vs {m.sells_h1} sells in 1h (nobody is selling)")
    if m.liquidity_usd is None or m.liquidity_usd < cfg.snipe_min_liquidity_usd:
        out.append(f"liquidity ${m.liquidity_usd or 0:,.0f} < ${cfg.snipe_min_liquidity_usd:,.0f} (exit would move the price too much)")
    return out


def snipe_realness_issues(cand: Candidate, sec: SecurityReport, cfg: TradingConfig) -> list[str]:
    """Is this a real token with real two-sided trading (not a fresh rug, not wash-traded volume)?"""
    f = sec.verified_facts or {}
    m = cand.market
    out: list[str] = []
    age = cand.age_minutes
    if age is None:
        out.append("pair age unknown")
    elif age < cfg.snipe_min_age_minutes:
        out.append(f"pair only {age:.0f} min old (< {cfg.snipe_min_age_minutes:.0f})")
    if cfg.snipe_reject_mint_authority and f.get("mint_authority"):
        out.append("mint authority active (supply can be inflated)")
    buys, sells, vol = m.buys_h1, m.sells_h1, m.volume_h1
    if buys is None or sells is None or vol is None:
        out.append("1h buys/sells/volume unavailable")
    else:
        txns = buys + sells
        if txns < cfg.snipe_min_txns_h1:
            out.append(f"only {txns} txns in 1h (< {cfg.snipe_min_txns_h1})")
        if txns and sells / txns * 100 < cfg.snipe_min_sell_share_pct:
            out.append(f"sellers only {sells / txns * 100:.0f}% of 1h txns (< {cfg.snipe_min_sell_share_pct:.0f}%): one-sided flow")
        if vol < cfg.snipe_min_volume_h1_usd:
            out.append(f"1h volume ${vol:,.0f} < ${cfg.snipe_min_volume_h1_usd:,.0f}")
        if txns and vol / txns > cfg.snipe_max_avg_trade_usd:
            out.append(f"avg trade ${vol / txns:,.0f} > ${cfg.snipe_max_avg_trade_usd:,.0f} (few large trades faking volume)")
        if m.liquidity_usd and vol / m.liquidity_usd > cfg.snipe_max_turnover_h1:
            out.append(f"1h volume is {vol / m.liquidity_usd:.0f}x liquidity (> {cfg.snipe_max_turnover_h1:.0f}x): wash-trading suspicion")
    holders = sec.holder_count
    top10 = sec.top10_holder_pct
    top1 = f.get("top1_holder_pct_ex_pools")
    if holders is None or top10 is None:
        if cfg.snipe_require_holder_data:
            out.append("holder data unavailable (cannot verify real holders)")
    else:
        if holders < cfg.snipe_min_holders:
            out.append(f"only {holders} holders (< {cfg.snipe_min_holders})")
        if top10 > cfg.snipe_max_top10_holder_pct:
            out.append(f"top-10 holders own {top10:.0f}% (> {cfg.snipe_max_top10_holder_pct:.0f}%)")
        if top1 is not None and top1 > cfg.snipe_max_single_holder_pct:
            out.append(f"largest holder owns {top1:.0f}% (> {cfg.snipe_max_single_holder_pct:.0f}%)")
    return out


def snipe_entry_signal(cand: Candidate, cfg: TradingConfig, ta: dict[str, Any] | None) -> tuple[bool, str]:
    """Entry = live buy pressure + a technical setup with room to the take-profit.

    Two setups are accepted: MOMENTUM (price rising, EMA9 > EMA21 trend, RSI not overbought) and
    BOUNCE (green candle off a nearby support with buyers stepping in)."""
    m = cand.market
    buys, sells, chg = m.buys_m5, m.sells_m5, m.price_change_m5
    if buys is None or sells is None or chg is None:
        return False, "5-minute buys/sells/price change unavailable"
    if buys < cfg.snipe_min_buys_m5:
        return False, f"only {buys} buys in 5m (< {cfg.snipe_min_buys_m5})"
    if buys < cfg.snipe_min_buy_ratio * max(sells, 1):
        return False, f"buys/sells {buys}/{sells} below {cfg.snipe_min_buy_ratio:.2f}x"
    if chg > cfg.snipe_max_m5_change_pct:
        return False, f"5m change {chg:+.1f}% > {cfg.snipe_max_m5_change_pct:.0f}% (too vertical, likely the top)"
    flow = f"{buys} buys vs {sells} sells in 5m, price {chg:+.1f}%"
    if not cfg.snipe_require_ta:
        if chg < cfg.snipe_min_m5_change_pct:
            return False, f"5m change {chg:+.1f}% < {cfg.snipe_min_m5_change_pct:+.1f}%"
        return True, f"MOMENTUM: {flow}"
    if not ta or ta.get("signal") == "INSUFFICIENT_DATA":
        return False, "no chart history yet (needs ≥ 5 one-minute candles)"
    signal = ta.get("signal")
    rsi = ta.get("rsi_14")
    score = float(ta.get("bounce_score") or 0)
    room = ta.get("dist_to_resistance_pct")
    tech = f"TA {signal} {score:.0f}/100, RSI {rsi if rsi is not None else 'n/a'}"
    if signal in ("AT_RESISTANCE", "DOWNTREND"):
        return False, f"{tech}: no setup"
    if rsi is not None and rsi > cfg.snipe_max_rsi:
        return False, f"{tech}: RSI > {cfg.snipe_max_rsi:.0f} (overbought)"
    if score < cfg.snipe_min_ta_score:
        return False, f"{tech}: score < {cfg.snipe_min_ta_score:.0f}"
    if room is not None and room < cfg.snipe_min_room_to_resistance_pct:
        return False, f"{tech}: resistance only {room:.1f}% away (< {cfg.snipe_min_room_to_resistance_pct:.1f}% room)"
    if signal == "BULLISH_BOUNCE":
        return True, f"BOUNCE: {flow}; {tech}"
    ema9, ema21 = ta.get("ema_9"), ta.get("ema_21")
    if chg < cfg.snipe_min_m5_change_pct:
        return False, f"{tech}: 5m change {chg:+.1f}% < {cfg.snipe_min_m5_change_pct:+.1f}% and no bounce setup"
    if ema9 is not None and ema21 is not None and ema9 <= ema21:
        return False, f"{tech}: EMA9 ≤ EMA21, no uptrend"
    return True, f"MOMENTUM: {flow}; {tech}"


def snipe_reentry_block(history: list[tuple[datetime, float]], cfg: TradingConfig, now: datetime) -> str | None:
    """history = (closed_at, realized_pnl) of this token's SNIPE trades in the window, newest first."""
    if len(history) >= cfg.snipe_max_trades_per_token:
        return f"already {len(history)} trades on this token in {cfg.snipe_token_window_hours:g}h (max {cfg.snipe_max_trades_per_token})"
    if history:
        closed_at, pnl = history[0]
        mins = (now - closed_at).total_seconds() / 60
        wait = cfg.snipe_loss_cooldown_minutes if pnl <= 0 else cfg.snipe_cooldown_minutes
        if mins < wait:
            return f"last trade {'lost' if pnl <= 0 else 'won'} {mins:.0f} min ago, cooldown {wait:g} min"
    return None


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
    strategy: str = Strategy.STANDARD.value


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
        sp = strategy_params(cfg)
        if pf.daily_drawdown_pct >= sp["max_daily_drawdown_pct"]:
            return f"Daily drawdown {pf.daily_drawdown_pct:.2f}% ≥ limit {sp['max_daily_drawdown_pct']:.2f}%"
        if pf.consecutive_losses >= sp["max_consecutive_losses"]:
            return f"{pf.consecutive_losses} consecutive losses ≥ limit {sp['max_consecutive_losses']:.0f}"
        return None

    # ---------------- entry approval ----------------
    def approve_entry(self, cand: Candidate, sec: SecurityReport, ana: AnalysisReport, pf: PortfolioState,
                      cfg: TradingConfig, *, price_impact_pct: float | None = None, now: datetime | None = None,
                      ta: dict[str, Any] | None = None) -> RiskDecision:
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
        snipe = cfg.strategy == Strategy.SNIPE
        sp = strategy_params(cfg)
        checks["strategy"] = str(cfg.strategy)
        if snipe:
            blockers = snipe_exit_blockers(cand, sec, cfg)
            check("exit_possible", not blockers, "Cannot safely exit: " + "; ".join(blockers))
            fake = snipe_realness_issues(cand, sec, cfg)
            check("real_token", not fake, "Not a real-trading token: " + "; ".join(fake))
            sig_ok, sig_msg = snipe_entry_signal(cand, cfg, ta)
            check("entry_signal", sig_ok, f"No entry setup: {sig_msg}")
        else:
            check("security_pass", sec.verdict == Verdict.PASS, f"Security verdict {sec.verdict.value} (only PASS is tradeable)")
            check("score", ana.score >= cfg.min_score and ana.tier in (Tier.OPPORTUNITY, Tier.HIGH_PRIORITY),
                  f"Score {ana.score:.1f} / tier {ana.tier.value} below entry threshold {cfg.min_score}")
            check("confidence", ana.confidence >= cfg.min_confidence, f"Confidence {ana.confidence:.2f} < {cfg.min_confidence:.2f}")
        max_open = int(sp["max_open_positions"])
        check("max_positions", pf.open_positions < max_open, f"Open positions {pf.open_positions} ≥ max {max_open}")
        check("daily_trades", pf.trades_today < cfg.max_daily_trades, f"Daily trade limit {cfg.max_daily_trades} reached")
        check("not_held", cand.mint not in pf.held_mints, "Already holding this token")
        check("cooldown", cand.mint not in pf.cooldown_mints, "Token in post-trade cooldown")
        liq = cand.market.liquidity_usd or 0
        check("min_liquidity", liq >= sp["min_liquidity_usd"], f"Liquidity ${liq:,.0f} below minimum")
        stale = (now - cand.market.fetched_at).total_seconds()
        check("fresh_data", stale <= cfg.stale_data_seconds, f"Market data is stale ({stale:.0f}s old)")
        price = cand.market.price_usd
        check("price_known", bool(price and price > 0), "Price unavailable")
        if price_impact_pct is not None:
            check("price_impact", price_impact_pct <= cfg.max_price_impact_pct,
                  f"Quoted price impact {price_impact_pct:.2f}% > {cfg.max_price_impact_pct:.2f}%")

        # ---- sizing ----
        size = min(
            pf.equity_usd * sp["position_pct"] / 100,
            sp["max_position_usd"],
            pf.cash_usd,
            liq * cfg.max_pool_share_pct / 100,
        )
        exposure_room = pf.equity_usd * sp["max_exposure_pct"] / 100 - pf.exposure_usd
        size = min(size, max(0.0, exposure_room))
        checks["size_usd"] = round(size, 2)
        checks["exposure_room_usd"] = round(exposure_room, 2)
        check("exposure", exposure_room > 1.0, f"Portfolio exposure limit {sp['max_exposure_pct']}% reached")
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
            stop_loss_price=price * (1 - sp["stop_loss_pct"] / 100) if price else None,
            take_profit_price=price * (1 + sp["take_profit_pct"] / 100) if price else None,
            strategy=str(cfg.strategy),
        )

    # ---------------- exits ----------------
    @staticmethod
    def evaluate_position(p: PositionView, price: float, cfg: TradingConfig, now: datetime | None = None) -> PositionUpdate:
        """Update trailing state and decide whether to exit. Order: stop → trailing → TP → max hold."""
        now = now or datetime.now(UTC)
        sp = strategy_params(cfg, p.strategy)
        hw = max(p.high_water, price)
        trailing_active = p.trailing_active or price >= p.entry_price * (1 + sp["trailing_activation_pct"] / 100)
        trail_px = p.trailing_stop_price
        if trailing_active:
            candidate = hw * (1 - sp["trailing_distance_pct"] / 100)
            trail_px = max(trail_px or 0.0, candidate)
        upd = PositionUpdate(high_water=hw, trailing_active=trailing_active, trailing_stop_price=trail_px)
        if price <= p.stop_loss_price:
            upd.exit_reason = "STOP_LOSS"
        elif trailing_active and trail_px is not None and price <= trail_px:
            upd.exit_reason = "TRAILING_STOP"
        elif p.take_profit_price is not None and price >= p.take_profit_price:
            upd.exit_reason = "TAKE_PROFIT"
        elif (now - p.opened_at).total_seconds() >= sp["max_hold_minutes"] * 60:
            upd.exit_reason = "MAX_HOLD"
        return upd
