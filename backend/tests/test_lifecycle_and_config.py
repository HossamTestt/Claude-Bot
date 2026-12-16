from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.engine import lifecycle
from app.engine.lifecycle import IllegalTransition, State, can_transition
from app.schemas.config import TradingConfig


def test_happy_path_is_legal():
    path = [State.DISCOVERED, State.FILTER_PASSED, State.ANALYZED, State.OPPORTUNITY, State.RISK_APPROVED, State.EXECUTING,
            State.POSITION_OPEN, State.POSITION_CLOSED]
    for a, b in zip(path, path[1:], strict=False):
        assert can_transition(a, b), (a, b)


def test_cannot_skip_security_or_risk():
    assert not can_transition(State.DISCOVERED, State.ANALYZED)
    assert not can_transition(State.FILTER_REVIEW, State.ANALYZED)
    assert not can_transition(State.OPPORTUNITY, State.EXECUTING)
    assert not can_transition(State.FILTER_REJECTED, State.EXECUTING)
    assert not can_transition(State.POSITION_CLOSED, State.POSITION_OPEN)


@pytest.mark.asyncio
async def test_transition_is_audited_and_illegal_raises(db):
    from sqlalchemy import select

    from app.db.models import LifecycleEvent, Token

    async with db.session() as s:
        t = Token(mint="m1", symbol="M")
        s.add(t)
        await s.flush()
        opp = await lifecycle.create(s, t.id)
        await lifecycle.transition(s, opp, State.FILTER_PASSED, "FILTER")
        with pytest.raises(IllegalTransition):
            await lifecycle.transition(s, opp, State.EXECUTING, "ROGUE")
        oid = opp.id
    async with db.session() as s:
        ev = list((await s.execute(select(LifecycleEvent).where(LifecycleEvent.opportunity_id == oid))).scalars())
        assert [e.to_state for e in ev] == ["DISCOVERED", "FILTER_PASSED"]


def test_config_validation_bounds():
    with pytest.raises(ValidationError):
        TradingConfig(max_position_pct=0)
    with pytest.raises(ValidationError):
        TradingConfig(min_score=60, watchlist_score=70)
    with pytest.raises(ValidationError):
        TradingConfig.model_validate({"unknown_field": 1})
    assert TradingConfig().mode.value == "PAPER"  # paper is default


@pytest.mark.asyncio
async def test_config_store_persists_and_blocks_live(db):
    from app.engine.config_store import ConfigStore

    cs = ConfigStore(db)
    await cs.load()
    await cs.update_trading({"stop_loss_pct": 8, "filters": {"min_liquidity_usd": 25_000}}, "test")
    with pytest.raises(ValueError):
        await cs.update_trading({"mode": "LIVE"}, "test")
    cs2 = ConfigStore(db)
    await cs2.load()
    assert cs2.trading.stop_loss_pct == 8 and cs2.trading.filters.min_liquidity_usd == 25_000
    assert cs2.trading.filters.max_top10_holder_pct == 35  # nested merge kept other fields
