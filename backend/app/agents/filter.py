"""AGENT 02 — FILTER: eliminate dangerous / unsuitable tokens.

Never claims safety. Distinguishes verified facts, unavailable data and risk indicators.
Missing security data → REVIEW (never PASS).
"""
from __future__ import annotations

import asyncio
from typing import Any

from app.agents.base import BaseAgent
from app.integrations.rugcheck import RugCheckClient
from app.integrations.solana_rpc import SolanaRpc
from app.schemas.agents import Candidate, SecurityReport, Verdict
from app.schemas.config import FilterRules

DANGEROUS_EXTENSIONS = ("permanentDelegate", "nonTransferable", "transferHook", "defaultAccountState", "pausableConfig", "pausable")


def _chain_transfer_fee(extensions: list[dict[str, Any]]) -> tuple[float, bool] | None:
    """(tax %, can it still be raised) from the on-chain Token-2022 transferFeeConfig; None when the token has none."""
    for e in extensions:
        if isinstance(e, dict) and e.get("extension") == "transferFeeConfig":
            st = e.get("state") or {}
            bps = max(float((st.get(k) or {}).get("transferFeeBasisPoints") or 0) for k in ("olderTransferFee", "newerTransferFee"))
            return bps / 100, bool(st.get("transferFeeConfigAuthority"))
    return None


def _holder_metrics(report: dict[str, Any], pair_address: str | None) -> tuple[float | None, float | None, list[str]]:
    """Top-10 and top-1 holder % of supply, excluding AMM pools / lockers / LP vaults."""
    holders = report.get("topHolders")
    if not holders:
        return None, None, []
    known = report.get("knownAccounts") or {}
    excluded_owners = {a for a, v in known.items() if isinstance(v, dict) and v.get("type") in ("AMM", "LOCKER")}
    for m in report.get("markets") or []:
        if m.get("pubkey"):
            excluded_owners.add(m["pubkey"])
        for k in ("liquidityAAccount", "liquidityBAccount"):
            acc = m.get(k) or {}
            if acc.get("owner"):
                excluded_owners.add(acc["owner"])
    if pair_address:
        excluded_owners.add(pair_address)
    notes: list[str] = []
    pcts = []
    for h in holders:
        if h.get("owner") in excluded_owners or h.get("address") in excluded_owners:
            notes.append(f"excluded pool/locker holder {str(h.get('owner'))[:8]}… ({h.get('pct', 0):.1f}%)")
            continue
        pcts.append(float(h.get("pct") or 0))
    pcts.sort(reverse=True)
    return sum(pcts[:10]), (pcts[0] if pcts else 0.0), notes


def evaluate(cand: Candidate, rug: dict[str, Any] | None, mint_info: dict[str, Any] | None, rules: FilterRules,
             rug_error: str | None = None, rpc_error: str | None = None) -> SecurityReport:
    reject: list[str] = []
    review: list[str] = []
    indicators: list[str] = []
    facts: dict[str, Any] = {}
    unavailable: list[str] = []
    sources: list[str] = ["dexscreener"]
    m = cand.market

    # ---------- authorities (prefer on-chain RPC; fall back to RugCheck) ----------
    mint_auth: Any = "unknown"
    freeze_auth: Any = "unknown"
    extensions: list[dict[str, Any]] = []
    if mint_info is not None:
        sources.append("solana_rpc")
        mint_auth, freeze_auth = mint_info.get("mintAuthority"), mint_info.get("freezeAuthority")
        extensions = mint_info.get("extensions") or []
        facts["token_program"] = mint_info.get("_program")
        facts["decimals"] = mint_info.get("decimals")
    elif rug:
        tok = rug.get("token") or {}
        facts["decimals"] = tok.get("decimals")
        mint_auth, freeze_auth = tok.get("mintAuthority", rug.get("mintAuthority")), tok.get("freezeAuthority", rug.get("freezeAuthority"))
    if mint_auth == "unknown":
        unavailable.append("mint_authority")
        review.append("Mint authority could not be verified")
    else:
        facts["mint_authority"] = mint_auth
        if mint_auth and rules.reject_mint_authority:
            reject.append("Mint authority is active (supply can be inflated)")
    if freeze_auth == "unknown":
        unavailable.append("freeze_authority")
        review.append("Freeze authority could not be verified")
    else:
        facts["freeze_authority"] = freeze_auth
        if freeze_auth and rules.reject_freeze_authority:
            reject.append("Freeze authority is active (holder accounts can be frozen)")
    if rpc_error:
        unavailable.append(f"solana_rpc ({rpc_error[:80]})")

    # Token-2022 extensions that restrict trading
    ext_names = {e.get("extension") for e in extensions if isinstance(e, dict)}
    if rug and isinstance(rug.get("token_extensions"), dict):
        for k, v in rug["token_extensions"].items():
            if v not in (None, False, {}, []):
                ext_names.add(k)
    bad_ext = [e for e in DANGEROUS_EXTENSIONS if e in ext_names]
    if bad_ext:
        facts["restrictive_extensions"] = bad_ext
        reject.append(f"Restrictive Token-2022 extensions: {', '.join(bad_ext)}")
    fee = _chain_transfer_fee(extensions)
    if fee is not None:
        facts["transfer_fee_pct"], facts["transfer_fee_changeable"] = fee
        if fee[0] > 0 and rules.reject_transfer_fee:
            reject.append(f"Transfer fee {fee[0]:g}% (sell tax / honeypot-like)")
    if ext_names:
        facts["token_extensions"] = sorted(x for x in ext_names if x)

    # ---------- liquidity ----------
    if m.liquidity_usd is None:
        unavailable.append("liquidity")
        review.append("Liquidity unavailable")
    else:
        facts["liquidity_usd"] = round(m.liquidity_usd, 2)
        if m.liquidity_usd < rules.min_liquidity_usd:
            reject.append(f"Liquidity ${m.liquidity_usd:,.0f} below minimum ${rules.min_liquidity_usd:,.0f}")

    # ---------- token age ----------
    age = cand.age_minutes
    if age is None:
        unavailable.append("token_age")
    else:
        facts["pair_age_minutes"] = round(age, 1)
        if age < rules.min_token_age_minutes:
            review.append(f"Pair only {age:.0f} min old (< {rules.min_token_age_minutes:.0f})")
        if age > rules.max_token_age_hours * 60:
            reject.append(f"Pair older than {rules.max_token_age_hours:.0f}h (not a new-token opportunity)")

    # ---------- honeypot-like flow ----------
    if m.buys_h1 is not None and m.sells_h1 is not None:
        facts["h1_buys"], facts["h1_sells"] = m.buys_h1, m.sells_h1
        if m.buys_h1 >= 20 and m.sells_h1 < rules.min_h1_sells_if_buys:
            reject.append(f"Honeypot-like flow: {m.buys_h1} buys vs {m.sells_h1} sells in 1h")
    else:
        unavailable.append("transaction_counts")

    top10: float | None = None
    holder_count: int | None = None
    # ---------- RugCheck report ----------
    if rug:
        sources.append("rugcheck")
        facts["rugcheck_rugged"] = bool(rug.get("rugged"))
        if rug.get("rugged"):
            reject.append("RugCheck flags token as rugged")
        holder_count = rug.get("totalHolders")
        facts["holder_count"] = holder_count
        facts["rugcheck_score_normalised"] = rug.get("score_normalised")
        tf = rug.get("transferFee") or {}
        if (tf.get("pct") or 0) > 0:
            facts["transfer_fee_pct"] = max(float(tf["pct"]), float(facts.get("transfer_fee_pct") or 0))
            if rules.reject_transfer_fee:
                reject.append(f"Transfer fee {tf.get('pct')}% (sell tax / honeypot-like)")
        for r in rug.get("risks") or []:
            label = f"{r.get('name')}: {r.get('description') or r.get('value') or ''}".strip(": ")
            if r.get("level") == "danger":
                indicators.append(f"[danger] {label}")
                if rules.reject_danger_risks:
                    reject.append(f"RugCheck danger: {r.get('name')}")
            else:
                indicators.append(f"[{r.get('level') or 'info'}] {label}")
        creator, rug_supply = rug.get("creator"), float((rug.get("token") or {}).get("supply") or 0)
        if creator:
            facts["creator"] = creator
            if rug.get("creatorBalance") is not None and rug_supply > 0:
                facts["creator_hold_pct"] = round(float(rug["creatorBalance"]) / rug_supply * 100, 2)
        top10, top1, notes = _holder_metrics(rug, m.pair_address)
        indicators.extend(notes)
        if top10 is None:
            unavailable.append("holder_distribution")
            review.append("Holder distribution unavailable")
        else:
            facts["top10_holder_pct_ex_pools"] = round(top10, 2)
            facts["top1_holder_pct_ex_pools"] = round(top1 or 0, 2)
            if top10 > rules.max_top10_holder_pct:
                reject.append(f"Top-10 holders own {top10:.1f}% (> {rules.max_top10_holder_pct:.0f}%)")
            if (top1 or 0) > rules.max_single_holder_pct:
                reject.append(f"Largest holder owns {top1:.1f}% (> {rules.max_single_holder_pct:.0f}%)")
        # LP lock / burn evidence
        lp_pcts = [float((mk.get("lp") or {}).get("lpLockedPct") or 0) for mk in rug.get("markets") or []]
        # the pool we would trade in: a locked side pool must not hide an unlocked main one
        traded = next((mk for mk in rug.get("markets") or [] if m.pair_address and mk.get("pubkey") == m.pair_address), None)
        if traded is not None and (traded.get("lp") or {}).get("lpLockedPct") is not None:
            facts["traded_pool_lp_locked_pct"] = round(float(traded["lp"]["lpLockedPct"]), 2)
        if lp_pcts:
            best = max(lp_pcts)
            facts["lp_locked_or_burnt_pct"] = round(best, 2)
            if best < rules.min_lp_locked_pct:
                review.append(f"LP locked/burnt only {best:.0f}% (< {rules.min_lp_locked_pct:.0f}%)")
        else:
            unavailable.append("lp_lock_status")
            review.append("LP lock/burn status unavailable")
        # insider networks
        nets = rug.get("insiderNetworks") or []
        supply = float((rug.get("token") or {}).get("supply") or 0)
        if nets and supply > 0:
            held = sum(float(n.get("currentHolding") or 0) for n in nets)
            # RugCheck networks can overlap (same wallets in several networks), so the sum is an
            # UPPER BOUND, capped at 100%.
            pct = min(held / supply * 100, 100.0)
            facts["insider_network_holding_pct_upper_bound"] = round(pct, 2)
            indicators.append(f"{len(nets)} insider wallet network(s) detected holding up to {pct:.1f}% of supply (networks may overlap)")
            if rules.review_on_insider_network and pct > 5:
                review.append(f"Insider networks hold up to {pct:.1f}% of supply")
    else:
        unavailable.append(f"rugcheck_report{f' ({rug_error[:80]})' if rug_error else ''}")
        review.append("Security report unavailable — cannot PASS without it")

    verdict = Verdict.REJECT if reject else Verdict.REVIEW if review else Verdict.PASS
    return SecurityReport(holders=[(h["owner"], int(h["amount"])) for h in (rug or {}).get("topHolders") or [] if h.get("owner") and h.get("amount")],
                          
        mint=cand.mint, verdict=verdict, reasons=reject + review, risk_indicators=indicators,
        verified_facts=facts, unavailable=unavailable, sources=sources, top10_holder_pct=top10, holder_count=holder_count,
    )


class FilterAgent(BaseAgent):
    name = "FILTER"
    code = "02"
    role = "Security & rug-risk screening"

    def __init__(self, rugcheck: RugCheckClient, rpc: SolanaRpc | None, logger=None) -> None:  # noqa: ANN001
        super().__init__(logger)
        self.rugcheck = rugcheck
        self.rpc = rpc
        self.passed = 0
        self.rejected = 0
        self.review = 0

    async def check(self, cand: Candidate, rules: FilterRules) -> SecurityReport:
        async with self.task("check", items_in=1) as ctx:
            rug_t = asyncio.create_task(self.rugcheck.report(cand.mint))
            rpc_t = asyncio.create_task(self.rpc.get_mint_info(cand.mint)) if self.rpc else None
            rug: dict[str, Any] | None = None
            info: dict[str, Any] | None = None
            rug_err = rpc_err = None
            try:
                rug = await rug_t
            except Exception as e:
                rug_err = f"{type(e).__name__}: {e}"
            if rpc_t:
                try:
                    info = await rpc_t
                except Exception as e:
                    rpc_err = f"{type(e).__name__}: {e}"
            rep = evaluate(cand, rug, info, rules, rug_err, rpc_err)
            if rep.verdict == Verdict.PASS:
                self.passed += 1
            elif rep.verdict == Verdict.REJECT:
                self.rejected += 1
            else:
                self.review += 1
            self.stats.extra.update({"passed": self.passed, "rejected": self.rejected, "review": self.review})
            ctx["items_out"] = 1
            return rep
