"""Deposits & withdrawals for the dedicated trading wallet (native SOL, Solana mainnet).

Model: the bot owns ONE dedicated wallet (the keypair at WALLET_KEYPAIR_PATH). It is NOT your Phantom
wallet and never touches its seed phrase.

- DEPOSIT   — you send SOL from anywhere (Phantom, exchange, ...) to the bot's public address.
              The bot detects incoming transfers on-chain and records them in `fund_transfers`.
- WITHDRAW  — SOL can only ever be sent to WITHDRAW_ADDRESS from the server environment (your own
              wallet). There is no way to choose another destination through the API or Telegram.

Safety controls (see also SECURITY_PLAN.md):
  1. fixed destination (env whitelist); a destination equal to the bot wallet is refused,
  2. every withdrawal needs an explicit confirmation (typed phrase on the API, one-time code on Telegram),
  3. while LIVE positions are open a reserve stays in the wallet so exits can still pay fees,
  4. the transfer is simulated and the simulated balance change must equal amount + fee before signing,
  5. the ledger row is written *before* broadcasting, so a crash never loses track of a transfer,
  6. one withdrawal at a time (lock), and restarts reconcile anything left SUBMITTED.
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from solders.hash import Hash
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError

from app.agents.logger import LoggerAgent
from app.config import Settings
from app.db.models import FundTransfer, Position
from app.db.session import Database
from app.engine.config_store import ConfigStore
from app.engine.wallet import WalletError, WalletSigner
from app.integrations.jupiter import LAMPORTS_PER_SOL
from app.integrations.solana_rpc import RpcRejected, SolanaRpc

log = logging.getLogger(__name__)

BASE_FEE_LAMPORTS = 5_000
RENT_EXEMPT_MIN_LAMPORTS = 890_880  # a system account must hold 0 or >= this after a transfer
MIN_WITHDRAW_LAMPORTS = 1_000_000  # 0.001 SOL
OPEN_POSITION_EXTRA_RESERVE_LAMPORTS = 10_000_000  # 0.01 SOL on top of cfg.min_sol_reserve
CODE_TTL_S = 120
CODE_MAX_ATTEMPTS = 3
WITHDRAW_CONFIRMATION_PHRASE = "WITHDRAW TO MY WHITELISTED ADDRESS"


class FundsError(ValueError):
    """User-facing problem (shown as-is in Telegram / API). Never contains secrets."""


def sol(lamports: int | None) -> float | None:
    return None if lamports is None else lamports / LAMPORTS_PER_SOL


def parse_amount_sol(text: str) -> int | None:
    """'0.5' -> lamports; 'all' -> None (= everything withdrawable). Exact decimal math, no floats."""
    t = (text or "").strip().lower()
    if t in ("all", "max", "الكل", "كله"):
        return None
    try:
        d = Decimal(t)
    except InvalidOperation:
        raise FundsError("المبلغ لازم يكون رقم (مثال: 0.5) أو all") from None
    if not d.is_finite() or d <= 0:
        raise FundsError("المبلغ لازم يكون أكبر من صفر")
    lamports = d * LAMPORTS_PER_SOL
    if lamports != lamports.to_integral_value():
        raise FundsError("أقصى دقة 9 أرقام عشرية (1 lamport)")
    return int(lamports)


def incoming_sol_transfers(tx: dict[str, Any], address: str) -> list[tuple[str, int]]:
    """System-program SOL transfers INTO `address` found in a jsonParsed transaction: [(sender, lamports)]."""
    if (tx.get("meta") or {}).get("err") is not None:
        return []
    ixs: list[dict[str, Any]] = list(((tx.get("transaction") or {}).get("message") or {}).get("instructions") or [])
    for inner in (tx.get("meta") or {}).get("innerInstructions") or []:
        ixs.extend(inner.get("instructions") or [])
    out: list[tuple[str, int]] = []
    for ix in ixs:
        parsed = ix.get("parsed")
        if ix.get("program") != "system" or not isinstance(parsed, dict):
            continue
        if parsed.get("type") not in ("transfer", "transferWithSeed"):
            continue
        info = parsed.get("info") or {}
        if info.get("destination") == address and info.get("source") != address and int(info.get("lamports") or 0) > 0:
            out.append((str(info.get("source")), int(info["lamports"])))
    return out


@dataclass
class _Pending:
    code: str
    lamports: int | None  # None = "all withdrawable" (re-computed at execution time)
    expires_at: float
    attempts: int = 0


class FundsManager:
    def __init__(self, settings: Settings, db: Database, rpc: SolanaRpc, logger: LoggerAgent, config: ConfigStore) -> None:
        self.settings = settings
        self.db = db
        self.rpc = rpc
        self.logger = logger
        self.config = config
        self.notify: Callable[[str], None] | None = None  # set by the Supervisor (Telegram alerts)
        self.confirm_timeout_s = 60.0
        self.poll_s = 2.0
        self._signer: WalletSigner | None = None
        self._lock = asyncio.Lock()
        self._pending: _Pending | None = None
        self._seen: set[str] = set()
        self._started_at = datetime.now(UTC)

    # ------------------------------------------------------------------ wallet
    def _load_signer(self) -> WalletSigner:
        if self._signer is None:
            if not self.settings.wallet_keypair_path:
                raise FundsError("المحفظة مش متعملة لسه. شغّل: python scripts/create_wallet.py")
            try:
                self._signer = WalletSigner.from_file(self.settings.wallet_keypair_path)
            except WalletError as e:
                raise FundsError(f"مشكلة في ملف المحفظة: {e}") from None
        return self._signer

    @property
    def address(self) -> str | None:
        try:
            return str(self._load_signer().pubkey)
        except FundsError:
            return None

    @property
    def withdraw_address(self) -> str | None:
        return self.settings.withdraw_address or None

    def _emit(self, text: str) -> None:
        if self.notify is not None:
            try:
                self.notify(text)
            except Exception:  # alerts must never break money movement
                log.exception("funds notifier failed")

    # ------------------------------------------------------------------ balances & limits
    async def balance_lamports(self) -> int:
        addr = self.address
        if not addr:
            raise FundsError("المحفظة مش متعملة لسه. شغّل: python scripts/create_wallet.py")
        try:
            return await self.rpc.get_balance_lamports(addr)
        except Exception as e:
            raise FundsError(f"مقدرتش أقرا الرصيد من الشبكة ({type(e).__name__}). جرّب تاني.") from None

    async def open_live_positions(self) -> int:
        async with self.db.session() as s:
            n = await s.scalar(select(func.count()).select_from(Position).where(Position.mode == "LIVE", Position.status.in_(("OPEN", "CLOSING"))))
        return int(n or 0)

    async def reserve_lamports(self) -> int:
        """SOL that must stay in the wallet so open LIVE positions can still be exited (fees + ATA rent)."""
        if await self.open_live_positions() == 0:
            return 0
        return int(self.config.trading.min_sol_reserve * LAMPORTS_PER_SOL) + OPEN_POSITION_EXTRA_RESERVE_LAMPORTS

    async def withdrawable_lamports(self, balance: int | None = None) -> int:
        bal = await self.balance_lamports() if balance is None else balance
        return max(0, bal - await self.reserve_lamports() - BASE_FEE_LAMPORTS)

    # ------------------------------------------------------------------ overview (API / Telegram)
    async def overview(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "network": "Solana mainnet-beta", "asset": "SOL", "wallet_configured": self.address is not None, "address": self.address,
            "withdraw_address": self.withdraw_address, "withdraw_enabled": bool(self.withdraw_address and self.address),
            "balance_lamports": None, "balance_sol": None, "withdrawable_sol": None, "reserve_sol": None, "open_live_positions": None,
            "confirmation_phrase": WITHDRAW_CONFIRMATION_PHRASE, "error": None, "recent": [],
        }
        if out["wallet_configured"]:
            try:
                bal = await self.balance_lamports()
                res = await self.reserve_lamports()
                out.update(balance_lamports=bal, balance_sol=sol(bal), reserve_sol=sol(res), open_live_positions=await self.open_live_positions(),
                           withdrawable_sol=sol(max(0, bal - res - BASE_FEE_LAMPORTS)))
            except FundsError as e:
                out["error"] = str(e)
        out["recent"] = await self.recent_transfers()
        return out

    async def recent_transfers(self, limit: int = 20) -> list[dict[str, Any]]:
        async with self.db.session() as s:
            rows = list((await s.execute(select(FundTransfer).order_by(desc(FundTransfer.created_at), desc(FundTransfer.id)).limit(limit))).scalars())
        return [{"id": r.id, "kind": r.kind, "status": r.status, "amount_sol": sol(r.amount_lamports), "fee_sol": sol(r.fee_lamports),
                 "counterparty": r.counterparty, "signature": r.signature, "error": r.error,
                 "at": (r.block_time or r.created_at).isoformat() if (r.block_time or r.created_at) else None} for r in rows]

    # ------------------------------------------------------------------ withdraw: plan → confirm → execute
    async def _plan(self, amount_lamports: int | None) -> tuple[int, int, int]:
        """Validate a request against current state. Returns (amount, balance, remaining_after)."""
        if not self.withdraw_address:
            raise FundsError("السحب مقفول: حط عنوان محفظتك في WITHDRAW_ADDRESS في ملف .env وأعد تشغيل البوت.")
        signer = self._load_signer()
        if Pubkey.from_string(self.withdraw_address) == signer.pubkey:
            raise FundsError("عنوان السحب لازم يكون غير عنوان محفظة البوت.")
        bal = await self.balance_lamports()
        avail = await self.withdrawable_lamports(bal)
        amount = avail if amount_lamports is None else amount_lamports
        if amount < MIN_WITHDRAW_LAMPORTS:
            raise FundsError(f"أقل مبلغ للسحب {sol(MIN_WITHDRAW_LAMPORTS)} SOL. المتاح دلوقتي {sol(avail):.6f} SOL.")
        if amount > avail:
            res = await self.reserve_lamports()
            why = f" (محجوز {sol(res):.4f} SOL لصفقات مفتوحة)" if res else ""
            raise FundsError(f"المتاح للسحب {sol(avail):.6f} SOL بس{why}.")
        remaining = bal - amount - BASE_FEE_LAMPORTS
        if 0 < remaining < RENT_EXEMPT_MIN_LAMPORTS:
            raise FundsError(f"المبلغ ده هيسيب {sol(remaining):.6f} SOL بس، والشبكة بترفض أقل من {sol(RENT_EXEMPT_MIN_LAMPORTS):.6f}. اسحب all أو قلّل المبلغ.")
        return amount, bal, remaining

    async def request_withdrawal(self, amount_lamports: int | None, actor: str = "TELEGRAM") -> dict[str, Any]:
        """Step 1 (Telegram): validate and issue a one-time code. Nothing moves until confirm_withdrawal()."""
        amount, _bal, remaining = await self._plan(amount_lamports)
        code = f"{secrets.randbelow(10**6):06d}"
        self._pending = _Pending(code=code, lamports=amount_lamports, expires_at=time.monotonic() + CODE_TTL_S)
        await self.logger.log("WARNING", "FUNDS", "withdraw_requested", f"Withdrawal of {sol(amount):.6f} SOL requested by {actor}; awaiting confirmation code",
                              {"amount_sol": sol(amount), "destination": self.withdraw_address})
        return {"code": code, "amount_sol": sol(amount), "fee_sol": sol(BASE_FEE_LAMPORTS), "remaining_sol": sol(remaining),
                "destination": self.withdraw_address, "expires_in_s": CODE_TTL_S, "all": amount_lamports is None}

    async def confirm_withdrawal(self, code: str, actor: str = "TELEGRAM") -> dict[str, Any]:
        p = self._pending
        if p is None:
            raise FundsError("مفيش طلب سحب معلّق. ابدأ بـ /withdraw")
        if time.monotonic() > p.expires_at:
            self._pending = None
            raise FundsError("الكود انتهت صلاحيته. ابدأ من جديد بـ /withdraw")
        p.attempts += 1
        if not hmac.compare_digest(code.strip().encode(), p.code.encode()):
            if p.attempts >= CODE_MAX_ATTEMPTS:
                self._pending = None
                await self.logger.risk_event("WITHDRAW_CODE_FAILED", "WARNING", f"Withdrawal cancelled: wrong confirmation code {CODE_MAX_ATTEMPTS} times ({actor})")
                raise FundsError("كود غلط 3 مرات. الطلب اتلغى.")
            raise FundsError("الكود غلط.")
        self._pending = None  # single use
        return await self.execute_withdrawal(p.lamports, actor)

    def cancel_pending(self) -> bool:
        had = self._pending is not None
        self._pending = None
        return had

    async def withdraw_with_phrase(self, amount_lamports: int | None, confirmation: str, actor: str = "USER") -> dict[str, Any]:
        """Dashboard/API path: a single call, authorised by the typed confirmation phrase."""
        if confirmation.strip() != WITHDRAW_CONFIRMATION_PHRASE:
            raise PermissionError("confirmation phrase mismatch")
        return await self.execute_withdrawal(amount_lamports, actor)

    async def execute_withdrawal(self, amount_lamports: int | None, actor: str) -> dict[str, Any]:
        async with self._lock:
            amount, bal, _ = await self._plan(amount_lamports)  # re-validated with fresh balance
            signer = self._load_signer()
            payer = signer.pubkey
            dest = Pubkey.from_string(self.settings.withdraw_address)
            try:
                blockhash, lvbh = await self.rpc.get_latest_blockhash()
                msg = Message.new_with_blockhash([transfer(TransferParams(from_pubkey=payer, to_pubkey=dest, lamports=amount))], payer, Hash.from_string(blockhash))
                tx = signer.sign_message(msg)
                raw = base64.b64encode(bytes(tx)).decode()
                sim = await self.rpc.simulate(raw, str(payer))
            except Exception as e:
                raise FundsError(f"فشل تجهيز التحويل ({type(e).__name__}). مفيش فلوس اتحركت.") from None
            if sim.get("err"):
                raise FundsError(f"محاكاة التحويل فشلت: {sim['err']}. مفيش فلوس اتحركت.")
            accs = sim.get("accounts") or []
            if not (accs and accs[0] and accs[0].get("lamports") is not None):
                raise FundsError("SAFETY: المحاكاة مرجعتش الرصيد. اتلغى التحويل.")
            loss = bal - int(accs[0]["lamports"])
            if not (amount <= loss <= amount + 2 * BASE_FEE_LAMPORTS):
                raise FundsError("SAFETY: نتيجة المحاكاة مش مطابقة للمبلغ. اتلغى التحويل.")
            sig = str(tx.signatures[0])
            row_id = await self._record(FundTransfer(kind="WITHDRAW", status="SUBMITTED", amount_lamports=amount, fee_lamports=BASE_FEE_LAMPORTS,
                                                    counterparty=str(dest), signature=sig, actor=actor[:32]))
            status, err = await self._send_and_confirm(raw, sig, lvbh)
            async with self.db.session() as s:
                row = await s.get(FundTransfer, row_id)
                if row is not None:
                    row.status, row.error = status, err
                    if status == "CONFIRMED":
                        row.block_time = datetime.now(UTC)
        result = {"status": status, "signature": sig, "amount_sol": sol(amount), "fee_sol": sol(BASE_FEE_LAMPORTS), "destination": str(dest), "error": err}
        await self.logger.risk_event("WITHDRAWAL", "WARNING" if status == "CONFIRMED" else "CRITICAL",
                                     f"Withdrawal {status}: {sol(amount):.6f} SOL -> {dest} by {actor}", data={**result, "amount_lamports": amount})
        if status == "CONFIRMED":
            self._emit(f"💸 تم سحب {sol(amount):.6f} SOL إلى محفظتك\n<code>{sig}</code>")
        elif status == "SUBMITTED":
            self._emit(f"⏳ السحب اتبعت بس لسه متأكدش ({sol(amount):.6f} SOL). هتابعه تلقائي.\n<code>{sig}</code>")
        else:
            self._emit(f"⚠️ السحب فشل ({status}): {err}. الفلوس لسه في المحفظة.")
        return result

    async def _record(self, row: FundTransfer) -> int:
        async with self.db.session() as s:
            s.add(row)
            await s.flush()
            return row.id

    async def _send_and_confirm(self, raw: str, sig: str, lvbh: int) -> tuple[str, str | None]:
        try:
            await self.rpc.send(raw)
        except RpcRejected as e:
            if not await self._status(sig):
                return "FAILED", f"send failed: {type(e).__name__}"
        except Exception as e:  # noqa: BLE001 - e.g. a timeout: it may have been accepted, so only the chain can tell
            log.warning("sending withdrawal %s…: %s", sig[:12], type(e).__name__)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.confirm_timeout_s
        while loop.time() < deadline:
            st = await self._status(sig)
            if st:
                if st.get("err"):
                    return "FAILED", f"on-chain error: {st['err']}"
                if st.get("confirmationStatus") in ("confirmed", "finalized"):
                    return "CONFIRMED", None
            else:
                try:
                    if lvbh and await self.rpc.get_block_height() > lvbh and not await self.rpc.signature_status(sig):
                        return "EXPIRED", "blockhash expired before confirmation"
                except Exception:
                    pass
            await asyncio.sleep(self.poll_s)
        return "SUBMITTED", "confirmation timeout - will reconcile"

    async def _status(self, sig: str) -> dict[str, Any] | None:
        try:
            return await self.rpc.signature_status(sig)
        except Exception:
            return None

    # ------------------------------------------------------------------ background: deposits + reconcile
    async def reconcile(self) -> int:
        """Resolve withdrawals left SUBMITTED (e.g. crash or confirmation timeout)."""
        fixed = 0
        async with self.db.session() as s:
            rows = list((await s.execute(select(FundTransfer).where(FundTransfer.kind == "WITHDRAW", FundTransfer.status == "SUBMITTED"))).scalars())
            for r in rows:
                st = await self._status(r.signature) if r.signature else None
                if st and st.get("err"):
                    r.status, r.error = "FAILED", f"on-chain error: {st['err']}"
                elif st and st.get("confirmationStatus") in ("confirmed", "finalized"):
                    r.status, r.error = "CONFIRMED", None
                elif not st:
                    created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=UTC)
                    if datetime.now(UTC) - created > timedelta(minutes=3):  # blockhash is long dead; it can never land
                        r.status, r.error = "EXPIRED", "never landed on-chain"
                    else:
                        continue
                else:
                    continue
                fixed += 1
        return fixed

    DEPOSIT_PAGE = 1000  # RPC maximum per getSignaturesForAddress call
    DEPOSIT_MAX_PAGES = 10  # bounds one scan; a longer backlog is kept as a backfill window and finished on later scans
    DEPOSIT_CURSOR_KEY = "deposit_scan_cursor"  # newest signature up to which everything has been processed
    DEPOSIT_BACKFILL_KEY = "deposit_scan_backfill"  # unread gaps: [{"before": sig, "until": sig | None}], oldest last

    async def scan_deposits(self) -> int:
        """Detect SOL transferred into the bot wallet and record it. Returns the number of new deposits.
        Reads every transaction since the last fully processed one (cursor saved across restarts), paging back with
        `before`/`until` instead of reading only the latest 25: a deposit buried under many swaps (busy LIVE trading,
        a restart, an RPC outage) is still found. The first scan ever reads only the newest 25 (old history is not replayed)."""
        addr = self.address
        if not addr:
            return 0
        rt = self.config.runtime
        cursor: str | None = rt.get(self.DEPOSIT_CURSOR_KEY)
        backfill: list[dict[str, Any]] = [dict(w) for w in rt.get(self.DEPOSIT_BACKFILL_KEY) or []]
        budget = self.DEPOSIT_MAX_PAGES
        recorded = 0

        # ---- forward: everything newer than the cursor, newest page first
        sigs: list[dict[str, Any]] = []
        complete = True
        if cursor is None:
            sigs = await self.rpc.get_signatures_for_address(addr, 25)
        else:
            before: str | None = None
            while True:
                page = await self.rpc.get_signatures_for_address(addr, self.DEPOSIT_PAGE, before=before, until=cursor)
                budget -= 1
                sigs.extend(page)
                if len(page) < self.DEPOSIT_PAGE:
                    break
                before = page[-1].get("signature")
                if budget <= 0 or not before:
                    complete = False
                    break
        new_cursor = cursor
        contiguous = True  # the cursor only advances over signatures processed in order, oldest first
        for item in reversed(sigs):
            if not item.get("signature"):
                continue
            done = await self._process_signature(addr, item)
            if done is None:
                contiguous = False  # not indexed yet: read again next scan, so the cursor must not pass it
                continue
            recorded += done
            if contiguous:
                new_cursor = item["signature"]
        if not complete and new_cursor != cursor:
            # signatures between the old cursor and the oldest one read here were not reached: remember the gap
            backfill.append({"before": sigs[-1]["signature"], "until": cursor})
            await self.logger.log("WARNING", "FUNDS", "deposit_scan_backlog",
                                  f"More than {len(sigs)} wallet transactions since the last deposit scan; reading the rest over the next scans",
                                  {"cursor": cursor})

        # ---- backfill: drain remembered gaps with what is left of this scan's page budget
        while backfill and budget > 0:
            w = backfill[0]
            page = await self.rpc.get_signatures_for_address(addr, self.DEPOSIT_PAGE, before=w["before"], until=w.get("until"))
            budget -= 1
            ok = True
            for item in reversed(page):
                if not item.get("signature"):
                    continue
                done = await self._process_signature(addr, item)
                if done is None:
                    ok = False
                    continue
                recorded += done
            if not ok:
                break  # retry this page next scan (already-recorded deposits are skipped by signature)
            if len(page) < self.DEPOSIT_PAGE or not page[-1].get("signature"):
                backfill.pop(0)  # reached the window's old end
            else:
                w["before"] = page[-1]["signature"]

        patch: dict[str, Any] = {}
        if new_cursor and new_cursor != cursor:
            patch[self.DEPOSIT_CURSOR_KEY] = new_cursor
        if backfill != (rt.get(self.DEPOSIT_BACKFILL_KEY) or []):
            patch[self.DEPOSIT_BACKFILL_KEY] = backfill
        if patch:
            await self.config.set_runtime(**patch)
        if len(self._seen) > 5000:
            self._seen.clear()
        return recorded

    async def _process_signature(self, addr: str, item: dict[str, Any]) -> int | None:
        """1 if a new deposit was recorded, 0 if the transaction is processed and holds none, None to retry later."""
        sig = item["signature"]
        if item.get("err") is not None or sig in self._seen:
            return 0
        async with self.db.session() as s:
            known = await s.scalar(select(FundTransfer.id).where(FundTransfer.signature == sig))
        if known is not None:
            self._seen.add(sig)
            return 0
        tx = await self.rpc.get_transaction(sig)
        if not tx:
            return None
        self._seen.add(sig)
        transfers = incoming_sol_transfers(tx, addr)
        if not transfers:
            return 0
        total = sum(v for _, v in transfers)
        sender = max(transfers, key=lambda t: t[1])[0]
        bt = item.get("blockTime")
        when = datetime.fromtimestamp(bt, UTC) if bt else datetime.now(UTC)
        try:
            await self._record(FundTransfer(kind="DEPOSIT", status="CONFIRMED", amount_lamports=total, counterparty=sender, signature=sig,
                                            actor="CHAIN", block_time=when))
        except IntegrityError:
            return 0
        await self.logger.log("INFO", "FUNDS", "deposit_detected", f"Deposit detected: {sol(total):.6f} SOL from {sender}", {"signature": sig, "amount_sol": sol(total)})
        if when >= self._started_at - timedelta(minutes=10):  # don't spam alerts for old history on first scan
            try:
                bal = f"\nالرصيد: {sol(await self.rpc.get_balance_lamports(addr)):.6f} SOL"
            except Exception:
                bal = ""
            self._emit(f"💰 إيداع جديد: {sol(total):.6f} SOL{bal}")
        return 1

    async def housekeeping(self) -> None:
        """Called periodically by the Supervisor."""
        await self.reconcile()
        await self.scan_deposits()
