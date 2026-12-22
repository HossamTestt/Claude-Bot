"""End-to-end lifecycle tests against the in-process fake market (paper mode)."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.db.models import LifecycleEvent, Opportunity, Order, PaperAccount, Position, RiskEvent, SystemLog, Token, TradeProposal, Transaction
from tests.conftest import BAD, GOOD, FakeToken


async def count(db, model, *where):
    async with db.session() as s:
        return (await s.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


@pytest.mark.asyncio
async def test_full_paper_lifecycle_entry_stop_loss_exit(supervisor, market, db):
    good = market.add(FakeToken(GOOD, "GOOD"))
    market.add(FakeToken(BAD, "BAD", mint_authority="Auth1111"))
    summary = await supervisor.scan_cycle()
    assert summary["candidates"] == 2 and summary["rejected"] == 1 and summary["passed"] == 1
    assert summary["opportunities"] == 1 and summary["entries"] == 1

    async with db.session() as s:
        pos = (await s.execute(select(Position))).scalars().one()
        assert pos.status == "OPEN" and pos.mode == "PAPER"
        assert pos.cost_usd == pytest.approx(10.0)  # 1% of 10k = $100, capped at max_position_usd $10
        acc = (await s.execute(select(PaperAccount))).scalars().one()
        assert acc.cash_usd == pytest.approx(10_000 - 10 - pos.entry_fees_usd)
        tx = (await s.execute(select(Transaction))).scalars().one()
        assert tx.status == "SIMULATED" and tx.signature.startswith("paper-")  # never broadcast
        bad_opp = (await s.execute(select(Opportunity).join(Token).where(Token.mint == BAD))).scalars().one()
        assert bad_opp.state == "FILTER_REJECTED"

    # sudden price decline → stop loss
    good.price = 0.00085  # -15% < 10% stop
    res = await supervisor.monitor_cycle()
    assert res["exits"] == 1
    async with db.session() as s:
        pos = (await s.execute(select(Position))).scalars().one()
        assert pos.status == "CLOSED" and pos.exit_reason == "STOP_LOSS" and pos.realized_pnl_usd < 0
        opp = await s.get(Opportunity, pos.opportunity_id)
        assert opp.state == "POSITION_CLOSED"
        states = [e.to_state for e in (await s.execute(select(LifecycleEvent).where(LifecycleEvent.opportunity_id == opp.id).order_by(LifecycleEvent.id))).scalars()]
        assert states == ["DISCOVERED", "FILTER_PASSED", "ANALYZED", "OPPORTUNITY", "RISK_APPROVED", "EXECUTING", "POSITION_OPEN", "POSITION_CLOSED"]
        acc = (await s.execute(select(PaperAccount))).scalars().one()
        assert acc.cash_usd == pytest.approx(10_000 + pos.realized_pnl_usd)
    assert await count(db, RiskEvent, RiskEvent.kind == "STOP_LOSS_HIT") == 1

    # dedup: token is not re-processed immediately, and is in cooldown
    s2 = await supervisor.scan_cycle()
    assert s2["candidates"] == 0
    # persistence: performance metrics computed from records
    await supervisor.housekeeping()
    snap = await supervisor.snapshot_portfolio("PAPER")
    assert snap["equity"] == pytest.approx(10_000 + pos.realized_pnl_usd)


@pytest.mark.asyncio
async def test_take_profit_exit(supervisor, market, db):
    t = market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()
    t.price = 0.0013
    await supervisor.monitor_cycle()
    async with db.session() as s:
        pos = (await s.execute(select(Position))).scalars().one()
        assert pos.exit_reason in ("TAKE_PROFIT",) and pos.realized_pnl_usd > 0


@pytest.mark.asyncio
async def test_low_liquidity_and_missing_data_never_trade(supervisor, market, db):
    market.add(FakeToken(GOOD, "THIN", liquidity=4_000))
    market.add(FakeToken(BAD, "NOLIQ", liquidity=None))
    s = await supervisor.scan_cycle()
    assert s["entries"] == 0 and s["rejected"] == 1 and s["review"] == 1
    assert await count(db, Order) == 0


@pytest.mark.asyncio
async def test_rugcheck_outage_results_in_review_not_trade(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    market.fail.add("rugcheck")
    s = await supervisor.scan_cycle()
    assert s["review"] == 1 and s["entries"] == 0
    assert await count(db, Order) == 0


@pytest.mark.asyncio
async def test_rpc_outage_falls_back_without_crashing(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    market.fail.add("rpc")
    s = await supervisor.scan_cycle()
    # authorities still verified via RugCheck; outage is recorded as unavailable data
    assert s["passed"] == 1
    from app.db.models import SecurityCheck

    async with db.session() as ss:
        chk = (await ss.execute(select(SecurityCheck))).scalars().one()
        assert any("solana_rpc" in u for u in chk.unavailable)


@pytest.mark.asyncio
async def test_failed_swap_marks_execution_failed_and_no_position(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.svc.config.update_trading({"max_price_impact_pct": 1}, "test")
    market.quote_impact = 0.04  # passes the safety gate (8% round trip), but over the broker's own impact limit
    s = await supervisor.scan_cycle()
    assert s["entries"] == 0
    assert await count(db, Position) == 0
    async with db.session() as ss:
        o = (await ss.execute(select(Order))).scalars().one()
        assert o.status == "FAILED" and "price impact" in o.error
        assert (await ss.execute(select(Opportunity).where(Opportunity.state == "EXECUTION_FAILED"))).scalars().first() is not None


@pytest.mark.asyncio
async def test_approval_mode_requires_user_and_rechecks_risk(supervisor, market, db):
    from app.schemas.config import TradingMode

    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.set_mode(TradingMode.APPROVAL)
    s = await supervisor.scan_cycle()
    assert s["entries"] == 0 and await count(db, Order) == 0
    async with db.session() as ss:
        prop = (await ss.execute(select(TradeProposal).where(TradeProposal.status == "PENDING"))).scalars().one()
    res = await supervisor.decide_proposal(prop.id, approve=True)
    assert res["status"] == "EXECUTED"
    assert await count(db, Position, Position.status == "OPEN") == 1
    with pytest.raises(ValueError):  # cannot approve twice
        await supervisor.decide_proposal(prop.id, approve=True)


@pytest.mark.asyncio
async def test_approval_reject_and_kill_switch_blocks_approval(supervisor, market, db):
    from app.schemas.config import TradingMode

    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.set_mode(TradingMode.APPROVAL)
    await supervisor.scan_cycle()
    async with db.session() as ss:
        prop = (await ss.execute(select(TradeProposal).where(TradeProposal.status == "PENDING"))).scalars().one()
    await supervisor.kill_switch("test")
    res = await supervisor.decide_proposal(prop.id, approve=True)
    assert res["status"] == "RISK_REJECTED"
    assert await count(db, Order) == 0


@pytest.mark.asyncio
async def test_kill_switch_closes_all_and_blocks_new_entries(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()
    assert await count(db, Position, Position.status == "OPEN") == 1
    r = await supervisor.kill_switch("panic")
    assert r["closed_positions"] == 1
    async with db.session() as s:
        assert (await s.execute(select(Position))).scalars().one().exit_reason == "EMERGENCY"
    market.add(FakeToken(BAD, "NEW"))
    s = await supervisor.scan_cycle()
    assert s["entries"] == 0
    assert supervisor.svc.config.runtime["halted"] is True  # persisted


@pytest.mark.asyncio
async def test_daily_loss_limit_halts_trading(supervisor, market, db):
    t = market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.svc.config.update_trading({"max_daily_drawdown_pct": 0.5, "stop_loss_pct": 50, "max_position_pct": 2,
                                                "max_position_usd": 250}, "test")
    await supervisor.scan_cycle()
    t.price = 0.0006  # -40% on a 2% position ≈ -0.8% equity
    await supervisor.monitor_cycle()
    assert supervisor.svc.risk.halted
    assert "Daily drawdown" in supervisor.svc.risk.halt_reason
    assert await count(db, RiskEvent, RiskEvent.kind == "TRADING_HALTED") == 1


@pytest.mark.asyncio
async def test_insufficient_balance_blocks_entry(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    async with db.session() as s:
        (await s.execute(select(PaperAccount))).scalars().one().cash_usd = 0.2
    s = await supervisor.scan_cycle()
    assert s["opportunities"] == 1 and s["entries"] == 0
    assert await count(db, Order) == 0


@pytest.mark.asyncio
async def test_max_positions_enforced(supervisor, market, db):
    await supervisor.svc.config.update_trading({"max_open_positions": 1}, "test")
    market.add(FakeToken(GOOD, "A"))
    market.add(FakeToken(BAD, "B"))
    s = await supervisor.scan_cycle()
    assert s["opportunities"] == 2 and s["entries"] == 1


@pytest.mark.asyncio
async def test_crash_recovery_reconciles_orders_and_positions(services, market, db):
    from app.agents.supervisor import Supervisor

    async with db.session() as s:
        t = Token(mint=GOOD, symbol="G", decimals=6)
        s.add(t)
        await s.flush()
        s.add(Order(idempotency_key="crash-1", token_id=t.id, side="BUY", mode="PAPER", status="PENDING", input_mint="a",
                    output_mint="b", in_amount_raw="1", slippage_bps=100))
        s.add(Position(token_id=t.id, mode="PAPER", status="CLOSING", qty_raw="1000", decimals=6, entry_price_usd=1, cost_usd=1,
                       high_water_price_usd=1, stop_loss_price_usd=0.9))
    sup = Supervisor(services)
    await sup.start(run_loops=False)
    async with db.session() as s:
        assert (await s.execute(select(Order))).scalars().one().status == "FAILED"
        assert (await s.execute(select(Position))).scalars().one().status == "OPEN"
    await sup.stop()


@pytest.mark.asyncio
async def test_halt_state_survives_restart(services, market, db):
    from app.agents.supervisor import Supervisor

    sup = Supervisor(services)
    await sup.start(run_loops=False)
    await sup.kill_switch("persist me")
    services.risk.resume()  # simulate fresh process memory
    sup2 = Supervisor(services)
    await sup2.start(run_loops=False)
    assert services.risk.halted and services.risk.halt_reason == "persist me"


@pytest.mark.asyncio
async def test_database_interruption_does_not_crash_logger(services):
    await services.db.dispose()
    orig = services.db.sessionmaker

    def broken():
        raise ConnectionError("db down")

    services.db.sessionmaker = broken  # type: ignore[assignment]
    await services.logger.log("ERROR", "TEST", "x", "db is down")  # must not raise
    assert services.logger.write_failures == 1
    services.db.sessionmaker = orig


@pytest.mark.asyncio
async def test_agent_failure_is_logged_and_loop_survives(supervisor, market, db):
    market.fail.add("dex")
    with pytest.raises(Exception):
        await supervisor.scan_cycle()
    assert supervisor.svc.scout.stats.errors == 1 and supervisor.svc.scout.stats.status.value == "ERROR"
    assert await count(db, SystemLog, SystemLog.event == "agent_failure") == 1
    # supervisor loop wrapper swallows the failure and keeps running
    import asyncio

    task = asyncio.create_task(supervisor._loop("scan", supervisor.scan_cycle, 5))
    for _ in range(100):
        await asyncio.sleep(0.02)
        if supervisor.stats.errors >= 1:
            break
    assert supervisor.stats.errors >= 1 and not task.done()  # loop survived the failure
    supervisor._stopping.set()
    await asyncio.wait_for(task, 5)
    market.fail.clear()


@pytest.mark.asyncio
async def test_live_authorization_gates(supervisor):
    with pytest.raises(PermissionError, match="LIVE_TRADING_ENABLED"):
        await supervisor.authorize_live("I AUTHORIZE LIVE TRADING WITH REAL FUNDS")
    supervisor.svc.settings.live_trading_enabled = True
    with pytest.raises(PermissionError, match="phrase"):
        await supervisor.authorize_live("yes")
    with pytest.raises(PermissionError, match="preflight"):  # no keypair configured
        await supervisor.authorize_live("I AUTHORIZE LIVE TRADING WITH REAL FUNDS")
    assert supervisor.cfg.mode.value == "PAPER" and not supervisor.svc.config.runtime["live_authorized"]
    supervisor.svc.settings.live_trading_enabled = False
