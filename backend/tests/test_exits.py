"""Take-profit / stop-loss logic, take-profit levels, exits fixed at entry, Basic mode and the limits written in SOL."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.agents.risk import PositionView, RiskManager
from app.db.models import Order, Position
from app.engine.brokers import Fill
from app.engine.manual import analyze_mint, manual_buy
from app.engine.portfolio import open_pnl
from app.schemas.config import SnipeProfile, Strategy, TradingConfig, effective_config, exit_rules, parse_tp_levels, strategy_params
from tests.conftest import GOOD, FakeToken

NOW = datetime(2026, 12, 22, tzinfo=UTC)


def cfg(**kw) -> TradingConfig:
    return TradingConfig(**{"stop_loss_pct": 10, "take_profit_pct": 50, "trailing_activation_pct": 500, "max_hold_minutes": 60, **kw})


def step(c: TradingConfig, price: float, *, minutes: float = 1, **view):
    rules = exit_rules(c)
    v = PositionView(**{"id": 1, "entry_price": 100, "high_water": 100, "stop_loss_price": 90, "trailing_active": False, "trailing_stop_price": None,
                        "take_profit_price": 100 * (1 + rules["target"] / 100) if rules["target"] else None, "opened_at": NOW, "exits": rules, **view})
    return RiskManager.evaluate_position(v, price, c, NOW + timedelta(minutes=minutes))


# ---------------------------------------------------------------- the decision
@pytest.mark.parametrize(("price", "minutes", "reason"), [
    (90.01, 1, None), (90, 1, "STOP_LOSS"), (20, 1, "STOP_LOSS"),
    (149.99, 1, None), (150, 1, "TAKE_PROFIT"), (400, 1, "TAKE_PROFIT"),
    (100, 59.9, None), (100, 60, "MAX_HOLD"), (89, 60, "STOP_LOSS"), (150, 60, "TAKE_PROFIT"),
])
def test_single_target_and_stop(price, minutes, reason):
    assert step(cfg(), price, minutes=minutes).exit_reason == reason


def test_trailing_stop_only_moves_up():
    c = cfg(trailing_activation_pct=10, trailing_distance_pct=5)
    assert not step(c, 109).trailing_active
    u = step(c, 120)
    assert u.trailing_active and u.trailing_stop_price == pytest.approx(114)
    u = step(c, 115, high_water=120, trailing_active=True, trailing_stop_price=114)
    assert u.exit_reason is None and u.trailing_stop_price == pytest.approx(114)
    assert step(c, 114, high_water=120, trailing_active=True, trailing_stop_price=114).exit_reason == "TRAILING_STOP"


def test_levels_sell_shares_of_the_original_position():
    c = cfg(tp_levels="50:25, 100:50, 200:25")
    assert step(c, 149).sell_share == 0
    u = step(c, 150)
    assert (u.tp_done, u.sell_share, u.exit_reason) == (1, 0.25, None)
    u = step(c, 200, tp_done=1)
    assert u.tp_done == 2 and u.sell_share == pytest.approx(50 / 75)  # 50% of the original = two thirds of what is left
    assert step(c, 199, tp_done=1).sell_share == 0  # the first level is not sold twice
    assert step(c, 300, tp_done=2).exit_reason == "TAKE_PROFIT"  # completes 100%


def test_a_jump_over_several_levels_sells_them_together():
    c = cfg(tp_levels="50:25, 100:50, 200:25")
    u = step(c, 210)
    assert u.tp_done == 2 and u.sell_share == pytest.approx(0.75)
    assert step(c, 1000).exit_reason == "TAKE_PROFIT"


def test_levels_under_100_percent_leave_the_rest_to_the_other_exits():
    c = cfg(tp_levels="50:40")
    assert exit_rules(c)["target"] is None
    assert step(c, 500, tp_done=1).exit_reason is None  # no fixed target any more
    assert step(c, 100, tp_done=1, stop_loss_price=100).exit_reason == "BREAKEVEN_STOP"
    assert step(c, 80).exit_reason == "STOP_LOSS"  # a stop always comes before the levels


@pytest.mark.parametrize("bad", ["50", "50:0", "50:101", "0:10", "100:10, 50:10", "50:60, 100:60", "a:b", "nan:10", "1:1,2:1,3:1,4:1,5:1,6:1,7:1"])
def test_bad_levels_are_refused(bad):
    with pytest.raises(ValidationError):
        TradingConfig(tp_levels=bad)


def test_levels_are_normalised():
    assert TradingConfig(tp_levels=" 50% : 25% ,100:50 ").tp_levels == "50:25, 100:50"
    assert parse_tp_levels("") == []


# ---------------------------------------------------------------- the whole trade
async def only(db) -> Position:
    async with db.session() as s:
        return (await s.execute(select(Position))).scalars().one()


async def sells(db) -> list[Order]:
    async with db.session() as s:
        return list((await s.execute(select(Order).where(Order.side == "SELL", Order.status == "FILLED"))).scalars())


@pytest.mark.asyncio
async def test_levels_from_buy_to_close_add_up(supervisor, market, db):
    await supervisor.svc.config.update_trading({"tp_levels": "50:25, 100:50, 200:25", "max_position_usd": 50, "trailing_activation_pct": 500}, "test")
    t = market.add(FakeToken(GOOD, "GOOD"))
    assert (await supervisor.scan_cycle())["entries"] == 1
    p = await only(db)
    qty, entry = int(p.qty_raw), t.price
    assert p.take_profit_price_usd is None and p.exit_params["tp_levels"] == [[50, 25], [100, 50], [200, 25]]
    for mult, left, done in ((1.6, 0.75, 1), (1.6, 0.75, 1), (2.1, 0.25, 2)):
        t.price = entry * mult
        assert (await supervisor.monitor_cycle())["exits"] == 0
        p = await only(db)
        assert p.tp_done == done and int(p.qty_raw) / qty == pytest.approx(left, abs=1e-6)
    assert p.stop_loss_price_usd >= p.entry_price_usd and open_pnl(p) > 0
    t.price = entry * 3.2
    assert (await supervisor.monitor_cycle())["exits"] == 1
    p, orders = await only(db), await sells(db)
    assert p.status == "CLOSED" and p.exit_reason == "TAKE_PROFIT" and len(orders) == 3
    assert p.proceeds_usd == pytest.approx(sum(o.notional_usd for o in orders))
    assert p.realized_pnl_usd == pytest.approx(p.proceeds_usd - p.exit_fees_usd - p.cost_usd - p.entry_fees_usd)


@pytest.mark.asyncio
async def test_changing_settings_never_moves_the_exits_of_an_open_trade(supervisor, market, db):
    t = market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()
    before = await only(db)
    await supervisor.svc.config.update_trading({"tp_levels": "1:100", "trailing_activation_pct": 1, "trailing_distance_pct": 0.1, "max_hold_minutes": 0.001}, "test")
    t.price *= 1.05
    assert (await supervisor.monitor_cycle())["exits"] == 0
    p = await only(db)
    assert p.status == "OPEN" and p.exit_params == before.exit_params and p.stop_loss_price_usd == before.stop_loss_price_usd


@pytest.mark.asyncio
async def test_a_trade_opened_before_the_upgrade_is_fixed_from_the_first_check(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()
    async with db.session() as s:
        (await s.execute(select(Position))).scalars().one().exit_params = None
    await supervisor.monitor_cycle()
    assert (await only(db)).exit_params == exit_rules(supervisor.cfg, Strategy.STANDARD)


@pytest.mark.asyncio
async def test_a_level_too_small_to_split_is_taken_whole_at_the_last_level(supervisor, market, db):
    await supervisor.svc.config.update_trading({"tp_levels": "20:10, 40:10", "max_position_usd": 5, "trailing_activation_pct": 500}, "test")
    t = market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()
    entry = t.price
    t.price = entry * 1.3
    await supervisor.monitor_cycle()
    assert (await only(db)).status == "OPEN"
    t.price = entry * 1.5
    await supervisor.monitor_cycle()
    p = await only(db)
    assert p.status == "CLOSED" and p.exit_reason == "TAKE_PROFIT"


@pytest.mark.asyncio
async def test_buy_retries_setting(supervisor, market, db, monkeypatch):
    attempts = []

    async def busy(*_a, **_k):
        attempts.append(1)
        return Fill(ok=False, side="BUY", error="busy", retryable=True)

    monkeypatch.setattr(supervisor.svc.paper_broker, "buy", busy)
    await supervisor.svc.config.update_trading({"buy_retries": 3}, "test")
    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()
    assert len(attempts) == 4


# ---------------------------------------------------------------- Basic mode
def basic(**kw) -> TradingConfig:
    return effective_config(TradingConfig(settings_mode="BASIC", **kw))


def test_basic_mode_uses_only_its_own_fields_and_the_default_safety_checks():
    e = basic(basic_mode="SNIPE", basic_take_profit_pct=40, basic_stop_loss_pct=9, basic_max_open_positions=3, basic_buy_sol=0.2,
              safety_max_top10_pct=70, snipe_take_profit_pct=999, max_slippage_bps=4000, tp_levels="5:100", scan_interval_seconds=33)
    assert e.strategy == Strategy.SNIPE and set(e.snipe_profiles) == {SnipeProfile.PUMP_FUN_EARLY_LAUNCH, SnipeProfile.NEW_POOL}
    for profile in SnipeProfile:
        sp = strategy_params(e, Strategy.SNIPE, profile)
        assert (sp["take_profit_pct"], sp["stop_loss_pct"], sp["max_open_positions"]) == (40, 9, 3)
        assert sp["trailing_activation_pct"] == 32
    d = TradingConfig()
    assert e.safety_max_top10_pct == d.safety_max_top10_pct and e.max_slippage_bps == d.max_slippage_bps and e.tp_levels == ""
    assert e.scan_interval_seconds == 33 and e.buy_amount_sol == 0.2


def test_basic_modes_pick_what_is_traded():
    assert set(basic(basic_mode="SCALP").snipe_profiles) == {SnipeProfile.DEX_SCALPING, SnipeProfile.PUMPSWAP_DEX}
    e = basic(basic_mode="TRADE", basic_take_profit_pct=30)
    assert e.strategy == Strategy.STANDARD and strategy_params(e)["take_profit_pct"] == 30


@pytest.mark.parametrize("mode", ["SNIPE", "TRADE", "SCALP"])
@pytest.mark.parametrize("tp", [1, 500])
@pytest.mark.parametrize("sl", [1, 50])
def test_every_allowed_basic_value_gives_valid_settings(mode, tp, sl):
    e = basic(basic_mode=mode, basic_take_profit_pct=tp, basic_stop_loss_pct=sl, basic_buy_sol=10, basic_max_open_positions=20)
    assert e.scalp_dex_min_reward_risk <= tp / sl


def test_advanced_is_untouched():
    c = TradingConfig(basic_take_profit_pct=99)
    assert effective_config(c) is c


@pytest.mark.asyncio
async def test_basic_trade_buys_the_set_amount_and_advanced_values_come_back(supervisor, market, db):
    store = supervisor.svc.config
    await store.update_trading({"take_profit_pct": 77, "settings_mode": "BASIC", "basic_mode": "TRADE", "basic_buy_sol": 0.1, "basic_take_profit_pct": 30,
                                "basic_stop_loss_pct": 8}, "test")
    market.add(FakeToken(GOOD, "GOOD"))
    assert (await supervisor.scan_cycle())["entries"] == 1
    p = await only(db)
    assert p.cost_usd == pytest.approx(0.1 * market.sol_price, rel=0.02)
    assert p.take_profit_price_usd / p.entry_price_usd == pytest.approx(1.3) and p.stop_loss_price_usd / p.entry_price_usd == pytest.approx(0.92)
    await store.update_trading({"settings_mode": "ADVANCED"}, "test")
    assert supervisor.cfg.take_profit_pct == 77


# ---------------------------------------------------------------- limits in SOL
@pytest.mark.asyncio
async def test_total_exposure_limit_in_sol(supervisor, market, db):
    await supervisor.svc.config.update_trading({"buy_amount_sol": 0.1, "max_total_exposure_sol": 0.05, "max_portfolio_exposure_pct": 100}, "test")
    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()
    assert (await only(db)).cost_usd == pytest.approx(0.05 * market.sol_price, rel=0.02)  # cut down to the room left


@pytest.mark.asyncio
async def test_daily_loss_limit_in_sol_stops_all_buying(supervisor, market, db):
    await supervisor.svc.config.update_trading({"buy_amount_sol": 1, "daily_loss_limit_sol": 0.3, "max_portfolio_exposure_pct": 100,
                                                "max_daily_drawdown_pct": 100, "stop_loss_pct": 40}, "test")
    t = market.add(FakeToken(GOOD, "GOOD"))
    assert (await supervisor.scan_cycle())["entries"] == 1
    t.price *= 0.5  # half a SOL lost
    await supervisor.monitor_cycle()
    await supervisor.monitor_cycle()
    assert supervisor.svc.risk.halted and "SOL" in supervisor.svc.risk.halt_reason
    other = "Dx7bVZ1Yq6Pqk3cGJ5QnVhJ2m4sFz8Wc9TtRrEeNnBbA"
    market.add(FakeToken(other, "OTHER"))
    with pytest.raises(ValueError):
        await manual_buy(supervisor, await analyze_mint(supervisor, other), 5)


@pytest.mark.asyncio
async def test_sol_limits_without_a_sol_price_refuse_the_entry(supervisor):
    from app.agents.risk import PortfolioState, position_cap_usd, sol_exposure_room_usd
    pf = PortfolioState(1000, 1000, 0, 0, 1000, 0, 0)
    c = TradingConfig(buy_amount_sol=1, max_total_exposure_sol=5)
    assert position_cap_usd(pf, strategy_params(c), c) is None and sol_exposure_room_usd(pf, c) == 0


# ---------------------------------------------------------------- stop-loss switch
def test_stop_loss_disabled_never_triggers_stop_loss():
    c = cfg(strategy="SNIPE", stop_loss_enabled=False, breakeven_trigger_pct=10)
    assert step(c, 20, stop_loss_price=0.0).exit_reason is None
    assert step(c, 100, high_water=111, stop_loss_price=0.0).stop_loss_price == pytest.approx(100.5)
    assert step(c, 100, high_water=111, stop_loss_price=100.5).exit_reason == "BREAKEVEN_STOP"


@pytest.mark.asyncio
async def test_stop_loss_disabled_opens_with_zero_stop_and_holds_on_drop(supervisor, market, db):
    await supervisor.svc.config.update_trading({"stop_loss_enabled": False}, "test")
    t = market.add(FakeToken(GOOD, "GOOD"))
    assert (await supervisor.scan_cycle())["entries"] == 1
    p = await only(db)
    assert p.stop_loss_price_usd == 0.0
    assert p.exit_params["stop_loss_enabled"] is False
    t.price *= 0.5
    await supervisor.monitor_cycle()
    p = await only(db)
    assert p.status == "OPEN"
    await supervisor.svc.config.update_trading({"stop_loss_enabled": True}, "test")
    await supervisor.monitor_cycle()
    assert (await only(db)).status == "OPEN"  # open position keeps the rules it opened with
