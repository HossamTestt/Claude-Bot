"""SNIPE profiles on DEX pairs (PUMPSWAP_DEX, DEX_SCALPING): separate filters, entries, exits, re-entry engine."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.agents.risk import PositionView, RiskManager, classify_dex_profile, scalp_entry_signal, snipe_entry_signal
from app.db.models import Position, Token
from app.schemas.config import SnipeProfile, TradingConfig
from tests.conftest import BAD, GOOD, FakeToken, make_candidate, pullback_bounce_closes, uptrend_closes

# STANDARD rejects this (top-10 38.5% > 35%, LP lock 10%) — the SNIPE profiles accept it: it is still a real token
# (3000 holders, 1400 txns/h with 36% sellers, $120k/h volume on $200k liquidity). Default venue: young PumpSwap pool.
RISKY = dict(top_holders=[12, 7, 5, 4, 3, 3, 2, 1, 1, 0.5], lp_locked=100, chg_m5=4, buys_m5=80, sells_m5=30, dex_id="pumpswap",
             age_minutes=120)


def risky(mint: str = GOOD, symbol: str = "RISKY", **kw) -> FakeToken:
    args = {**RISKY, **kw}
    t = FakeToken(mint, symbol, **args)
    if t.closes is None:
        t.closes = uptrend_closes(t.price)
    return t


def scalp_token(mint: str = GOOD, symbol: str = "SCALP", **kw) -> FakeToken:
    """Established raydium pair, 3h old, pulled back ~13% from its high and bouncing with buyers."""
    args = {**RISKY, "dex_id": "raydium", "age_minutes": 180, "chg_m5": 2, **kw}
    t = FakeToken(mint, symbol, **args)
    if t.closes is None:
        t.closes = pullback_bounce_closes(t.price)
    return t


async def _snipe(supervisor, **extra) -> None:
    await supervisor.svc.config.update_trading({"strategy": "SNIPE", **extra}, "test")


async def _allow_reprocess(db) -> None:
    async with db.session() as s:
        await s.execute(update(Token).values(last_processed_at=datetime.now(UTC) - timedelta(hours=1)))


async def _age_last_close(db, minutes: float) -> None:
    async with db.session() as s:
        await s.execute(update(Position).where(Position.status == "CLOSED")
                        .values(closed_at=datetime.now(UTC) - timedelta(minutes=minutes)))


async def _positions(db) -> list[Position]:
    async with db.session() as s:
        return list((await s.execute(select(Position).order_by(Position.id))).scalars())


# ---------------------------------------------------------------- PUMPSWAP_DEX (graduated tokens)
@pytest.mark.asyncio
async def test_standard_skips_but_pumpswap_profile_enters_graduated_token(supervisor, market, db):
    market.add(risky())
    assert (await supervisor.scan_cycle())["entries"] == 0  # STANDARD: holder concentration / LP lock → no trade

    await _snipe(supervisor)
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 1
    pos = (await _positions(db))[0]
    assert pos.strategy == "SNIPE" and pos.profile == SnipeProfile.PUMPSWAP_DEX.value
    assert pos.cost_usd == pytest.approx(10.0)  # 1% of $10k = $100, capped at snipe_max_position_usd $10
    assert pos.take_profit_price_usd == pytest.approx(pos.entry_price_usd * 1.15)
    assert pos.stop_loss_price_usd == pytest.approx(pos.entry_price_usd * 0.90)
    assert pos.entry_liquidity_usd == pytest.approx(200_000)


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [
    dict(freeze_authority="Freeze111"),                      # cannot exit: frozen
    dict(liquidity=20_000, vol_h1=600_000),                  # 30x turnover: wash trading
    dict(buys_h1=900, sells_h1=60),                          # 6% sellers: one-sided flow
    dict(buys_h1=30, sells_h1=15),                           # 45 txns/h < 50: not real activity
    dict(holders=40),                                        # almost no holders
    dict(top_holders=[20, 5, 5, 3, 2, 2, 1, 1, 1, 1]),       # one wallet owns 20% > 15%
    dict(age_minutes=2),                                     # pool 2 min old < 3
    dict(mint_authority="Mint111"),                          # supply can be inflated
    dict(liquidity=8_000, vol_h1=20_000),                    # liquidity < $10k
])
async def test_pumpswap_refuses_fake_or_unexitable_tokens(supervisor, market, bad):
    await _snipe(supervisor, snipe_profiles=["PUMPSWAP_DEX"])  # a young pool may be a valid NEW_POOL buy
    market.add(risky(BAD, "FAKE", **bad))
    summary = await supervisor.scan_cycle()
    assert summary["entries"] == 0 and summary["rejected"] == 1


@pytest.mark.asyncio
async def test_pumpswap_needs_a_chart_setup_not_just_flow(supervisor, market):
    await _snipe(supervisor)
    t = risky()
    t.closes = None  # no candle history → no technical confirmation
    market.add(t)
    summary = await supervisor.scan_cycle()
    assert summary["passed"] == 1 and summary["entries"] == 0


# ---------------------------------------------------------------- profile routing: different filters per profile
def test_profiles_are_routed_by_venue_and_age():
    cfg = TradingConfig(strategy="SNIPE")
    graduated = make_candidate(market={"dex_id": "pumpswap", "pair_created_at": datetime.now(UTC) - timedelta(hours=2)})
    curve = make_candidate(market={"dex_id": "pumpfun"})
    established = make_candidate(market={"dex_id": "raydium", "pair_created_at": datetime.now(UTC) - timedelta(hours=3)})
    young_amm = make_candidate(market={"dex_id": "raydium", "pair_created_at": datetime.now(UTC) - timedelta(minutes=30)})
    old_pumpswap = make_candidate(market={"dex_id": "pumpswap", "pair_created_at": datetime.now(UTC) - timedelta(hours=30)})
    assert classify_dex_profile(graduated, cfg)[0] == SnipeProfile.PUMPSWAP_DEX
    assert classify_dex_profile(curve, cfg)[0] is None  # bonding curve → early-launch profile only
    assert classify_dex_profile(established, cfg)[0] == SnipeProfile.DEX_SCALPING
    assert classify_dex_profile(young_amm, cfg)[0] is None  # not graduated, too young to scalp
    assert classify_dex_profile(old_pumpswap, cfg)[0] == SnipeProfile.DEX_SCALPING
    only_scalp = TradingConfig(strategy="SNIPE", snipe_profiles=["DEX_SCALPING"])
    assert classify_dex_profile(graduated, only_scalp)[0] is None


@pytest.mark.asyncio
async def test_young_non_graduated_pair_has_no_profile(supervisor, market):
    await _snipe(supervisor)
    market.add(risky(dex_id="raydium", age_minutes=30))
    summary = await supervisor.scan_cycle()
    assert summary["entries"] == 0 and summary["rejected"] == 1


# ---------------------------------------------------------------- DEX_SCALPING (established pairs)
@pytest.mark.asyncio
async def test_scalping_enters_healthy_pullback_bounce(supervisor, market, db):
    await _snipe(supervisor)
    market.add(scalp_token())
    assert (await supervisor.scan_cycle())["entries"] == 1
    pos = (await _positions(db))[0]
    assert pos.profile == SnipeProfile.DEX_SCALPING.value
    assert pos.take_profit_price_usd == pytest.approx(pos.entry_price_usd * 1.20)  # scalping uses position-management exits
    assert pos.stop_loss_price_usd == pytest.approx(pos.entry_price_usd * 0.90)


@pytest.mark.asyncio
async def test_scalping_does_not_chase_a_straight_uptrend(supervisor, market):
    await _snipe(supervisor)
    market.add(scalp_token(closes=uptrend_closes(0.001)))  # no pullback → nothing to buy
    summary = await supervisor.scan_cycle()
    assert summary["passed"] == 1 and summary["entries"] == 0


@pytest.mark.asyncio
async def test_scalping_needs_more_liquidity_and_age_than_pumpswap(supervisor, market):
    await _snipe(supervisor)
    market.add(scalp_token(liquidity=15_000, vol_h1=60_000))  # fine for PUMPSWAP_DEX ($10k), too thin to scalp ($25k)
    summary = await supervisor.scan_cycle()
    assert summary["entries"] == 0 and summary["rejected"] == 1


def test_scalp_entry_signal_rules():
    cfg = TradingConfig()
    c = make_candidate(market={"buys_m5": 40, "sells_m5": 20, "price_change_m5": 2, "volume_m5": 30_000, "volume_h1": 120_000})
    ta = {"signal": "BULLISH_BOUNCE", "bounce_score": 75, "rsi_14": 35, "pullback_from_high_pct": 12, "dist_to_resistance_pct": 10}
    assert scalp_entry_signal(c, cfg, ta)[0]
    assert not scalp_entry_signal(c, cfg, {**ta, "pullback_from_high_pct": 2})[0]       # no pullback
    assert not scalp_entry_signal(c, cfg, {**ta, "pullback_from_high_pct": 40})[0]      # breakdown
    assert not scalp_entry_signal(c, cfg, {**ta, "signal": "NEUTRAL"})[0]               # bounce not confirmed
    assert not scalp_entry_signal(c, cfg, {**ta, "dist_to_resistance_pct": 5})[0]       # resistance too close
    weak_vol = make_candidate(market={"buys_m5": 40, "sells_m5": 20, "price_change_m5": 2, "volume_m5": 5_000, "volume_h1": 120_000})
    assert not scalp_entry_signal(weak_vol, cfg, ta)[0]                                # no volume confirmation
    sellers = make_candidate(market={"buys_m5": 20, "sells_m5": 20, "price_change_m5": 2, "volume_m5": 30_000, "volume_h1": 120_000})
    assert not scalp_entry_signal(sellers, cfg, ta)[0]                                 # no new buying pressure


def test_pumpswap_entry_signal_rules():
    cfg = TradingConfig()
    c = make_candidate(market={"buys_m5": 40, "sells_m5": 20, "price_change_m5": 5})
    up = {"signal": "UPTREND", "bounce_score": 80, "rsi_14": 60, "dist_to_resistance_pct": None, "ema_9": 2, "ema_21": 1}
    assert snipe_entry_signal(c, cfg, up)[0]
    assert not snipe_entry_signal(c, cfg, {**up, "rsi_14": 80})[0]                    # overbought (> 75)
    assert not snipe_entry_signal(c, cfg, {**up, "dist_to_resistance_pct": 6})[0]     # < 8% room
    assert not snipe_entry_signal(c, cfg, {**up, "bounce_score": 60})[0]              # chart score < 65
    assert not snipe_entry_signal(c, cfg, {**up, "signal": "DOWNTREND"})[0]
    assert not snipe_entry_signal(c, cfg, None)[0]                                    # no chart
    slow = make_candidate(market={"buys_m5": 40, "sells_m5": 20, "price_change_m5": 1})
    assert not snipe_entry_signal(slow, cfg, up)[0]                                   # momentum < 2%
    vertical = make_candidate(market={"buys_m5": 40, "sells_m5": 20, "price_change_m5": 20})
    assert not snipe_entry_signal(vertical, cfg, up)[0]                               # > 15%: don't buy the top
    few = make_candidate(market={"buys_m5": 8, "sells_m5": 2, "price_change_m5": 5})
    assert not snipe_entry_signal(few, cfg, up)[0]                                    # < 10 buys


# ---------------------------------------------------------------- exits
@pytest.mark.asyncio
async def test_sudden_crash_hits_stop_loss(supervisor, market, db):
    await _snipe(supervisor)
    tok = market.add(risky())
    await supervisor.scan_cycle()
    tok.price *= 0.7
    assert (await supervisor.monitor_cycle())["exits"] == 1
    assert (await _positions(db))[0].exit_reason == "STOP_LOSS"


@pytest.mark.asyncio
async def test_liquidity_removal_exits_and_blocks_reentry(supervisor, market, db):
    await _snipe(supervisor)
    tok = market.add(risky())
    await supervisor.scan_cycle()
    tok.liquidity = 80_000  # pool lost 60% of its liquidity, price not moved yet
    assert (await supervisor.monitor_cycle())["exits"] == 1
    assert (await _positions(db))[0].exit_reason == "LIQUIDITY_DROP"
    tok.liquidity = 200_000  # even if it comes back
    await _age_last_close(db, 120)
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 0


@pytest.mark.asyncio
async def test_trailing_stop_uses_executable_price_and_survives_restart(supervisor, services, market, db):
    from app.agents.supervisor import Supervisor

    await _snipe(supervisor)
    tok = market.add(risky())
    await supervisor.scan_cycle()
    entry = tok.price
    tok.price = entry * 1.12  # executable ≈ +11% > 8% activation, below the 15% target
    await supervisor.monitor_cycle()
    pos = (await _positions(db))[0]
    assert pos.trailing_active and pos.status == "OPEN"
    exec_peak = pos.high_water_price_usd
    assert exec_peak < entry * 1.12  # peak is what selling returns (impact + paper slippage + fees), not the mid price
    stop = pos.trailing_stop_price_usd
    assert stop == pytest.approx(exec_peak * 0.96, rel=1e-6)

    # "restart": a fresh supervisor reads the persisted peak / trailing stop from the database
    await supervisor.stop()
    sup2 = Supervisor(services)
    await sup2.start(run_loops=False)
    try:
        tok.price = entry * 1.08  # executable falls under the stored trail
        assert (await sup2.monitor_cycle())["exits"] == 1
        pos = (await _positions(db))[0]
        assert pos.exit_reason == "TRAILING_STOP" and pos.realized_pnl_usd > 0
    finally:
        await sup2.stop()


def test_trailing_widens_with_volatility_and_never_loosens():
    cfg = TradingConfig(strategy="SNIPE")
    base = dict(id=1, entry_price=1.0, high_water=1.2, stop_loss_price=0.9, take_profit_price=1.5, trailing_active=True,
                trailing_stop_price=None, opened_at=datetime.now(UTC), strategy="SNIPE", profile="PUMPSWAP_DEX")
    calm = RiskManager.evaluate_position(PositionView(**base), 1.19, cfg)
    wild = RiskManager.evaluate_position(PositionView(**base), 1.19, cfg, volatility_pct=3.0)  # 3%/check → 6% (capped at 2x 4% = 8%)
    assert calm.trailing_stop_price == pytest.approx(1.2 * 0.96)
    assert wild.trailing_stop_price == pytest.approx(1.2 * 0.94)
    ratchet = RiskManager.evaluate_position(PositionView(**{**base, "trailing_stop_price": 1.16}), 1.19, cfg, volatility_pct=3.0)
    assert ratchet.trailing_stop_price == pytest.approx(1.16)  # a wider distance never moves the stop down
    # execution buffer: 0.5% above the stop already exits (the sell lands a few seconds later)
    near = RiskManager.evaluate_position(PositionView(**{**base, "trailing_stop_price": 1.152}), 1.157, cfg)
    assert near.exit_reason == "TRAILING_STOP"


def test_snipe_exits_after_max_hold_and_standard_positions_keep_their_rules():
    cfg = TradingConfig(strategy="SNIPE")
    opened = datetime.now(UTC) - timedelta(minutes=21)
    base = dict(id=1, entry_price=1.0, high_water=1.0, stop_loss_price=0.9, take_profit_price=1.15,
                trailing_active=False, trailing_stop_price=None, opened_at=opened)
    assert RiskManager.evaluate_position(PositionView(**base, strategy="SNIPE", profile="PUMPSWAP_DEX"), 1.01, cfg).exit_reason == "MAX_HOLD"
    assert RiskManager.evaluate_position(PositionView(**base, strategy="SNIPE", profile="DEX_SCALPING"), 1.01, cfg).exit_reason is None  # 30 min
    assert RiskManager.evaluate_position(PositionView(**base, strategy="STANDARD"), 1.01, cfg).exit_reason is None


# ---------------------------------------------------------------- re-entry engine, end to end
@pytest.mark.asyncio
async def test_take_profit_then_reentry_only_after_pullback_and_bounce(supervisor, market, db):
    await _snipe(supervisor)
    tok = market.add(risky())
    await supervisor.scan_cycle()
    tok.price *= 1.2
    assert (await supervisor.monitor_cycle())["exits"] == 1
    assert (await _positions(db))[0].exit_reason == "TAKE_PROFIT"
    peak = tok.price

    await _age_last_close(db, 6)  # past the 5-min win cooldown
    tok.closes = uptrend_closes(tok.price * 1.02)
    tok.price *= 1.02  # still climbing: re-buying now would be chasing
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 0

    tok.price = peak * 0.92  # an 8% pullback from the exit area ...
    tok.closes = pullback_bounce_closes(tok.price)  # ... that is bouncing, with buyers
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 1
    assert len(await _positions(db)) == 2


@pytest.mark.asyncio
async def test_after_a_stop_loss_waits_longer(supervisor, market, db):
    await _snipe(supervisor)
    tok = market.add(risky())
    await supervisor.scan_cycle()
    tok.price *= 0.85
    assert (await supervisor.monitor_cycle())["exits"] == 1  # stop loss
    tok.closes = pullback_bounce_closes(tok.price)
    await _age_last_close(db, 10)
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 0  # loss cooldown is 30 min
    await _age_last_close(db, 31)
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 1  # setup score 75 ≥ 65 + 10 stricter after a stop-loss


@pytest.mark.asyncio
async def test_manual_exit_is_not_reentered_automatically(supervisor, market, db):
    await _snipe(supervisor)
    market.add(risky())
    await supervisor.scan_cycle()
    pos = (await _positions(db))[0]
    assert await supervisor.close_position(pos.id, "MANUAL")
    await _age_last_close(db, 120)
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 0


@pytest.mark.asyncio
async def test_duplicate_signals_open_one_position(supervisor, market, db):
    await _snipe(supervisor)
    market.add(risky())
    await supervisor.scan_cycle()
    await _allow_reprocess(db)
    await supervisor.scan_cycle()  # same token, same signal again while the position is open
    assert len(await _positions(db)) == 1


@pytest.mark.asyncio
async def test_dexscreener_outage_means_no_trades_and_no_crash(supervisor, market, db):
    await _snipe(supervisor)
    market.add(risky())
    market.fail.add("dex")
    await supervisor.scan_cycle()
    assert await _positions(db) == []


@pytest.mark.asyncio
async def test_jupiter_outage_falls_back_to_dex_price_for_stops(supervisor, market, db):
    await _snipe(supervisor)
    tok = market.add(risky())
    await supervisor.scan_cycle()
    market.fail.add("jupiter")  # no executable quote and no Jupiter price
    tok.price *= 0.7
    res = await supervisor.monitor_cycle()
    pos = (await _positions(db))[0]
    assert pos.last_price_usd == pytest.approx(tok.price)  # DexScreener mid price still drives the stop
    assert res["exits"] == 1 and pos.status == "OPEN"  # stop fired; the sell needs Jupiter, so it is retried (not faked)


# ---------------------------------------------------------------- coins you pick to scalp
@pytest.mark.asyncio
async def test_picked_coin_is_scalped_even_when_young(supervisor, market, db):
    await _snipe(supervisor)
    market.add(scalp_token(age_minutes=30))  # too young for automatic scalping (needs 60 min)
    assert (await supervisor.scan_cycle())["entries"] == 0
    await supervisor.pin_scalp(GOOD, 24, "SCALP")
    await _allow_reprocess(db)
    assert (await supervisor.scan_cycle())["entries"] == 1
    pos = (await _positions(db))[0]
    assert pos.profile == SnipeProfile.DEX_SCALPING.value
    assert supervisor.pinned_status()[0]["note"]["state"] == "bought"


@pytest.mark.asyncio
async def test_approving_a_young_picked_coin_passes_the_recheck(supervisor, market, db):
    from app.db.models import TradeProposal
    from app.schemas.config import TradingMode

    await _snipe(supervisor)
    await supervisor.set_mode(TradingMode.APPROVAL)
    market.add(scalp_token(age_minutes=30))  # too young for automatic scalping; waived because you picked it
    await supervisor.pin_scalp(GOOD, 24, "SCALP")
    await supervisor.scan_cycle()
    async with db.session() as ss:
        prop = (await ss.execute(select(TradeProposal).where(TradeProposal.status == "PENDING"))).scalars().one()
    res = await supervisor.decide_proposal(prop.id, approve=True)
    assert res["status"] == "EXECUTED", res  # the re-check waives the pair-age minimum too, as the scan did


@pytest.mark.asyncio
async def test_picked_coin_still_needs_its_checks(supervisor, market, db):
    await _snipe(supervisor)
    market.add(scalp_token(freeze_authority="Freeze111"))
    await supervisor.pin_scalp(GOOD, 24)
    assert (await supervisor.scan_cycle())["entries"] == 0
    note = supervisor.pinned_status()[0]["note"]
    assert note["state"] == "rejected" and "freeze" in note["text"].lower()
    await supervisor.unpin_scalp(GOOD)
    assert supervisor.pinned_status() == []
