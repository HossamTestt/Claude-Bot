"""Coin sources: on/off, paper by default, own amount and filters, and never the same coin from two sources."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy import select

from app.db.models import Order, Position, Token, TokenClaim, TradeProposal
from app.engine.brokers import Fill
from app.engine.manual import analyze_mint, manual_buy
from app.engine.sources import claim, claim_issue, source_config, source_issues
from app.schemas.config import Source, TradingConfig, effective_config
from tests.conftest import GOOD, FakeToken, make_candidate
from tests.test_early_launch import announce, new_launch, observe, snipe
from tests.test_telegram import OWNER, buttons, cb, msg, tg  # noqa: F401


class FakeLive:
    """The paper broker under the name of the live one: shows where an order went without sending anything."""
    mode, wallet = "LIVE", "test-wallet"

    def __init__(self, paper) -> None:
        self.buy, self.sell = paper.buy, paper.sell


@pytest_asyncio.fixture
async def live(supervisor, monkeypatch):
    supervisor.live_broker = FakeLive(supervisor.svc.paper_broker)
    real_cash = supervisor.cash_usd

    async def cash(mode):
        return 1000.0 if mode == "LIVE" else await real_cash(mode)

    monkeypatch.setattr(supervisor, "cash_usd", cash)
    await supervisor.svc.config.update_trading({"mode": "LIVE"}, "test", allow_live=True)
    await supervisor.svc.config.set_runtime(live_authorized=True)
    return supervisor


async def change(supervisor, source: str = "dex", **rules) -> None:
    await supervisor.svc.config.update_trading({"sources": {source: rules}}, "test")


async def rows(db, model):
    async with db.session() as s:
        return list((await s.execute(select(model))).scalars())


async def own(db, mint: str, source: Source, mode: str = "PAPER") -> None:
    """Another source bought this coin before."""
    async with db.session() as s:
        tok = (await s.execute(select(Token).where(Token.mint == mint))).scalars().first()
        if tok is None:
            tok = Token(mint=mint)
            s.add(tok)
            await s.flush()
        await claim(s, tok.id, mode, source, None)


# ---------------------------------------------------------------- settings
def test_every_source_starts_on_paper():
    c = TradingConfig()
    assert all(getattr(c.sources, s).paper for s in type(c.sources).model_fields)


def test_sources_apply_in_basic_mode_too():
    c = TradingConfig(settings_mode="BASIC", basic_buy_sol=0.2, sources={"dex": {"enabled": False, "buy_sol": 0.5}})
    e = effective_config(c)
    assert not e.sources.dex.enabled
    assert source_config(e, Source.DEX).buy_amount_sol == 0.5 and source_config(e, Source.PUMPFUN).buy_amount_sol == 0.2


def test_a_source_can_only_tighten_the_safety_limits():
    def top10(own_limit):
        return source_config(TradingConfig(safety_max_top10_pct=40, sources={"dex": {"max_top10_pct": own_limit}}), Source.DEX).safety_max_top10_pct

    assert (top10(0), top10(25), top10(90)) == (40, 25, 40)
    with pytest.raises(ValidationError):
        TradingConfig(sources={"dex": {"min_market_cap_usd": 10, "max_market_cap_usd": 5}})


@pytest.mark.parametrize(("rules", "market", "word"), [
    ({}, {}, None), ({"min_liquidity_usd": 300_000}, {}, "liquidity"), ({"min_market_cap_usd": 3e6}, {}, "below"),
    ({"max_market_cap_usd": 1e6}, {}, "above"), ({"max_market_cap_usd": 1e6}, {"market_cap_usd": None}, "unknown"),
    ({"min_liquidity_usd": 200_000, "min_market_cap_usd": 2e6, "max_market_cap_usd": 2e6}, {}, None),
])
def test_source_filters(rules, market, word):
    out = source_issues(TradingConfig(sources={"dex": rules}), Source.DEX, make_candidate(market=market).market)
    assert (word in out[0]) if word else out == []


# ---------------------------------------------------------------- buying
@pytest.mark.asyncio
async def test_a_buy_records_its_source_and_claims_the_coin(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    assert (await supervisor.scan_cycle())["entries"] == 1
    assert (await rows(db, Position))[0].source == "dex"
    assert [(c.mode, c.source) for c in await rows(db, TokenClaim)] == [("PAPER", "dex")]


@pytest.mark.asyncio
async def test_a_source_switched_off_buys_nothing(supervisor, market, db):
    await change(supervisor, enabled=False)
    market.add(FakeToken(GOOD, "GOOD"))
    res = await supervisor.scan_cycle()
    assert res["entries"] == 0 and await rows(db, Position) == []


@pytest.mark.asyncio
async def test_pumpfun_source_switch_amount_and_claim(supervisor, market, db):
    await snipe(supervisor)
    await change(supervisor, "pumpfun", enabled=False)
    la = market.add_launch(new_launch())
    announce(supervisor, la)
    await supervisor.scan_cycle()
    assert la.mint not in supervisor.launches.launches  # not even watched
    await change(supervisor, "pumpfun", enabled=True, buy_sol=0.05)
    assert (await observe(supervisor, market, la))["entries"] == 1
    p = (await rows(db, Position))[0]
    assert p.source == "pumpfun" and p.cost_usd == pytest.approx(0.05 * market.sol_price, rel=0.02)


@pytest.mark.asyncio
async def test_own_amount_and_filter_of_the_dex_source(supervisor, market, db):
    await change(supervisor, buy_sol=0.1, max_market_cap_usd=1)
    t = market.add(FakeToken(GOOD, "GOOD"))
    assert (await supervisor.scan_cycle())["entries"] == 0 and await rows(db, TradeProposal) == []
    await change(supervisor, max_market_cap_usd=0)
    async with db.session() as s:
        (await s.execute(select(Token).where(Token.mint == t.mint))).scalars().one().last_processed_at = datetime.now(UTC) - timedelta(days=1)
    assert (await supervisor.scan_cycle())["entries"] == 1
    assert (await rows(db, Position))[0].cost_usd == pytest.approx(0.1 * market.sol_price, rel=0.02)


# ---------------------------------------------------------------- one source per coin
@pytest.mark.asyncio
async def test_a_coin_of_another_source_is_refused_before_a_proposal(supervisor, market, db):
    await own(db, GOOD, Source.PUMPFUN)
    market.add(FakeToken(GOOD, "GOOD"))
    async with db.session() as s:
        (await s.execute(select(Token))).scalars().one().last_processed_at = None
    assert (await supervisor.scan_cycle())["entries"] == 0
    assert await rows(db, TradeProposal) == [] and await rows(db, Position) == []


@pytest.mark.asyncio
async def test_a_claim_taken_while_the_checks_run_still_stops_the_order(supervisor, market, db, monkeypatch):
    real = supervisor._safety_pass

    async def slow(prop_id, c, by, source):
        await own(db, c.mint, Source.PUMPFUN)
        return await real(prop_id, c, by, source)

    monkeypatch.setattr(supervisor, "_safety_pass", slow)
    market.add(FakeToken(GOOD, "GOOD"))
    assert (await supervisor.scan_cycle())["entries"] == 0
    assert await rows(db, Order) == [] and [p.status for p in await rows(db, TradeProposal)] == ["RISK_REJECTED"]


@pytest.mark.asyncio
async def test_two_buys_of_one_coin_at_the_same_moment_make_one_order(supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    analysis = await analyze_mint(supervisor, GOOD)
    out = await asyncio.gather(supervisor.scan_cycle(), manual_buy(supervisor, analysis, 5), return_exceptions=True)
    unexpected = [e for e in out if isinstance(e, BaseException) and not isinstance(e, ValueError)]
    assert unexpected == []
    assert len(await rows(db, Order)) == 1 and len(await rows(db, Position)) == 1


@pytest.mark.asyncio
async def test_second_buy_is_refused_while_the_first_is_running(supervisor, market, db):
    supervisor._buying.add(GOOD)
    market.add(FakeToken(GOOD, "GOOD"))
    assert (await supervisor.scan_cycle())["entries"] == 0 and await rows(db, Order) == []
    assert GOOD in supervisor._buying  # the refused buy does not release the running one


@pytest.mark.parametrize(("fill", "kept"), [(Fill(ok=False, side="BUY", error="no route"), False),
                                            (Fill(ok=False, side="BUY", error="timeout", tx_status="SUBMITTED"), True)])
@pytest.mark.asyncio
async def test_a_failed_buy_gives_the_coin_back_unless_it_may_have_gone_through(supervisor, market, db, monkeypatch, fill, kept):
    async def buy(*_a, **_k):
        return fill

    monkeypatch.setattr(supervisor.svc.paper_broker, "buy", buy)
    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()
    assert len(await rows(db, Order)) == 1 and bool(await rows(db, TokenClaim)) is kept


@pytest.mark.asyncio
async def test_claim_rules(db):
    async with db.session() as s:
        tok = Token(mint=GOOD)
        s.add(tok)
        await s.flush()
        assert await claim(s, tok.id, "PAPER", Source.MANUAL, None) and not await claim(s, tok.id, "PAPER", Source.DEX, None)

        async def refused(source, mode="PAPER", since=None, picked=False):
            return await claim_issue(s, tok.id, mode, source, since, picked) is not None

        assert await refused(Source.DEX) and await refused(Source.PUMPFUN)
        assert not await refused(Source.MANUAL) and not await refused(Source.DEX, "LIVE")  # paper never blocks real trades
        assert not await refused(Source.DEX, picked=True)  # bought by hand, then pinned for the bot
        later = datetime.now(UTC) + timedelta(minutes=1)
        assert not await refused(Source.DEX, since=later)  # a new paper account starts clean
        assert await claim(s, tok.id, "PAPER", Source.DEX, later) and (await s.get(TokenClaim, (tok.id, "PAPER"))).source == "dex"


@pytest.mark.asyncio
async def test_manual_buy_has_its_own_source(supervisor, market, db):
    await change(supervisor, enabled=False)
    market.add(FakeToken(GOOD, "GOOD"))
    assert (await manual_buy(supervisor, await analyze_mint(supervisor, GOOD), 5))["ok"]
    assert (await rows(db, Position))[0].source == "manual"


# ---------------------------------------------------------------- paper and real money
@pytest.mark.asyncio
async def test_live_mode_still_trades_a_paper_source_on_paper(live, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    assert (await live.scan_cycle())["entries"] == 1
    assert (await rows(db, Position))[0].mode == "PAPER" and [o.mode for o in await rows(db, Order)] == ["PAPER"]


@pytest.mark.asyncio
async def test_a_source_uses_real_money_only_when_its_paper_switch_is_off(live, market, db):
    await change(live, paper=False)
    assert live.execution_broker(Source.DEX).mode == "LIVE" and live.execution_broker(Source.PUMPFUN).mode == "PAPER"
    market.add(FakeToken(GOOD, "GOOD"))
    assert (await live.scan_cycle())["entries"] == 1
    assert (await rows(db, Position))[0].mode == "LIVE"
    await live.svc.config.set_runtime(live_authorized=False)
    assert live.execution_broker(Source.DEX) is None


@pytest.mark.parametrize("patch", [{"paper": True}, {"enabled": False}])
@pytest.mark.asyncio
async def test_switching_a_source_while_its_checks_run_stops_the_real_order(live, market, db, monkeypatch, patch):
    await change(live, paper=False)
    real = live._safety_pass

    async def slow(*a):
        ok = await real(*a)
        await change(live, **patch)
        return ok

    monkeypatch.setattr(live, "_safety_pass", slow)
    market.add(FakeToken(GOOD, "GOOD"))
    assert (await live.scan_cycle())["entries"] == 0 and await rows(db, Order) == []


@pytest.mark.asyncio
async def test_buy_retries_stop_when_the_source_is_switched_off(supervisor):
    assert supervisor._buy_abort("PAPER", Source.DEX) is None
    await change(supervisor, enabled=False)
    assert "switched off" in supervisor._buy_abort("PAPER", Source.DEX)
    assert supervisor._buy_abort("PAPER", Source.MANUAL) is None


# ---------------------------------------------------------------- approval and Telegram
@pytest.mark.asyncio
async def test_approving_checks_the_source_again(supervisor, market, db):
    await supervisor.svc.config.update_trading({"mode": "APPROVAL"}, "test")
    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.scan_cycle()
    prop = (await rows(db, TradeProposal))[0]
    assert prop.risk_decision["source"] == "dex"
    await change(supervisor, max_market_cap_usd=1)
    res = await supervisor.decide_proposal(prop.id, True)
    assert res["status"] == "RISK_REJECTED" and "market cap" in res["reasons"][0]


@pytest.mark.asyncio
async def test_telegram_real_money_needs_a_confirmation(tg):  # noqa: F811
    bot, fake = tg
    await bot.sup.svc.config.update_trading({"settings_mode": "BASIC"}, "test")
    await bot.handle_update(msg(OWNER, "/settings"))
    assert "sc:src_dex" in buttons(fake.sent[-1])  # sources are there in Basic mode too
    await bot.handle_update(cb("sp:sources.dex.paper:off"))
    assert bot.sup.cfg.sources.dex.paper
    await bot.handle_update(cb("sv:sources.dex.paper:off"))
    assert not bot.sup.cfg.sources.dex.paper and bot.sup.cfg.sources.pumpfun.paper


def test_telegram_buttons_fit():
    from app.schemas import settings_catalog as cat

    assert all(len(f"sv:{k}:1000000000".encode()) <= 64 for k in cat.BY_KEY if k.startswith("sources."))


@pytest.mark.asyncio
async def test_two_sources_seeing_a_new_coin_at_once_store_it_once(supervisor, db):
    out = await asyncio.gather(*(supervisor._persist_candidate(make_candidate()) for _ in range(5)))
    assert len({token_id for token_id, *_ in out}) == 1 and len(await rows(db, Token)) == 1
