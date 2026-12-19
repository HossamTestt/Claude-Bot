"""The audit log must never be written from inside another open write transaction: SQLite allows one writer, so the log
call waited the full 30 s busy timeout ("db write failed: OperationalError") and stop-loss monitoring froze with it."""
from __future__ import annotations

import time

import pytest
from sqlalchemy import select

from app.db.models import Order, SystemLog, Token, Transaction
from tests.conftest import BAD, GOOD
from tests.test_snipe import _positions, _snipe, risky


async def _events(db, event: str) -> list[SystemLog]:
    async with db.session() as s:
        return list((await s.execute(select(SystemLog).where(SystemLog.event == event))).scalars())


@pytest.mark.asyncio
async def test_monitoring_does_not_freeze_when_a_later_position_activates_its_trailing_stop(supervisor, market, db):
    await _snipe(supervisor, snipe_max_open_positions=4, snipe_max_exposure_pct=60, snipe_max_position_usd=10,
                 snipe_profile_max_open={"PUMPSWAP_DEX": 4}, snipe_profile_max_exposure_pct={"PUMPSWAP_DEX": 60})
    toks = [market.add(risky(GOOD, "ONE")), market.add(risky(BAD, "TWO"))]
    await supervisor.scan_cycle()
    assert len(await _positions(db)) == 2
    for t in toks:
        t.price *= 1.12  # both activate: the second log call used to run with the first position's update uncommitted
    t0 = time.monotonic()
    await supervisor.monitor_cycle()
    took = time.monotonic() - t0
    assert all(p.trailing_active for p in await _positions(db))
    assert supervisor.svc.logger.write_failures == 0
    assert len(await _events(db, "trailing_activated")) == 2
    assert took < 10, f"monitor cycle took {took:.0f}s"


@pytest.mark.asyncio
async def test_manual_buy_does_not_log_inside_its_own_transaction(supervisor, market, db):
    from app.engine.manual import analyze_mint, manual_buy

    await _snipe(supervisor)
    market.add(risky(GOOD, "ONE"))
    a = await analyze_mint(supervisor, GOOD)
    t0 = time.monotonic()
    await manual_buy(supervisor, a, 10.0)
    assert supervisor.svc.logger.write_failures == 0 and time.monotonic() - t0 < 10


@pytest.mark.asyncio
async def test_reconcile_after_restart_records_its_risk_event(supervisor, db, monkeypatch):
    async with db.session() as s:
        tok = Token(mint=GOOD, symbol="X")
        s.add(tok)
        await s.flush()
        orders = [Order(idempotency_key=f"k{i}", token_id=tok.id, side="BUY", mode="LIVE", status="SUBMITTED", input_mint="a", output_mint="b",
                        in_amount_raw="1", slippage_bps=1) for i in range(2)]
        s.add_all(orders)
        await s.flush()
        s.add_all([Transaction(order_id=o.id, signature=f"sig{o.id}", status="SUBMITTED") for o in orders])

    async def confirmed(_sig):
        return {"err": None, "confirmationStatus": "confirmed"}

    monkeypatch.setattr(supervisor, "live_broker", object())  # status lookup is faked: nothing is sent
    monkeypatch.setattr(supervisor.svc.rpc, "signature_status", confirmed)
    t0 = time.monotonic()
    await supervisor.reconcile()
    assert supervisor.svc.logger.write_failures == 0 and time.monotonic() - t0 < 10
    assert len(await _events(db, "ORDER_RECONCILE")) == 2
