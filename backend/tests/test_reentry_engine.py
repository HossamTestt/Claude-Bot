"""Re-entry engine: decisions depend on how the last trade ended."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.engine.reentry import ClosedTrade, ReentryStage, ReentryView, reentry_decision
from app.schemas.config import TradingConfig

CFG = TradingConfig()
NOW = datetime.now(UTC)
BOUNCE = {"signal": "BULLISH_BOUNCE", "bounce_score": 80}


def trade(reason: str = "TAKE_PROFIT", pnl: float = 1.5, mins_ago: float = 10, peak: float = 1.0, liq: float = 100_000,
          score: float | None = 70) -> ClosedTrade:
    return ClosedTrade(closed_at=NOW - timedelta(minutes=mins_ago), exit_reason=reason, pnl_usd=pnl, exit_price=peak * 0.99,
                       peak_price=peak, entry_liquidity_usd=liq, entry_score=score)


def view(price: float = 0.92, liq: float = 100_000, buys: int = 30, sells: int = 10, chg: float = 2.0, score: float = 70,
         ta: dict | None = BOUNCE) -> ReentryView:
    return ReentryView(price=price, liquidity_usd=liq, buys_m5=buys, sells_m5=sells, change_m5=chg, score=score, ta=ta)


def decide(hist, v=None):
    return reentry_decision(hist, v or view(), CFG, NOW)


def test_first_trade_is_ready():
    assert decide([])[0] == ReentryStage.READY
    assert decide([trade("DEMO_RESET")])[0] == ReentryStage.READY  # bookkeeping closes don't count


def test_win_needs_cooldown_then_pullback_then_bounce():
    assert decide([trade(mins_ago=2)])[0] == ReentryStage.COOLDOWN          # 5-min win cooldown
    assert decide([trade()], view(price=0.99))[0] == ReentryStage.WAIT_PULLBACK  # 1% under the peak: chasing
    assert decide([trade()], view(price=1.05))[0] == ReentryStage.WAIT_PULLBACK  # above the peak
    assert decide([trade()], view(ta={"signal": "NEUTRAL", "bounce_score": 80}))[0] == ReentryStage.WAIT_BOUNCE
    assert decide([trade()], view(chg=-1))[0] == ReentryStage.WAIT_BOUNCE    # still falling
    assert decide([trade()], view(chg=20))[0] == ReentryStage.WAIT_BOUNCE    # extended candle
    assert decide([trade()], view(buys=12, sells=11))[0] == ReentryStage.WAIT_BOUNCE  # no renewed buy pressure
    stage, msg = decide([trade()])
    assert stage == ReentryStage.READY and "pulled back 8.0%" in msg


def test_trailing_stop_win_behaves_like_take_profit():
    assert decide([trade("TRAILING_STOP")])[0] == ReentryStage.READY
    assert decide([trade("TRAILING_STOP", pnl=-0.2)])[0] == ReentryStage.COOLDOWN  # trailing exit at a loss = loss rules


def test_stop_loss_waits_longer_and_needs_a_better_chart():
    assert decide([trade("STOP_LOSS", pnl=-1, mins_ago=10)])[0] == ReentryStage.COOLDOWN  # 30-min loss cooldown
    ok = decide([trade("STOP_LOSS", pnl=-1, mins_ago=31)], view(ta={"signal": "BULLISH_BOUNCE", "bounce_score": 72}))
    assert ok[0] == ReentryStage.WAIT_BOUNCE  # 72 < 65 + 10
    assert decide([trade("STOP_LOSS", pnl=-1, mins_ago=31)])[0] == ReentryStage.READY  # 80 ≥ 75


def test_manual_emergency_and_liquidity_exits_block():
    for reason in ("MANUAL", "EMERGENCY", "LIQUIDITY_DROP"):
        assert decide([trade(reason, mins_ago=300)])[0] == ReentryStage.BLOCKED


def test_deterioration_rejects():
    assert decide([trade()], view(liq=50_000))[0] == ReentryStage.DETERIORATED     # liquidity < 70% of last entry
    assert decide([trade()], view(score=55))[0] == ReentryStage.DETERIORATED       # score fell > 10
    assert decide([trade()], view(price=0.6))[0] == ReentryStage.DETERIORATED      # 40% dump: breakdown


def test_max_reentries():
    two = [trade(mins_ago=10), trade(mins_ago=60)]
    assert decide(two)[0] == ReentryStage.READY      # 1 re-entry done, 2 allowed
    three = two + [trade(mins_ago=120)]
    assert decide(three)[0] == ReentryStage.BLOCKED  # 2 re-entries done


# ---------------------------------------------------------------- one-time paper preset
import pytest  # noqa: E402

from app.db.models import ConfigEntry  # noqa: E402
from app.engine.config_store import ConfigStore  # noqa: E402


@pytest.mark.asyncio
async def test_saved_settings_are_never_overwritten_by_a_preset(db):
    async with db.session() as s:  # an existing installation with its own saved values and no preset marker at all
        old = TradingConfig(max_position_usd=250, snipe_position_pct=5, snipe_max_open_positions=5, strategy="SNIPE",
                            snipe_profiles=["DEX_SCALPING"])
        s.add(ConfigEntry(key="trading", value=old.model_dump(mode="json"), updated_by="user"))
    store = ConfigStore(db)
    await store.load()
    t = store.trading
    assert (t.max_position_usd, t.snipe_position_pct, t.snipe_max_open_positions) == (250, 5, 5)
    assert [p.value for p in t.snipe_profiles] == ["DEX_SCALPING"]  # the user's choice, even a narrow one, is kept
    assert len(store.migration_log) == 1 and "scalp-v2" in store.migration_log[0]  # only adds the new PAPER rules
    assert store.runtime["preset_applied"].endswith(":retired")  # the old automatic presets can never fire again


@pytest.mark.asyncio
async def test_new_install_starts_from_the_reference_paper_settings_with_all_four_profiles(db):
    store = ConfigStore(db)
    await store.load()
    t = store.trading
    assert t.mode == "PAPER"
    assert (t.min_score, t.min_confidence, t.max_position_usd, t.snipe_max_position_usd, t.snipe_max_open_positions) == (80, 0.70, 10, 10, 2)
    assert (t.snipe_take_profit_pct, t.snipe_stop_loss_pct, t.snipe_max_hold_minutes, t.snipe_max_consecutive_losses) == (15, 10, 20, 3)
    assert {p.value for p in t.snipe_profiles} == {"PUMP_FUN_EARLY_LAUNCH", "PUMPSWAP_DEX", "NEW_POOL", "DEX_SCALPING"}


@pytest.mark.asyncio
async def test_migration_restores_profiles_only_when_a_preset_wrote_them_and_nobody_edited(db):
    narrowed = TradingConfig(strategy="SNIPE", snipe_profiles=["PUMP_FUN_EARLY_LAUNCH", "NEW_POOL"]).model_dump(mode="json")
    async with db.session() as s:
        s.add(ConfigEntry(key="trading", value=narrowed, updated_by="preset:paper-test-2026-12-18d"))
    store = ConfigStore(db)
    await store.load()
    assert {p.value for p in store.trading.snipe_profiles} == {"PUMP_FUN_EARLY_LAUNCH", "PUMPSWAP_DEX", "NEW_POOL", "DEX_SCALPING"}
    assert store.migration_log and "restore-snipe-profiles" in store.migration_log[0]
    # recorded once: a later user choice is kept on the next start
    await store.update_trading({"snipe_profiles": ["NEW_POOL"]}, "user")
    again = ConfigStore(db)
    await again.load()
    assert [p.value for p in again.trading.snipe_profiles] == ["NEW_POOL"] and again.migration_log == []


@pytest.mark.asyncio
async def test_migration_leaves_a_user_edited_profile_list_alone(db):
    narrowed = TradingConfig(snipe_profiles=["PUMP_FUN_EARLY_LAUNCH", "NEW_POOL"]).model_dump(mode="json")
    async with db.session() as s:
        s.add(ConfigEntry(key="trading", value=narrowed, updated_by="TELEGRAM"))
    store = ConfigStore(db)
    await store.load()
    assert [p.value for p in store.trading.snipe_profiles] == ["PUMP_FUN_EARLY_LAUNCH", "NEW_POOL"]


@pytest.mark.asyncio
async def test_presets_apply_only_on_request_and_always_in_paper(db):
    from app.schemas.config import PHASE2_REFERENCE_ID

    store = ConfigStore(db)
    await store.load()
    await store.update_trading({"max_position_usd": 99, "snipe_profiles": ["DEX_SCALPING"]}, "user")
    await store.apply_preset(PHASE2_REFERENCE_ID, "test")
    assert store.trading.max_position_usd == 10 and store.trading.mode == "PAPER"
    assert len(store.trading.snipe_profiles) == 4
    assert store.runtime["last_preset"]["id"] == PHASE2_REFERENCE_ID
    with pytest.raises(KeyError):
        await store.apply_preset("nope", "test")


@pytest.mark.asyncio
async def test_stale_saved_setting_does_not_reset_the_config(db):
    saved = TradingConfig(max_open_positions=7).model_dump(mode="json")
    saved["snipe_max_trades_per_token"] = 4  # removed in this version
    saved["filters"]["old_rule"] = True
    async with db.session() as s:
        s.add(ConfigEntry(key="trading", value=saved, updated_by="user"))
    store = ConfigStore(db)
    await store.load()
    assert store.trading.max_open_positions == 7




@pytest.mark.asyncio
async def test_switching_to_paper_by_any_path_revokes_live(db):
    from app.schemas.config import PHASE2_REFERENCE_ID

    store = ConfigStore(db)
    await store.load()
    await store.set_runtime(live_authorized=True)
    await store.apply_preset(PHASE2_REFERENCE_ID, "test")  # a later switch to APPROVAL must not route trades to the live broker
    assert store.trading.mode == "PAPER" and not store.runtime["live_authorized"]
    await store.update_trading({"mode": "APPROVAL"}, "test")
    await store.set_runtime(live_authorized=True)
    await store.update_trading({"max_position_usd": 12}, "test")  # a change that keeps APPROVAL leaves LIVE alone
    assert store.runtime["live_authorized"]
    await store.update_trading({"mode": "PAPER"}, "test")
    assert not store.runtime["live_authorized"]


@pytest.mark.asyncio
async def test_preset_marker_fits_the_column_and_is_not_read_as_an_automatic_preset(db):
    from app.db.models import ConfigEntry
    from app.engine.config_store import TRADING_KEY
    from app.schemas.config import PRESETS

    store = ConfigStore(db)
    await store.load()
    for pid in PRESETS:
        await store.apply_preset(pid, "TELEGRAM")
        async with db.session() as s:
            by = (await s.get(ConfigEntry, TRADING_KEY)).updated_by
        assert len(by) <= 32 and not by.startswith("preset:")  # Postgres String(32); "preset:" means an old automatic preset
    await store.update_trading({"max_position_usd": 11}, "x" * 50)
    async with db.session() as s:
        assert len((await s.get(ConfigEntry, TRADING_KEY)).updated_by) == 32


@pytest.mark.asyncio
async def test_migrations_stay_pending_while_saved_settings_are_invalid(db):
    from app.db.models import ConfigEntry
    from app.engine.config_store import RUNTIME_KEY, TRADING_KEY

    store = ConfigStore(db)
    await store.load()
    async with db.session() as s:
        row = await s.get(ConfigEntry, TRADING_KEY)
        row.value = {**row.value, "max_position_usd": -5}  # one value newer bounds reject
        rt = await s.get(ConfigEntry, RUNTIME_KEY)
        rt.value = {**rt.value, "config_version": 0, "config_migrations": []}
    store = ConfigStore(db)
    await store.load()
    assert any("invalid" in m for m in store.migration_log)
    assert store.runtime["config_version"] == 0 and store.runtime["config_migrations"] == []  # not recorded as done
    async with db.session() as s:
        row = await s.get(ConfigEntry, TRADING_KEY)
        row.value = {**row.value, "max_position_usd": 10}  # the user fixes the bad value
    store = ConfigStore(db)
    await store.load()
    assert store.runtime["config_version"] >= 2 and len(store.runtime["config_migrations"]) == 2  # now they run
