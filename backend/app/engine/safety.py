"""Safety gate: the checks every BUY must pass, whatever found the coin (scan, launch, Telegram, approval, any later source).

Called from Supervisor._execute_entry, the one place every buy goes through. There is no setting that switches it off;
the `safety_*` settings only move its thresholds, inside bounds. Missing data is a reason to skip, never a pass.

Honeypot check: a real sell of our size is built for an existing holder's wallet and simulated on-chain WITHOUT a signature
(simulateTransaction, sigVerify=false). Checked against mainnet on 2026-12-22: the simulated SOL received was within about
3% of the quote. It proves that holders can sell NOW; it cannot promise that they still can later.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from solders.pubkey import Pubkey

from app.engine import market_validation
from app.integrations.dexscreener import parse_pair
from app.integrations.jupiter import LAMPORTS_PER_SOL, SOL_MINT, JupiterClient
from app.integrations.pumpfun import BondingCurve, HolderStats, PumpFunChain
from app.integrations.solana_rpc import RpcError, SolanaRpc
from app.schemas.agents import Candidate, MarketData, SecurityReport
from app.schemas.config import TradingConfig

if TYPE_CHECKING:
    from app.services import Services

SYSTEM_PROGRAM = "11111111111111111111111111111111"
MIN_WALLET_LAMPORTS = 5_000_000  # the simulated seller pays fees and account rent
MIN_TEST_LAMPORTS = 3_000_000  # a smaller sell says nothing: fees would dominate the result
SIM_PRIORITY_LAMPORTS = 100_000
SIM_SLIPPAGE_BPS = 1_000
SIM_NOISE_PCT = 5.0  # price moves and account rent between the quote and the simulation
MAX_SELLERS_TRIED = 3
GATE_TIMEOUT_S = 45.0


@dataclass
class SafetyResult:
    issues: list[str] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.issues


def token_issues(sec: SecurityReport, cfg: TradingConfig) -> list[str]:
    """Can the supply be inflated, our tokens be frozen, or a transfer be taxed or blocked?"""
    f = sec.verified_facts or {}
    out: list[str] = []
    for key, name in (("mint_authority", "mint authority"), ("freeze_authority", "freeze authority")):
        if key not in f:
            out.append(f"{name} could not be verified")
        elif f[key]:
            out.append(f"{name} is not revoked")
    if f.get("restrictive_extensions"):
        out.append(f"restrictive Token-2022 extensions: {', '.join(f['restrictive_extensions'])}")
    tax = float(f.get("transfer_fee_pct") or 0)
    if tax > cfg.safety_max_tax_pct:
        out.append(f"token tax {tax:g}% (> {cfg.safety_max_tax_pct:g}%)")
    if f.get("transfer_fee_changeable"):
        out.append("the token tax can still be raised (fee authority active)")
    if f.get("rugcheck_rugged"):
        out.append("RugCheck flags the token as rugged")
    return out


def _limit(value: float | None, limit: float, name: str, *, floor: bool, unit: str = "$") -> str | None:
    def fmt(v: float) -> str:
        return f"${v:,.0f}" if unit == "$" else f"{v:.1f}{unit}"

    if value is None:
        return f"{name} unknown"
    if floor and value < limit:
        return f"{name} {fmt(value)} (< {fmt(limit)})"
    if not floor and value > limit:
        return f"{name} {fmt(value)} (> {fmt(limit)})"
    return None


def pool_issues(m: MarketData, sec: SecurityReport, cfg: TradingConfig) -> list[str]:
    """A coin that trades in a DEX pool."""
    f = sec.verified_facts or {}
    return [x for x in (
        _limit(m.liquidity_usd, cfg.safety_min_liquidity_usd, "liquidity", floor=True),
        _limit(m.market_cap_usd, cfg.safety_min_market_cap_usd, "market cap", floor=True),
        _limit(f.get("traded_pool_lp_locked_pct"), cfg.safety_min_lp_locked_pct, "LP burned/locked", floor=True, unit="%"),
        _limit(sec.top10_holder_pct, cfg.safety_max_top10_pct, "top-10 holders", floor=False, unit="%"),
        _limit(f.get("creator_hold_pct"), cfg.safety_max_dev_pct, "dev wallet", floor=False, unit="%"),
    ) if x]


def curve_safety_issues(curve: BondingCurve | None, holders: HolderStats | None, sol_usd: float, cfg: TradingConfig) -> list[str]:
    """A coin still on the Pump.fun bonding curve. There is no LP to burn yet: the curve program holds the SOL that sells
    are paid from, so the real SOL in the curve takes the place of the LP and liquidity checks."""
    if curve is None:
        return ["bonding curve could not be read"]
    if curve.complete:
        return ["bonding curve is complete: the coin is moving to a DEX pool"]
    px = curve.price_sol
    mcap = px * sol_usd * curve.token_total_supply / 10**6 if px and sol_usd > 0 else None
    return [x for x in (
        _limit(curve.real_sol, cfg.safety_min_curve_sol, "real SOL in the curve", floor=True, unit=" SOL"),
        _limit(mcap, cfg.safety_min_market_cap_usd, "market cap", floor=True),
        _limit(holders.top10_pct if holders else None, cfg.safety_max_top10_pct, "top-10 holders", floor=False, unit="%"),
        _limit(holders.creator_pct if holders else None, cfg.safety_max_dev_pct, "dev wallet", floor=False, unit="%"),
    ) if x]


def blacklist_issues(mint: str, dev: str | None, blacklist: dict[str, dict[str, str]]) -> list[str]:
    out = []
    if mint in (blacklist.get("tokens") or {}):
        out.append("token is on your blacklist")
    if dev and dev in (blacklist.get("devs") or {}):
        out.append("dev wallet is on your blacklist")
    return out


def _is_wallet(owner: str) -> bool:
    """A normal wallet. Pools, curves and lockers are program-derived addresses, which are off the ed25519 curve."""
    try:
        return Pubkey.from_string(owner).is_on_curve()
    except ValueError:
        return False


async def simulate_holder_sell(jupiter: JupiterClient, rpc: SolanaRpc, mint: str, qty_raw: int, holders: list[tuple[str | None, int]],
                               dev: str | None, max_tax_pct: float) -> tuple[str | None, dict[str, Any]]:
    """(problem or None, facts). One existing holder must be able to sell our size (or all they have, when it is less).

    The dev is never used as the seller: a honeypot usually lets its creator sell."""
    wallets: dict[str, int] = {}
    for owner, amount in holders:
        if owner and owner != dev and _is_wallet(owner):
            wallets[owner] = wallets.get(owner, 0) + amount
    if not wallets:
        return "sell could not be simulated: no ordinary holder found", {}
    # the biggest wallets are often insiders: start with those just able to sell our size
    owners = sorted(wallets, key=lambda o: (wallets[o] < qty_raw, wallets[o] if wallets[o] >= qty_raw else -wallets[o]))[:10]
    lamports = await rpc.system_balances(owners)
    errors: list[str] = []
    for owner in [o for o in owners if (lamports.get(o) or 0) >= MIN_WALLET_LAMPORTS][:MAX_SELLERS_TRIED]:
        qty = min(qty_raw, wallets[owner])
        try:
            q = await jupiter.quote(mint, SOL_MINT, qty, SIM_SLIPPAGE_BPS)
            quoted = int(q["outAmount"])
            if quoted < MIN_TEST_LAMPORTS:
                errors.append("holder's balance is too small to test")
                continue
            swap = await jupiter.build_swap(q, owner, SIM_PRIORITY_LAMPORTS)
            sim = await rpc.simulate(swap["swapTransaction"], owner)
        except Exception as e:  # noqa: BLE001 - tried with the next holder; no success at all = skip the coin
            errors.append(f"{type(e).__name__}: {e}"[:120])
            continue
        if sim.get("err"):
            errors.append(f"sell rejected on-chain: {sim['err']}"[:120])
            continue
        acc = (sim.get("accounts") or [None])[0]
        if not acc or acc.get("lamports") is None:
            errors.append("simulation returned no balance")
            continue
        received = int(acc["lamports"]) - lamports[owner] + SIM_PRIORITY_LAMPORTS
        shortfall = (1 - received / quoted) * 100
        facts = {"sell_sim": "ok", "sell_sim_shortfall_pct": round(shortfall, 2)}
        if shortfall > max_tax_pct + SIM_NOISE_PCT:
            return f"a simulated sell returned {shortfall:.0f}% less than quoted (hidden tax?)", {**facts, "sell_sim": "short"}
        return None, facts
    return f"sell could not be simulated: {errors[-1] if errors else 'no holder has SOL for fees'}", {"sell_sim": "failed", "sell_sim_errors": errors}


class SafetyGate:
    def __init__(self, svc: Services) -> None:
        self.svc = svc

    async def check(self, c: Candidate, size_usd: float, cfg: TradingConfig, sol_usd: float) -> SafetyResult:
        """Every check with data read now. Any error or timeout is itself a reason to skip."""
        try:
            return await asyncio.wait_for(self._check(c, size_usd, cfg, sol_usd), GATE_TIMEOUT_S)
        except TimeoutError:
            return SafetyResult([f"safety checks did not finish in {GATE_TIMEOUT_S:.0f}s"])
        except Exception as e:  # noqa: BLE001 - fail closed
            return SafetyResult([f"safety checks failed: {type(e).__name__}: {e}"[:200]])

    async def _holders(self, mint: str, sec: SecurityReport, live_first: bool) -> tuple[list[tuple[str | None, int]], str]:
        """RugCheck's report already lists the holders. A coin minutes old changes too fast for that, so the chain is asked
        first there; the public RPC refuses that call (HTTP 429 on every try, 2026-12-22), hence RugCheck as the fallback."""
        known: list[tuple[str | None, int]] = list(sec.holders)
        if known and not live_first:
            return known, "rugcheck"
        try:
            live = await self.svc.rpc.largest_holders(mint)
        except RpcError:
            live = []
        return (live, "chain") if live else (known, "rugcheck" if known else "none")

    async def _check(self, c: Candidate, size_usd: float, cfg: TradingConfig, sol_usd: float) -> SafetyResult:
        blacklist = self.svc.config.blacklist
        listed = blacklist_issues(c.mint, None, blacklist)
        if listed:
            return SafetyResult(listed)
        res = SafetyResult()
        m = c.market
        on_curve = (m.dex_id or "").lower() == "pumpfun"
        if not on_curve and (datetime.now(UTC) - m.fetched_at).total_seconds() > cfg.stale_data_seconds:
            pair = (await self.svc.dex.pairs_for_mints([c.mint])).get(c.mint)
            if pair is None:
                return SafetyResult(["fresh market data unavailable"])
            m = parse_pair(pair, datetime.now(UTC))
            c = c.model_copy(update={"market": m})
            on_curve = (m.dex_id or "").lower() == "pumpfun"

        async def read_curve() -> BondingCurve | None:
            return await self.svc.pumpfun.curve(c.mint) if on_curve and self.svc.pumpfun is not None else None

        sec, curve = await asyncio.gather(self.svc.filter.check(c, cfg.filters), read_curve())
        holders, source = await self._holders(c.mint, sec, live_first=on_curve)
        res.facts["holders_from"] = source
        f = sec.verified_facts or {}
        dev = curve.creator if curve is not None else f.get("creator")
        res.issues += blacklist_issues(c.mint, dev, blacklist)
        res.issues += token_issues(sec, cfg)
        if on_curve:
            stats = PumpFunChain.holder_stats(holders, curve, dev) if curve is not None else None
            res.issues += curve_safety_issues(curve, stats, sol_usd, cfg)
        else:
            res.issues += pool_issues(m, sec, cfg)
        if res.issues:
            return res  # the sell simulation costs several rate-limited calls: only for coins that pass everything else

        lamports = int(size_usd / sol_usd * LAMPORTS_PER_SOL)
        try:
            buy = await self.svc.jupiter.quote(SOL_MINT, c.mint, lamports, cfg.max_slippage_bps)
            tokens = int(buy["outAmount"])
        except Exception as e:  # noqa: BLE001
            res.issues.append(f"no buy route for this size ({type(e).__name__})")
            return res
        try:
            back = int((await self.svc.jupiter.quote(c.mint, SOL_MINT, tokens, cfg.max_slippage_bps))["outAmount"])
        except Exception as e:  # noqa: BLE001
            res.issues.append(f"no sell route for this size ({type(e).__name__})")
            return res
        loss = market_validation.round_trip(lamports, tokens, back).get("round_trip_cost_pct")
        res.facts["round_trip_loss_pct"] = loss
        bad = _limit(loss, cfg.safety_max_round_trip_loss_pct, "buy + sell cost", floor=False, unit="%")
        if bad:
            res.issues.append(bad)
            return res
        problem, facts = await simulate_holder_sell(self.svc.jupiter, self.svc.rpc, c.mint, tokens, holders, dev, cfg.safety_max_tax_pct)
        res.facts.update(facts)
        if problem:
            res.issues.append(problem)
        return res
