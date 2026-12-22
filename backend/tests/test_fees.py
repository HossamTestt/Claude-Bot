"""Priority fee and Jito tip: what a real transaction may pay, how it is sent, and what counts as the price. Nothing here reaches a network."""
from __future__ import annotations

import asyncio
import base64

import httpx
import pytest
from pydantic import ValidationError
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.hash import Hash
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.system_program import TransferParams, transfer
from solders.transaction import VersionedTransaction

from app.db.models import Token
from app.engine.brokers import Fees, Fill, LiveBroker, PaperBroker, fees_for, swap_cost_lamports, validate_fees
from app.engine.wallet import WalletSigner
from app.integrations.http import HealthRegistry, HttpClient
from app.integrations.jito import TIP_ACCOUNTS, JitoClient
from app.integrations.jupiter import JupiterClient
from app.integrations.solana_rpc import RpcError, RpcRejected, SolanaRpc
from app.schemas.config import SettingsMode, TradingConfig, effective_config
from tests.conftest import GOOD

TIP_TO = sorted(TIP_ACCOUNTS)[0]
ME = Keypair()
CFG = TradingConfig(min_sol_reserve=0.01, max_price_impact_pct=50)
SOL = 1_000_000_000


def make_tx(units: int = 200_000, price: int = 0, tip: int = 0, tip_to: str = TIP_TO) -> VersionedTransaction:
    ixs = [set_compute_unit_limit(units)]
    if price:
        ixs.append(set_compute_unit_price(price))
    if tip:
        ixs.append(transfer(TransferParams(from_pubkey=ME.pubkey(), to_pubkey=Pubkey.from_string(tip_to), lamports=tip)))
    return VersionedTransaction.populate(MessageV0.try_compile(ME.pubkey(), ixs, [], Hash.default()), [Signature.default()])


# ---------------------------------------------------------------- settings
def test_the_tip_is_for_buys_and_replaces_the_priority_fee():
    cfg = TradingConfig(jito_tip_sol=0.001, max_priority_fee_sol=0.002, priority_level="veryHigh")
    assert fees_for(cfg, "BUY") == Fees(0, "veryHigh", 1_000_000)
    assert fees_for(cfg, "SELL") == Fees(2_000_000, "veryHigh", 0)
    assert fees_for(TradingConfig(), "BUY") == Fees(200_000, "high", 0)  # as before these settings existed


def test_limits_and_basic_mode():
    for bad in ({"jito_tip_sol": 0.0000001}, {"jito_tip_sol": 0.03}, {"max_priority_fee_sol": 0.03}, {"priority_level": "max"}):
        with pytest.raises(ValidationError):
            TradingConfig(**bad)
    basic = effective_config(TradingConfig(settings_mode=SettingsMode.BASIC, jito_tip_sol=0.01, max_priority_fee_sol=0.01))
    assert (basic.jito_tip_sol, basic.max_priority_fee_sol) == (0, 0.0002)


def test_paper_costs_include_the_fees():
    assert swap_cost_lamports(TradingConfig(), "BUY") == swap_cost_lamports(TradingConfig(), "SELL") == 105_000
    cfg = TradingConfig(jito_tip_sol=0.001, max_priority_fee_sol=0.0012)
    assert swap_cost_lamports(cfg, "BUY") == 1_105_000
    assert swap_cost_lamports(cfg, "SELL") == 105_000 + 500_000


@pytest.mark.asyncio
async def test_a_paper_buy_pays_the_tip():
    class Jup:
        async def quote(self, a, b, amount, slip):
            return {"outAmount": str(10**6)}
    cfg = TradingConfig(jito_tip_sol=0.001, max_price_impact_pct=50)
    f = await PaperBroker(Jup()).buy(GOOD, 6, 1.0, 1.0, 100.0, cfg)
    assert f.ok and f.fee_usd == pytest.approx(0.001105 * 100)


# ---------------------------------------------------------------- the transaction itself is checked, not the API's word for it
def test_fees_in_the_transaction_must_be_ours():
    validate_fees(make_tx(price=1_000_000), Fees(200_000))  # 200k units at 1 lamport each
    validate_fees(make_tx(tip=5000), Fees(0, tip_lamports=5000))
    with pytest.raises(RuntimeError, match="priority fee"):
        validate_fees(make_tx(price=1_000_010), Fees(200_000))
    with pytest.raises(RuntimeError, match="priority fee"):
        validate_fees(make_tx(price=10, tip=5000), Fees(0, tip_lamports=5000))
    for tx, fees in ((make_tx(tip=5001), Fees(0, tip_lamports=5000)), (make_tx(tip=5000), Fees()), (make_tx(), Fees(0, tip_lamports=5000)),
                     (make_tx(tip=5000, tip_to=str(Pubkey.new_unique())), Fees(0, tip_lamports=5000))):
        with pytest.raises(RuntimeError, match="Jito tip"):
            validate_fees(tx, fees)


@pytest.mark.asyncio
async def test_what_jupiter_is_asked_for():
    sent = []

    class Http:
        async def post(self, path, json):
            sent.append(json["prioritizationFeeLamports"])
    j = JupiterClient(Http())
    await j.build_swap({}, "w", 0, "high", 7000)
    await j.build_swap({}, "w", 300, "medium")
    await j.build_swap({}, "w", 0)
    assert sent == [{"jitoTipLamports": 7000}, {"priorityLevelWithMaxLamports": {"maxLamports": 300, "priorityLevel": "medium"}}, 0]


# ---------------------------------------------------------------- sending
class Chain:
    """RPC and Jito in one: `lands_after` = number of status checks before the transaction shows up (None: never)."""

    def __init__(self, errors=(), lands_after: int | None = 1, height: int = 1, tip: int = 0) -> None:
        self.errors, self.lands_after, self.height, self.tip = list(errors), lands_after, height, tip
        self.sent: list[tuple[str, str]] = []
        self.checks = 0
        self.balance = 10 * SOL
        self.jito = type("J", (), {"send": lambda _s, raw: self._send("jito", raw)})()

    async def _send(self, via, raw):
        self.sent.append((via, raw))
        if self.errors:
            raise self.errors.pop(0)

    async def send(self, raw):
        await self._send("rpc", raw)

    async def signature_status(self, sig):
        self.checks += 1
        return {"err": None, "confirmationStatus": "confirmed"} if self.lands_after is not None and self.checks > self.lands_after else None

    async def get_block_height(self):
        return self.height

    async def get_balance_lamports(self, pk):
        return self.balance

    async def get_token_balance_raw(self, owner, mint):
        return 10**9

    async def simulate(self, tx, acct):
        return {"err": None, "accounts": [{"lamports": self.balance - 1000}]}

    async def quote(self, a, b, amount, slip):
        return {"inputMint": a, "outputMint": b, "inAmount": str(amount), "outAmount": str(10**9), "otherAmountThreshold": str(10**9), "slippageBps": slip}

    async def build_swap(self, q, user, prio, level="high", tip=0):
        self.asked = (prio, level, tip)
        return {"swapTransaction": base64.b64encode(bytes(make_tx(tip=tip))).decode(), "lastValidBlockHeight": 100}

    async def get_transaction(self, sig):
        """1 SOL in, 1000 coins out: 5000 lamports network fee, the tip, and rent for a new coin account."""
        me, rent = str(ME.pubkey()), 2_039_280
        return {"meta": {"err": None, "fee": 5000, "preBalances": [10 * SOL, 0, 5], "postBalances": [9 * SOL - 5000 - rent - self.tip, rent, 5 + self.tip],
                         "preTokenBalances": [], "postTokenBalances": [{"accountIndex": 1, "owner": me, "mint": GOOD, "uiTokenAmount": {"amount": str(10**9)}}]},
                "transaction": {"message": {"accountKeys": [{"pubkey": me}, {"pubkey": "ata"}, {"pubkey": TIP_TO}], "instructions": [
                    {"programId": "JUP", "accounts": [], "data": ""},
                    {"program": "system", "parsed": {"type": "transfer", "info": {"source": me, "destination": "ata", "lamports": SOL}}},
                    {"program": "system", "parsed": {"type": "transfer", "info": {"source": me, "destination": TIP_TO, "lamports": self.tip}}}]}}}


def broker(ch: Chain) -> LiveBroker:
    return LiveBroker(ch, ch, WalletSigner(ME), ch.jito, poll_s=0, confirm_timeout_s=2)


async def buy(ch: Chain, **cfg) -> Fill:
    return await broker(ch).buy(GOOD, 6, 100.0, 0.1, 100.0, CFG.model_copy(update=cfg))


@pytest.mark.asyncio
async def test_a_tipped_buy_goes_to_jito_only_and_a_sell_never_does():
    ch = Chain(tip=1_000_000)
    f = await buy(ch, jito_tip_sol=0.001)
    assert f.ok, f.error
    assert ch.asked == (0, "high", 1_000_000) and {v for v, _ in ch.sent} == {"jito"}
    ch = Chain()
    await broker(ch).sell(GOOD, 6, 10**9, 0.1, 100.0, CFG.model_copy(update={"jito_tip_sol": 0.001}))
    assert ch.asked == (200_000, "high", 0) and {v for v, _ in ch.sent} == {"rpc"}


@pytest.mark.asyncio
async def test_fees_tip_and_rent_are_costs_not_part_of_the_price():
    f = await buy(Chain(tip=1_000_000), jito_tip_sol=0.001)
    assert f.fill_price_usd == pytest.approx(0.1)  # 1 SOL at $100 for 1000 coins
    assert f.fee_lamports == 5000 + 1_000_000 + 2_039_280


@pytest.mark.asyncio
async def test_a_refused_transaction_failed_and_may_be_tried_again():
    f = await buy(Chain([RpcRejected("simulation failed")], lands_after=None))
    assert (f.tx_status, f.retryable) == ("FAILED", True)


@pytest.mark.parametrize("cfg", [{}, {"jito_tip_sol": 0.001}])
@pytest.mark.asyncio
async def test_a_lost_answer_is_not_a_failure(cfg):
    ch = Chain([RpcError("timeout")], lands_after=2, tip=1_000_000 if cfg else 0)
    f = await buy(ch, **cfg)
    assert f.ok and f.tx_status == "CONFIRMED"  # before: "failed", and bought a second time


@pytest.mark.asyncio
async def test_the_same_transaction_is_sent_again_until_it_expires():
    ch = Chain(lands_after=9)
    assert (await buy(ch)).ok
    assert len(ch.sent) > 2 and len(set(ch.sent)) == 1
    ch = Chain(lands_after=None, height=101)
    f = await buy(ch)
    assert (f.tx_status, f.retryable) == ("EXPIRED", True)
    f = await buy(Chain(lands_after=None))
    assert (f.tx_status, f.retryable) == ("SUBMITTED", False)  # unknown: never retried


@pytest.mark.asyncio
async def test_landed_in_the_last_block_is_not_expired():
    assert (await buy(Chain(lands_after=1, height=101))).tx_status == "CONFIRMED"


@pytest.mark.asyncio
async def test_a_balance_that_moves_during_the_simulation_stops_the_buy():
    ch = Chain()

    async def simulate(tx, acct):
        ch.balance += SOL  # a sell landed
        return {"err": None, "accounts": [{"lamports": ch.balance - 5 * SOL}]}
    ch.simulate = simulate
    f = await buy(ch)
    assert "balance changed" in f.error and f.retryable and ch.sent == []


@pytest.mark.asyncio
async def test_no_tip_without_jito():
    ch = Chain()
    f = await LiveBroker(ch, ch, WalletSigner(ME)).buy(GOOD, 6, 100.0, 0.1, 100.0, CFG.model_copy(update={"jito_tip_sol": 0.001}))
    assert "Jito is not available" in f.error and ch.sent == []


# ---------------------------------------------------------------- what an answer means
def http(name: str, answer) -> HttpClient:
    def handle(req):
        if isinstance(answer, Exception):
            raise answer
        return answer
    return HttpClient(name, "https://x", HealthRegistry().get(name), max_retries=0, rate_per_sec=1000, transport=httpx.MockTransport(handle))


def js(body, status=200):
    return httpx.Response(status, json=body)


@pytest.mark.parametrize(("answer", "error"), [
    (js({"result": "sig"}), None), (js({"error": {"code": -32600, "message": "bad"}}), RpcRejected), (js({}, 429), RpcRejected), (js({}, 400), RpcRejected),
    (js({"error": {"message": "Transaction already processed"}}), RpcError), (js({}, 503), RpcError), (httpx.ReadTimeout("slow"), RpcError),
])
@pytest.mark.asyncio
async def test_jito_answers(answer, error):
    c = JitoClient(http("jito", answer))
    if error is None:
        return None if await c.send("dHg=") == "sig" else pytest.fail("wrong signature")
    with pytest.raises(RpcError) as e:
        await c.send("dHg=")
    assert type(e.value) is error


@pytest.mark.parametrize(("answers", "error"), [
    ([js({"error": {"code": -32002, "message": "simulation failed"}})], RpcRejected),
    ([js({"error": {"code": -32002, "message": "This transaction has already been processed"}})], RpcError),
    ([httpx.ReadTimeout("slow"), js({"error": {"code": -32002, "message": "simulation failed"}})], RpcError),  # the first node may have sent it
    ([httpx.ReadTimeout("slow")], RpcError),
])
@pytest.mark.asyncio
async def test_rpc_answers(answers, error):
    with pytest.raises(RpcError) as e:
        await SolanaRpc([http(f"r{i}", a) for i, a in enumerate(answers)]).send("dHg=")
    assert type(e.value) is error


# ---------------------------------------------------------------- a slow buy never holds up a stop-loss
@pytest.mark.asyncio
async def test_a_sell_does_not_wait_for_a_buy(services, db):
    async with db.session() as s:
        t = Token(mint=GOOD, symbol="G", decimals=6)
        s.add(t)
        await s.flush()
        tid = t.id
    release = asyncio.Event()

    class B:
        mode = "PAPER"

        async def buy(self, *a):
            await release.wait()
            return Fill(ok=True, side="BUY")

        async def sell(self, *a):
            return Fill(ok=True, side="SELL")
    kw = dict(token_id=tid, mint=GOOD, decimals=6, cfg=CFG, sol_price=100, mid_price=0.1)
    slow = asyncio.create_task(services.executor.execute(B(), key="b", side="BUY", size_usd=1.0, **kw))
    await asyncio.sleep(0.05)
    _, f = await asyncio.wait_for(services.executor.execute(B(), key="s", side="SELL", qty_raw=1, **kw), 5)
    assert f.ok and not slow.done()
    release.set()
    assert (await slow)[1].ok
