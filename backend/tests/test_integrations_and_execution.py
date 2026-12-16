from __future__ import annotations

import base64

import httpx
import pytest
from solders.hash import Hash
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.signature import Signature
from solders.system_program import TransferParams, transfer
from solders.transaction import VersionedTransaction

from app.engine.brokers import Fill, LiveBroker, PaperBroker
from app.engine.wallet import WalletSigner
from app.integrations.http import HealthRegistry, HttpClient, IntegrationError
from app.integrations.jupiter import JupiterClient
from app.integrations.solana_rpc import SolanaRpc
from app.schemas.config import TradingConfig
from tests.conftest import GOOD, FakeToken

CFG = TradingConfig()


# ---------------------------------------------------------------- http resilience
@pytest.mark.asyncio
async def test_http_retries_429_then_succeeds_and_tracks_health():
    n = {"c": 0}

    def h(req):
        n["c"] += 1
        return httpx.Response(429) if n["c"] < 3 else httpx.Response(200, json={"ok": 1})

    reg = HealthRegistry()
    c = HttpClient("x", "https://x.test", reg.get("x"), transport=httpx.MockTransport(h), backoff_base=0.001, max_retries=3)
    assert await c.get("/") == {"ok": 1}
    assert n["c"] == 3 and reg.get("x").status == "OK"


@pytest.mark.asyncio
async def test_http_gives_up_and_marks_down():
    reg = HealthRegistry()
    c = HttpClient("x", "https://x.test", reg.get("x"), transport=httpx.MockTransport(lambda r: httpx.Response(503)),
                   backoff_base=0.001, max_retries=1)
    for _ in range(3):
        with pytest.raises(IntegrationError):
            await c.get("/")
    assert reg.get("x").status == "DOWN"


@pytest.mark.asyncio
async def test_rpc_failover_to_second_endpoint():
    def h(req):
        if req.url.host == "rpc1.test":
            return httpx.Response(503)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": 42})

    reg = HealthRegistry()
    t = httpx.MockTransport(h)
    rpc = SolanaRpc([HttpClient(f"r{i}", u, reg.get("rpc"), transport=t, backoff_base=0.001, max_retries=0)
                     for i, u in enumerate(["https://rpc1.test", "https://rpc2.test"])])
    assert await rpc.get_block_height() == 42
    assert rpc._primary == 1


# ---------------------------------------------------------------- paper broker
@pytest.mark.asyncio
async def test_paper_buy_and_sell_use_quotes_and_model_costs(services, market):
    market.add(FakeToken(GOOD, "GOOD", price=0.001))
    pb: PaperBroker = services.paper_broker
    b = await pb.buy(GOOD, 6, 100.0, 0.001, 150.0, CFG)
    assert b.ok and b.signature.startswith("paper-") and b.tx_status == "SIMULATED"
    tokens = b.filled_out_raw / 1e6
    assert tokens < 100_000  # less than the frictionless 100k tokens (impact + extra slippage)
    assert b.fee_usd == pytest.approx(105_000 / 1e9 * 150)
    assert b.slippage_cost_usd > 0
    s = await pb.sell(GOOD, 6, b.filled_out_raw, 0.001, 150.0, CFG)
    assert s.ok and s.notional_usd < 100


@pytest.mark.asyncio
async def test_paper_buy_rejects_excess_price_impact(services, market):
    market.add(FakeToken(GOOD, "GOOD"))
    market.quote_impact = 0.10
    b = await services.paper_broker.buy(GOOD, 6, 100.0, 0.001, 150.0, CFG)
    assert not b.ok and "price impact" in b.error


@pytest.mark.asyncio
async def test_paper_failed_swap_when_quote_unavailable(services, market):
    market.add(FakeToken(GOOD, "GOOD"))
    market.fail.add("jupiter")
    b = await services.paper_broker.buy(GOOD, 6, 100.0, 0.001, 150.0, CFG)
    assert not b.ok and b.retryable and "quote failed" in b.error


# ---------------------------------------------------------------- executor idempotency
class CountingBroker:
    mode = "PAPER"

    def __init__(self, fills):
        self.fills = list(fills)
        self.calls = 0

    async def buy(self, *a, **k):
        self.calls += 1
        return self.fills.pop(0)

    sell = buy


@pytest.mark.asyncio
async def test_duplicate_execution_is_prevented(services, db):
    from app.db.models import Token

    async with db.session() as s:
        t = Token(mint=GOOD, symbol="G", decimals=6)
        s.add(t)
        await s.flush()
        tid = t.id
    ok = Fill(ok=True, side="BUY", in_amount_raw=1, filled_out_raw=10, notional_usd=1, fill_price_usd=0.1, signature="paper-1", tx_status="SIMULATED")
    br = CountingBroker([ok, ok])
    kw = dict(key="entry-proposal-1", side="BUY", token_id=tid, mint=GOOD, decimals=6, cfg=CFG, sol_price=150, mid_price=0.1, size_usd=1.0)
    oid, f1 = await services.executor.execute(br, **kw)
    oid2, f2 = await services.executor.execute(br, **kw)
    assert f1.ok and oid is not None
    assert oid2 is None and not f2.ok and f2.extra.get("duplicate")
    assert br.calls == 1


@pytest.mark.asyncio
async def test_executor_retries_only_provably_failed_attempts(services, db):
    from app.db.models import Order, Token

    async with db.session() as s:
        t = Token(mint=GOOD, symbol="G", decimals=6)
        s.add(t)
        await s.flush()
        tid = t.id
    kw = dict(side="BUY", token_id=tid, mint=GOOD, decimals=6, cfg=CFG, sol_price=150, mid_price=0.1, size_usd=1.0)
    fail = Fill(ok=False, side="BUY", error="quote failed", retryable=True)
    ok = Fill(ok=True, side="BUY", filled_out_raw=10, notional_usd=1, fill_price_usd=0.1, signature="paper-2", tx_status="SIMULATED")
    br = CountingBroker([fail, ok])
    oid, f = await services.executor.execute(br, key="k-retry", **kw)
    assert f.ok and br.calls == 2
    unknown = Fill(ok=False, side="BUY", error="timeout", retryable=True, tx_status="SUBMITTED", signature="sigX")
    br2 = CountingBroker([unknown, ok])
    oid2, f2 = await services.executor.execute(br2, key="k-unknown", **kw)
    assert not f2.ok and br2.calls == 1  # never blindly resubmit an unknown-outcome tx
    async with db.session() as s:
        assert (await s.get(Order, oid2)).status == "SUBMITTED"
        assert (await s.get(Order, oid)).attempts == 2


# ---------------------------------------------------------------- live broker safety
def _swap_tx(payer: Keypair, dest) -> str:  # noqa: ANN001
    ix = transfer(TransferParams(from_pubkey=payer.pubkey(), to_pubkey=dest, lamports=1000))
    msg = MessageV0.try_compile(payer.pubkey(), [ix], [], Hash.default())
    tx = VersionedTransaction.populate(msg, [Signature.default()])  # unsigned, as Jupiter returns it
    return base64.b64encode(bytes(tx)).decode()


class _FakeJup:
    def __init__(self, tx_b64):
        self.tx = tx_b64

    async def build_swap(self, q, user, prio):
        return {"swapTransaction": self.tx, "lastValidBlockHeight": 10, "prioritizationFeeLamports": 5000}


class _FakeRpc:
    def __init__(self, pre, post, err=None):
        self.pre, self.post, self.err = pre, post, err

    async def get_balance_lamports(self, pk):
        return self.pre

    async def simulate(self, tx, acct):
        return {"err": self.err, "accounts": [{"lamports": self.post}]}


@pytest.mark.asyncio
async def test_live_broker_refuses_foreign_fee_payer():
    me, other = Keypair(), Keypair()
    lb = LiveBroker(_FakeJup(_swap_tx(other, me.pubkey())), _FakeRpc(10**9, 10**9), WalletSigner(me))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="fee payer"):
        await lb._prepare({"inputMint": "So11111111111111111111111111111111111111112", "outputMint": GOOD}, 10**6)


@pytest.mark.asyncio
async def test_live_broker_refuses_excess_sol_loss_and_failed_simulation():
    me = Keypair()
    tx = _swap_tx(me, Keypair().pubkey())
    q = {"inputMint": "So11111111111111111111111111111111111111112", "outputMint": GOOD}
    lb = LiveBroker(_FakeJup(tx), _FakeRpc(10**9, 10**9 - 5 * 10**8), WalletSigner(me))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="exceeds allowed"):
        await lb._prepare(q, 10**6)
    lb2 = LiveBroker(_FakeJup(tx), _FakeRpc(10**9, 10**9, err={"InstructionError": [0, "x"]}), WalletSigner(me))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="simulation failed"):
        await lb2._prepare(q, 10**6)
    lb3 = LiveBroker(_FakeJup(tx), _FakeRpc(10**9, 10**9 - 1000), WalletSigner(me))  # type: ignore[arg-type]
    signed, lvbh, _ = await lb3._prepare(q, 10**6)
    assert lvbh == 10 and str(signed.message.account_keys[0]) == str(me.pubkey())
    assert signed.signatures[0] != Signature.default()


@pytest.mark.asyncio
async def test_live_buy_insufficient_balance():
    me = Keypair()
    lb = LiveBroker(None, _FakeRpc(1000, 1000), WalletSigner(me))  # type: ignore[arg-type]
    f = await lb.buy(GOOD, 6, 100.0, 0.001, 150.0, CFG)
    assert not f.ok and "insufficient SOL" in f.error
