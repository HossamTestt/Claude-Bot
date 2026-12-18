"""Timed demo sessions: fresh paper balance, normal pipeline, no entries after time is up, auto-close."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.db.models import PaperAccount, Position
from tests.conftest import GOOD, FakeToken
from tests.test_api import H, client  # noqa: F401  (fixture)


async def _expire(supervisor) -> None:
    d = supervisor.demo
    past = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    await supervisor.svc.config.set_runtime(demo={**d, "ends_at": past})


@pytest.mark.asyncio
async def test_demo_trades_on_fresh_balance_then_closes_at_end(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    demo = await supervisor.start_demo(300, 4)
    assert demo["phase"] == "RUNNING" and demo["starting_balance_usd"] == 300

    summary = await supervisor.scan_cycle()
    assert summary["entries"] == 1
    async with db.session() as s:
        pos = (await s.execute(select(Position))).scalars().one()
        assert pos.cost_usd == pytest.approx(3.0)  # 1% of the $300 demo balance, not the old $10k account
        accs = list((await s.execute(select(PaperAccount).where(PaperAccount.active.is_(True)))).scalars())
        assert len(accs) == 1 and accs[0].starting_balance_usd == 300

    await _expire(supervisor)
    await supervisor.housekeeping()
    rep = await supervisor.demo_report()
    assert rep["demo"]["phase"] == "FINISHED"
    assert rep["open_positions"] == 0
    assert rep["metrics"]["total_trades"] == 1
    assert rep["trades"][0]["exit_reason"] == "DEMO_END"
    assert rep["equity_usd"] == pytest.approx(300 + rep["metrics"]["realized_pnl_usd"], abs=1e-3)


@pytest.mark.asyncio
async def test_no_entries_after_demo_time_is_up(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.start_demo(300, 1)
    await _expire(supervisor)
    summary = await supervisor.scan_cycle()
    assert summary["entries"] == 0
    async with db.session() as s:
        assert (await s.execute(select(Position))).first() is None


@pytest.mark.asyncio
async def test_new_demo_ignores_previous_paper_history(supervisor, market, db):
    good = market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()  # opens on the default $10k account
    good.price = 0.0005  # big loss → stop loss on the old account
    await supervisor.monitor_cycle()
    await supervisor.start_demo(300, 2)
    pf, _ = await supervisor._portfolio("PAPER")
    assert pf.equity_usd == pytest.approx(300)
    assert pf.consecutive_losses == 0 and pf.trades_today == 0
    assert supervisor.svc.risk.check_circuit_breakers(pf, supervisor.cfg) is None


@pytest.mark.asyncio
async def test_demo_validation_and_early_stop(supervisor):
    with pytest.raises(ValueError):
        await supervisor.start_demo(1, 4)
    with pytest.raises(ValueError):
        await supervisor.start_demo(300, 100)
    with pytest.raises(ValueError):
        await supervisor.stop_demo()
    await supervisor.start_demo(300, 6)
    d = await supervisor.stop_demo()
    assert d["phase"] == "FINISHED" and "early" in d["end_reason"]


@pytest.mark.asyncio
async def test_demo_api(client):  # noqa: F811
    r = await client.post("/api/v1/demo/start", json={"starting_balance_usd": 300, "hours": 4}, headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["demo"]["phase"] == "RUNNING" and body["equity_usd"] == pytest.approx(300)
    r = await client.get("/api/v1/demo", headers=H)
    assert r.status_code == 200 and r.json()["funnel"]["entries"] == 0
    r = await client.post("/api/v1/demo/start", json={"starting_balance_usd": 300, "hours": 0}, headers=H)
    assert r.status_code == 422
    r = await client.post("/api/v1/demo/stop", headers=H)
    assert r.status_code == 200 and r.json()["demo"]["phase"] == "FINISHED"


@pytest.mark.asyncio
async def test_demo_runs_on_the_saved_settings_and_does_not_reset_them(supervisor, market, db):
    await supervisor.svc.config.update_trading(
        {"mode": "APPROVAL", "strategy": "SNIPE", "early_min_market_cap_usd": 15_000, "early_min_age_minutes": 5, "snipe_min_holders": 100,
         "autonomous": True}, "test")
    before = supervisor.cfg.model_dump(mode="json")
    await supervisor.start_demo(300, 4)
    after = supervisor.cfg.model_dump(mode="json")
    changed = {k for k in before if before[k] != after[k]}
    assert changed <= {"mode", "paper_starting_balance_usd"}, changed  # nothing else is touched
    assert after["mode"] == "PAPER" and after["strategy"] == "SNIPE" and after["autonomous"] is True
    assert (after["early_min_market_cap_usd"], after["early_min_age_minutes"], after["snipe_min_holders"]) == (15_000, 5, 100)
