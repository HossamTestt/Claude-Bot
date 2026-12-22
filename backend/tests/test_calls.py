"""Telegram channels and call groups: reading messages, what counts as a call, and buying it at most once."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import pytest
import pytest_asyncio
from pydantic import SecretStr, ValidationError
from solders.pubkey import Pubkey
from sqlalchemy import select
from telethon.tl import types as t

from app.db.models import Order, Position, TokenClaim, TradeProposal
from app.engine.calls import find_addresses
from app.engine.sources import source_config
from app.integrations.http import HealthRegistry
from app.integrations.telegram_reader import ChannelMessage, TelegramReader
from app.schemas.config import Source, SourcesConfig, TradingConfig, channel_ref
from tests.conftest import GOOD, FakeToken
from tests.test_api import H, client  # noqa: F401
from tests.test_early_launch import new_launch
from tests.test_telegram import OWNER, msg, tg  # noqa: F401

SOL = "So11111111111111111111111111111111111111112"


def addr() -> str:
    return str(Pubkey.new_unique())


async def rows(db, model):
    async with db.session() as s:
        return list((await s.execute(select(model))).scalars())


@pytest_asyncio.fixture
async def desk(supervisor):
    """Listens to one channel and two call groups. The scanner sources are off, so every buy here comes from a call."""
    await supervisor.svc.config.update_trading({"sources": {"telegram": {"channels": ["@news"]}, "calls": {"channels": ["@grp_one", "@grp_two"]},
                                                            "dex": {"enabled": False}, "pumpfun": {"enabled": False}}}, "test")
    return supervisor.calls


async def say(desk, ref: str, text: str, by_admin: bool = True, age_s: float = 0) -> str:
    """One message through the queue. Returns the result written for it ("" = nothing was written)."""
    n = len(desk.recent)
    desk.tried.clear()  # as if a minute had passed
    desk.queue.append(ChannelMessage(ref, ref.upper(), text, by_admin, datetime.now(UTC) - timedelta(seconds=age_s)))
    await desk.cycle()
    return desk.recent[0]["result"] if len(desk.recent) > n else ""


# ---------------------------------------------------------------- channel names and addresses
@pytest.mark.parametrize(("text", "ref"), [
    ("@Alpha_Calls", "@alpha_calls"), ("alpha_calls", "@alpha_calls"), ("https://t.me/Alpha_Calls", "@alpha_calls"), ("t.me/s/alpha_calls/55?x=1", "@alpha_calls"),
    ("https://t.me/+AbCdEfGhIjK_-12", "+AbCdEfGhIjK_-12"), ("https://t.me/joinchat/AbCdEfGhIjK", "+AbCdEfGhIjK"),
    ("-1001234567890", "-1001234567890"), ("1234567890", "-1001234567890"), ("https://t.me/c/1234567890/77", "-1001234567890"),
])
def test_channel_names(text, ref):
    assert channel_ref(text) == ref and channel_ref(ref) == ref


@pytest.mark.parametrize("text", ["", "a b", "@x", "https://evil.com/alpha", "+201001234567", "https://t.me/", "<b>alpha</b>"])
def test_bad_channel_names(text):
    with pytest.raises(ValueError):
        channel_ref(text)


def test_a_channel_is_in_one_list_once():
    assert SourcesConfig(telegram={"channels": ["@Aaaa", "t.me/aaaa"]}).telegram.channels == ["@aaaa"]
    with pytest.raises(ValidationError, match="one list only"):
        SourcesConfig(telegram={"channels": ["@aaaa"]}, calls={"channels": ["t.me/AAAA"]})


def test_addresses_in_a_message():
    a, b = addr(), addr()
    assert find_addresses(f"CA: {a} buy on https://t.me/bot?start=ref_me_{a} with {SOL}") == [a]
    assert find_addresses(f"{a}\nhttps://dexscreener.com/solana/{b}?x=1") == [a, b]
    assert find_addresses("no coin here " + "1" * 60 + " 0OIl" * 12) == []


def test_new_sources_start_on_paper():
    c = TradingConfig().sources
    assert c.telegram.paper and c.calls.paper and c.telegram.admins_only and c.calls.admins_only


# ---------------------------------------------------------------- from a message to a buy
@pytest.mark.asyncio
async def test_a_call_is_bought_without_the_entry_signals(desk, supervisor, market, db):
    # no volume, falling, brand new: the scanner would never buy it, but it passes the safety checks
    market.add(FakeToken(GOOD, "GOOD", vol_h1=10, buys_m5=0, chg_m5=-5, age_minutes=2))
    assert await say(desk, "@news", f"new gem {GOOD}") == "bought"
    p = (await rows(db, Position))[0]
    assert (p.source, p.mode, p.status) == ("telegram", "PAPER", "OPEN") and p.exit_params["stop_loss_pct"] == supervisor.cfg.stop_loss_pct
    assert [c.source for c in await rows(db, TokenClaim)] == ["telegram"]


@pytest.mark.parametrize("strategy", ["STANDARD", "SNIPE"])
@pytest.mark.asyncio
async def test_a_call_for_a_coin_still_on_the_curve(desk, supervisor, market, db, strategy):
    await supervisor.svc.config.update_trading({"strategy": strategy}, "test")
    la = market.add_launch(new_launch(sol_bought=12.0))
    assert await say(desk, "@news", la.mint) == "bought"
    p = (await rows(db, Position))[0]
    assert p.entry_liquidity_usd == pytest.approx(12 * market.sol_price, rel=0.05)
    await supervisor.monitor_cycle()
    assert (await rows(db, Position))[0].status == "OPEN"  # same liquidity source: no false "liquidity dropped" exit


@pytest.mark.parametrize("bad", [{"lp_locked": 0}, {"mint_authority": addr()}, {"freeze_authority": addr()}, {"liquidity": 500}, {"top_holders": [60, 5]}])
@pytest.mark.asyncio
async def test_a_call_never_skips_the_safety_checks(desk, market, db, bad):
    market.add(FakeToken(GOOD, "GOOD", **bad))
    res = await say(desk, "@news", GOOD)
    assert res.startswith("skipped: ") and "event log" not in res  # the reason is named
    assert await rows(db, Order) == [] and await rows(db, TokenClaim) == []


@pytest.mark.asyncio
async def test_a_repeated_call_never_buys_twice(desk, supervisor, market, db):
    tok = market.add(FakeToken(GOOD, "GOOD"))
    assert await say(desk, "@news", GOOD) == "bought"
    assert "already bought" in await say(desk, "@news", f"up 3x! {GOOD}")
    tok.price *= 0.5
    await supervisor.monitor_cycle()
    assert (await rows(db, Position))[0].status == "CLOSED"
    assert "already bought" in await say(desk, "@news", f"dip, buy again {GOOD}")
    assert "already bought by Telegram channels" in await say(desk, "@grp_one", GOOD)
    assert len(await rows(db, Position)) == 1


@pytest.mark.asyncio
async def test_what_does_not_count_as_a_call(desk, market, db):
    other, pool = addr(), addr()
    market.add(FakeToken(GOOD, "GOOD"))
    market.add(FakeToken(other, "OTHER"))
    assert await say(desk, "@news", "gm everyone") == ""
    assert await say(desk, "@news", GOOD, by_admin=False) == ""  # a member's message
    assert await say(desk, "@news", GOOD, age_s=120) == ""  # delivered late
    assert await say(desk, "@unlisted", GOOD) == ""
    assert "several coins" in await say(desk, "@news", f"{GOOD} or {other}")
    assert "no coin address" in await say(desk, "@news", pool)
    assert "addresses in one message" in await say(desk, "@news", " ".join(addr() for _ in range(9)))
    assert await rows(db, TradeProposal) == []
    assert await say(desk, "@news", f"{GOOD} chart https://dexscreener.com/solana/{pool}") == "bought"


@pytest.mark.asyncio
async def test_members_count_when_the_user_allows_it(desk, supervisor, market):
    await supervisor.svc.config.update_trading({"sources": {"telegram": {"admins_only": False}}}, "test")
    market.add(FakeToken(GOOD, "GOOD"))
    assert await say(desk, "@news", GOOD, by_admin=False) == "bought"


@pytest.mark.asyncio
async def test_waits_for_enough_groups_within_the_time(desk, supervisor, market, db):
    await supervisor.svc.config.update_trading({"sources": {"calls": {"min_channels": 2, "window_minutes": 10}}}, "test")
    market.add(FakeToken(GOOD, "GOOD"))
    assert "waiting: 1 of 2" in await say(desk, "@grp_one", GOOD)
    assert "waiting: 1 of 2" in await say(desk, "@grp_one", GOOD)  # the same group twice is still one group
    desk.calls[GOOD]["@grp_one"] -= timedelta(minutes=11)
    assert "waiting: 1 of 2" in await say(desk, "@grp_two", GOOD)  # the first call is too old
    assert await rows(db, TradeProposal) == []
    assert await say(desk, "@grp_one", GOOD) == "bought"
    assert (await rows(db, Position))[0].source == "calls"


@pytest.mark.asyncio
async def test_stop_buying_and_source_switch(desk, supervisor, market, db):
    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.svc.config.update_trading({"sources": {"telegram": {"enabled": False}}}, "test")
    assert await say(desk, "@news", GOOD) == "" and desk.refs() == ["@grp_one", "@grp_two"]
    await supervisor.stop_buying("test")
    assert "buying is stopped" in await say(desk, "@grp_one", GOOD)
    assert await rows(db, TradeProposal) == []


@pytest.mark.asyncio
async def test_own_amount_and_money_limits(desk, supervisor, market, db):
    other = addr()
    market.add(FakeToken(GOOD, "GOOD"))
    market.add(FakeToken(other, "OTHER"))
    await supervisor.svc.config.update_trading({"max_open_positions": 1, "sources": {"telegram": {"buy_sol": 0.05}}}, "test")
    assert source_config(supervisor.cfg, Source.TELEGRAM).buy_amount_sol == 0.05
    assert await say(desk, "@news", GOOD) == "bought"
    assert (await rows(db, Position))[0].cost_usd == pytest.approx(0.05 * market.sol_price, rel=0.02)
    assert "Open positions 1" in await say(desk, "@news", other)


@pytest.mark.asyncio
async def test_two_sources_cannot_both_take_the_last_slot(desk, supervisor, market, db):
    other = addr()
    market.add(FakeToken(GOOD, "GOOD"))
    market.add(FakeToken(other, "OTHER"))
    await supervisor.svc.config.update_trading({"max_open_positions": 1}, "test")
    out = await asyncio.gather(supervisor.buy_signal(GOOD, Source.TELEGRAM, "a"), supervisor.buy_signal(other, Source.CALLS, "b"))
    assert sorted(x == "bought" for x in out) == [False, True] and len(await rows(db, Position)) == 1


@pytest.mark.asyncio
async def test_approval_mode_asks_once_and_checks_again(desk, supervisor, market, db):
    await supervisor.svc.config.update_trading({"mode": "APPROVAL"}, "test")
    tok = market.add(FakeToken(GOOD, "GOOD", buys_m5=0, chg_m5=-5))
    assert "approval" in await say(desk, "@news", GOOD)
    assert "already waiting" in await say(desk, "@news", GOOD)
    prop = (await rows(db, TradeProposal))[0]
    tok.lp_locked = 0
    assert (await supervisor.decide_proposal(prop.id, True))["status"] == "RISK_REJECTED"
    tok.lp_locked = 100
    assert "approval" in await say(desk, "@news", GOOD)
    assert (await supervisor.decide_proposal((await rows(db, TradeProposal))[1].id, True))["status"] == "EXECUTED"


@pytest.mark.asyncio
async def test_one_bad_message_does_not_stop_the_next(desk, supervisor, market, monkeypatch):
    market.add(FakeToken(GOOD, "GOOD"))
    real = supervisor.svc.rpc.get_mint_info
    calls = []

    async def flaky(mint):
        calls.append(mint)
        if len(calls) == 1:
            raise RuntimeError("rpc down")
        return await real(mint)

    monkeypatch.setattr(supervisor.svc.rpc, "get_mint_info", flaky)
    assert "failed: RuntimeError" in await say(desk, "@news", GOOD)
    assert await say(desk, "@news", GOOD) == "bought"


# ---------------------------------------------------------------- the reader, with a fake Telegram client
class FakeClient:
    def __init__(self, authorized=True, dialogs=(), members=(), invite=None) -> None:
        self.authorized, self.dialogs, self.members, self.invite = authorized, dialogs, members, invite
        self.connected, self.handler = False, None

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.connected = False

    def is_connected(self):
        return self.connected

    async def is_user_authorized(self):
        return self.authorized

    def add_event_handler(self, handler, _event):
        self.handler = handler

    async def iter_dialogs(self):
        for d in self.dialogs:
            yield d

    async def iter_participants(self, entity, filter=None):  # noqa: A002
        if self.members is None:
            raise PermissionError("hidden")
        for u in self.members:
            yield u

    async def get_peer_id(self, entity):
        return entity.id

    async def __call__(self, _request):
        return NS(chat=self.invite) if self.invite else NS()


def chat(cid: int, name: str | None, broadcast: bool):
    return NS(id=cid, is_channel=True, is_group=not broadcast, entity=NS(id=cid, username=name, title=name or "Private", broadcast=broadcast))


def event(cid: int, sender: int, text: str, age_s: float = 0, entities=(), markup=None):
    return NS(chat_id=cid, sender_id=sender, message=NS(message=text, date=datetime.now(UTC) - timedelta(seconds=age_s), entities=list(entities), reply_markup=markup))


@pytest.fixture
def reader(settings):
    def make(client, refs):
        settings.telegram_api_id, settings.telegram_api_hash = "123", SecretStr("abc")
        got: list[ChannelMessage] = []
        r = TelegramReader(settings, HealthRegistry().get("x", requires_credentials=True), lambda: refs, got.append, client_factory=lambda: client)
        r.poll_s = 0.01
        return r, got
    return make


async def until(cond):
    for _ in range(300):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")


@pytest.mark.asyncio
async def test_reader_passes_on_new_messages_of_listed_chats(reader):
    admin, member = NS(id=7, participant=t.ChatParticipantAdmin(7, 1, None)), NS(id=8, participant=t.ChatParticipant(8, 1, None))
    private = NS(id=-4, title="Private", broadcast=True)
    c = FakeClient(dialogs=[chat(-1, "News", True), chat(-2, "Group", False), chat(-3, "Unlisted", True)], members=[admin, member], invite=private)
    r, got = reader(c, ["@news", "@group", "@missing", "+AbCdEfGhIjK"])
    r.start()
    try:
        await until(lambda: r.state == "CONNECTED")
        assert set(r.chats) == {-1, -2, -4} and "not a member" in r.problems["@missing"]
        link = t.MessageEntityTextUrl(0, 4, "https://pump.fun/coin/HIDDEN")
        markup = t.ReplyInlineMarkup([t.KeyboardButtonRow([t.KeyboardButton("Buy", t.InlineButtonTypeUrl("https://button")), t.KeyboardButton("x", None)])])
        await c.handler(event(-1, -1, "post", entities=[link, t.MessageEntityBold(0, 1)], markup=markup))
        for sender in (7, 8, -2):  # an admin, a member, an anonymous admin
            await c.handler(event(-2, sender, "hi"))
        await c.handler(event(-3, -3, "unlisted"))
        await c.handler(event(-1, -1, "late", age_s=600))
        assert [(m.ref, m.by_admin) for m in got] == [("@news", True), ("@group", True), ("@group", False), ("@group", True)]
        assert "HIDDEN" in got[0].text and "https://button" in got[0].text
    finally:
        await r.stop()
    assert not c.connected and r.state == "OFF"


@pytest.mark.asyncio
async def test_hidden_member_list_means_nobody_is_an_admin(reader):
    c = FakeClient(dialogs=[chat(-2, "Group", False)], members=None)
    r, got = reader(c, ["@group"])
    r.start()
    try:
        await until(lambda: r.state == "CONNECTED")
        await c.handler(event(-2, 7, "hi"))
        assert [m.by_admin for m in got] == [False]
    finally:
        await r.stop()


@pytest.mark.asyncio
async def test_reader_states_without_a_connection(reader, settings, tmp_path):
    r, _ = reader(FakeClient(authorized=False), ["@news"])
    await r.session()
    assert r.state == "LOGIN_NEEDED"
    r, _ = reader(FakeClient(), [])
    await r.session()
    assert r.state == "IDLE"
    settings.telegram_reader_session = str(tmp_path / "none")
    real = TelegramReader(settings, HealthRegistry().get("x"), lambda: ["@news"], print)
    await real.session()
    assert real.state == "LOGIN_NEEDED" and not (tmp_path / "none.session").exists()
    settings.telegram_api_hash = SecretStr("")
    await real.session()
    assert real.state == "NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_a_lost_connection_is_reported_and_retried(reader):
    c = FakeClient(dialogs=[chat(-1, "News", True)])
    r, _ = reader(c, ["@news"])
    r.start()
    try:
        await until(lambda: r.state == "CONNECTED")
        c.connected = False
        await until(lambda: r.state == "ERROR")
        assert "lost" in r.detail and r.chats == {}
    finally:
        await r.stop()


def test_the_api_hash_never_reaches_a_log():
    from app.logging_setup import redact

    assert "deadbeef" not in redact("TELEGRAM_API_HASH=deadbeef failed")


# ---------------------------------------------------------------- changing the lists
@pytest.mark.asyncio
async def test_api(client):  # noqa: F811
    async def post(**body):
        return await client.post("/api/v1/sources/channels", headers=H, json=body)

    r = await post(source="calls", channel="https://t.me/Alpha")
    assert r.status_code == 200 and [(c["source"], c["ref"], c["ok"]) for c in r.json()["channels"]] == [("calls", "@alpha", False)]
    assert (await post(source="calls", channel="@alpha")).status_code == 400  # already there
    assert (await post(source="telegram", channel="@alpha")).status_code == 400  # in the other list
    assert (await post(source="telegram", channel="not a channel")).status_code == 400
    assert (await post(source="dex", channel="@alpha")).status_code == 422
    assert (await post(source="calls", channel="@alpha", listed=False)).json()["channels"] == []
    assert (await client.post("/api/v1/sources/channels", json={"source": "calls", "channel": "@alpha"})).status_code == 401


@pytest.mark.asyncio
async def test_telegram_commands(tg):  # noqa: F811
    bot, fake = tg
    await bot.handle_update(msg(OWNER, "/channel add calls https://t.me/Alpha"))
    assert bot.sup.cfg.sources.calls.channels == ["@alpha"]
    await bot.handle_update(msg(OWNER, "/channels"))
    assert "@alpha" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "/channel add nowhere @beta"))
    assert "/channel add" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "/channel remove calls @alpha"))
    assert bot.sup.cfg.sources.calls.channels == []
