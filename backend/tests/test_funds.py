"""Deposits & withdrawals: amount parsing, safety gates, two-step code, simulation check, ledger, deposit scan."""
from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from solders.keypair import Keypair
from solders.transaction import VersionedTransaction
from sqlalchemy import select

from app.agents.logger import LoggerAgent
from app.config import Settings
from app.db.models import FundTransfer, Position, Token
from app.engine.config_store import ConfigStore
from app.engine.funds import (
    BASE_FEE_LAMPORTS,
    WITHDRAW_CONFIRMATION_PHRASE,
    FundsError,
    FundsManager,
    incoming_sol_transfers,
    parse_amount_sol,
)
from app.engine.wallet import WalletError, WalletSigner
from app.integrations.solana_rpc import RpcError, RpcRejected

SOL = 1_000_000_000
DEST = str(Keypair().pubkey())
SENDER = str(Keypair().pubkey())


class FakeRpc:
    """Just enough of SolanaRpc for FundsManager. Records every broadcast tx."""

    def __init__(self, balance: int = 2 * SOL) -> None:
        self.balance = balance
        self.sent: list[str] = []
        self.sim_override: dict[str, Any] | None = None
        self.status: dict[str, Any] | None = {"confirmationStatus": "confirmed", "err": None}
        self.sigs: list[dict[str, Any]] = []
        self.txs: dict[str, dict[str, Any]] = {}
        self.block_height = 100

    async def get_balance_lamports(self, pubkey: str) -> int:
        return self.balance

    async def get_latest_blockhash(self) -> tuple[str, int]:
        return "11111111111111111111111111111111", 200

    async def simulate(self, tx_b64: str, account: str) -> dict[str, Any]:
        if self.sim_override is not None:
            return self.sim_override
        tx = VersionedTransaction.from_bytes(base64.b64decode(tx_b64))
        ix = tx.message.instructions[0]
        lamports = int.from_bytes(bytes(ix.data)[4:12], "little")  # system transfer: u32 tag + u64 lamports
        return {"err": None, "accounts": [{"lamports": self.balance - lamports - BASE_FEE_LAMPORTS}]}

    async def send(self, tx_b64: str) -> str:
        self.sent.append(tx_b64)
        return "sig"

    async def signature_status(self, sig: str) -> dict[str, Any] | None:
        return self.status

    async def get_block_height(self) -> int:
        return self.block_height

    async def get_signatures_for_address(self, address: str, limit: int = 25, *, before: str | None = None,
                                         until: str | None = None) -> list[dict[str, Any]]:
        """Like the RPC: newest first, starting below `before`, stopping at `until` (exclusive), at most `limit`."""
        names = [x["signature"] for x in self.sigs]
        lo = names.index(before) + 1 if before in names else 0
        hi = names.index(until) if until in names else len(names)
        return self.sigs[lo:hi][:limit]

    async def get_transaction(self, sig: str) -> dict[str, Any] | None:
        return self.txs.get(sig)


@pytest.fixture
def wallet_file(tmp_path):
    p = tmp_path / "w.json"
    WalletSigner.generate_file(str(p))
    return p


@pytest_asyncio.fixture
async def funds(db, wallet_file, tmp_path):
    st = Settings(_env_file=None, database_url="sqlite+aiosqlite:///x", api_key="k" * 40, wallet_keypair_path=str(wallet_file), withdraw_address=DEST)
    f = FundsManager(st, db, FakeRpc(), LoggerAgent(db), ConfigStore(db))
    f.poll_s = 0.001
    f.confirm_timeout_s = 0.2
    return f


# ---------------------------------------------------------------- pure helpers
def test_parse_amount_is_exact_decimal():
    assert parse_amount_sol("0.5") == 500_000_000
    assert parse_amount_sol("1") == SOL
    assert parse_amount_sol("0.000000001") == 1
    assert parse_amount_sol("ALL") is None and parse_amount_sol(" all ") is None
    for bad in ("0", "-1", "abc", "", "1e3x", "nan", "inf", "0.0000000001"):
        with pytest.raises(FundsError):
            parse_amount_sol(bad)


def test_incoming_transfers_only_counts_real_deposits():
    addr = "ME"

    def tx(src: str, dst: str, lamports: int, err: Any = None) -> dict[str, Any]:
        return {"meta": {"err": err, "innerInstructions": []},
                "transaction": {"message": {"instructions": [{"program": "system", "parsed": {"type": "transfer", "info": {"source": src, "destination": dst, "lamports": lamports}}}]}}}

    assert incoming_sol_transfers(tx("X", "ME", 5), addr) == [("X", 5)]
    assert incoming_sol_transfers(tx("ME", "X", 5), addr) == []  # our own outgoing transfer
    assert incoming_sol_transfers(tx("X", "ME", 5, err={"InstructionError": 1}), addr) == []  # failed tx
    assert incoming_sol_transfers(tx("X", "OTHER", 5), addr) == []
    inner = {"meta": {"err": None, "innerInstructions": [{"instructions": tx("X", "ME", 7)["transaction"]["message"]["instructions"]}]}, "transaction": {"message": {"instructions": []}}}
    assert incoming_sol_transfers(inner, addr) == [("X", 7)]


def test_generate_wallet_never_overwrites(tmp_path):
    p = tmp_path / "sub" / "w.json"
    addr = WalletSigner.generate_file(str(p))
    assert addr == str(WalletSigner.from_file(str(p)).pubkey)
    with pytest.raises(WalletError):
        WalletSigner.generate_file(str(p))


def test_withdraw_address_must_be_valid():
    with pytest.raises(ValueError):
        Settings(_env_file=None, api_key="k" * 40, withdraw_address="not-an-address")


# ---------------------------------------------------------------- withdrawals
@pytest.mark.asyncio
async def test_withdraw_requires_whitelist_and_wallet(db, wallet_file):
    st = Settings(_env_file=None, api_key="k" * 40, wallet_keypair_path=str(wallet_file))  # no WITHDRAW_ADDRESS
    f = FundsManager(st, db, FakeRpc(), LoggerAgent(db), ConfigStore(db))
    with pytest.raises(FundsError, match="WITHDRAW_ADDRESS"):
        await f.request_withdrawal(SOL)
    st2 = Settings(_env_file=None, api_key="k" * 40, withdraw_address=DEST)  # no wallet
    with pytest.raises(FundsError):
        await FundsManager(st2, db, FakeRpc(), LoggerAgent(db), ConfigStore(db)).request_withdrawal(SOL)


@pytest.mark.asyncio
async def test_withdraw_to_own_wallet_is_refused(db, wallet_file):
    own = str(WalletSigner.from_file(str(wallet_file)).pubkey)
    st = Settings(_env_file=None, api_key="k" * 40, wallet_keypair_path=str(wallet_file), withdraw_address=own)
    with pytest.raises(FundsError, match="غير عنوان"):
        await FundsManager(st, db, FakeRpc(), LoggerAgent(db), ConfigStore(db)).request_withdrawal(SOL)


@pytest.mark.asyncio
async def test_two_step_withdrawal_sends_exactly_the_requested_amount_to_the_whitelist(funds, db):
    req = await funds.request_withdrawal(SOL // 2)
    assert req["destination"] == DEST and len(req["code"]) == 6
    assert funds.rpc.sent == []  # nothing moves before confirmation
    res = await funds.confirm_withdrawal(req["code"])
    assert res["status"] == "CONFIRMED" and res["destination"] == DEST
    tx = VersionedTransaction.from_bytes(base64.b64decode(funds.rpc.sent[0]))
    keys = [str(k) for k in tx.message.account_keys]
    assert DEST in keys and len(tx.message.instructions) == 1  # a single transfer, nothing else
    assert int.from_bytes(bytes(tx.message.instructions[0].data)[4:12], "little") == SOL // 2
    async with db.session() as s:
        row = (await s.execute(select(FundTransfer))).scalar_one()
    assert (row.kind, row.status, row.amount_lamports, row.counterparty, row.signature) == ("WITHDRAW", "CONFIRMED", SOL // 2, DEST, str(tx.signatures[0]))
    with pytest.raises(FundsError):  # code is single-use
        await funds.confirm_withdrawal(req["code"])


@pytest.mark.asyncio
async def test_wrong_code_three_times_cancels(funds):
    req = await funds.request_withdrawal(SOL // 2)
    wrong = "000000" if req["code"] != "000000" else "111111"
    for _ in range(2):
        with pytest.raises(FundsError, match="غلط"):
            await funds.confirm_withdrawal(wrong)
    with pytest.raises(FundsError, match="اتلغى"):
        await funds.confirm_withdrawal(wrong)
    with pytest.raises(FundsError, match="مفيش طلب"):
        await funds.confirm_withdrawal(req["code"])  # even the right code no longer works
    assert funds.rpc.sent == []


@pytest.mark.asyncio
async def test_expired_code_is_rejected(funds, monkeypatch):
    req = await funds.request_withdrawal(SOL // 2)
    funds._pending.expires_at -= 1000
    with pytest.raises(FundsError, match="انتهت"):
        await funds.confirm_withdrawal(req["code"])


@pytest.mark.asyncio
async def test_withdraw_all_empties_the_wallet_when_no_positions(funds):
    res = await funds.withdraw_with_phrase(None, WITHDRAW_CONFIRMATION_PHRASE)
    assert res["status"] == "CONFIRMED"
    assert res["amount_sol"] == pytest.approx((2 * SOL - BASE_FEE_LAMPORTS) / SOL)


@pytest.mark.asyncio
async def test_open_live_positions_keep_a_reserve(funds, db):
    async with db.session() as s:
        tok = Token(mint="Mint1111111111111111111111111111111111pump")
        s.add(tok)
        await s.flush()
        s.add(Position(token_id=tok.id, mode="LIVE", status="OPEN", qty_raw="1", decimals=6, entry_price_usd=1, cost_usd=1, high_water_price_usd=1, stop_loss_price_usd=0.5))
    ov = await funds.overview()
    assert ov["open_live_positions"] == 1 and ov["reserve_sol"] > 0
    assert ov["withdrawable_sol"] < ov["balance_sol"] - ov["reserve_sol"] + 1e-9
    with pytest.raises(FundsError, match="المتاح للسحب"):
        await funds.request_withdrawal(2 * SOL)  # more than balance minus reserve
    res = await funds.withdraw_with_phrase(None, WITHDRAW_CONFIRMATION_PHRASE)  # "all" leaves the reserve behind
    left = 2 * SOL - int(res["amount_sol"] * SOL) - BASE_FEE_LAMPORTS
    assert left >= int(ov["reserve_sol"] * SOL) - 1


@pytest.mark.asyncio
async def test_limits_dust_and_minimum(funds):
    with pytest.raises(FundsError, match="أقل مبلغ"):
        await funds.request_withdrawal(10)
    with pytest.raises(FundsError, match="هيسيب"):  # would leave a tiny non-rent-exempt remainder
        await funds.request_withdrawal(2 * SOL - BASE_FEE_LAMPORTS - 100_000)


@pytest.mark.asyncio
async def test_phrase_is_required_on_api_path(funds):
    with pytest.raises(PermissionError):
        await funds.withdraw_with_phrase(SOL // 2, "yes")
    assert funds.rpc.sent == []


@pytest.mark.asyncio
async def test_simulation_mismatch_aborts_before_broadcast(funds):
    funds.rpc.sim_override = {"err": None, "accounts": [{"lamports": 0}]}  # simulation says more leaves the wallet than requested
    with pytest.raises(FundsError, match="SAFETY"):
        await funds.withdraw_with_phrase(SOL // 2, WITHDRAW_CONFIRMATION_PHRASE)
    assert funds.rpc.sent == []
    funds.rpc.sim_override = {"err": {"InstructionError": [0, "Custom"]}, "accounts": []}
    with pytest.raises(FundsError, match="فشلت"):
        await funds.withdraw_with_phrase(SOL // 2, WITHDRAW_CONFIRMATION_PHRASE)
    assert funds.rpc.sent == []


@pytest.mark.asyncio
async def test_on_chain_failure_is_recorded_as_failed(funds, db):
    funds.rpc.status = {"confirmationStatus": "confirmed", "err": {"InstructionError": [0, "x"]}}
    res = await funds.withdraw_with_phrase(SOL // 2, WITHDRAW_CONFIRMATION_PHRASE)
    assert res["status"] == "FAILED"
    async with db.session() as s:
        assert (await s.execute(select(FundTransfer))).scalar_one().status == "FAILED"


@pytest.mark.asyncio
async def test_timeout_leaves_submitted_then_reconcile_settles_it(funds, db):
    funds.rpc.status = None  # never seen on chain
    funds.rpc.block_height = 100  # blockhash (lvbh=200) still valid → stays SUBMITTED
    res = await funds.withdraw_with_phrase(SOL // 2, WITHDRAW_CONFIRMATION_PHRASE)
    assert res["status"] == "SUBMITTED"
    assert await funds.reconcile() == 0  # too young to expire
    funds.rpc.status = {"confirmationStatus": "finalized", "err": None}  # it landed after all
    assert await funds.reconcile() == 1
    async with db.session() as s:
        assert (await s.execute(select(FundTransfer))).scalar_one().status == "CONFIRMED"


@pytest.mark.asyncio
async def test_a_lost_answer_is_not_reported_as_a_failed_withdrawal(funds, monkeypatch):
    seen = iter([None, None])  # not visible at first, then confirmed

    async def lost(raw):
        raise RpcError("timeout")

    async def status(sig):
        return next(seen, {"confirmationStatus": "confirmed", "err": None})
    monkeypatch.setattr(funds.rpc, "send", lost)
    monkeypatch.setattr(funds.rpc, "signature_status", status)
    assert (await funds.withdraw_with_phrase(SOL // 2, WITHDRAW_CONFIRMATION_PHRASE))["status"] == "CONFIRMED"


@pytest.mark.asyncio
async def test_a_refused_withdrawal_failed(funds, monkeypatch):
    async def refused(raw):
        raise RpcRejected("simulation failed")
    funds.rpc.status = None
    monkeypatch.setattr(funds.rpc, "send", refused)
    assert (await funds.withdraw_with_phrase(SOL // 2, WITHDRAW_CONFIRMATION_PHRASE))["status"] == "FAILED"


@pytest.mark.asyncio
async def test_a_withdrawal_that_lands_in_the_last_block_is_not_called_expired(funds, monkeypatch):
    seen = iter([None])  # not visible on the first look; confirmed on the look after the deadline

    async def status(sig):
        return next(seen, {"confirmationStatus": "confirmed", "err": None})
    monkeypatch.setattr(funds.rpc, "signature_status", status)
    funds.rpc.block_height = 10_000
    assert (await funds.withdraw_with_phrase(SOL // 2, WITHDRAW_CONFIRMATION_PHRASE))["status"] == "CONFIRMED"


@pytest.mark.asyncio
async def test_expired_blockhash_is_reported(funds):
    funds.rpc.status = None
    funds.rpc.block_height = 10_000  # past lastValidBlockHeight
    res = await funds.withdraw_with_phrase(SOL // 2, WITHDRAW_CONFIRMATION_PHRASE)
    assert res["status"] == "EXPIRED"


@pytest.mark.asyncio
async def test_old_submitted_withdrawal_that_never_landed_expires(funds, db):
    funds.rpc.status = None
    async with db.session() as s:
        s.add(FundTransfer(kind="WITHDRAW", status="SUBMITTED", amount_lamports=1, counterparty=DEST, signature="old", created_at=datetime.now(UTC) - timedelta(minutes=10)))
    assert await funds.reconcile() == 1
    async with db.session() as s:
        assert (await s.execute(select(FundTransfer))).scalar_one().status == "EXPIRED"


# ---------------------------------------------------------------- deposits
@pytest.mark.asyncio
async def test_deposit_is_detected_once_and_notified(funds, db):
    addr = funds.address
    now = int(datetime.now(UTC).timestamp())
    funds.rpc.sigs = [{"signature": "dep1", "err": None, "blockTime": now}, {"signature": "bad", "err": {"x": 1}, "blockTime": now}]
    funds.rpc.txs = {"dep1": {"meta": {"err": None, "innerInstructions": []}, "transaction": {"message": {"instructions": [
        {"program": "system", "parsed": {"type": "transfer", "info": {"source": SENDER, "destination": addr, "lamports": 3 * SOL}}}]}}}}
    alerts: list[str] = []
    funds.notify = alerts.append
    assert await funds.scan_deposits() == 1
    assert await funds.scan_deposits() == 0  # idempotent
    funds._seen.clear()
    assert await funds.scan_deposits() == 0  # and survives a restart (signature is unique in the DB)
    async with db.session() as s:
        row = (await s.execute(select(FundTransfer))).scalar_one()
    assert (row.kind, row.status, row.amount_lamports, row.counterparty) == ("DEPOSIT", "CONFIRMED", 3 * SOL, SENDER)
    assert len(alerts) == 1 and "3.000000" in alerts[0]


@pytest.mark.asyncio
async def test_old_history_is_recorded_but_not_announced(funds):
    old = int((datetime.now(UTC) - timedelta(days=3)).timestamp())
    funds.rpc.sigs = [{"signature": "dep0", "err": None, "blockTime": old}]
    funds.rpc.txs = {"dep0": {"meta": {"err": None, "innerInstructions": []}, "transaction": {"message": {"instructions": [
        {"program": "system", "parsed": {"type": "transfer", "info": {"source": SENDER, "destination": funds.address, "lamports": SOL}}}]}}}}
    alerts: list[str] = []
    funds.notify = alerts.append
    assert await funds.scan_deposits() == 1 and alerts == []


@pytest.mark.asyncio
async def test_non_deposit_transactions_and_unindexed_txs_are_ignored(funds):
    funds.rpc.sigs = [{"signature": "swap", "err": None, "blockTime": 1}, {"signature": "pending", "err": None, "blockTime": 1}]
    funds.rpc.txs = {"swap": {"meta": {"err": None, "innerInstructions": []}, "transaction": {"message": {"instructions": []}}}}  # 'pending' not indexed yet
    assert await funds.scan_deposits() == 0
    assert "pending" not in funds._seen  # retried next scan


@pytest.mark.asyncio
async def test_overview_without_wallet_is_graceful(db):
    f = FundsManager(Settings(_env_file=None, api_key="k" * 40), db, FakeRpc(), LoggerAgent(db), ConfigStore(db))
    ov = await f.overview()
    assert ov["wallet_configured"] is False and ov["address"] is None and ov["balance_sol"] is None
    assert await f.scan_deposits() == 0


# ---------------------------------------------------------------- risk accounting: transfers are not P&L
@pytest.mark.asyncio
async def test_withdrawal_does_not_trip_the_daily_drawdown_guard(db):
    from app.db.models import PortfolioSnapshot
    from app.engine.portfolio import day_start, portfolio_state

    ds = day_start()
    price = 100.0  # USD per SOL
    async with db.session() as s:
        s.add(PortfolioSnapshot(mode="LIVE", cash_usd=1000, positions_value_usd=0, equity_usd=1000, realized_pnl_usd=0, unrealized_pnl_usd=0,
                                open_positions=0, created_at=ds - timedelta(minutes=5)))
        s.add(FundTransfer(kind="WITHDRAW", status="CONFIRMED", amount_lamports=5 * SOL - BASE_FEE_LAMPORTS, fee_lamports=BASE_FEE_LAMPORTS,
                           counterparty=DEST, signature="w1", created_at=datetime.now(UTC)))
    async with db.session() as s:
        # equity fell from $1000 to $500 only because 5 SOL ($500) was withdrawn
        pf, _ = await portfolio_state(s, "LIVE", 500.0, 10, sol_price_usd=price)
        assert pf.daily_drawdown_pct == pytest.approx(0, abs=0.01)
        # without the adjustment this would be a false 50% "loss"
        naive, _ = await portfolio_state(s, "LIVE", 500.0, 10)
        assert naive.daily_drawdown_pct == pytest.approx(50, abs=0.01)
        # a REAL loss on top of the withdrawal is still detected
        real, _ = await portfolio_state(s, "LIVE", 450.0, 10, sol_price_usd=price)
        assert real.daily_drawdown_pct == pytest.approx(10, abs=0.01)


@pytest.mark.asyncio
async def test_deposit_does_not_hide_a_real_loss(db):
    from app.db.models import PortfolioSnapshot
    from app.engine.portfolio import day_start, portfolio_state

    ds = day_start()
    async with db.session() as s:
        s.add(PortfolioSnapshot(mode="LIVE", cash_usd=1000, positions_value_usd=0, equity_usd=1000, realized_pnl_usd=0, unrealized_pnl_usd=0,
                                open_positions=0, created_at=ds - timedelta(minutes=5)))
        s.add(FundTransfer(kind="DEPOSIT", status="CONFIRMED", amount_lamports=10 * SOL, counterparty=SENDER, signature="d9", block_time=datetime.now(UTC)))
    async with db.session() as s:
        # deposited $1000 and lost $300 of the total $2000 → equity $1700
        pf, _ = await portfolio_state(s, "LIVE", 1700.0, 10, sol_price_usd=100.0)
        assert pf.daily_drawdown_pct == pytest.approx(15, abs=0.01)  # 300 / 2000, not hidden by the deposit


@pytest.mark.asyncio
async def test_paper_mode_ignores_transfers(db):
    from app.engine.portfolio import portfolio_state

    async with db.session() as s:
        s.add(FundTransfer(kind="DEPOSIT", status="CONFIRMED", amount_lamports=10 * SOL, counterparty=SENDER, signature="d8", block_time=datetime.now(UTC)))
    async with db.session() as s:
        pf, _ = await portfolio_state(s, "PAPER", 1000.0, 10, sol_price_usd=100.0)
        assert pf.daily_drawdown_pct == 0 and pf.day_start_equity_usd == 1000.0


def _transfer_tx(addr: str, lamports: int) -> dict[str, Any]:
    return {"meta": {"err": None, "innerInstructions": []}, "transaction": {"message": {"instructions": [
        {"program": "system", "parsed": {"type": "transfer", "info": {"source": SENDER, "destination": addr, "lamports": lamports}}}]}}}


def _swap_tx() -> dict[str, Any]:
    return {"meta": {"err": None, "innerInstructions": []}, "transaction": {"message": {"instructions": []}}}


@pytest.mark.asyncio
async def test_deposit_buried_under_more_than_25_transactions_is_still_found(funds):
    funds.rpc.sigs = [{"signature": "start", "err": None, "blockTime": 1}]
    funds.rpc.txs = {"start": _swap_tx()}
    assert await funds.scan_deposits() == 0  # first scan sets the cursor
    swaps = [{"signature": f"swap{i}", "err": None, "blockTime": 2} for i in range(40)]
    funds.rpc.sigs = [*swaps, {"signature": "dep", "err": None, "blockTime": 2}, *funds.rpc.sigs]  # newest first
    funds.rpc.txs.update({x["signature"]: _swap_tx() for x in swaps})
    funds.rpc.txs["dep"] = _transfer_tx(funds.address, SOL)
    assert await funds.scan_deposits() == 1
    assert funds.config.runtime["deposit_scan_cursor"] == "swap0"


@pytest.mark.asyncio
async def test_backlog_longer_than_one_scan_is_finished_on_the_next_scans(funds):
    funds.DEPOSIT_PAGE, funds.DEPOSIT_MAX_PAGES = 5, 2  # 10 signatures per scan
    funds.rpc.sigs = [{"signature": "start", "err": None, "blockTime": 1}]
    funds.rpc.txs = {"start": _swap_tx()}
    await funds.scan_deposits()
    swaps = [{"signature": f"swap{i}", "err": None, "blockTime": 2} for i in range(23)]
    funds.rpc.sigs = [*swaps, {"signature": "dep", "err": None, "blockTime": 2}, *funds.rpc.sigs]
    funds.rpc.txs.update({x["signature"]: _swap_tx() for x in swaps})
    funds.rpc.txs["dep"] = _transfer_tx(funds.address, SOL)
    found = 0
    for _ in range(4):
        found += await funds.scan_deposits()
    assert found == 1  # the deposit next to the old cursor was reached through the backfill window
    assert funds.config.runtime["deposit_scan_backfill"] == []
