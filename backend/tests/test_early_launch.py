"""PUMP_FUN_EARLY_LAUNCH: on-chain bonding-curve data, observation window, launch-specific filters."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from solders.pubkey import Pubkey
from sqlalchemy import select

from app.db.models import Position
from app.engine.launch import evaluate_launch
from app.integrations.pumpfun import (
    INITIAL_REAL_TOKEN_RESERVES,
    BondingCurve,
    LaunchObservation,
    decode_bonding_curve,
    flow_from_transactions,
)
from app.schemas.config import SnipeProfile, TradingConfig
from tests.conftest import FakeLaunch, healthy_launch_trades


def new_launch(**kw) -> FakeLaunch:
    creator = str(Pubkey.new_unique())
    trades = kw.pop("trades", None) or healthy_launch_trades(creator)
    return FakeLaunch(str(Pubkey.new_unique()), creator, sol_bought=kw.pop("sol_bought", 11.0), trades=trades, **kw)


def announce(supervisor, la: FakeLaunch, symbol: str = "LNCH") -> None:
    supervisor.svc.pumpportal.ingest_payload({"txType": "create", "mint": la.mint, "symbol": symbol, "name": symbol,
                                              "traderPublicKey": la.creator})


async def snipe(supervisor, **extra) -> None:
    await supervisor.svc.config.update_trading({"strategy": "SNIPE", **extra}, "test")


async def observe(supervisor, market, la: FakeLaunch, sol_after: float = 12.0) -> dict:
    """First scan only snapshots the curve; after the (backdated) observation window the launch is evaluated."""
    first = await supervisor.scan_cycle()
    assert first["entries"] == 0
    t = supervisor.launches.launches[la.mint]
    assert t.snapshot_at is not None
    t.snapshot_at -= timedelta(seconds=61)
    la.sol_bought = sol_after  # buying during the window moves the curve price up
    market.sync_launch(la)
    return await supervisor.scan_cycle()


async def positions(db) -> list[Position]:
    async with db.session() as s:
        return list((await s.execute(select(Position))).scalars())


@pytest.mark.asyncio
async def test_launch_is_watched_first_then_entered_and_exits_at_target(supervisor, market, db):
    await snipe(supervisor)
    la = market.add_launch(new_launch())
    announce(supervisor, la)
    res = await observe(supervisor, market, la)
    assert res["entries"] == 1, supervisor.launches.launches[la.mint].notes
    pos = (await positions(db))[0]
    assert pos.profile == SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value and pos.strategy == "SNIPE"
    assert pos.cost_usd == pytest.approx(10.0)
    assert pos.take_profit_price_usd == pytest.approx(pos.entry_price_usd * 1.15)
    assert pos.entry_liquidity_usd == pytest.approx(12.0 * market.sol_price)  # real SOL in the curve

    la.sol_bought = 16.0  # curve price ≈ +45%
    market.sync_launch(la)
    assert (await supervisor.monitor_cycle())["exits"] == 1
    assert (await positions(db))[0].exit_reason == "TAKE_PROFIT"


@pytest.mark.asyncio
async def test_no_momentum_during_observation_means_no_entry_yet(supervisor, market, db):
    await snipe(supervisor)
    la = market.add_launch(new_launch())
    announce(supervisor, la)
    res = await observe(supervisor, market, la, sol_after=11.0)  # flat curve price
    assert res["entries"] == 0 and res["rejected"] == 1
    t = supervisor.launches.launches[la.mint]
    assert not t.done  # not a rug sign: it will be re-checked after another window


def _creator_sold(la):
    la.trades.append((la.creator, -0.4, 300))


def _bundled(la):
    la.trades = healthy_launch_trades(la.creator, n_buyers=18, n_sellers=5)  # small enough that the sample reaches the creation slot
    for _ in range(4):
        la.trades.insert(1, (str(Pubkey.new_unique()), 0.5, 100))  # other wallets buying in the creation slot


def _whale(la):
    la.holders = [(la.creator, 3.0), (str(Pubkey.new_unique()), 20.0)] + [(str(Pubkey.new_unique()), 1.0) for _ in range(10)]


def _creator_bag(la):
    la.holders = [(la.creator, 15.0)] + [(str(Pubkey.new_unique()), 1.0) for _ in range(10)]


def _few_buyers(la):
    w = [str(Pubkey.new_unique()) for _ in range(4)]
    la.trades = [(la.creator, 0.5, 100)] + [(w[i % 4], 0.4, 101 + i) for i in range(24)] + [(str(Pubkey.new_unique()), -0.2, 130 + i) for i in range(6)]


def _no_sellers(la):
    la.trades = [t for t in la.trades if t[1] > 0]


def _wash(la):
    buyers = [t[0] for t in la.trades[1:13]]
    la.trades += [(b, -0.1, 200 + i) for i, b in enumerate(buyers)]


def _one_big_buyer(la):
    la.trades.append((str(Pubkey.new_unique()), 8.0, 250))


def _near_graduation(la):
    la.sol_bought = 60.0  # ~90% of the curve sold


@pytest.mark.asyncio
@pytest.mark.parametrize("break_it", [_creator_sold, _bundled, _whale, _creator_bag, _few_buyers, _no_sellers, _wash, _one_big_buyer,
                                      _near_graduation])
async def test_launch_filters_reject(supervisor, market, db, break_it):
    await snipe(supervisor)
    la = new_launch()
    break_it(la)
    market.add_launch(la)
    announce(supervisor, la)
    after = la.sol_bought + 1 if la.sol_bought != 11.0 else 12.0
    res = await observe(supervisor, market, la, sol_after=after)
    assert res["entries"] == 0 and res["rejected"] == 1
    assert await positions(db) == []


@pytest.mark.asyncio
async def test_freeze_authority_rejects_launch(supervisor, market, db):
    await snipe(supervisor)
    la = market.add_launch(new_launch())
    market.tokens[la.mint].freeze_authority = "Freeze1111"
    announce(supervisor, la)
    res = await observe(supervisor, market, la)
    assert res["entries"] == 0 and supervisor.launches.launches[la.mint].done


@pytest.mark.asyncio
async def test_duplicate_launch_events_trade_once(supervisor, market, db):
    await snipe(supervisor)
    la = market.add_launch(new_launch())
    announce(supervisor, la)
    announce(supervisor, la)  # PumpPortal repeats the create event
    assert (await observe(supervisor, market, la))["entries"] == 1
    t = supervisor.launches.launches[la.mint]
    t.last_eval_at -= timedelta(seconds=120)
    announce(supervisor, la)
    await supervisor.scan_cycle()
    assert len(await positions(db)) == 1


@pytest.mark.asyncio
async def test_rpc_outage_rejects_without_inventing_data_then_recovers(supervisor, market, db):
    await snipe(supervisor)
    la = market.add_launch(new_launch())
    announce(supervisor, la)
    await supervisor.scan_cycle()  # snapshot while RPC works
    t = supervisor.launches.launches[la.mint]
    t.snapshot_at -= timedelta(seconds=61)
    la.sol_bought = 12.0
    market.sync_launch(la)
    market.fail.add("rpc")
    res = await supervisor.scan_cycle()
    assert res["entries"] == 0 and res["rejected"] == 1 and not t.done
    market.fail.discard("rpc")
    t.last_eval_at -= timedelta(seconds=61)
    assert (await supervisor.scan_cycle())["entries"] == 1


@pytest.mark.asyncio
async def test_launch_profile_can_be_disabled(supervisor, market, db):
    await snipe(supervisor, snipe_profiles=["PUMPSWAP_DEX", "DEX_SCALPING"])
    la = market.add_launch(new_launch())
    announce(supervisor, la)
    await supervisor.scan_cycle()
    assert la.mint not in supervisor.launches.launches


# ---------------------------------------------------------------- pure units
def test_bonding_curve_decode_and_math():
    la = new_launch(sol_bought=12.0)
    import base64
    curve = decode_bonding_curve(la.curve, base64.b64decode(la.account_data()))
    assert curve is not None and curve.creator == la.creator and not curve.complete
    assert curve.real_sol == pytest.approx(12.0)
    assert 30 < curve.progress_pct < 45
    assert curve.price_sol * 150 == pytest.approx(la.price_usd(150))
    rt = curve.roundtrip_cost_pct(10 / 150, 125)
    assert 2.4 < rt < 3.0  # two 1.25% fees + tiny curve impact for $10
    assert decode_bonding_curve("x", b"\x00" * 20) is None  # truncated account data → unknown, not zeros


def test_flow_classifies_buys_sells_creator_and_bundles():
    creator, curve = "Creator", "Curve"

    def tx(trader, delta, slot):
        return {"slot": slot, "blockTime": 1000 + slot, "meta": {"err": None, "preBalances": [0, 10**10], "postBalances": [0, 10**10 + int(delta * 1e9)]},
                "transaction": {"message": {"accountKeys": [{"pubkey": trader}, {"pubkey": curve}]}}}
    txs = [tx(creator, 1, 5), tx("a", 0.5, 5), tx("b", 0.5, 6), tx("a", -0.2, 7), tx("c", 0.5, 8),
           {**tx("d", 9, 9), "meta": {"err": {"x": 1}, "preBalances": [0, 0], "postBalances": [0, 0]}}]  # failed tx ignored
    f = flow_from_transactions(txs, curve, creator, reaches_launch=True)
    assert (f.buys, f.sells, f.unique_buyers, f.unique_sellers) == (4, 1, 4, 1)
    assert f.creator_sold is False and f.bundle_buys == 1  # "a" bought in the creation slot
    assert f.round_trip_wallet_pct == pytest.approx(25.0)  # "a" bought and sold
    partial = flow_from_transactions(txs, curve, None, reaches_launch=False)
    assert partial.bundle_buys is None and partial.creator_sold is None  # unknown stays unknown


def test_missing_data_is_never_a_pass():
    cfg = TradingConfig()
    curve = BondingCurve("c", 900_000_000_000_000, 40_000_000_000, INITIAL_REAL_TOKEN_RESERVES // 2, 10_000_000_000, 10**15, False, None)
    obs = LaunchObservation(mint="m", curve=curve, flow=None, holders=None, creator=None, age_minutes=None, momentum_pct=None,
                            observed_seconds=61, sol_price_usd=150)
    issues, _ = evaluate_launch(obs, cfg, 10)
    text = " | ".join(issues)
    for needle in ("age unknown", "trade activity unavailable", "holder distribution unavailable", "momentum"):
        assert needle in text


# ---------------------------------------------------------------- minimum age / minimum market cap
@pytest.mark.asyncio
async def test_min_launch_age_waits_then_enters(supervisor, market, db):
    await snipe(supervisor, early_min_age_minutes=5)
    la = market.add_launch(new_launch())
    announce(supervisor, la)
    res = await observe(supervisor, market, la)  # 1 minute old: not evaluated at all yet (no RPC reads spent on it)
    assert res["entries"] == 0 and res["rejected"] == 0
    t = supervisor.launches.launches[la.mint]
    assert t.last_eval_at is None and not t.done

    t.seen_at -= timedelta(minutes=6)  # now 6 minutes old (inside the 5-15 minute window)
    assert (await supervisor.scan_cycle())["entries"] == 1, t.notes
    assert len(await positions(db)) == 1


@pytest.mark.asyncio
async def test_min_market_cap_rejects_small_and_accepts_big_enough(supervisor, market, db):
    await snipe(supervisor, early_min_market_cap_usd=100_000_000)  # far above any curve market cap
    la = market.add_launch(new_launch())
    announce(supervisor, la)
    res = await observe(supervisor, market, la)
    assert res["entries"] == 0 and res["rejected"] == 1

    await snipe(supervisor, early_min_market_cap_usd=1)  # same launch now clears the floor
    t = supervisor.launches.launches[la.mint]
    t.last_eval_at = None
    t.snapshot_at -= timedelta(seconds=61)
    la.sol_bought = 13.0  # momentum is measured over this window, from the price at the last evaluation
    market.sync_launch(la)
    assert (await supervisor.scan_cycle())["entries"] == 1, t.notes


def test_curve_market_cap_matches_price_times_supply():
    from app.engine.launch import curve_issues

    cfg = TradingConfig(early_min_market_cap_usd=1_000_000)
    curve = BondingCurve("a", virtual_token_reserves=900_000_000_000_000, virtual_sol_reserves=60_000_000_000,
                         real_token_reserves=INITIAL_REAL_TOKEN_RESERVES - 100_000_000_000_000, real_sol_reserves=30_000_000_000,
                         token_total_supply=1_000_000_000_000_000, complete=False)
    obs = LaunchObservation(mint="m", curve=curve, flow=None, holders=None, creator=None, age_minutes=6, momentum_pct=5,
                            observed_seconds=61, sol_price_usd=150.0, errors=[])
    issues, _ = curve_issues(obs, cfg, 10.0)
    mcap = obs.price_usd * curve.token_total_supply / 10**6
    assert any(f"market cap ${mcap:,.0f}" in i for i in issues)
    assert not any("market cap" in i for i in curve_issues(obs, TradingConfig(early_min_market_cap_usd=1000), 10.0)[0])


def test_curve_market_cap_ceiling_rejects_launches_that_already_ran():
    from app.engine.launch import curve_issues

    curve = BondingCurve("a", virtual_token_reserves=900_000_000_000_000, virtual_sol_reserves=60_000_000_000,
                         real_token_reserves=INITIAL_REAL_TOKEN_RESERVES - 100_000_000_000_000, real_sol_reserves=30_000_000_000,
                         token_total_supply=1_000_000_000_000_000, complete=False)
    obs = LaunchObservation(mint="m", curve=curve, flow=None, holders=None, creator=None, age_minutes=6, momentum_pct=5,
                            observed_seconds=61, sol_price_usd=150.0, errors=[])
    mcap = obs.price_usd * curve.token_total_supply / 10**6
    over = curve_issues(obs, TradingConfig(early_max_market_cap_usd=mcap - 1), 10.0)[0]
    assert any(i == f"market cap ${mcap:,.0f} > ${mcap - 1:,.0f}: the early move is over" for i in over)
    assert not any("market cap" in i for i in curve_issues(obs, TradingConfig(early_max_market_cap_usd=mcap + 1), 10.0)[0])
    assert not any("market cap" in i for i in curve_issues(obs, TradingConfig(early_max_market_cap_usd=0), 10.0)[0])  # 0 = off
    # a coin you picked is exempt, like the floor
    assert not any("market cap" in i for i in curve_issues(obs, TradingConfig(early_max_market_cap_usd=1), 10.0, pinned=True)[0])


# ---------------------------------------------------------------- coins you pick ("scalp this coin") that are still on the curve
async def _pinned_run(supervisor, market, sol_after: float):
    await snipe(supervisor, early_min_age_minutes=5, early_min_market_cap_usd=100_000_000)  # would reject any unpicked launch
    la = market.add_launch(new_launch())  # never announced by PumpPortal: found only because you picked it
    await supervisor.pin_scalp(la.mint, 24, "PICK")
    first = await supervisor.scan_cycle()
    assert first["entries"] == 0
    t = supervisor.launches.launches[la.mint]
    assert t.pinned and t.snapshot_at is not None
    t.snapshot_at -= timedelta(seconds=61)
    la.sol_bought = sol_after
    market.sync_launch(la)
    return la, t, await supervisor.scan_cycle()


@pytest.mark.asyncio
async def test_picked_coin_on_the_curve_is_bought_without_age_or_market_cap_floor(supervisor, market, db):
    la, t, res = await _pinned_run(supervisor, market, sol_after=12.0)
    assert res["entries"] == 1, (t.notes, supervisor.pinned_status())
    pos = (await positions(db))[0]
    assert pos.profile == SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value
    assert supervisor.pinned_notes[la.mint]["state"] == "bought"


@pytest.mark.asyncio
async def test_picked_coin_still_faces_every_other_check_and_says_why(supervisor, market, db):
    la, t, res = await _pinned_run(supervisor, market, sol_after=11.0)  # flat curve price: no momentum
    assert res["entries"] == 0 and await positions(db) == []
    note = supervisor.pinned_notes[la.mint]
    assert note["state"] == "waiting" and "curve price" in note["text"]
    assert not t.done  # it keeps being re-checked while the pick is active


@pytest.mark.asyncio
async def test_expired_or_removed_pick_stops_being_tracked(supervisor, market, db):
    await snipe(supervisor)
    la = market.add_launch(new_launch())
    await supervisor.pin_scalp(la.mint, 24, "PICK")
    await supervisor.scan_cycle()
    assert la.mint in supervisor.launches.launches
    await supervisor.unpin_scalp(la.mint)
    await supervisor.scan_cycle()
    assert la.mint not in supervisor.launches.launches


# ---------------------------------------------------------------- manual check / buy by contract address (Telegram)
@pytest.mark.asyncio
async def test_manual_check_reads_a_curve_coin_and_buys_it_with_the_launch_profile(supervisor, market, db):
    from app.engine.manual import analyze_mint, manual_buy

    await snipe(supervisor, early_min_age_minutes=5, early_min_market_cap_usd=100_000_000,  # the bot itself would never take it
                snipe_max_position_usd=20)
    la = market.add_launch(new_launch())
    la.sol_bought = 12.0
    market.sync_launch(la)
    a = await analyze_mint(supervisor, la.mint)
    assert a.kind == "CURVE" and a.profile == SnipeProfile.PUMP_FUN_EARLY_LAUNCH
    assert not any("market cap" in s or "too young" in s for s in a.soft)  # your own pick: no age / market-cap floor
    res = await manual_buy(supervisor, a, 15.0)
    assert res["ok"]
    pos = (await positions(db))[0]
    assert pos.profile == SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value and pos.strategy == "SNIPE" and round(pos.cost_usd) == 15


@pytest.mark.asyncio
async def test_manual_buy_is_blocked_when_the_coin_cannot_be_exited(supervisor, market, db):
    from app.engine.manual import Analysis, manual_buy

    await snipe(supervisor)
    la = market.add_launch(new_launch())
    la.sol_bought = 12.0
    market.sync_launch(la)
    from app.engine.manual import analyze_mint

    a = await analyze_mint(supervisor, la.mint)
    blocked = Analysis(a.mint, a.symbol, a.kind, a.profile, a.candidate, a.security, hard=["freeze authority active or unverified"])
    with pytest.raises(ValueError, match="مينفعش"):
        await manual_buy(supervisor, blocked, 10.0)
    assert await positions(db) == []


@pytest.mark.asyncio
async def test_manual_buy_takes_the_typed_amount_within_cash_and_held_limits(supervisor, market, db):
    from app.engine.manual import analyze_mint, manual_buy

    await snipe(supervisor, snipe_max_position_usd=10, snipe_max_exposure_pct=100)
    la = market.add_launch(new_launch())
    la.sol_bought = 12.0
    market.sync_launch(la)
    a = await analyze_mint(supervisor, la.mint)
    with pytest.raises(ValueError, match="الكاش المتاح"):  # more than the cash: refused
        await manual_buy(supervisor, a, 1_000_000.0)
    assert await positions(db) == []
    assert (await manual_buy(supervisor, a, 25.0))["ok"]  # the user's amount, above the $10 auto-trade cap
    a = await analyze_mint(supervisor, la.mint)
    with pytest.raises(ValueError, match="بالفعل"):  # no duplicate position on a coin already held
        await manual_buy(supervisor, a, 10.0)
    assert len(await positions(db)) == 1


@pytest.mark.asyncio
async def test_manual_buy_respects_max_open_positions(supervisor, market, db):
    from app.engine.manual import analyze_mint, manual_buy

    await snipe(supervisor, snipe_max_open_positions=1, snipe_max_exposure_pct=100)
    first, second = market.add_launch(new_launch()), market.add_launch(new_launch())
    for la in (first, second):
        la.sol_bought = 12.0
        market.sync_launch(la)
    assert (await manual_buy(supervisor, await analyze_mint(supervisor, first.mint), 5.0))["ok"]
    with pytest.raises(ValueError, match="أقصى عدد"):
        await manual_buy(supervisor, await analyze_mint(supervisor, second.mint), 5.0)


@pytest.mark.asyncio
async def test_exit_data_for_many_curve_positions_takes_one_timeout_not_one_per_position(supervisor, monkeypatch):
    import asyncio
    import time
    from types import SimpleNamespace

    async def slow(*_a, **_k):
        await asyncio.sleep(10)

    supervisor.EXIT_DATA_TIMEOUT_S = 0.2
    supervisor.sol_price, supervisor.sol_price_at = 150.0, datetime.now(UTC)
    supervisor.svc.pumpfun = SimpleNamespace(curve=slow)
    monkeypatch.setattr(supervisor.svc.jupiter, "quote", slow)
    monkeypatch.setattr(supervisor.svc.dex, "pairs_for_mints", slow)
    pos = [SimpleNamespace(id=i, qty_raw="1000000", decimals=6, mode="PAPER", profile=SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value,
                           token=SimpleNamespace(mint=f"mint{i}")) for i in range(5)]
    t0 = time.monotonic()
    exec_px, liq = await supervisor._snipe_exit_data(pos)
    assert time.monotonic() - t0 < 0.6  # was 5 curve reads + 1 DexScreener call in sequence: ~6 timeouts
    assert exec_px == {} and liq == {}  # nothing invented when every source is slow


@pytest.mark.asyncio
async def test_momentum_is_measured_over_the_last_window_not_since_first_sighting(supervisor, market, db):
    await snipe(supervisor, early_min_momentum_pct=3, early_max_momentum_pct=8)
    la = market.add_launch(new_launch())
    announce(supervisor, la)
    res = await observe(supervisor, market, la, sol_after=11.0)  # flat: rejected, re-checked later
    assert res["entries"] == 0
    t = supervisor.launches.launches[la.mint]
    first_px = t.snapshot_price_sol
    assert t.prev_snapshot_at is not None and t.snapshot_at > t.prev_snapshot_at  # rolled forward at this evaluation
    # a slow climb (each window under the +3% minimum, so rejected), then one window inside +3..8%:
    # measured from first sighting the total is over +8% ("too extended"); per window it is a valid entry
    for sol in (11.4, 11.8, 12.2, 12.6, 13.5):
        t.snapshot_at -= timedelta(seconds=61)
        t.last_eval_at -= timedelta(seconds=61)
        la.sol_bought = sol
        market.sync_launch(la)
        res = await supervisor.scan_cycle()
        if res["entries"]:
            break
    assert res["entries"] == 1, t.notes
    assert t.snapshot_price_sol / first_px > 1.08  # price at entry vs first sighting: the old code rejected this as too extended
