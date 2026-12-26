"""AGENT 05 — RISK MANAGER: deterministic capital-protection engine.

Pure, deterministic rules. No AI input. Holds final authority to reject any trade.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.agents.base import BaseAgent
from app.schemas.agents import AnalysisReport, Candidate, RiskDecision, RiskDecisionStatus, SecurityReport, Tier, Verdict
from app.schemas.config import SnipeProfile, Strategy, TradingConfig, exit_rules, simple_rules, simple_style, strategy_params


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
    profile_open: dict[str, int] = field(default_factory=dict)  # open positions per SNIPE profile
    profile_exposure_usd: dict[str, float] = field(default_factory=dict)  # current value per SNIPE profile
    sol_price_usd: float | None = None  # for the limits written in SOL
    pnl_today_usd: float = 0.0  # closed today + open trades opened today (deposits and SOL price moves are not in it)

    @property
    def daily_drawdown_pct(self) -> float:
        if self.day_start_equity_usd <= 0:
            return 0.0
        return max(0.0, (self.day_start_equity_usd - self.equity_usd) / self.day_start_equity_usd * 100)


def position_cap_usd(pf: PortfolioState, sp: dict, cfg: TradingConfig) -> float | None:
    """What one position may cost: the fixed SOL amount when one is set, else the % / $ settings. None = no SOL price."""
    if cfg.buy_amount_sol:
        return cfg.buy_amount_sol * pf.sol_price_usd if pf.sol_price_usd else None
    return min(pf.equity_usd * sp["position_pct"] / 100, sp["max_position_usd"])


def sol_exposure_room_usd(pf: PortfolioState, cfg: TradingConfig) -> float:
    if not cfg.max_total_exposure_sol:
        return float("inf")
    return cfg.max_total_exposure_sol * pf.sol_price_usd - pf.exposure_usd if pf.sol_price_usd else 0.0


def snipe_exit_blockers(cand: Candidate, sec: SecurityReport, cfg: TradingConfig, min_liquidity_usd: float | None = None) -> list[str]:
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
    min_liq = cfg.snipe_min_liquidity_usd if min_liquidity_usd is None else min_liquidity_usd
    if m.liquidity_usd is None or m.liquidity_usd < min_liq:
        out.append(f"liquidity ${m.liquidity_usd or 0:,.0f} < ${min_liq:,.0f} (exit would move the price too much)")
    return out


def simple_filters(cand: Candidate, sec: SecurityReport, cfg: TradingConfig) -> list[str]:
    """A simple style (الكابتن معتمد / انتش واجري) buys any coin that passes these, from any source:
    not a scam (mint / freeze authority, sell tax, restrictive Token-2022, rug flag, RugCheck danger, honeypot flow, thin
    liquidity, a pool minutes old, insider wallet groups), real buyers AND sellers,
    and inside the style's holder and market-cap limits. The safety gate still runs before the buy (simulated sell included)."""
    r = simple_rules(cfg)
    f = sec.verified_facts or {}
    m = cand.market
    out: list[str] = []
    if f.get("mint_authority"):
        out.append("mint authority active (supply can be inflated)")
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
    if r["reject_danger_risks"]:
        out += [f"RugCheck {x}" for x in sec.risk_indicators if x.startswith("[danger]")][:2]
    if r["min_liquidity_usd"] and (m.liquidity_usd or 0) < r["min_liquidity_usd"]:
        out.append(f"liquidity ${m.liquidity_usd or 0:,.0f} < ${r['min_liquidity_usd']:,.0f} (easy to pull)")
    if r["min_pair_age_minutes"]:
        age = cand.age_minutes
        if age is None:
            out.append("pool age unknown")
        elif age < r["min_pair_age_minutes"]:
            out.append(f"pool only {age:.0f} min old (< {r['min_pair_age_minutes']:g}): most rugs happen in the first minutes")
    if r["max_pair_age_hours"]:
        age = cand.age_minutes
        if age is None:
            out.append("pool age unknown")
        elif age > r["max_pair_age_hours"] * 60:
            out.append(f"coin is {age / 60:,.0f}h old (> {r['max_pair_age_hours']:g}h)")
    insiders = f.get("insider_network_holding_pct_upper_bound")
    if insiders is not None and insiders > r["max_insider_pct"]:
        out.append(f"insider wallet groups hold up to {insiders:.0f}% (> {r['max_insider_pct']:g}%)")
    buys = m.buys_h1 if m.buys_h1 is not None else m.buys_m5
    sells = m.sells_h1 if m.sells_h1 is not None else m.sells_m5
    if not buys or not sells:
        out.append(f"no two-way trading: {buys or 0} buys / {sells or 0} sells")
    elif buys >= 20 and sells < cfg.filters.min_h1_sells_if_buys:
        out.append(f"honeypot-like flow: {buys} buys vs {sells} sells (nobody is selling)")
    mcap = m.market_cap_usd or m.fdv_usd
    if mcap is None:
        out.append("market cap unknown")
    elif mcap < r["min_market_cap_usd"]:
        out.append(f"market cap ${mcap:,.0f} < ${r['min_market_cap_usd']:,.0f}")
    elif r["max_market_cap_usd"] and mcap > r["max_market_cap_usd"]:
        out.append(f"market cap ${mcap:,.0f} > ${r['max_market_cap_usd']:,.0f}")
    if r["min_buys_h1"] and (m.buys_h1 or 0) < r["min_buys_h1"]:
        out.append(f"only {m.buys_h1 or 0} buys in 1h (< {r['min_buys_h1']})")
    if r["min_buy_ratio"] and buys and sells and buys / sells < r["min_buy_ratio"]:
        out.append(f"buys/sells {buys}/{sells} = {buys / sells:.2f}x (< {r['min_buy_ratio']:g}x): not more buying than selling")
    if r["require_socials"] and not m.socials:
        out.append("no website or social media")
    if r["dip_pct"]:
        chg = m.price_change_m5
        if chg is None or chg > -r["dip_pct"]:
            out.append(f"5m price {'unknown' if chg is None else f'{chg:+.1f}%'}: not going down (buys at -{r['dip_pct']:g}% or lower)")
    if r["min_holders"]:
        if sec.holder_count is None:
            out.append("holder count unavailable")
        elif sec.holder_count < r["min_holders"]:
            out.append(f"only {sec.holder_count} holders (< {r['min_holders']})")
    return out


def snipe_realness_issues(cand: Candidate, sec: SecurityReport, cfg: TradingConfig, min_age_minutes: float | None = None) -> list[str]:
    """Is this a real token with real two-sided trading (not a fresh rug, not wash-traded volume)?"""
    f = sec.verified_facts or {}
    m = cand.market
    out: list[str] = []
    age = cand.age_minutes
    min_age = cfg.snipe_min_age_minutes if min_age_minutes is None else min_age_minutes
    if age is None:
        out.append("pair age unknown")
    elif age < min_age:
        out.append(f"pair only {age:.0f} min old (< {min_age:.0f})")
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


def flow_precheck(profile: SnipeProfile, cand: Candidate, cfg: TradingConfig) -> tuple[bool, str]:
    """The order-flow half of the chart-based entry signals. Runs before candles are requested (the chart API is rate
    limited), so coins that cannot pass anyway do not use up the budget."""
    m = cand.market
    buys, sells, chg = m.buys_m5, m.sells_m5, m.price_change_m5
    if buys is None or sells is None or chg is None:
        return False, "5-minute buys/sells/price change unavailable"
    scalp = profile == SnipeProfile.DEX_SCALPING
    min_buys, ratio = (cfg.scalp_min_buys_m5, cfg.scalp_min_buy_ratio) if scalp else (cfg.snipe_min_buys_m5, cfg.snipe_min_buy_ratio)
    if chg > cfg.snipe_max_m5_change_pct:
        return False, f"5m change {chg:+.1f}% > {cfg.snipe_max_m5_change_pct:g}% (too vertical, no chasing)"
    if scalp and chg <= 0:
        return False, f"5m price {chg:+.1f}% not turning up"
    if buys < min_buys or buys < ratio * max(sells, 1):
        return False, f"buy pressure {buys}/{sells} below {min_buys} buys / {ratio:g}x"
    return True, ""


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


def scalp_entry_signal(cand: Candidate, cfg: TradingConfig, ta: dict[str, Any] | None) -> tuple[bool, str]:
    """DEX_SCALPING: healthy pullback from a recent high, then a confirmed bounce with new buying, volume confirmation,
    room to resistance and a favourable reward/risk. Never buys an extended candle."""
    m = cand.market
    buys, sells, chg = m.buys_m5, m.sells_m5, m.price_change_m5
    if buys is None or sells is None or chg is None:
        return False, "5-minute buys/sells/price change unavailable"
    if not ta or ta.get("signal") == "INSUFFICIENT_DATA":
        return False, "no chart history yet (needs ≥ 5 one-minute candles)"
    pull = ta.get("pullback_from_high_pct")
    if pull is None or pull < cfg.scalp_pullback_pct:
        return False, f"pullback {pull if pull is not None else 'n/a'}% from the recent high (< {cfg.scalp_pullback_pct:g}%): no dip to buy"
    if pull > cfg.scalp_dex_max_pullback_pct:
        return False, f"{pull:.0f}% below the recent high (> {cfg.scalp_dex_max_pullback_pct:g}%): breakdown, not a pullback"
    signal, score, rsi_v = ta.get("signal"), float(ta.get("bounce_score") or 0), ta.get("rsi_14")
    tech = f"TA {signal} {score:.0f}/100, RSI {rsi_v if rsi_v is not None else 'n/a'}"
    if signal not in ("BULLISH_BOUNCE", "UPTREND"):
        return False, f"{tech}: bounce not confirmed"
    if score < cfg.snipe_min_ta_score:
        return False, f"{tech}: score < {cfg.snipe_min_ta_score:g}"
    if rsi_v is not None and rsi_v > cfg.snipe_max_rsi:
        return False, f"{tech}: RSI > {cfg.snipe_max_rsi:g}"
    if chg <= 0:
        return False, f"{tech}: 5m price {chg:+.1f}% not turning up"
    if chg > cfg.snipe_max_m5_change_pct:
        return False, f"5m change {chg:+.1f}% > {cfg.snipe_max_m5_change_pct:g}% (extended, no chasing)"
    if buys < cfg.scalp_min_buys_m5 or buys < cfg.scalp_min_buy_ratio * max(sells, 1):
        return False, f"buy pressure {buys}/{sells} below {cfg.scalp_min_buys_m5} buys / {cfg.scalp_min_buy_ratio:g}x"
    if m.volume_m5 is None or not m.volume_h1:
        return False, "volume data unavailable"
    vr = m.volume_m5 / (m.volume_h1 / 12)
    if vr < cfg.scalp_dex_min_volume_ratio:
        return False, f"5m volume {vr:.1f}x the hourly pace (< {cfg.scalp_dex_min_volume_ratio:g}x): no volume confirmation"
    room = ta.get("dist_to_resistance_pct")
    if room is not None and room < cfg.snipe_min_room_to_resistance_pct:
        return False, f"{tech}: resistance only {room:.1f}% away (< {cfg.snipe_min_room_to_resistance_pct:g}%)"
    reward = min(room, cfg.take_profit_pct) if room is not None else cfg.take_profit_pct
    rr = reward / cfg.stop_loss_pct
    if rr < cfg.scalp_dex_min_reward_risk:
        return False, f"reward/risk {rr:.2f} (< {cfg.scalp_dex_min_reward_risk:g})"
    return True, f"PULLBACK-BOUNCE: -{pull:.1f}% from high, {buys}/{sells} buys/sells, volume {vr:.1f}x, R/R {rr:.1f}; {tech}"


def classify_dex_profile(cand: Candidate, cfg: TradingConfig, pinned: bool = False) -> tuple[SnipeProfile | None, str]:
    """Which SNIPE profile owns a DEX-listed candidate (bonding-curve tokens belong to PUMP_FUN_EARLY_LAUNCH).

    pinned = the user picked this coin to scalp: it is scalped whatever its age once it trades on a DEX pool
    (all exit, realness, entry and risk checks still apply)."""
    dex = (cand.market.dex_id or "").lower()
    age = cand.age_minutes
    enabled = set(cfg.snipe_profiles)
    if dex == "pumpfun":
        return None, "still on the Pump.fun bonding curve (handled by PUMP_FUN_EARLY_LAUNCH)"
    if pinned:
        return SnipeProfile.DEX_SCALPING, "picked by you to scalp"
    if SnipeProfile.NEW_POOL in enabled and dex in {d.lower() for d in cfg.new_pool_dex_ids} \
            and age is not None and age <= cfg.new_pool_max_age_minutes:
        return SnipeProfile.NEW_POOL, f"pool got liquidity {age:.0f} min ago"
    graduated = dex in {d.lower() for d in cfg.pumpswap_dex_ids} or cand.discovery_source == "pumpportal_migrate"
    if graduated and age is not None and age <= cfg.pumpswap_max_pair_age_hours * 60:
        if SnipeProfile.PUMPSWAP_DEX in enabled:
            return SnipeProfile.PUMPSWAP_DEX, "graduated PumpSwap pool"
        return None, "PUMPSWAP_DEX profile disabled"
    if age is not None and age >= cfg.scalp_dex_min_pair_age_minutes:
        if SnipeProfile.DEX_SCALPING in enabled:
            return SnipeProfile.DEX_SCALPING, "established DEX pair"
        return None, "DEX_SCALPING profile disabled"
    return None, (f"pair {age:.0f} min old: too young for DEX_SCALPING (≥ {cfg.scalp_dex_min_pair_age_minutes:g} min)"
                  if age is not None else "pair age unknown")


def dex_profile_filters(profile: SnipeProfile, cand: Candidate, sec: SecurityReport, cfg: TradingConfig, pinned: bool = False) -> list[str]:
    """Profile-specific 'can I exit + is it real' filters (PUMPSWAP_DEX and DEX_SCALPING differ).
    A coin you picked skips only the scalping pair-age requirement (liquidity and every other check stay)."""
    if profile == SnipeProfile.NEW_POOL:
        return snipe_exit_blockers(cand, sec, cfg, min_liquidity_usd=cfg.new_pool_min_liquidity_usd) + new_pool_issues(cand, sec, cfg)
    if profile == SnipeProfile.DEX_SCALPING:
        return (snipe_exit_blockers(cand, sec, cfg, min_liquidity_usd=max(cfg.snipe_min_liquidity_usd, cfg.scalp_dex_min_liquidity_usd))
                + snipe_realness_issues(cand, sec, cfg, min_age_minutes=cfg.snipe_min_age_minutes if pinned else cfg.scalp_dex_min_pair_age_minutes))
    return snipe_exit_blockers(cand, sec, cfg) + snipe_realness_issues(cand, sec, cfg)


def new_pool_issues(cand: Candidate, sec: SecurityReport, cfg: TradingConfig) -> list[str]:
    """NEW_POOL: rug defences for a pool that is minutes old (LP, authorities, holder spread, minimum age)."""
    f = sec.verified_facts or {}
    out: list[str] = []
    age = cand.age_minutes
    if age is None:
        out.append("pool age unknown")
    elif age < cfg.new_pool_min_age_minutes:
        out.append(f"pool only {age:.1f} min old (< {cfg.new_pool_min_age_minutes:g}): waiting for the first sells")
    if f.get("mint_authority") or "mint_authority" not in f:
        out.append("mint authority active or unverified (supply can be inflated)")
    lp = f.get("lp_locked_or_burnt_pct")
    if lp is None:
        out.append("LP lock status unknown (the liquidity could be pulled)")
    elif lp < cfg.new_pool_min_lp_locked_pct:
        out.append(f"LP locked/burnt only {lp:.0f}% (< {cfg.new_pool_min_lp_locked_pct:g}%): the liquidity can be pulled")
    top10 = sec.top10_holder_pct
    if top10 is None:
        out.append("holder data unavailable")
    elif top10 > cfg.new_pool_max_top10_pct:
        out.append(f"top-10 holders own {top10:.0f}% (> {cfg.new_pool_max_top10_pct:g}%)")
    return out


def new_pool_entry_signal(cand: Candidate, cfg: TradingConfig) -> tuple[bool, str]:
    """No chart yet: buyers outnumber sellers, sells go through, and the price is rising but not already vertical."""
    m = cand.market
    buys, sells, chg = m.buys_m5, m.sells_m5, m.price_change_m5
    if buys is None or sells is None or chg is None:
        return False, "5-minute buys/sells/price change unavailable"
    if buys < cfg.new_pool_min_buys_m5:
        return False, f"only {buys} buys in 5m (< {cfg.new_pool_min_buys_m5})"
    if sells < cfg.new_pool_min_sells_m5:
        return False, f"only {sells} sells in 5m (< {cfg.new_pool_min_sells_m5}): selling not proven yet"
    if buys < cfg.new_pool_min_buy_ratio * max(sells, 1):
        return False, f"buys/sells {buys}/{sells} below {cfg.new_pool_min_buy_ratio:g}x"
    if chg <= 0:
        return False, f"5m price {chg:+.1f}%: not rising"
    if chg > cfg.new_pool_max_m5_change_pct:
        return False, f"5m price {chg:+.1f}% > {cfg.new_pool_max_m5_change_pct:g}%: already pumped, too late"
    liq = f", liquidity ${m.liquidity_usd:,.0f}" if m.liquidity_usd else ""
    return True, f"NEW POOL: {buys} buys vs {sells} sells in 5m, price {chg:+.1f}%{liq}"


def dex_profile_signal(profile: SnipeProfile, cand: Candidate, cfg: TradingConfig, ta: dict[str, Any] | None) -> tuple[bool, str]:
    if profile == SnipeProfile.NEW_POOL:
        return new_pool_entry_signal(cand, cfg)
    if profile == SnipeProfile.DEX_SCALPING:
        return scalp_entry_signal(cand, cfg, ta)
    return snipe_entry_signal(cand, cfg, ta)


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
    profile: str | None = None
    entry_liquidity_usd: float | None = None
    tp_done: int = 0  # take-profit levels already sold
    exits: dict[str, Any] | None = None  # rules fixed at entry; None = today's settings


BREAKEVEN_BUFFER_PCT = 0.5  # the break-even stop sits this much above the entry, to cover the exit itself


@dataclass
class PositionUpdate:
    high_water: float
    trailing_active: bool
    trailing_stop_price: float | None
    stop_loss_price: float
    exit_reason: str | None = None
    tp_done: int = 0
    sell_share: float = 0.0  # sell this share of what is left now, keep the rest (take-profit levels up to tp_done)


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
        if cfg.daily_loss_limit_sol and pf.sol_price_usd and -pf.pnl_today_usd >= cfg.daily_loss_limit_sol * pf.sol_price_usd:
            return f"Daily loss {-pf.pnl_today_usd / pf.sol_price_usd:.3f} SOL ≥ limit {cfg.daily_loss_limit_sol:g} SOL"
        if simple_style(cfg) and cfg.simple_daily_loss_usd and -pf.pnl_today_usd >= cfg.simple_daily_loss_usd:
            return f"Daily loss ${-pf.pnl_today_usd:,.2f} ≥ limit ${cfg.simple_daily_loss_usd:,.0f}"
        return None

    # ---------------- entry approval ----------------
    def approve_entry(self, cand: Candidate, sec: SecurityReport, ana: AnalysisReport, pf: PortfolioState,
                      cfg: TradingConfig, *, price_impact_pct: float | None = None, now: datetime | None = None,
                      profile: SnipeProfile | str | None = None, entry_issues: list[str] | None = None,
                      signal_only: bool = False) -> RiskDecision:
        """`signal_only`: someone else picked the coin (a call, a copied trade). The strategy's entry rules and per-profile
        budgets do not apply; every limit on money, positions and trades does."""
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
        sp = strategy_params(cfg, profile=profile if snipe else None)
        checks["strategy"] = str(cfg.strategy)
        simple = simple_style(cfg)
        if signal_only:
            check("profile_rules", not entry_issues, "; ".join((entry_issues or [])[:4]))
        elif simple:  # simple_filters ran: they are the whole entry rule
            checks["simple_style"] = simple.value
            check("simple_rules", entry_issues is not None and not entry_issues,
                  "Simple rules: " + ("not evaluated" if entry_issues is None else "; ".join(entry_issues[:4])))
        elif snipe:
            # profile rules (filters, entry signal, re-entry engine) are computed by the profile functions in this module
            # and engine/launch.py; Risk refuses when they were not run or reported any issue
            checks["profile"] = str(profile) if profile else None
            allowed = {p.value for p in cfg.snipe_profiles}
            if cfg.scalp_enabled:  # coins already sniped, or picked by the user: only those are routed here while it is off
                allowed.add(SnipeProfile.DEX_SCALPING.value)
            check("profile_known", profile is not None and str(profile) in allowed,
                  f"Profile {profile} not enabled")
            check("profile_rules", entry_issues is not None and not entry_issues,
                  "Profile rules: " + ("not evaluated" if entry_issues is None else "; ".join(entry_issues[:4])))
        else:
            check("security_pass", sec.verdict == Verdict.PASS, f"Security verdict {sec.verdict.value} (only PASS is tradeable)")
            check("score", ana.score >= cfg.min_score and ana.tier in (Tier.OPPORTUNITY, Tier.HIGH_PRIORITY),
                  f"Score {ana.score:.1f} / tier {ana.tier.value} below entry threshold {cfg.min_score}")
            check("confidence", ana.confidence >= cfg.min_confidence, f"Confidence {ana.confidence:.2f} < {cfg.min_confidence:.2f}")
        max_open = int(sp["max_open_positions"])
        check("max_positions", pf.open_positions < max_open, f"Open positions {pf.open_positions} ≥ max {max_open}")
        prof = str(profile) if snipe and profile and not signal_only else None
        prof_cap = cfg.snipe_profile_max_open.get(prof) if prof else None
        if prof_cap is not None:  # each profile has its own slot budget inside the shared SNIPE limit
            n = pf.profile_open.get(prof, 0)
            check("profile_positions", n < prof_cap, f"{prof}: {n} open ≥ its budget of {prof_cap}")
        check("daily_trades", bool(simple) or pf.trades_today < cfg.max_daily_trades, f"Daily trade limit {cfg.max_daily_trades} reached")
        check("not_held", cand.mint not in pf.held_mints, "Already holding this token")
        check("cooldown", cand.mint not in pf.cooldown_mints, "Token in post-trade cooldown")
        liq = cand.market.liquidity_usd or 0
        check("min_liquidity", signal_only or liq >= sp["min_liquidity_usd"], f"Liquidity ${liq:,.0f} below minimum")
        stale = (now - cand.market.fetched_at).total_seconds()
        check("fresh_data", stale <= cfg.stale_data_seconds, f"Market data is stale ({stale:.0f}s old)")
        price = cand.market.price_usd
        check("price_known", bool(price and price > 0), "Price unavailable")
        if price_impact_pct is not None:
            check("price_impact", price_impact_pct <= cfg.max_price_impact_pct,
                  f"Quoted price impact {price_impact_pct:.2f}% > {cfg.max_price_impact_pct:.2f}%")

        # ---- sizing ----
        cap = position_cap_usd(pf, sp, cfg)
        check("sol_price", bool(pf.sol_price_usd) or not (cfg.buy_amount_sol or cfg.max_total_exposure_sol or cfg.daily_loss_limit_sol),
              "SOL price unavailable: the limits in SOL cannot be applied")
        size = min(
            cap or 0.0,
            pf.cash_usd,
            liq * cfg.max_pool_share_pct / 100,
        )
        if sp["risk_per_trade_pct"] and sp["stop_loss_enabled"]:  # a wider stop gets a smaller position, so every stop costs about the same
            size = min(size, pf.equity_usd * sp["risk_per_trade_pct"] / sp["stop_loss_pct"])
        exposure_room = pf.equity_usd * sp["max_exposure_pct"] / 100 - pf.exposure_usd  # global limit (all profiles together)
        exposure_room = min(exposure_room, sol_exposure_room_usd(pf, cfg))
        prof_exp = cfg.snipe_profile_max_exposure_pct.get(prof) if prof else None
        if prof_exp is not None:
            exposure_room = min(exposure_room, pf.equity_usd * prof_exp / 100 - pf.profile_exposure_usd.get(prof, 0.0))
        size = min(size, max(0.0, exposure_room))
        checks["size_usd"] = round(size, 2)
        checks["exposure_room_usd"] = round(exposure_room, 2)
        check("exposure", exposure_room > 1.0, f"Portfolio exposure limit reached ({sp['max_exposure_pct']}%" + (f" / {cfg.max_total_exposure_sol:g} SOL)" if cfg.max_total_exposure_sol else ")"))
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
            stop_loss_price=(price * (1 - sp["stop_loss_pct"] / 100) if sp["stop_loss_enabled"] else 0.0) if price else None,
            take_profit_price=price * (1 + sp["take_profit_pct"] / 100) if price else None,
            strategy=str(cfg.strategy),
            profile=str(profile) if snipe and profile else None,
        )

    # ---------------- exits ----------------
    @staticmethod
    def evaluate_position(p: PositionView, price: float, cfg: TradingConfig, now: datetime | None = None, *,
                          liquidity_usd: float | None = None, volatility_pct: float | None = None) -> PositionUpdate:
        """Update trailing state and decide whether to exit.

        `price` should be the EXECUTABLE price (what selling the position returns now, after route impact and fees);
        the peak (high_water) and the trailing stop are persisted on the position, so they survive restarts.
        The trail only ever moves up. It widens with recent volatility (up to 2x the configured distance) and,
        for SNIPE positions, fires `trailing_exec_buffer_pct` early to absorb the delay between check and sell.
        Order: stop-loss → liquidity collapse → trailing stop → take-profit → stalled → max hold → take-profit levels.
        Levels are shares of the ORIGINAL position; several reached at once are sold together, and reaching the level that
        completes 100% closes the trade.
        The stop only moves up: to break-even once the position has gained breakeven_trigger_pct."""
        now = now or datetime.now(UTC)
        sp = p.exits or exit_rules(cfg, p.strategy, p.profile)
        hw = max(p.high_water, price)
        trailing_active = p.trailing_active or price >= p.entry_price * (1 + sp["trailing_activation_pct"] / 100)
        trail_px = p.trailing_stop_price
        if trailing_active:
            dist = sp["trailing_distance_pct"]
            if volatility_pct:
                dist = min(dist * 2, max(dist, sp["trailing_volatility_mult"] * volatility_pct))
            trail_px = max(trail_px or 0.0, hw * (1 - dist / 100))
        upd = PositionUpdate(high_water=hw, trailing_active=trailing_active, trailing_stop_price=trail_px, stop_loss_price=p.stop_loss_price, tp_done=p.tp_done)
        if sp["breakeven_trigger_pct"] and hw >= p.entry_price * (1 + sp["breakeven_trigger_pct"] / 100):
            upd.stop_loss_price = max(p.stop_loss_price, p.entry_price * (1 + BREAKEVEN_BUFFER_PCT / 100))
        age_min = (now - p.opened_at).total_seconds() / 60
        drop = sp["liquidity_drop_exit_pct"]
        levels = sp["tp_levels"]
        reached = p.tp_done
        while reached < len(levels) and price >= p.entry_price * (1 + levels[reached][0] / 100):
            reached += 1
        sold, due = (sum(share for _, share in levels[a:b]) for a, b in ((0, p.tp_done), (p.tp_done, reached)))
        if upd.stop_loss_price > 0 and price <= upd.stop_loss_price:
            upd.exit_reason = "BREAKEVEN_STOP" if upd.stop_loss_price >= p.entry_price else "STOP_LOSS"
        elif (drop and p.entry_liquidity_usd and liquidity_usd is not None
              and liquidity_usd < p.entry_liquidity_usd * (1 - drop / 100)):
            upd.exit_reason = "LIQUIDITY_DROP"
        elif trailing_active and trail_px is not None and price <= trail_px * (1 + sp["trailing_exec_buffer_pct"] / 100):
            upd.exit_reason = "TRAILING_STOP"
        elif (p.take_profit_price is not None and price >= p.take_profit_price) or (due and sold + due >= 99.99):
            upd.exit_reason = "TAKE_PROFIT"
        elif sp["stall_exit_minutes"] and age_min >= sp["stall_exit_minutes"] and hw < p.entry_price * (1 + sp["stall_min_gain_pct"] / 100):
            upd.exit_reason = "STALLED"
        elif age_min >= sp["max_hold_minutes"]:
            upd.exit_reason = "MAX_HOLD"
        elif due:
            upd.tp_done, upd.sell_share = reached, due / (100 - sold)
        return upd
