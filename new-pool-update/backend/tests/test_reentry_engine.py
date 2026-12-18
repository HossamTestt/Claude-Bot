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
async def test_paper_preset_applies_once_and_keeps_later_edits(db):
    async with db.session() as s:  # an older installation with its own saved values
        old = TradingConfig(max_position_usd=250, snipe_position_pct=5, snipe_max_open_positions=5, strategy="SNIPE")
        s.add(ConfigEntry(key="trading", value=old.model_dump(mode="json"), updated_by="user"))
        s.add(ConfigEntry(key="runtime", value={"halted": False, "live_authorized": False, "preset3_applied": "paper-test-2026-12-18c",
                                       "preset4_applied": "paper-test-2026-12-18d"}, updated_by="system"))
    store = ConfigStore(db)
    await store.load()
    t = store.trading
    assert (t.max_position_usd, t.snipe_position_pct, t.snipe_max_open_positions, t.min_confidence) == (10, 1.0, 2, 0.70)
    assert t.strategy == "SNIPE" and t.mode == "PAPER"  # unrelated choices kept, never LIVE
    await store.update_trading({"snipe_max_open_positions": 3}, "user")
    again = ConfigStore(db)
    await again.load()
    assert again.trading.snipe_max_open_positions == 3  # the preset does not overwrite later edits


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
async def test_second_preset_loosens_entry_filters_but_never_touches_risk_limits(db):
    from app.schemas.config import PAPER_TEST_PRESET_ID

    risk = {"snipe_stop_loss_pct": 10.0, "snipe_position_pct": 1.0, "snipe_max_exposure_pct": 5.0, "snipe_max_daily_drawdown_pct": 5.0,
            "snipe_max_consecutive_losses": 3, "snipe_max_open_positions": 2, "max_daily_drawdown_pct": 5.0}
    async with db.session() as s:  # his installation: step 1 already applied, mode left on APPROVAL
        saved = TradingConfig(strategy="SNIPE", mode="APPROVAL", **risk)
        s.add(ConfigEntry(key="trading", value=saved.model_dump(mode="json"), updated_by="user"))
        s.add(ConfigEntry(key="runtime", value={"halted": False, "live_authorized": False, "preset_applied": PAPER_TEST_PRESET_ID,
                                       "preset3_applied": "paper-test-2026-12-18c",
                                       "preset4_applied": "paper-test-2026-12-18d"},
                          updated_by="system"))
    store = ConfigStore(db)
    await store.load()
    t = store.trading
    assert (t.snipe_min_holders, t.early_min_market_cap_usd, t.early_min_age_minutes, t.early_max_progress_pct) == (100, 15_000, 5.0, 85.0)
    assert t.mode == "PAPER" and t.strategy == "SNIPE"
    for k, v in risk.items():
        assert getattr(t, k) == v, k  # risk limits are exactly what they were
    await store.update_trading({"early_min_market_cap_usd": 20_000}, "user")
    again = ConfigStore(db)
    await again.load()
    assert again.trading.early_min_market_cap_usd == 20_000  # applied once; later edits stay


@pytest.mark.asyncio
async def test_third_preset_switches_a_standard_install_to_the_pump_fun_launch_profile(db):
    from app.schemas.config import PAPER_TEST_PRESET_2_ID, PAPER_TEST_PRESET_ID

    async with db.session() as s:  # saved strategy STANDARD: the launch pipeline never ran
        s.add(ConfigEntry(key="trading", value=TradingConfig().model_dump(mode="json"), updated_by="user"))
        s.add(ConfigEntry(key="runtime", value={"halted": False, "live_authorized": False, "preset_applied": PAPER_TEST_PRESET_ID,
                                                "preset2_applied": PAPER_TEST_PRESET_2_ID, "preset4_applied": "paper-test-2026-12-18d"},
                                  updated_by="system"))
    store = ConfigStore(db)
    await store.load()
    t = store.trading
    assert t.strategy == "SNIPE" and t.mode == "PAPER" and [p.value for p in t.snipe_profiles] == ["PUMP_FUN_EARLY_LAUNCH"]
    assert (t.early_min_market_cap_usd, t.early_min_age_minutes, t.snipe_position_pct) == (6_000, 2.0, 5.0)
    assert t.snipe_stop_loss_pct == 12.0 and t.snipe_take_profit_pct == 20.0
    await store.update_trading({"strategy": "STANDARD"}, "user")
    again = ConfigStore(db)
    await again.load()
    assert again.trading.strategy == "STANDARD"  # applied once; later edits stay
