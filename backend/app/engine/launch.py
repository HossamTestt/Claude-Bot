"""PUMP_FUN_EARLY_LAUNCH: watch new bonding-curve launches, then judge them with launch-specific rules.

A launch is never bought on sight. First sighting stores a curve price snapshot; the token is only evaluated after
`early_observation_seconds`, using what happened during that window (curve momentum, real buyers and sellers,
creator behaviour, holder concentration, whether selling back is actually executable).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.integrations.pumpfun import TOKEN_DECIMALS, LaunchObservation
from app.schemas.config import TradingConfig


@dataclass
class TrackedLaunch:
    mint: str
    symbol: str | None
    name: str | None
    creator_hint: str | None  # PumpPortal create event's trader (used only when the curve has no creator field)
    seen_at: datetime
    snapshot_price_sol: float | None = None
    snapshot_at: datetime | None = None
    # the snapshot before the latest roll-forward (in memory only): a re-check inside one window (approval) measures from it
    prev_snapshot_price_sol: float | None = None
    prev_snapshot_at: datetime | None = None
    last_eval_at: datetime | None = None
    evaluations: int = 0
    attempts: int = 0  # curve snapshot attempts
    done: bool = False  # entered, or rejected for a reason that will not change (rug signs, curve complete)
    pinned: bool = False  # you picked this coin to scalp: age and market-cap floors do not apply, every other check does
    notes: list[str] = field(default_factory=list)


class LaunchTracker:
    """In-memory watch list of recent Pump.fun launches (deduplicated by mint)."""

    def __init__(self, max_tracked: int = 500) -> None:
        self.launches: dict[str, TrackedLaunch] = {}
        self.max_tracked = max_tracked

    def ingest(self, events: list[dict[str, Any]], now: datetime, max_age_minutes: float) -> int:
        added = 0
        for ev in events:
            if ev.get("tx_type") != "create":
                continue
            mint = ev.get("mint")
            if not mint or mint in self.launches:
                continue  # duplicate create events are ignored
            try:
                seen = datetime.fromisoformat(ev["received_at"])
            except (KeyError, ValueError):
                seen = now
            if (now - seen).total_seconds() > max_age_minutes * 60:
                continue
            self.launches[mint] = TrackedLaunch(mint=mint, symbol=ev.get("symbol"), name=ev.get("name"), creator_hint=ev.get("trader"),
                                                seen_at=seen)
            added += 1
        self.prune(now, max_age_minutes)
        return added

    def prune(self, now: datetime, max_age_minutes: float) -> None:
        cutoff = now - timedelta(minutes=max_age_minutes)
        for m in [m for m, t in self.launches.items() if t.seen_at < cutoff and not t.pinned]:
            del self.launches[m]
        if len(self.launches) > self.max_tracked:
            for m in sorted((k for k in self.launches if not self.launches[k].pinned), key=lambda k: self.launches[k].seen_at)[
                    : len(self.launches) - self.max_tracked]:
                del self.launches[m]

    def restore(self, rows: list[Any], now: datetime) -> int:
        """Rebuild the watch list from the persistent discovery queue after a restart (snapshot and evaluation state kept)."""
        added = 0
        for r in rows:
            if r.mint in self.launches:
                continue
            seen = r.discovered_at if r.discovered_at.tzinfo else r.discovered_at.replace(tzinfo=now.tzinfo)
            snap_at = r.snapshot_at if (r.snapshot_at is None or r.snapshot_at.tzinfo) else r.snapshot_at.replace(tzinfo=now.tzinfo)
            ev_at = r.last_eval_at if (r.last_eval_at is None or r.last_eval_at.tzinfo) else r.last_eval_at.replace(tzinfo=now.tzinfo)
            self.launches[r.mint] = TrackedLaunch(mint=r.mint, symbol=r.symbol, name=r.name, creator_hint=r.creator, seen_at=seen,
                                                  snapshot_price_sol=r.snapshot_price_sol, snapshot_at=snap_at, last_eval_at=ev_at,
                                                  evaluations=r.evaluations or 0, attempts=r.attempts or 0)
            added += 1
        return added

    def state(self) -> list[dict[str, Any]]:
        """What the discovery queue stores for each tracked launch."""
        return [{"mint": t.mint, "snapshot_price_sol": t.snapshot_price_sol, "snapshot_at": t.snapshot_at, "last_eval_at": t.last_eval_at,
                 "evaluations": t.evaluations, "attempts": t.attempts, "done": t.done, "note": "; ".join(t.notes[-3:]) or None}
                for t in self.launches.values() if not t.pinned]

    def sync_pinned(self, picked: dict[str, str | None], now: datetime) -> None:
        """Coins you picked to scalp are tracked whatever their age (never pruned) until the pick expires or is removed."""
        for mint, symbol in picked.items():
            t = self.launches.get(mint)
            if t is None:
                self.launches[mint] = TrackedLaunch(mint=mint, symbol=symbol, name=None, creator_hint=None, seen_at=now, pinned=True)
            else:
                t.pinned = True
        for mint in [m for m, t in self.launches.items() if t.pinned and m not in picked]:
            del self.launches[mint]

    def need_snapshot(self, limit: int) -> list[TrackedLaunch]:
        """Newest launches that have no first price snapshot yet."""
        out = [t for t in self.launches.values() if t.snapshot_at is None and not t.done]
        out.sort(key=lambda t: (t.pinned, t.seen_at), reverse=True)  # your picks first
        return out[:limit]

    def ready(self, now: datetime, cfg: TradingConfig, limit: int) -> list[TrackedLaunch]:
        """Launches whose observation window is over (re-checked at most every observation window)."""
        win = timedelta(seconds=cfg.early_observation_seconds)
        min_age = timedelta(minutes=cfg.early_min_age_minutes)  # too young: skip without spending RPC reads on it
        out = [t for t in self.launches.values()
               if not t.done and t.snapshot_at is not None and now - t.snapshot_at >= win and (t.pinned or now - t.seen_at >= min_age)
               and (t.last_eval_at is None or now - t.last_eval_at >= win)]
        out.sort(key=lambda t: (t.pinned, t.seen_at), reverse=True)
        return out[:limit]


# Issues that will not get better by waiting: the launch is dropped instead of re-checked.
TERMINAL_MARKERS = ("creator sold", "curve complete", "bundled launch", "creator holds", "freeze authority", "mint authority",
                    "transfer fee", "restrictive")


def is_terminal(issues: list[str]) -> bool:
    return any(any(mark in i for mark in TERMINAL_MARKERS) for i in issues)


def curve_issues(obs: LaunchObservation, cfg: TradingConfig, size_usd: float, pinned: bool = False) -> tuple[list[str], float | None]:
    """Checks that need only the curve account (one RPC read). Returns (issues, round-trip cost %).

    pinned = you picked this coin: the launch-age window and the market-cap floor are waived, everything else still applies."""
    issues: list[str] = []
    c = obs.curve
    # --- age / curve state ---
    if pinned:
        pass
    elif obs.age_minutes is None:
        issues.append("launch age unknown")
    elif obs.age_minutes > cfg.early_max_age_minutes:
        issues.append(f"launch {obs.age_minutes:.0f} min old (> {cfg.early_max_age_minutes:g}): no longer early")
    elif obs.age_minutes < cfg.early_min_age_minutes:
        issues.append(f"launch only {obs.age_minutes:.1f} min old (< {cfg.early_min_age_minutes:g}): too young, re-checked later")
    if obs.observed_seconds < cfg.early_observation_seconds:
        issues.append(f"observed only {obs.observed_seconds:.0f}s (< {cfg.early_observation_seconds}s)")
    if c.complete:
        issues.append("curve complete: token migrated, trade it through PUMPSWAP_DEX")
    prog = c.progress_pct
    if not cfg.early_min_progress_pct <= prog <= cfg.early_max_progress_pct:
        issues.append(f"curve progress {prog:.1f}% outside {cfg.early_min_progress_pct:g}-{cfg.early_max_progress_pct:g}%")
    if (cfg.early_min_market_cap_usd > 0 or cfg.early_max_market_cap_usd > 0) and not pinned:
        px = obs.price_usd
        mcap = px * c.token_total_supply / 10**TOKEN_DECIMALS if px else None
        if mcap is None:
            issues.append("market cap unknown (no curve price)")
        elif cfg.early_min_market_cap_usd > 0 and mcap < cfg.early_min_market_cap_usd:
            issues.append(f"market cap ${mcap:,.0f} < ${cfg.early_min_market_cap_usd:,.0f}")
        elif cfg.early_max_market_cap_usd > 0 and mcap > cfg.early_max_market_cap_usd:
            issues.append(f"market cap ${mcap:,.0f} > ${cfg.early_max_market_cap_usd:,.0f}: the early move is over")
    if c.real_sol < cfg.early_min_real_sol:
        issues.append(f"real SOL in curve {c.real_sol:.2f} < {cfg.early_min_real_sol:g} (too little to sell into)")
    # --- executable sell: buy our size and sell it straight back on the current reserves ---
    sol_in = size_usd / obs.sol_price_usd if obs.sol_price_usd > 0 else 0
    rt = c.roundtrip_cost_pct(sol_in, cfg.early_curve_fee_bps) if sol_in > 0 else None
    if rt is None:
        issues.append("sell-back not executable on current curve reserves")
    elif rt > cfg.early_max_roundtrip_cost_pct:
        issues.append(f"buy+sell round trip costs {rt:.1f}% (> {cfg.early_max_roundtrip_cost_pct:g}%)")
    # --- momentum over the observation window (never chase a vertical candle) ---
    mo = obs.momentum_pct
    if mo is None:
        issues.append("no price snapshot to measure momentum")
    elif mo < cfg.early_min_momentum_pct:
        issues.append(f"curve price {mo:+.1f}% in {obs.observed_seconds:.0f}s (< {cfg.early_min_momentum_pct:+g}%)")
    elif mo > cfg.early_max_momentum_pct:
        issues.append(f"curve price {mo:+.1f}% in {obs.observed_seconds:.0f}s (> {cfg.early_max_momentum_pct:g}%): too extended")
    return issues, rt


def evaluate_launch(obs: LaunchObservation, cfg: TradingConfig, size_usd: float, pinned: bool = False) -> tuple[list[str], str]:
    """Return (blocking issues, summary). Empty issues = launch qualifies. Missing data is an issue, never a pass."""
    issues: list[str] = list(obs.errors)
    c = obs.curve
    prog = c.progress_pct
    cheap, rt = curve_issues(obs, cfg, size_usd, pinned)
    issues += cheap
    mo = obs.momentum_pct
    f = obs.flow
    h = obs.holders
    if obs.activity_checked:
        issues += activity_issues(obs, cfg)
    summary = (f"LAUNCH: curve {prog:.0f}%, {c.real_sol:.1f} SOL real, "
               + (f"{f.buys}/{f.sells} buys/sells, {f.unique_buyers} buyers, " if f else "")
               + (f"top-10 {h.top10_pct:.0f}%, " if h else "")
               + (f"price {mo:+.1f}% in {obs.observed_seconds:.0f}s" if mo is not None else "momentum n/a")
               + (f", round trip {rt:.1f}%" if rt is not None else ""))
    return issues, summary


def activity_issues(obs: LaunchObservation, cfg: TradingConfig) -> list[str]:
    """Checks on trades and holders (dozens of RPC reads): real buyers and sellers, creator, concentration."""
    issues: list[str] = []
    f = obs.flow
    if f is None or f.sampled == 0:
        issues.append("trade activity unavailable (curve transactions could not be read)")
    else:
        if f.txns < cfg.early_min_txns:
            issues.append(f"only {f.txns} trades (< {cfg.early_min_txns})")
        if f.buys < cfg.early_min_buys:
            issues.append(f"only {f.buys} buys (< {cfg.early_min_buys})")
        if f.sells < cfg.early_min_sells:
            issues.append(f"only {f.sells} sells (< {cfg.early_min_sells}): selling not proven")
        if f.buys < cfg.early_min_buy_ratio * max(f.sells, 1):
            issues.append(f"buys/sells {f.buys}/{f.sells} below {cfg.early_min_buy_ratio:g}x")
        if f.unique_buyers < cfg.early_min_unique_buyers:
            issues.append(f"only {f.unique_buyers} unique buyers (< {cfg.early_min_unique_buyers})")
        if f.top_buyer_volume_pct is not None and f.top_buyer_volume_pct > cfg.early_max_top_buyer_volume_pct:
            issues.append(f"one wallet made {f.top_buyer_volume_pct:.0f}% of buy volume (> {cfg.early_max_top_buyer_volume_pct:g}%)")
        if f.round_trip_wallet_pct is not None and f.round_trip_wallet_pct > cfg.early_max_round_trip_wallet_pct:
            issues.append(f"{f.round_trip_wallet_pct:.0f}% of wallets bought and sold (> {cfg.early_max_round_trip_wallet_pct:g}%): wash/flip trading")
        if f.bundle_buys is not None and f.bundle_buys > cfg.early_max_bundle_buys:
            issues.append(f"bundled launch: {f.bundle_buys} other wallets bought in the creation slot")
        if cfg.early_reject_creator_sold:
            if f.creator_sold is None:
                issues.append("creator unknown (cannot check creator selling)")
            elif f.creator_sold:
                issues.append("creator sold during the observation window")
    # --- holders ---
    h = obs.holders
    if h is None:
        issues.append("holder distribution unavailable")
    else:
        if h.top10_pct > cfg.early_max_top10_pct:
            issues.append(f"top-10 wallets hold {h.top10_pct:.0f}% (> {cfg.early_max_top10_pct:g}%)")
        if h.top1_pct > cfg.early_max_single_holder_pct:
            issues.append(f"largest wallet holds {h.top1_pct:.0f}% (> {cfg.early_max_single_holder_pct:g}%)")
        if h.creator_pct is not None and h.creator_pct > cfg.early_max_creator_hold_pct:
            issues.append(f"creator holds {h.creator_pct:.0f}% (> {cfg.early_max_creator_hold_pct:g}%)")
    return issues
