"""Trading lifecycle state machine. Every transition is validated and audited."""
from __future__ import annotations

from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import LifecycleEvent, Opportunity


class State(StrEnum):
    DISCOVERED = "DISCOVERED"
    FILTER_REJECTED = "FILTER_REJECTED"
    FILTER_REVIEW = "FILTER_REVIEW"
    FILTER_PASSED = "FILTER_PASSED"
    ANALYZED = "ANALYZED"
    SCORE_REJECTED = "SCORE_REJECTED"
    WATCHLIST = "WATCHLIST"
    OPPORTUNITY = "OPPORTUNITY"
    RISK_REJECTED = "RISK_REJECTED"
    RISK_APPROVED = "RISK_APPROVED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    USER_REJECTED = "USER_REJECTED"
    EXPIRED = "EXPIRED"
    EXECUTING = "EXECUTING"
    EXECUTION_FAILED = "EXECUTION_FAILED"
    POSITION_OPEN = "POSITION_OPEN"
    POSITION_CLOSED = "POSITION_CLOSED"
    NOT_EXECUTED = "NOT_EXECUTED"  # risk-approved but autonomous execution disabled


TRANSITIONS: dict[State, set[State]] = {
    State.DISCOVERED: {State.FILTER_REJECTED, State.FILTER_REVIEW, State.FILTER_PASSED},
    State.FILTER_PASSED: {State.ANALYZED},
    State.ANALYZED: {State.SCORE_REJECTED, State.WATCHLIST, State.OPPORTUNITY},
    State.OPPORTUNITY: {State.RISK_REJECTED, State.RISK_APPROVED},
    State.RISK_APPROVED: {State.AWAITING_APPROVAL, State.EXECUTING, State.NOT_EXECUTED, State.RISK_REJECTED},
    State.AWAITING_APPROVAL: {State.EXECUTING, State.USER_REJECTED, State.EXPIRED, State.RISK_REJECTED},
    State.EXECUTING: {State.POSITION_OPEN, State.EXECUTION_FAILED},
    State.POSITION_OPEN: {State.POSITION_CLOSED},
}

TERMINAL = {s for s in State if s not in TRANSITIONS}


class IllegalTransition(Exception):
    pass


def can_transition(a: State | str, b: State | str) -> bool:
    return State(b) in TRANSITIONS.get(State(a), set())


async def transition(s: AsyncSession, opp: Opportunity, to: State, actor: str, detail: dict[str, Any] | None = None) -> None:
    frm = State(opp.state)
    if not can_transition(frm, to):
        raise IllegalTransition(f"opportunity {opp.id}: {frm} → {to} not allowed")
    opp.state = to.value
    s.add(LifecycleEvent(opportunity_id=opp.id, from_state=frm.value, to_state=to.value, actor=actor, detail=detail or {}))


async def create(s: AsyncSession, token_id: int, actor: str = "SCOUT", detail: dict[str, Any] | None = None) -> Opportunity:
    opp = Opportunity(token_id=token_id, state=State.DISCOVERED.value)
    s.add(opp)
    await s.flush()
    s.add(LifecycleEvent(opportunity_id=opp.id, from_state=None, to_state=State.DISCOVERED.value, actor=actor, detail=detail or {}))
    return opp
