"""Copy trading: reading a wallet's trades from the chain, copying buys once, and selling the same part."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from pydantic import ValidationError
from solders.pubkey import Pubkey
from sqlalchemy import select

from app.db.models import Order, Position, TradeProposal
from app.engine.copytrade import CopyDesk, _Sell
from app.integrations.solana_logs import WSOL
from app.integrations.solana_rpc import RpcError
from app.integrations.wallet_watch import WalletWatcher, read_trade
from app.schemas.config import CopyRules, TradingConfig
from tests.conftest import GOOD, FakeToken
from tests.test_api import H, client  # noqa: F401
from tests.test_telegram import OWNER, msg, tg  # noqa: F401

W, W2 = str(Pubkey.new_unique()), str(Pubkey.new_unique())
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
OTHER = str(Pubkey.new_unique())


def tx(coins: dict[str, tuple[float, float]], sol: float = 0.0, wallet: str = W, signer: bool = True, err=None, age_s: float = 1, slot: int = 1,
       payer: bool = True) -> dict:
    """A getTransaction result. coins: mint -> (held before, held after). sol: change of the wallet, network fee excluded."""
    fee, start = 5000, 10_000_000_000
    keys = [{"pubkey": wallet, "signer": signer}, {"pubkey": OTHER, "signer": not payer}]
    end = start + round(sol * 1e9) - (fee if payer else 0)
    pre, post = [start, 1], [end, 1]
    if not payer:
        keys, pre, post = keys[::-1], pre[::-1], post[::-1]

    def side(n: int) -> list[dict]:
        return [{"mint": m, "owner": wallet, "uiTokenAmount": {"amount": str(round(v[n] * 1e6)), "decimals": 6}} for m, v in coins.items() if m != WSOL] + \
               [{"mint": WSOL, "owner": wallet, "uiTokenAmount": {"amount": str(round(v[n] * 1e9)), "decimals": 9}} for m, v in coins.items() if m == WSOL]
    return {"slot": slot, "blockTime": int(datetime.now(UTC).timestamp() - age_s), "transaction": {"message": {"accountKeys": keys}},
            "meta": {"err": err, "fee": fee, "preBalances": pre, "postBalances": post, "preTokenBalances": side(0), "postTokenBalances": side(1)}}


def buy(sol: float = 1.0, **kw) -> dict:
    return tx({GOOD: (0, 100)}, -sol, **kw)


def sell(part: float = 1.0, **kw) -> dict:
    return tx({GOOD: (100, 100 * (1 - part))}, 1.0, **kw)


async def rows(db, model):
    async with db.session() as s:
        return list((await s.execute(select(model))).scalars())


@pytest_asyncio.fixture
async def desk(supervisor, market, monkeypatch):
    market.add(FakeToken(GOOD, "GOOD"))
    await supervisor.svc.config.update_trading({"sources": {"copy_wallets": {"wallets": [W, W2]}, "dex": {"enabled": False}, "pumpfun": {"enabled": False}}}, "test")
    d = supervisor.copy
    d.chain = {}

    async def get_transaction(sig):
        r = d.chain.get(sig)
        if isinstance(r, Exception):
            raise r
        return r

    async def signatures(address, limit=25, *, before=None, until=None):
        return [{"signature": s, "err": None} for s in reversed(d.missed)][:limit]
    d.missed = []
    monkeypatch.setattr(supervisor.svc.rpc, "get_transaction", get_transaction)
    monkeypatch.setattr(supervisor.svc.rpc, "get_signatures_for_address", signatures)
    return d


async def see(desk, *txs: dict, wallet: str = W) -> str:
    """The wallet makes these transactions; both loops run once. Returns the latest result."""
    for t in txs:
        assert any(k["pubkey"] == wallet for k in t["transaction"]["message"]["accountKeys"])
        sig = f"sig{len(desk.chain)}"
        desk.chain[sig] = t
        desk._on_signature(wallet, sig)
    await desk.cycle()
    await desk.buy_cycle()
    return desk.recent[0]["result"] if desk.recent else ""


# ---------------------------------------------------------------- what counts as a trade
@pytest.mark.parametrize(("t", "side", "share", "sol", "usd"), [
    (tx({GOOD: (0, 50)}, -1.5), "BUY", 1, 1.5, 0),
    (tx({GOOD: (0, 50), WSOL: (2, 0.5)}), "BUY", 1, 1.5, 0),  # paid with wrapped SOL
    (tx({GOOD: (0, 50), USDC: (100, 40)}, -0.00204), "BUY", 1, 0.00204, 60),
    (tx({GOOD: (0, 50)}, -1.5, payer=False), "BUY", 1, 1.5, 0),  # someone else paid the network fee
    (tx({GOOD: (100, 60)}, 0.7), "SELL", 0.4, 0.7, 0),
    (tx({GOOD: (100, 0), USDC: (0, 30)}, 0.00204), "SELL", 1, 0.00204, 30),
    (tx({GOOD: (100, 50), OTHER: (0, 9)}), "SELL", 0.5, 0, 0),  # swapped into another coin
])
def test_trades_are_read_from_the_balances(t, side, share, sol, usd):
    r = read_trade(t, W)
    assert (r.side, r.mint) == (side, GOOD)
    assert (r.share, r.sol, r.usd) == pytest.approx((share, sol, usd))


@pytest.mark.parametrize("t", [
    tx({GOOD: (0, 50)}, signer=False),  # airdrop
    tx({GOOD: (0, 50)}, -0.00204),  # claimed: only the account rent was paid
    tx({GOOD: (0, 50)}, -1, signer=False),
    tx({GOOD: (50, 0)}),  # sent to someone
    tx({GOOD: (50, 0)}, 0.00204),  # sent, and the empty account closed
    tx({GOOD: (50, 0)}, -1),  # added liquidity
    tx({GOOD: (0, 50)}, 1),  # removed liquidity
    tx({GOOD: (0, 50)}, -1, err={"x": 1}),
    tx({WSOL: (0, 1)}, -1),  # wrapped SOL
    tx({GOOD: (0, 50)}, -1, wallet=W2),  # another wallet
    {}, {"meta": None, "transaction": None},
])
def test_everything_else_is_not_a_trade(t):
    assert read_trade(t, W) is None


# ---------------------------------------------------------------- settings
def test_settings():
    r = TradingConfig().sources.copy_wallets
    assert r.paper and r.wallets == []
    assert CopyRules(wallets=[W, f"https://solscan.io/account/{W}?x=1"]).wallets == [W]
    for bad in ({"wallets": ["nope"]}, {"wallets": [str(Pubkey.new_unique()) for _ in range(21)]}, {"max_buy_sol": -1}, {"delay_seconds": 601}):
        with pytest.raises(ValidationError):
            CopyRules(**bad)


# ---------------------------------------------------------------- buying
@pytest.mark.asyncio
async def test_a_buy_is_copied_once_with_my_amount(desk, supervisor, market, db):
    await supervisor.svc.config.update_trading({"sources": {"copy_wallets": {"buy_sol": 0.2}}}, "test")
    assert await see(desk, buy(50)) == "bought"
    p, = await rows(db, Position)
    assert (p.source, p.mode, p.source_ref["wallet"]) == ("copy_wallets", "PAPER", W)
    assert p.cost_usd == pytest.approx(0.2 * market.sol_price, rel=0.02)
    assert "already bought" in await see(desk, buy(5, wallet=W2), wallet=W2)
    assert len([o for o in await rows(db, Order) if o.side == "BUY"]) == 1


@pytest.mark.asyncio
async def test_max_per_trade_caps_every_amount_setting(desk, supervisor, market, db):
    await supervisor.svc.config.update_trading({"sources": {"copy_wallets": {"buy_sol": 0.5, "max_buy_sol": 0.1}}}, "test")
    assert await see(desk, buy()) == "bought"
    assert (await rows(db, Position))[0].cost_usd == pytest.approx(0.1 * market.sol_price, rel=0.02)


@pytest.mark.asyncio
async def test_max_per_trade_never_raises_the_amount(desk, supervisor, market, db):
    await supervisor.svc.config.update_trading({"sources": {"copy_wallets": {"buy_sol": 0.1, "max_buy_sol": 5}}}, "test")
    assert await see(desk, buy()) == "bought"
    assert (await rows(db, Position))[0].cost_usd == pytest.approx(0.1 * market.sol_price, rel=0.02)


@pytest.mark.asyncio
async def test_old_and_small_buys_are_ignored(desk, db):
    assert await see(desk, buy(age_s=90)) == ""
    assert "below the minimum" in await see(desk, buy(0.02))
    assert await rows(db, Position) == []


@pytest.mark.parametrize("bad", [{"lp_locked": 0}, {"freeze_authority": W}, {"liquidity": 500}])
@pytest.mark.asyncio
async def test_a_copied_buy_never_skips_the_safety_checks(desk, market, db, bad):
    market.add(FakeToken(GOOD, "GOOD", **bad))
    assert (await see(desk, buy())).startswith("skipped: ")
    assert await rows(db, Order) == []


@pytest.mark.asyncio
async def test_stop_buying_and_source_off(desk, supervisor, db):
    supervisor.svc.risk.halted, supervisor.svc.risk.halt_reason = True, "stopped by you"
    assert "buying is stopped" in await see(desk, buy())
    supervisor.svc.risk.halted = False
    await supervisor.svc.config.update_trading({"sources": {"copy_wallets": {"enabled": False}}}, "test")
    assert desk.wallets() == []
    n = len(desk.recent)
    await see(desk, buy())
    assert len(desk.recent) == n and await rows(db, Position) == []


@pytest.mark.asyncio
async def test_delay(desk, supervisor, db):
    await supervisor.svc.config.update_trading({"sources": {"copy_wallets": {"delay_seconds": 30}}}, "test")
    assert "copying in 30 s" in await see(desk, buy())
    assert await rows(db, Position) == []
    desk.buys[0].due = 0
    await desk.buy_cycle()
    assert len(await rows(db, Position)) == 1


@pytest.mark.asyncio
async def test_nothing_is_bought_when_they_sell_during_the_delay(desk, supervisor, db):
    await supervisor.svc.config.update_trading({"sources": {"copy_wallets": {"delay_seconds": 30}}}, "test")
    assert "sold again before the delay" in await see(desk, buy(), sell())
    assert desk.buys == [] and await rows(db, Position) == []


@pytest.mark.asyncio
async def test_a_wallet_removed_during_the_delay_is_not_copied(desk, supervisor, db):
    await supervisor.svc.config.update_trading({"sources": {"copy_wallets": {"delay_seconds": 30}}}, "test")
    await see(desk, buy())
    await desk.set_wallet(W, False, "test")
    desk.buys[0].due = 0
    await desk.buy_cycle()
    assert "switched off" in desk.recent[0]["result"] and await rows(db, Position) == []


# ---------------------------------------------------------------- selling
@pytest.mark.asyncio
async def test_sells_are_copied_in_the_same_proportion(desk, supervisor, db):
    await see(desk, buy())
    p0, = await rows(db, Position)
    assert "sold the same part" in await see(desk, sell(0.4))
    p1, = await rows(db, Position)
    assert int(p1.qty_raw) == pytest.approx(int(p0.qty_raw) * 0.6, rel=0.001)
    assert (p1.status, p1.tp_done, p1.stop_loss_price_usd) == ("OPEN", 0, p0.stop_loss_price_usd)  # no take-profit used up, stop not moved
    await see(desk, sell(0.99))
    p2, = await rows(db, Position)
    assert (p2.status, p2.exit_reason) == ("CLOSED", "COPIED_SELL")


@pytest.mark.asyncio
async def test_only_the_copied_wallets_sells_count(desk, db):
    await see(desk, buy())
    await see(desk, sell(wallet=W2), wallet=W2)
    assert (await rows(db, Position))[0].status == "OPEN"


@pytest.mark.asyncio
async def test_copying_sells_can_be_switched_off(desk, supervisor, db):
    await supervisor.svc.config.update_trading({"sources": {"copy_wallets": {"copy_sells": False}}}, "test")
    await see(desk, buy())
    await see(desk, sell())
    assert (await rows(db, Position))[0].status == "OPEN"


@pytest.mark.asyncio
async def test_sells_are_followed_when_buying_is_off(desk, supervisor, db):
    await see(desk, buy())
    supervisor.svc.risk.halted = True
    await desk.set_wallet(W, False, "test")
    await supervisor.svc.config.update_trading({"sources": {"copy_wallets": {"enabled": False}}}, "test")
    assert desk.wallets() == [W]
    await see(desk, sell())
    assert (await rows(db, Position))[0].status == "CLOSED"


@pytest.mark.asyncio
async def test_a_sell_while_the_buy_is_running_is_not_lost(desk, supervisor, db, monkeypatch):
    real = supervisor.buy_signal

    async def slow(*a):
        r = await real(*a)
        desk.chain["mid"] = sell()
        desk._on_signature(W, "mid")
        await desk.cycle()
        return r
    monkeypatch.setattr(supervisor, "buy_signal", slow)
    await see(desk, buy())
    await desk.cycle()
    assert (await rows(db, Position))[0].status == "CLOSED"


@pytest.mark.asyncio
async def test_a_failed_sell_is_tried_again(desk, supervisor, db, monkeypatch):
    await see(desk, buy())
    real = supervisor.copy_sell

    async def fails(*a):
        return False
    monkeypatch.setattr(supervisor, "copy_sell", fails)
    await see(desk, sell())
    assert len(desk.sells) == 1
    monkeypatch.setattr(supervisor, "copy_sell", real)
    desk.sells[0].due = 0
    await desk.cycle()
    assert desk.sells == [] and (await rows(db, Position))[0].status == "CLOSED"


@pytest.mark.asyncio
async def test_no_second_sell_while_the_first_is_unconfirmed(desk, supervisor, db, monkeypatch):
    await see(desk, buy())
    calls = []

    async def sent(position_id, share):
        calls.append(position_id)
        async with db.session() as s:
            (await s.get(Position, position_id)).status = "CLOSING"
        return False
    monkeypatch.setattr(supervisor, "copy_sell", sent)
    await see(desk, sell())
    assert len(calls) == 1 and desk.sells == []


@pytest.mark.asyncio
async def test_a_buy_waiting_for_approval_is_cancelled_when_they_sell(desk, supervisor, db):
    await supervisor.svc.config.update_trading({"mode": "APPROVAL"}, "test")
    assert await see(desk, buy()) == "waiting for your approval"
    assert "before you approved" in await see(desk, sell())
    prop = (await rows(db, TradeProposal))[0]
    assert prop.status == "REJECTED"
    with pytest.raises(ValueError):
        await supervisor.decide_proposal(prop.id, True)


@pytest.mark.asyncio
async def test_a_transaction_is_read_again_when_the_rpc_is_down(desk, db):
    await see(desk, buy())
    desk.chain["s"] = RpcError("down")
    desk._on_signature(W, "s")
    for _ in range(8):
        await desk.cycle()
        desk.inbox = type(desk.inbox)((*i[:3], 0.0) for i in desk.inbox)
    desk.chain["s"] = sell()
    await desk.cycle()
    assert (await rows(db, Position))[0].status == "CLOSED"


@pytest.mark.asyncio
async def test_a_sell_missed_while_the_bot_was_off_is_caught_up(desk, supervisor, db):
    await see(desk, buy())
    assert supervisor.svc.config.runtime["copy_cursor"] == {W: ["sig0", 1]}
    after = CopyDesk(supervisor)  # a restart
    desk.chain["late"], desk.missed = sell(age_s=4000, slot=9), ["late"]
    await after.cycle()
    assert (await rows(db, Position))[0].status == "CLOSED"


@pytest.mark.asyncio
async def test_a_transaction_is_handled_once(desk):
    desk._on_signature(W, "x")
    desk._on_signature(W, "x")
    assert len(desk.inbox) == 1


@pytest.mark.asyncio
async def test_a_flood_never_pushes_out_a_followed_wallet(desk):
    desk.followed = {W}
    for i in range(700):
        desk._on_signature(W2, f"n{i}")
    desk._on_signature(W, "sell")
    assert desk.dropped == 200 and desk.inbox[-1][:2] == (W, "sell")


@pytest.mark.asyncio
async def test_a_sell_with_no_position_does_nothing(desk, db):
    await desk._sell(_Sell(W, GOOD, 1.0))
    assert desk.sells == [] and await rows(db, Order) == []


# ---------------------------------------------------------------- the connection
class FakeWs:
    def __init__(self, refuse: str | None = None) -> None:
        self.q: asyncio.Queue = asyncio.Queue()
        self.subs, self.refuse = {}, refuse

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def send(self, raw):
        m = json.loads(raw)
        w = m["params"][0]["mentions"][0]
        self.subs[w] = 100 + m["id"]
        self.q.put_nowait({"id": m["id"], "error": {"message": "limit"}} if w == self.refuse else {"id": m["id"], "result": 100 + m["id"]})

    def trade(self, w, sig, err=None):
        self.q.put_nowait({"method": "logsNotification", "params": {"subscription": self.subs[w], "result": {"value": {"signature": sig, "err": err}}}})

    async def recv(self):
        r = await self.q.get()
        if isinstance(r, Exception):
            raise r
        return json.dumps(r)


async def until(cond):
    end = time.monotonic() + 5
    while not cond():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_watcher_reports_reconnects_and_follows_the_list():
    made, got, connects, wanted = [], [], [], [W, W2]

    def connect(_url):
        made.append(FakeWs(refuse=W2))
        return made[-1]
    w = WalletWatcher("wss://x/?api-key=SECRET", lambda: list(wanted), lambda a, s: got.append((a, s)), lambda: connects.append(1), connect)
    w.poll_s = 0.02
    w.max_backoff = 0.01
    w.start()
    try:
        await until(lambda: w.state == "CONNECTED")
        assert w.listening == {W} and "limit" in w.problems[W2]
        made[0].trade(W, "a", err={"x": 1})
        made[0].trade(W, "b")
        await until(lambda: got)
        assert got == [(W, "b")]
        made[0].q.put_nowait(ConnectionError("lost wss://x/?api-key=SECRET"))
        await until(lambda: len(connects) == 2)
        assert "SECRET" not in w.detail
        wanted[:] = [W]
        await until(lambda: len(made) == 3 and w.state == "CONNECTED" and set(made[2].subs) == {W})
        wanted.clear()
        await until(lambda: w.state == "IDLE")
    finally:
        await w.stop()
    assert w.state == "OFF"


# ---------------------------------------------------------------- commands and API
@pytest.mark.asyncio
async def test_the_bots_own_wallet_is_refused(desk, supervisor):
    supervisor.live_broker = type("B", (), {"wallet": OTHER})()
    with pytest.raises(ValueError, match="own wallet"):
        await desk.set_wallet(OTHER, True, "test")
    supervisor.live_broker = None


@pytest.mark.asyncio
async def test_api(client, supervisor):  # noqa: F811
    r = await client.post("/api/v1/sources/channels", json={"source": "copy_wallets", "channel": W, "listed": True}, headers=H)
    assert r.status_code == 200, r.text
    assert [c["ref"] for c in r.json()["channels"]] == [W] and r.json()["wallets"]["state"] == "OFF"
    r = await client.post("/api/v1/sources/channels", json={"source": "copy_wallets", "channel": "nope", "listed": True}, headers=H)
    assert r.status_code in (400, 422)
    assert supervisor.cfg.sources.copy_wallets.wallets == [W]


@pytest.mark.asyncio
async def test_telegram_commands(tg):  # noqa: F811
    bot, fake = tg
    await bot.handle_update(msg(OWNER, f"/wallet add {W}"))
    assert bot.sup.cfg.sources.copy_wallets.wallets == [W] and bot.sup.cfg.sources.copy_wallets.paper
    await bot.handle_update(msg(OWNER, "/wallets"))
    assert W in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "/wallet add nope"))
    assert "not a Solana wallet" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, f"/wallet remove {W}"))
    assert bot.sup.cfg.sources.copy_wallets.wallets == []
