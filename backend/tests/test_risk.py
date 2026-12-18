from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.agents.analyst import analyse
from app.agents.risk import PortfolioState, PositionView, RiskManager
from app.schemas.agents import SecurityReport, Verdict
from app.schemas.config import TradingConfig
from tests.conftest import GOOD, make_candidate

# pinned (pre paper-preset defaults) so the sizing / exit arithmetic in these tests stays readable
CFG = TradingConfig(max_position_pct=2.0, max_position_usd=250, stop_loss_pct=6, take_profit_pct=25, trailing_activation_pct=12,
                    trailing_distance_pct=6, max_hold_minutes=240, min_confidence=0.6, watchlist_score=70)
SEC = SecurityReport(mint=GOOD, verdict=Verdict.PASS, top10_holder_pct=15, holder_count=3000)


def pf(**kw):
    base = dict(equity_usd=10_000, cash_usd=10_000, exposure_usd=0, open_positions=0, day_start_equity_usd=10_000,
                trades_today=0, consecutive_losses=0)
    base.update(kw)
    return PortfolioState(**base)


def decide(rm=None, cand=None, sec=SEC, p=None, cfg=CFG, **kw):
    rm = rm or RiskManager()
    c = cand or make_candidate()
    return rm.approve_entry(c, sec, analyse(c, sec, cfg), p or pf(), cfg, **kw)


def test_approves_and_sizes_at_2pct_of_equity():
    d = decide()
    assert d.status.value == "APPROVED", d.reasons
    assert d.size_usd == 200.0  # 2% of 10k
    assert d.stop_loss_price == 0.001 * 0.94


def test_size_capped_by_pool_share_and_cash():
    # thin pool also lowers the score, so relax score thresholds to isolate the sizing rule
    lax = CFG.model_copy(update={"min_score": 50, "watchlist_score": 40})
    d = decide(cand=make_candidate(market={"liquidity_usd": 16_000}), cfg=lax)
    assert d.status.value == "APPROVED", d.reasons
    assert d.size_usd == 160.0  # 1% of pool
    d2 = decide(p=pf(cash_usd=50))
    assert d2.size_usd == 50.0


def test_review_or_reject_verdict_blocks():
    for v in (Verdict.REVIEW, Verdict.REJECT):
        d = decide(sec=SecurityReport(mint=GOOD, verdict=v, top10_holder_pct=15, holder_count=3000))
        assert d.status.value == "REJECTED" and any("Security verdict" in r for r in d.reasons)


def test_kill_switch_blocks_everything():
    rm = RiskManager()
    rm.halt("manual")
    d = decide(rm=rm)
    assert d.status.value == "REJECTED" and any("halted" in r for r in d.reasons)
    rm.resume()
    assert decide(rm=rm).status.value == "APPROVED"


def test_max_open_positions_and_exposure():
    assert decide(p=pf(open_positions=3)).status.value == "REJECTED"
    d = decide(p=pf(exposure_usd=1_000, equity_usd=10_000))  # 10% exposure cap reached
    assert d.status.value == "REJECTED" and any("exposure" in r.lower() for r in d.reasons)
    d2 = decide(p=pf(exposure_usd=900))
    assert d2.status.value == "APPROVED" and d2.size_usd == 100.0  # limited by remaining exposure room


def test_daily_loss_limit_and_consecutive_losses():
    d = decide(p=pf(equity_usd=9_400, cash_usd=9_400, day_start_equity_usd=10_000))  # -6% > 5%
    assert d.status.value == "REJECTED" and any("Daily drawdown" in r for r in d.reasons)
    d2 = decide(p=pf(consecutive_losses=4))
    assert d2.status.value == "REJECTED" and any("consecutive" in r for r in d2.reasons)


def test_daily_trade_limit_duplicate_holding_and_cooldown():
    assert decide(p=pf(trades_today=20)).status.value == "REJECTED"
    assert decide(p=pf(held_mints={GOOD})).status.value == "REJECTED"
    assert decide(p=pf(cooldown_mints={GOOD})).status.value == "REJECTED"


def test_stale_data_low_liquidity_and_price_impact():
    c = make_candidate()
    c.market.fetched_at = datetime.now(UTC) - timedelta(minutes=10)
    assert any("stale" in r for r in decide(cand=c).reasons)
    assert decide(cand=make_candidate(market={"liquidity_usd": 5_000})).status.value == "REJECTED"
    d = decide(price_impact_pct=7.0)
    assert d.status.value == "REJECTED" and any("impact" in r for r in d.reasons)


def test_insufficient_balance_rejected():
    d = decide(p=pf(cash_usd=0.5))
    assert d.status.value == "REJECTED" and any("too small" in r for r in d.reasons)


def _pos(entry=1.0, hw=1.0, opened=None, **kw):
    return PositionView(id=1, entry_price=entry, high_water=hw, stop_loss_price=entry * 0.94, take_profit_price=entry * 1.25,
                        trailing_active=kw.get("trailing_active", False), trailing_stop_price=kw.get("trailing_stop_price"),
                        opened_at=opened or datetime.now(UTC))


def test_stop_loss_on_sudden_decline():
    assert RiskManager.evaluate_position(_pos(), 0.80, CFG).exit_reason == "STOP_LOSS"
    assert RiskManager.evaluate_position(_pos(), 0.97, CFG).exit_reason is None


def test_trailing_stop_activation_and_trigger():
    u = RiskManager.evaluate_position(_pos(), 1.15, CFG)  # +15% ≥ 12% activation
    assert u.trailing_active and u.exit_reason is None
    assert abs(u.trailing_stop_price - 1.15 * 0.94) < 1e-9
    p2 = _pos(hw=1.20, trailing_active=True, trailing_stop_price=1.20 * 0.94)
    assert RiskManager.evaluate_position(p2, 1.12, CFG).exit_reason == "TRAILING_STOP"
    # trailing stop never moves down
    u3 = RiskManager.evaluate_position(_pos(hw=1.20, trailing_active=True, trailing_stop_price=1.128), 1.14, CFG)
    assert u3.trailing_stop_price == 1.128


def test_take_profit_and_max_hold():
    assert RiskManager.evaluate_position(_pos(), 1.30, CFG).exit_reason == "TAKE_PROFIT"
    old = _pos(opened=datetime.now(UTC) - timedelta(minutes=CFG.max_hold_minutes + 1))
    assert RiskManager.evaluate_position(old, 1.01, CFG).exit_reason == "MAX_HOLD"


def test_circuit_breaker_detection():
    rm = RiskManager()
    assert rm.check_circuit_breakers(pf(equity_usd=9_000, day_start_equity_usd=10_000), CFG)
    assert rm.check_circuit_breakers(pf(), CFG) is None


def test_each_profile_has_its_own_budget_inside_the_global_snipe_limit():
    from app.schemas.agents import AnalysisReport

    cfg = TradingConfig(strategy="SNIPE", snipe_max_open_positions=3, snipe_max_exposure_pct=10, snipe_position_pct=2,
                        snipe_max_position_usd=50, snipe_profile_max_open={"DEX_SCALPING": 1},
                        snipe_profile_max_exposure_pct={"NEW_POOL": 1.0})
    risk = RiskManager()
    cand = make_candidate()
    sec = SEC
    ana = AnalysisReport.model_construct(score=90, tier="OPPORTUNITY", confidence=0.9)

    def pf(**kw):
        return PortfolioState(equity_usd=1000, cash_usd=900, exposure_usd=20, open_positions=1, day_start_equity_usd=1000,
                              trades_today=0, consecutive_losses=0, **kw)

    full = risk.approve_entry(cand, sec, ana, pf(profile_open={"DEX_SCALPING": 1}), cfg, profile="DEX_SCALPING", entry_issues=[])
    assert full.status == "REJECTED" and any("DEX_SCALPING" in r for r in full.reasons)
    other = risk.approve_entry(cand, sec, ana, pf(profile_open={"DEX_SCALPING": 1}), cfg, profile="PUMPSWAP_DEX", entry_issues=[])
    assert other.status == "APPROVED", other.reasons  # another profile still has its own slot
    small = risk.approve_entry(cand, sec, ana, pf(profile_exposure_usd={"NEW_POOL": 4.0}), cfg, profile="NEW_POOL", entry_issues=[])
    assert small.status == "APPROVED" and small.size_usd <= 6.0  # 1% of $1000 minus the $4 already in NEW_POOL
    import pytest
    with pytest.raises(ValueError):
        TradingConfig(snipe_profile_max_open={"BOGUS": 1})
