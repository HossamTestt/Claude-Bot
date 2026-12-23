"""Old scan data is deleted; trades and everything about traded coins stay."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.db.models import AgentRun, AnalysisResult, LifecycleEvent, MarketSnapshot, Opportunity, SecurityCheck, SystemLog, Token, TradeProposal
from app.engine.cleanup import BATCH, delete_old_scans

NOW = datetime.now(UTC)


async def scan(s, mint: str, at: datetime) -> Token:
    tok = Token(mint=mint, created_at=at)
    s.add(tok)
    await s.flush()
    snap = MarketSnapshot(token_id=tok.id, source="t", created_at=at)
    chk = SecurityCheck(token_id=tok.id, verdict="REJECT", created_at=at)
    s.add_all([snap, chk])
    await s.flush()
    an = AnalysisResult(token_id=tok.id, snapshot_id=snap.id, score=1, tier="REJECT", confidence=1, created_at=at)
    s.add(an)
    await s.flush()
    opp = Opportunity(token_id=tok.id, state="FILTER_REJECTED", security_check_id=chk.id, analysis_id=an.id, created_at=at)
    s.add(opp)
    await s.flush()
    s.add(LifecycleEvent(opportunity_id=opp.id, to_state="DISCOVERED", actor="T", created_at=at))
    return tok


async def left(db) -> dict[str, int]:
    async with db.session() as s:
        return {m.__tablename__: (await s.execute(select(func.count()).select_from(m))).scalar_one()
                for m in (Token, MarketSnapshot, SecurityCheck, AnalysisResult, Opportunity, LifecycleEvent, TradeProposal, SystemLog, AgentRun)}


@pytest.mark.asyncio
async def test_only_old_scans_of_untraded_coins_are_deleted(db):
    old = NOW - timedelta(days=4)
    async with db.session() as s:
        await scan(s, "old", old)
        await scan(s, "new", NOW)
        traded = await scan(s, "traded", old)
        s.add(TradeProposal(token_id=traded.id, side="BUY", mode="PAPER", reason="t", status="EXECUTED", created_at=old))
        s.add_all(SystemLog(level="INFO", agent="A", event=e, message="m", created_at=at)
                  for e, at in [("snipe_reject", NOW), ("position_closed", old), ("pipeline_error", old)] + [("snipe_reject", old)] * (BATCH + 5))
        s.add_all([AgentRun(agent="A", status="ok", created_at=old), AgentRun(agent="A", status="error", created_at=old)])
    await delete_old_scans(db, NOW, pause=0)
    assert await left(db) == {"tokens": 3, "market_snapshots": 2, "security_checks": 2, "analysis_results": 2, "opportunities": 2,
                              "lifecycle_events": 2, "trade_proposals": 1, "system_logs": 3, "agent_runs": 1}
    assert await delete_old_scans(db, NOW, pause=0) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(("phase", "kept"), [("RUNNING", 1), ("FINISHED", 0)])
async def test_a_running_demo_keeps_its_scans(supervisor, phase, kept):
    async with supervisor.svc.db.session() as s:
        await scan(s, "old", NOW - timedelta(days=4))
    await supervisor.svc.config.set_runtime(demo={"phase": phase, "started_at": (NOW - timedelta(days=5)).isoformat()})
    await supervisor.cleanup_cycle()
    assert (await left(supervisor.svc.db))["opportunities"] == kept
