from __future__ import annotations

from app.agents.filter import evaluate
from app.schemas.agents import Verdict
from app.schemas.config import FilterRules
from tests.conftest import make_candidate

RULES = FilterRules()


def rug(**kw):
    base = {
        "token": {"mintAuthority": None, "freezeAuthority": None, "supply": 10**15, "decimals": 6},
        "topHolders": [{"owner": "pair-x", "address": "vault", "pct": 45.0}] + [{"owner": f"o{i}", "address": f"a{i}", "pct": 2.0} for i in range(10)],
        "knownAccounts": {}, "risks": [], "rugged": False, "totalHolders": 2500, "transferFee": {"pct": 0},
        "markets": [{"pubkey": "pair-x", "lp": {"lpLockedPct": 100}}], "insiderNetworks": [],
    }
    base.update(kw)
    return base


MINT_OK = {"mintAuthority": None, "freezeAuthority": None, "decimals": 6, "extensions": []}


def test_clean_token_passes_with_disclaimer_and_pool_excluded():
    r = evaluate(make_candidate(), rug(), MINT_OK, RULES)
    assert r.verdict == Verdict.PASS, r.reasons
    assert r.top10_holder_pct == 20.0  # pool holder (45%) excluded
    assert "not a safety guarantee" in r.disclaimer
    assert any("excluded pool" in i for i in r.risk_indicators)


def test_mint_authority_rejects():
    r = evaluate(make_candidate(), rug(), {**MINT_OK, "mintAuthority": "Auth111"}, RULES)
    assert r.verdict == Verdict.REJECT and any("Mint authority" in x for x in r.reasons)


def test_freeze_authority_rejects():
    r = evaluate(make_candidate(), rug(), {**MINT_OK, "freezeAuthority": "Frz"}, RULES)
    assert r.verdict == Verdict.REJECT and any("Freeze" in x for x in r.reasons)


def test_low_liquidity_rejects():
    r = evaluate(make_candidate(market={"liquidity_usd": 3_000}), rug(), MINT_OK, RULES)
    assert r.verdict == Verdict.REJECT and any("Liquidity" in x for x in r.reasons)


def test_suspicious_holder_distribution_rejects():
    holders = [{"owner": "whale", "address": "w", "pct": 30.0}] + [{"owner": f"o{i}", "address": f"a{i}", "pct": 3.0} for i in range(9)]
    r = evaluate(make_candidate(), rug(topHolders=holders), MINT_OK, RULES)
    assert r.verdict == Verdict.REJECT
    assert any("Top-10" in x for x in r.reasons) and any("Largest holder" in x for x in r.reasons)


def test_missing_security_report_is_review_never_pass():
    r = evaluate(make_candidate(), None, MINT_OK, RULES, rug_error="HTTP 503")
    assert r.verdict == Verdict.REVIEW
    assert any("rugcheck_report" in u for u in r.unavailable)


def test_missing_everything_is_review():
    r = evaluate(make_candidate(market={"liquidity_usd": None}), None, None, RULES, rug_error="down", rpc_error="down")
    assert r.verdict == Verdict.REVIEW
    assert {"mint_authority", "freeze_authority", "liquidity"} <= set(r.unavailable)


def test_rpc_unavailable_falls_back_to_rugcheck_authorities():
    r = evaluate(make_candidate(), rug(), None, RULES, rpc_error="RPC outage")
    assert r.verdict == Verdict.PASS
    assert r.verified_facts["mint_authority"] is None
    assert any("solana_rpc" in u for u in r.unavailable)


def test_transfer_fee_and_danger_risk_reject():
    r = evaluate(make_candidate(), rug(transferFee={"pct": 5}, risks=[{"name": "Copycat", "level": "danger"}]), MINT_OK, RULES)
    assert r.verdict == Verdict.REJECT
    assert any("Transfer fee" in x for x in r.reasons) and any("danger" in x.lower() for x in r.reasons)


def test_honeypot_like_flow_rejects():
    r = evaluate(make_candidate(market={"buys_h1": 300, "sells_h1": 1}), rug(), MINT_OK, RULES)
    assert r.verdict == Verdict.REJECT and any("Honeypot" in x for x in r.reasons)


def test_restrictive_token2022_extension_rejects():
    info = {**MINT_OK, "extensions": [{"extension": "permanentDelegate"}]}
    r = evaluate(make_candidate(), rug(), info, RULES)
    assert r.verdict == Verdict.REJECT and any("permanentDelegate" in x for x in r.reasons)


def test_rugged_flag_rejects_and_low_lp_lock_reviews():
    assert evaluate(make_candidate(), rug(rugged=True), MINT_OK, RULES).verdict == Verdict.REJECT
    r = evaluate(make_candidate(), rug(markets=[{"pubkey": "pair-x", "lp": {"lpLockedPct": 10}}]), MINT_OK, RULES)
    assert r.verdict == Verdict.REVIEW and any("LP locked" in x for x in r.reasons)


def test_too_young_reviews_and_insider_network_reviews():
    from datetime import timedelta

    c = make_candidate()
    c.market.pair_created_at = c.market.fetched_at - timedelta(minutes=2)
    assert evaluate(c, rug(), MINT_OK, RULES).verdict == Verdict.REVIEW
    r = evaluate(make_candidate(), rug(insiderNetworks=[{"currentHolding": 10**14}]), MINT_OK, RULES)
    assert r.verdict == Verdict.REVIEW and r.verified_facts["insider_network_holding_pct_upper_bound"] == 10.0
    # overlapping networks can sum past 100% — must be capped
    r2 = evaluate(make_candidate(), rug(insiderNetworks=[{"currentHolding": 9 * 10**14}, {"currentHolding": 9 * 10**14}]), MINT_OK, RULES)
    assert r2.verified_facts["insider_network_holding_pct_upper_bound"] == 100.0
