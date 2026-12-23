"""Deletes old scan data, so the database does not fill the disk.

Only what the scanner writes about coins that were never bought or proposed is deleted, once it is older than KEEP_DAYS
(or than the start of the running demo, whose report counts it). Trades, orders, proposals, transfers, balances, signal results,
errors, and everything about a coin that was traded are kept.

SQLite reuses the freed space: the file stops growing, it does not get smaller.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from sqlalchemy import delete, select, union

from app.db.models import AgentRun, AnalysisResult, MarketSnapshot, Opportunity, Position, SecurityCheck, SystemLog, TradeProposal
from app.db.session import Database

KEEP_DAYS = 3
BATCH = 500  # small, so a trade never waits long for the database
SCAN_EVENTS = ("snipe_reject", "snipe_pass", "snipe_no_signal", "token_scored", "token_reject", "token_review", "token_pass", "scan_complete")


async def delete_old_scans(db: Database, now: datetime, demo_start: datetime | None = None, pause: float = 0.1) -> int:
    """Returns how many rows were deleted (the history of a deleted opportunity goes with it and is not counted)."""
    cut = now - timedelta(days=KEEP_DAYS)
    if demo_start is not None:
        cut = min(cut, demo_start)
    traded = union(select(Position.token_id), select(TradeProposal.token_id)).subquery()
    jobs = [(m, m.token_id.not_in(select(traded.c.token_id))) for m in (Opportunity, AnalysisResult, SecurityCheck, MarketSnapshot)]
    jobs += [(SystemLog, SystemLog.event.in_(SCAN_EVENTS)), (AgentRun, AgentRun.status == "ok")]
    total = 0
    for model, extra in jobs:
        while True:
            async with db.session() as s:
                old = select(model.id).where(model.created_at < cut, extra).limit(BATCH)
                n = int((await s.execute(delete(model).where(model.id.in_(old)).execution_options(synchronize_session=False))).rowcount or 0)
            total += n
            if n < BATCH:
                break
            await asyncio.sleep(pause)
    return total


__all__ = ["delete_old_scans"]
