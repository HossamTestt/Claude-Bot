"""The always-on safety gate: every check, for every way a buy can start, and failing closed when data is missing."""
from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError
from solders.pubkey import Pubkey
from sqlalchemy import select

from app.db.models import LifecycleEvent, Order, Position, SystemLog, TradeProposal
from app.engine.brokers import Fill
from app.engine.config_store import ConfigStore
from app.engine.manual import analyze_mint, manual_buy
from app.engine.safety import curve_safety_issues, simulate_holder_sell
from app.integrations.pumpfun import BondingCurve, HolderStats
from app.integrations.solana_rpc import RpcError
from app.schemas.config import TradingConfig
from tests.conftest import GOOD, FakeLaunch, FakeToken, healthy_launch_trades, make_candidate, wallet_address


async def gate(supervisor, market, **token):
    """The gate's answer for a token that is fine apart from `token`."""
    t = market.add(FakeToken(GOOD, "GOOD", **token))
    c = make_candidate(market={"pair_address": f"pair-{GOOD[:10]}", "liquidity_usd": t.liquidity, "market_cap_usd": t.mcap, "dex_id": t.dex_id})
    return await supervisor.svc.safety.check(c, 100, supervisor.cfg, market.sol_price)


async def rows(db, model):
    async with db.session() as s:
        return list((await s.execute(select(model))).scalars())


# ---------------------------------------------------------------- each check
@pytest.mark.asyncio
async def test_a_clean_coin_passes_and_the_sell_was_simulated(supervisor, market):
    res = await gate(supervisor, market)
    assert res.ok, res.issues
    assert res.facts["sell_sim"] == "ok"
    assert any("/swap/v1/swap" in c for c in market.calls)


@pytest.mark.parametrize(("token", "reason"), [
    ({"sell_blocked": True}, "sell rejected on-chain"),  # honeypot: the quotes are perfect
    ({"hidden_tax_pct": 30}, "30% less than quoted"),
    ({"mint_authority": "Auth"}, "mint authority is not revoked"),
    ({"freeze_authority": "Auth"}, "freeze authority is not revoked"),
    ({"lp_locked": 89}, "LP burned/locked 89.0%"),
    ({"top_holders": [15, 15, 11]}, "top-10 holders 41.0%"),
    ({"creator_pct": 11}, "dev wallet 11.0%"),
    ({"liquidity": 4_999}, "liquidity"),
    ({"mcap": 5_999}, "market cap"),
    ({"rugged": True}, "rugged"),
    ({"extensions": [{"extension": "permanentDelegate"}]}, "permanentDelegate"),
    ({"extensions": [{"extension": "transferFeeConfig", "state": {"newerTransferFee": {"transferFeeBasisPoints": 500}}}]}, "token tax 5%"),
    ({"extensions": [{"extension": "transferFeeConfig", "state": {"transferFeeConfigAuthority": "X"}}]}, "can still be raised"),
    # unknown is not a pass
    ({"creator": None}, "dev wallet unknown"),
    ({"liquidity": None}, "liquidity unknown"),
    ({"lp_locked": None}, "LP burned/locked unknown"),
    ({"wallets": []}, "no ordinary holder"),
])
@pytest.mark.asyncio
async def test_each_problem_alone_skips_the_coin(supervisor, market, token, reason):
    res = await gate(supervisor, market, **token)
    assert not res.ok and any(reason in i for i in res.issues), res.issues


@pytest.mark.parametrize("host", ["rugcheck", "rpc", "jupiter"])
@pytest.mark.asyncio
async def test_an_api_that_is_down_means_skip(supervisor, market, host):
    market.fail.add(host)
    assert not (await gate(supervisor, market)).ok


@pytest.mark.asyncio
async def test_no_sell_route_and_an_expensive_round_trip(supervisor, market):
    market.no_sell_route.add(GOOD)
    assert "no sell route" in (await gate(supervisor, market)).issues[0]
    market.no_sell_route.clear()
    market.quote_impact = 0.08
    assert "buy + sell cost" in (await gate(supervisor, market)).issues[0]


@pytest.mark.asyncio
async def test_checks_that_hang_are_a_skip(supervisor, market, monkeypatch):
    async def hang(*_a, **_k):
        await asyncio.sleep(60)

    monkeypatch.setattr("app.engine.safety.GATE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(supervisor.svc.filter, "check", hang)
    assert "did not finish" in (await gate(supervisor, market)).issues[0]


@pytest.mark.asyncio
async def test_the_dev_and_program_accounts_are_never_the_simulated_seller(supervisor, market):
    market.add(FakeToken(GOOD, "GOOD"))
    dev = wallet_address()
    pda = str(Pubkey.find_program_address([b"pool"], Pubkey.new_unique())[0])
    problem, _ = await simulate_holder_sell(supervisor.svc.jupiter, supervisor.svc.rpc, GOOD, 10**11, [(dev, 10**13), (pda, 10**14), (None, 10**12)], dev, 0)
    assert "no ordinary holder" in problem


def curve(real_sol: float = 10, complete: bool = False) -> BondingCurve:
    vs = int((30 + real_sol) * 1e9)
    return BondingCurve("curve", 1_073_000_000_000_000 * 30_000_000_000 // vs, vs, 5 * 10**14, int(real_sol * 1e9), 10**15, complete, "dev")


def test_bonding_curve_rules_at_their_limits():
    cfg = TradingConfig(safety_min_market_cap_usd=1_000)
    ok = HolderStats(top10_pct=40, top1_pct=5, creator_pct=10, accounts_seen=20)
    assert curve_safety_issues(curve(2), ok, 150, cfg) == []
    assert "real SOL" in curve_safety_issues(curve(1.9), ok, 150, cfg)[0]
    assert "complete" in curve_safety_issues(curve(complete=True), ok, 150, cfg)[0]
    assert "top-10" in curve_safety_issues(curve(), HolderStats(40.1, 5, 10, 20), 150, cfg)[0]
    assert "dev wallet" in curve_safety_issues(curve(), HolderStats(40, 5, 10.1, 20), 150, cfg)[0]
    assert len(curve_safety_issues(curve(), None, 150, cfg)) == 2  # holders unknown: both limits fail
    assert "market cap" in curve_safety_issues(curve(), ok, 150, TradingConfig(safety_min_market_cap_usd=100_000))[0]
    assert curve_safety_issues(None, ok, 150, cfg)


@pytest.mark.parametrize("change", [
    {"safety_max_top10_pct": 100}, {"safety_max_dev_pct": 100}, {"safety_min_lp_locked_pct": 0}, {"safety_min_liquidity_usd": 0},
    {"safety_min_curve_sol": 0}, {"safety_min_market_cap_usd": 0}, {"safety_max_tax_pct": 100}, {"safety_max_round_trip_loss_pct": 100},
])
def test_no_threshold_can_switch_a_check_off(change):
    with pytest.raises(ValidationError):
        TradingConfig(**change)


# ---------------------------------------------------------------- every way in
async def assert_skipped(db, reason: str) -> None:
    assert await rows(db, Position) == [] and await rows(db, Order) == []
    [prop] = await rows(db, TradeProposal)
    assert (prop.status, prop.decided_by) == ("RISK_REJECTED", "SAFETY")
    [log] = [x for x in await rows(db, SystemLog) if x.event == "safety_skip"]
    assert reason in log.message
    assert any(e.actor == "SAFETY" and reason in str(e.detail) for e in await rows(db, LifecycleEvent))


@pytest.mark.asyncio
async def test_a_scanned_honeypot_is_skipped_and_logged(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD", sell_blocked=True))
    assert (await supervisor.scan_cycle())["entries"] == 0
    await assert_skipped(db, "sell rejected on-chain")


@pytest.mark.asyncio
async def test_a_manual_buy_cannot_skip_the_checks(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD", sell_blocked=True))
    res = await manual_buy(supervisor, await analyze_mint(supervisor, GOOD), 5)
    assert not res["ok"] and "sell rejected" in res["reasons"][0]
    await assert_skipped(db, "sell rejected on-chain")


@pytest.mark.asyncio
async def test_an_approved_trade_is_checked_again(supervisor, market, db):
    await supervisor.svc.config.update_trading({"mode": "APPROVAL"}, "test")
    t = market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()
    [prop] = await rows(db, TradeProposal)
    t.sell_blocked = True  # became a honeypot while waiting for the tap
    res = await supervisor.decide_proposal(prop.id, True)
    assert res["status"] == "RISK_REJECTED" and "sell rejected" in res["reasons"][0]
    await assert_skipped(db, "sell rejected on-chain")


@pytest.mark.asyncio
async def test_a_curve_coin_is_checked_too(supervisor, market, db):
    creator = wallet_address()
    la = market.add_launch(FakeLaunch(wallet_address(), creator, trades=healthy_launch_trades(creator)))
    a = await analyze_mint(supervisor, la.mint)
    await supervisor.svc.config.set_blacklisted(creator, "devs", True)
    res = await manual_buy(supervisor, a, 5)
    assert not res["ok"] and res["reasons"] == ["dev wallet is on your blacklist"]
    await supervisor.svc.config.set_blacklisted(creator, "devs", False)
    assert (await manual_buy(supervisor, await analyze_mint(supervisor, la.mint), 5))["ok"]


@pytest.mark.asyncio
async def test_holders_come_from_rugcheck_when_the_rpc_refuses_and_the_other_way_round(supervisor, market, monkeypatch):
    async def refuse(_mint):
        raise RpcError("429")

    monkeypatch.setattr(supervisor.svc.rpc, "largest_holders", refuse)
    res = await gate(supervisor, market)
    assert res.ok and res.facts["holders_from"] == "rugcheck"
    sec = await supervisor.svc.filter.check(make_candidate(), supervisor.cfg.filters)
    assert (await supervisor.svc.safety._holders(GOOD, sec, live_first=True))[1] == "rugcheck"
    sec.holders = []
    assert await supervisor.svc.safety._holders(GOOD, sec, live_first=False) == ([], "none")  # nothing known: skipped later


# ---------------------------------------------------------------- blacklist
@pytest.mark.asyncio
async def test_blacklist_blocks_tokens_and_devs_and_survives_a_restart(supervisor, market, db):
    store, dev = supervisor.svc.config, wallet_address()
    await store.set_blacklisted(GOOD, "tokens", True, "scam")
    calls = len(market.calls)
    assert (await gate(supervisor, market)).issues == ["token is on your blacklist"]
    assert len(market.calls) == calls  # answered without any request
    await store.set_blacklisted(GOOD, "tokens", False)
    await store.set_blacklisted(dev, "devs", True)
    assert "dev wallet is on your blacklist" in (await gate(supervisor, market, creator=dev)).issues
    again = ConfigStore(db)
    await again.load()
    assert again.blacklist == {"tokens": {}, "devs": {dev: ""}}
    with pytest.raises(ValueError):
        await store.set_blacklisted("not-an-address", "tokens", True)


# ---------------------------------------------------------------- stop buying
@pytest.mark.asyncio
async def test_stop_buying_blocks_new_buys_and_keeps_managing_open_trades(supervisor, market, db):
    t = market.add(FakeToken(GOOD, "GOOD"))
    assert (await supervisor.scan_cycle())["entries"] == 1
    res = await supervisor.stop_buying()
    assert res["halted"] and res["closed_positions"] == 0
    [p] = await rows(db, Position)
    assert p.status == "OPEN"
    other = wallet_address()
    market.add(FakeToken(other, "OTHER"))
    await supervisor.scan_cycle()
    assert len(await rows(db, Position)) == 1
    t.price *= 0.5
    assert (await supervisor.monitor_cycle())["exits"] == 1  # the stop-loss still works


@pytest.mark.asyncio
async def test_a_stop_during_the_checks_or_between_retries_prevents_the_buy(supervisor, market, db, monkeypatch):
    market.add(FakeToken(GOOD, "GOOD"))
    check, attempts = supervisor.svc.safety.check, []

    async def stop_meanwhile(*a, **k):
        res = await check(*a, **k)
        await supervisor.stop_buying()
        return res

    monkeypatch.setattr(supervisor.svc.safety, "check", stop_meanwhile)
    assert (await supervisor.scan_cycle())["entries"] == 0
    assert await rows(db, Order) == []

    async def failing_buy(*_a, **_k):
        attempts.append(1)
        await supervisor.stop_buying()
        return Fill(ok=False, side="BUY", error="busy", retryable=True)

    monkeypatch.setattr(supervisor.svc.safety, "check", check)
    await supervisor.resume()
    monkeypatch.setattr(supervisor.svc.paper_broker, "buy", failing_buy)
    res = await manual_buy(supervisor, await analyze_mint(supervisor, GOOD), 5)
    assert not res["ok"] and len(attempts) == 1  # the second attempt never happened
