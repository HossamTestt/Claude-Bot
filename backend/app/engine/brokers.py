"""Execution brokers.

PaperBroker — real Jupiter quotes, simulated fills, never signs or broadcasts.
LiveBroker  — Jupiter swap build → pre-sign safety checks → sign → send → confirm → parse fill.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import random
import struct
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from solders.transaction import VersionedTransaction

from app.engine.wallet import WalletSigner
from app.integrations.jito import MIN_TIP_LAMPORTS, TIP_ACCOUNTS, JitoClient
from app.integrations.jupiter import LAMPORTS_PER_SOL, SOL_MINT, JupiterClient
from app.integrations.solana_rpc import RpcRejected, SolanaRpc
from app.schemas.config import TradingConfig

log = logging.getLogger(__name__)

# Upper bound for SOL the wallet may lose on top of the swap input (fees + ATA rent).
ATA_RENT_BUFFER_LAMPORTS = 2_100_000

# Programs a Jupiter swap transaction may call at the TOP level. DEX programs (Raydium, Meteora, PumpSwap...) are only
# reached through Jupiter's CPI. In a v0 message a program id is always a static account key (never loaded from a lookup
# table), so this check sees every top-level program. Anything else -> refuse to sign.
ALLOWED_TOP_LEVEL_PROGRAMS = {
    "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",  # Jupiter Aggregator v6
    "ComputeBudget111111111111111111111111111111",  # compute unit limit / priority fee
    "11111111111111111111111111111111",  # System (wSOL account funding)
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",  # SPL Token (wrap/close wSOL)
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",  # Token-2022
    "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL",  # Associated Token Account (create the output account)
}


COMPUTE_BUDGET = "ComputeBudget111111111111111111111111111111"
SYSTEM_PROGRAM = "11111111111111111111111111111111"
BASE_FEE_LAMPORTS = 5_000
DEFAULT_PRIORITY_LAMPORTS = 200_000  # the cap network_fee_lamports was estimated for
RESEND_EVERY_POLLS = 2


@dataclass(frozen=True)
class Fees:
    """What one transaction may pay on top of the swap: a priority fee up to `priority_lamports`, or a Jito tip."""
    priority_lamports: int = DEFAULT_PRIORITY_LAMPORTS
    level: str = "high"
    tip_lamports: int = 0

    @property
    def most(self) -> int:
        return self.tip_lamports or self.priority_lamports


def fees_for(cfg: TradingConfig, side: str) -> Fees:
    """The tip is for buys: it hides them from sandwich bots. A sell goes the ordinary way with a priority fee, because
    through Jito alone it only lands when a Jito validator is next, and a stop-loss cannot wait for that."""
    tip = round(cfg.jito_tip_sol * LAMPORTS_PER_SOL) if side == "BUY" else 0
    return Fees(0 if tip else round(cfg.max_priority_fee_sol * LAMPORTS_PER_SOL), cfg.priority_level.value, max(tip, MIN_TIP_LAMPORTS) if tip else 0)


def swap_cost_lamports(cfg: TradingConfig, side: str) -> int:
    """Estimated cost of a swap, for paper trades and exit prices: network_fee_lamports, plus the tip, plus half of what the
    priority fee cap was raised by (the real fee is usually well below the cap)."""
    f = fees_for(cfg, side)
    return cfg.network_fee_lamports + (f.tip_lamports or max(0, f.priority_lamports - DEFAULT_PRIORITY_LAMPORTS) // 2)


def validate_fees(tx: VersionedTransaction, fees: Fees) -> None:
    """Read the fees from the transaction itself, not from what the API says about it (raises when they are not ours)."""
    keys = [str(k) for k in tx.message.account_keys]
    units, price, tip = 1_400_000, 0, 0
    for ix in tx.message.instructions:
        program, data = keys[ix.program_id_index], bytes(ix.data)
        if program == COMPUTE_BUDGET and data[:1] == b"\x02" and len(data) >= 5:
            units = struct.unpack("<I", data[1:5])[0]
        elif program == COMPUTE_BUDGET and data[:1] == b"\x03" and len(data) >= 9:
            price = struct.unpack("<Q", data[1:9])[0]
        elif program == SYSTEM_PROGRAM and data[:4] == b"\x02\0\0\0" and len(data) >= 12:
            dest = ix.accounts[1]
            if dest < len(keys) and keys[dest] in TIP_ACCOUNTS:
                tip += struct.unpack("<Q", data[4:12])[0]
    priority = units * price // 1_000_000
    if priority > fees.priority_lamports:
        raise RuntimeError(f"SAFETY: priority fee {priority} lamports is above the maximum of {fees.priority_lamports}")
    if tip != fees.tip_lamports:
        raise RuntimeError(f"SAFETY: Jito tip is {tip} lamports, expected {fees.tip_lamports}")


def validate_swap_message(tx: VersionedTransaction, wallet: str) -> None:
    """Structural checks on an unsigned swap transaction before we sign it (raises on anything unexpected)."""
    msg = tx.message
    keys = [str(k) for k in msg.account_keys]
    if not keys or keys[0] != wallet:
        raise RuntimeError("SAFETY: transaction fee payer is not the trading wallet — refusing to sign")
    if msg.header.num_required_signatures != 1:
        raise RuntimeError(f"SAFETY: transaction needs {msg.header.num_required_signatures} signers (only our wallet may sign)")
    for ix in msg.instructions:
        idx = ix.program_id_index
        prog = keys[idx] if idx < len(keys) else None
        if prog not in ALLOWED_TOP_LEVEL_PROGRAMS:
            raise RuntimeError(f"SAFETY: instruction calls program {prog} which is not on the swap allowlist — refusing to sign")


def validate_quote(q: dict[str, Any], in_mint: str, out_mint: str, in_amount: int, max_slippage_bps: int) -> int:
    """The quote must be exactly the swap we asked for. Returns the minimum acceptable output (raw units)."""
    if q.get("inputMint") != in_mint or q.get("outputMint") != out_mint:
        raise RuntimeError(f"SAFETY: quote is {q.get('inputMint')} -> {q.get('outputMint')}, expected {in_mint} -> {out_mint}")
    if int(q.get("inAmount") or -1) != int(in_amount):
        raise RuntimeError(f"SAFETY: quote input {q.get('inAmount')} != requested {in_amount}")
    slip = int(q.get("slippageBps") if q.get("slippageBps") is not None else 10_001)
    if slip > max_slippage_bps:
        raise RuntimeError(f"SAFETY: quote slippage {slip} bps > allowed {max_slippage_bps}")
    out_amt = int(q.get("outAmount") or 0)
    min_out = int(q.get("otherAmountThreshold") or 0)
    if out_amt <= 0 or min_out <= 0:
        raise RuntimeError("SAFETY: quote has no output / no minimum output")
    if min_out < out_amt * (10_000 - max_slippage_bps) // 10_000:
        raise RuntimeError(f"SAFETY: minimum output {min_out} is below the slippage bound of {out_amt} at {max_slippage_bps} bps")
    return min_out


@dataclass
class Fill:
    ok: bool
    side: str
    in_amount_raw: int = 0
    quoted_out_raw: int | None = None
    filled_out_raw: int | None = None  # tokens bought (BUY) or lamports received (SELL)
    notional_usd: float | None = None  # USD spent (BUY) / gross USD received (SELL)
    fill_price_usd: float | None = None
    fee_usd: float = 0.0
    slippage_cost_usd: float = 0.0
    price_impact_pct: float | None = None
    signature: str | None = None
    tx_status: str | None = None
    fee_lamports: int | None = None
    last_valid_block_height: int | None = None
    quote: dict[str, Any] | None = None
    error: str | None = None
    retryable: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


class Broker(Protocol):
    mode: str

    async def buy(self, mint: str, decimals: int, size_usd: float, mid_price: float, sol_price: float, cfg: TradingConfig) -> Fill: ...
    async def sell(self, mint: str, decimals: int, qty_raw: int, mid_price: float | None, sol_price: float, cfg: TradingConfig) -> Fill: ...


def impact_vs_mid(paid_usd: float, tokens: float, mid: float | None) -> float | None:
    """Effective-price deviation from mid, in percent (positive = worse)."""
    if not mid or tokens <= 0:
        return None
    eff = paid_usd / tokens
    return (eff / mid - 1) * 100


class PaperBroker:
    mode = "PAPER"

    def __init__(self, jupiter: JupiterClient, rng: random.Random | None = None) -> None:
        self.jupiter = jupiter
        self.rng = rng or random.Random()

    async def _quote(self, in_mint: str, out_mint: str, amount: int, cfg: TradingConfig) -> dict[str, Any]:
        """Executable quote; with an execution delay, quoted again after it and the worse output is kept."""
        q = await self.jupiter.quote(in_mint, out_mint, amount, cfg.max_slippage_bps)
        if cfg.paper_execution_delay_ms > 0:
            await asyncio.sleep(cfg.paper_execution_delay_ms / 1000)
            try:
                q2 = await self.jupiter.quote(in_mint, out_mint, amount, cfg.max_slippage_bps)
            except Exception:  # noqa: BLE001 - the route vanished during the delay: treat as a failed swap
                raise RuntimeError("route unavailable after the execution delay") from None
            if int(q2.get("outAmount") or 0) < int(q.get("outAmount") or 0):
                q = q2
        return q

    def _dropped(self, cfg: TradingConfig) -> bool:
        return cfg.paper_swap_failure_pct > 0 and self.rng.random() * 100 < cfg.paper_swap_failure_pct

    async def buy(self, mint: str, decimals: int, size_usd: float, mid_price: float, sol_price: float, cfg: TradingConfig) -> Fill:
        lamports = int(size_usd / sol_price * LAMPORTS_PER_SOL)
        if self._dropped(cfg):
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, error="simulated swap failure (paper_swap_failure_pct)", retryable=True)
        try:
            q = await self._quote(SOL_MINT, mint, lamports, cfg)
        except Exception as e:
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, error=f"quote failed: {e}", retryable=True)
        out_raw = int(q["outAmount"])
        filled = int(out_raw * (1 - cfg.paper_extra_slippage_bps / 10_000))
        tokens = filled / 10**decimals
        if tokens <= 0:
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, quote=q, error="quote returned zero output")
        impact = impact_vs_mid(size_usd, tokens, mid_price)
        if impact is not None and impact > cfg.max_price_impact_pct:
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, quoted_out_raw=out_raw, quote=q, price_impact_pct=impact,
                        error=f"price impact {impact:.2f}% exceeds max {cfg.max_price_impact_pct:.2f}%")
        fee_usd = swap_cost_lamports(cfg, "BUY") / LAMPORTS_PER_SOL * sol_price
        return Fill(
            ok=True, side="BUY", in_amount_raw=lamports, quoted_out_raw=out_raw, filled_out_raw=filled,
            notional_usd=size_usd, fill_price_usd=size_usd / tokens, fee_usd=fee_usd,
            slippage_cost_usd=max(0.0, size_usd - tokens * mid_price) if mid_price else 0.0,
            price_impact_pct=impact, signature=f"paper-{uuid.uuid4().hex}", tx_status="SIMULATED", quote=_slim(q),
        )

    async def sell(self, mint: str, decimals: int, qty_raw: int, mid_price: float | None, sol_price: float, cfg: TradingConfig) -> Fill:
        if self._dropped(cfg):
            return Fill(ok=False, side="SELL", in_amount_raw=qty_raw, error="simulated swap failure (paper_swap_failure_pct)", retryable=True)
        try:
            q = await self._quote(mint, SOL_MINT, qty_raw, cfg)
        except Exception as e:  # no route = the exit is not executable right now (liquidity gone): retried next cycle
            return Fill(ok=False, side="SELL", in_amount_raw=qty_raw, error=f"quote failed: {e}", retryable=True)
        out_raw = int(q["outAmount"])
        if out_raw <= 0:
            return Fill(ok=False, side="SELL", in_amount_raw=qty_raw, quote=_slim(q), error="no executable output for this size", retryable=True)
        filled = int(out_raw * (1 - cfg.paper_extra_slippage_bps / 10_000))
        gross_usd = filled / LAMPORTS_PER_SOL * sol_price
        tokens = qty_raw / 10**decimals
        fee_usd = swap_cost_lamports(cfg, "SELL") / LAMPORTS_PER_SOL * sol_price
        return Fill(
            ok=True, side="SELL", in_amount_raw=qty_raw, quoted_out_raw=out_raw, filled_out_raw=filled,
            notional_usd=gross_usd, fill_price_usd=gross_usd / tokens if tokens else None, fee_usd=fee_usd,
            slippage_cost_usd=max(0.0, tokens * mid_price - gross_usd) if mid_price else 0.0,
            price_impact_pct=((mid_price * tokens - gross_usd) / (mid_price * tokens) * 100) if mid_price and tokens else None,
            signature=f"paper-{uuid.uuid4().hex}", tx_status="SIMULATED", quote=_slim(q),
        )


def _slim(q: dict[str, Any]) -> dict[str, Any]:
    keep = ("inputMint", "outputMint", "inAmount", "outAmount", "otherAmountThreshold", "slippageBps", "priceImpactPct", "contextSlot")
    d = {k: q.get(k) for k in keep}
    d["route"] = [r.get("swapInfo", {}).get("label") for r in q.get("routePlan") or []]
    return d


class LiveBroker:
    """Signs only Jupiter swaps between SOL and the target mint for our own wallet."""
    mode = "LIVE"

    def __init__(self, jupiter: JupiterClient, rpc: SolanaRpc, signer: WalletSigner, jito: JitoClient | None = None, *,
                 confirm_timeout_s: float = 90.0, poll_s: float = 2.0) -> None:
        self.jupiter = jupiter
        self.rpc = rpc
        self.signer = signer
        self.jito = jito
        self.confirm_timeout_s = confirm_timeout_s
        self.poll_s = poll_s

    @property
    def wallet(self) -> str:
        return str(self.signer.pubkey)

    async def sol_balance(self) -> int:
        return await self.rpc.get_balance_lamports(self.wallet)

    async def _prepare(self, q: dict[str, Any], max_sol_loss_lamports: int, fees: Fees = Fees()) -> tuple[VersionedTransaction, int, int]:
        """Build, verify and simulate the swap. Returns (signed_tx, lastValidBlockHeight, prio_fee)."""
        swap = await self.jupiter.build_swap(q, self.wallet, fees.priority_lamports, fees.level, fees.tip_lamports)
        if not swap or "swapTransaction" not in swap:
            raise RuntimeError(f"swap build failed: {str(swap)[:200]}")
        if swap.get("simulationError"):
            raise RuntimeError(f"Jupiter simulation error: {swap['simulationError']}")
        tx = VersionedTransaction.from_bytes(base64.b64decode(swap["swapTransaction"]))
        validate_swap_message(tx, self.wallet)  # fee payer, single signer, allowlisted top-level programs
        validate_fees(tx, fees)
        if q.get("inputMint") not in (SOL_MINT,) and q.get("outputMint") not in (SOL_MINT,):
            raise RuntimeError("SAFETY: only SOL<->token swaps are permitted")
        # independent simulation with our RPC: verify success + bounded SOL loss
        pre = await self.sol_balance()
        sim = await self.rpc.simulate(swap["swapTransaction"], self.wallet)
        if await self.sol_balance() != pre:  # e.g. a sell landed in between: the loss below would be measured wrongly
            raise RuntimeError("the wallet balance changed during the simulation")
        if sim.get("err"):
            raise RuntimeError(f"simulation failed: {sim.get('err')}")
        accs = sim.get("accounts") or []
        if accs and accs[0] and accs[0].get("lamports") is not None:
            loss = pre - int(accs[0]["lamports"])
            if loss > max_sol_loss_lamports:
                raise RuntimeError(f"SAFETY: simulated SOL loss {loss} exceeds allowed {max_sol_loss_lamports}")
        else:
            raise RuntimeError("SAFETY: simulation did not return wallet balance — refusing to sign")
        signed = self.signer.sign(tx)
        return signed, int(swap.get("lastValidBlockHeight") or 0), int(swap.get("prioritizationFeeLamports") or 0)

    async def _send_and_confirm(self, signed: VersionedTransaction, lvbh: int, tip: bool = False) -> tuple[str, str, str | None]:
        """Returns (signature, status CONFIRMED|FAILED|EXPIRED|SUBMITTED, error). FAILED and EXPIRED mean it certainly did not
        go through, so the caller may try again. The same signed transaction is sent again while waiting: it can run once only."""
        send = self.jito.send if tip else self.rpc.send
        sig = str(signed.signatures[0])
        raw = base64.b64encode(bytes(signed)).decode()
        try:
            await send(raw)
        except RpcRejected as e:
            if not await _safe_status(self.rpc, sig):
                return sig, "FAILED", f"send failed: {e}"
        except Exception as e:  # noqa: BLE001 - e.g. a timeout: it may have been accepted, so only the chain can tell
            log.warning("sending %s…: %s", sig[:12], e)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.confirm_timeout_s
        polls = 0
        while loop.time() < deadline:
            st = await _safe_status(self.rpc, sig)
            if st:
                if st.get("err"):
                    return sig, "FAILED", f"on-chain error: {st['err']}"
                if st.get("confirmationStatus") in ("confirmed", "finalized"):
                    return sig, "CONFIRMED", None
            else:
                try:
                    if lvbh and await self.rpc.get_block_height() > lvbh:
                        if not await self.rpc.signature_status(sig):  # asked again: it could have landed between the two answers
                            return sig, "EXPIRED", "blockhash expired before confirmation"
                        continue
                except Exception:
                    pass
                polls += 1
                if polls % RESEND_EVERY_POLLS == 0:
                    with contextlib.suppress(Exception):
                        await send(raw)
            await asyncio.sleep(self.poll_s)
        return sig, "SUBMITTED", "confirmation timeout — will reconcile"

    async def _fill_from_chain(self, sig: str, mint: str) -> tuple[int, int, int]:
        """(token_delta_raw, sol_delta_lamports, cost_lamports) for our wallet. The cost is the network fee, the Jito tip and the
        rent of a token account opened for the coin: none of them is part of the price paid."""
        tx = await self.rpc.get_transaction(sig)
        if not tx:
            raise RuntimeError("transaction not found")
        meta = tx["meta"]
        keys = [k["pubkey"] if isinstance(k, dict) else k for k in tx["transaction"]["message"]["accountKeys"]]
        idx = keys.index(self.wallet)
        sol_delta = int(meta["postBalances"][idx]) - int(meta["preBalances"][idx])

        def tok(bal: list[dict[str, Any]]) -> int:
            return sum(int(b["uiTokenAmount"]["amount"]) for b in bal or [] if b.get("owner") == self.wallet and b.get("mint") == mint)

        cost = int(meta.get("fee") or 0)
        for ix in tx["transaction"]["message"].get("instructions") or []:
            p = ix.get("parsed") if ix.get("program") == "system" else None
            info = p.get("info") or {} if isinstance(p, dict) and p.get("type") == "transfer" else {}
            if info.get("source") == self.wallet and info.get("destination") in TIP_ACCOUNTS:
                cost += int(info["lamports"])
        for b in meta.get("postTokenBalances") or []:
            n = b.get("accountIndex")
            if b.get("owner") == self.wallet and b.get("mint") == mint and n is not None and not meta["preBalances"][n]:
                cost += int(meta["postBalances"][n])
        return tok(meta.get("postTokenBalances")) - tok(meta.get("preTokenBalances")), sol_delta, cost

    async def buy(self, mint: str, decimals: int, size_usd: float, mid_price: float, sol_price: float, cfg: TradingConfig) -> Fill:
        lamports = int(size_usd / sol_price * LAMPORTS_PER_SOL)
        reserve = int(cfg.min_sol_reserve * LAMPORTS_PER_SOL)
        fees = fees_for(cfg, "BUY")
        if fees.tip_lamports and self.jito is None:
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, error="a Jito tip is set but Jito is not available")
        try:
            bal = await self.sol_balance()
        except Exception as e:
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, error=f"balance check failed: {e}", retryable=True)
        if bal < lamports + reserve + fees.most + ATA_RENT_BUFFER_LAMPORTS:
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, error=f"insufficient SOL balance ({bal} lamports)")
        try:
            q = await self.jupiter.quote(SOL_MINT, mint, lamports, cfg.max_slippage_bps)
            validate_quote(q, SOL_MINT, mint, lamports, cfg.max_slippage_bps)
            expected_tokens = int(q["outAmount"]) / 10**decimals
            impact = impact_vs_mid(size_usd, expected_tokens, mid_price)
            if impact is not None and impact > cfg.max_price_impact_pct:
                return Fill(ok=False, side="BUY", in_amount_raw=lamports, quote=_slim(q), price_impact_pct=impact,
                            error=f"price impact {impact:.2f}% exceeds max")
            signed, lvbh, prio = await self._prepare(q, lamports + fees.most + ATA_RENT_BUFFER_LAMPORTS + 10_000, fees)
        except Exception as e:
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, error=f"pre-execution check failed: {e}", retryable=True)
        sig, status, err = await self._send_and_confirm(signed, lvbh, tip=bool(fees.tip_lamports))
        f = Fill(ok=False, side="BUY", in_amount_raw=lamports, quoted_out_raw=int(q["outAmount"]), signature=sig, tx_status=status,
                 last_valid_block_height=lvbh, quote=_slim(q), error=err, retryable=status in ("FAILED", "EXPIRED"))
        if status != "CONFIRMED":
            return f
        try:
            tok_delta, sol_delta, fee = await self._fill_from_chain(sig, mint)
        except Exception as e:
            f.error = f"confirmed but fill parse failed: {e}"
            f.tx_status = "CONFIRMED"
            f.extra["needs_reconcile"] = True
            return f
        spent_usd = (-sol_delta - fee) / LAMPORTS_PER_SOL * sol_price
        tokens = tok_delta / 10**decimals
        f.ok = tok_delta > 0
        f.filled_out_raw = tok_delta
        f.notional_usd = spent_usd
        f.fill_price_usd = spent_usd / tokens if tokens else None
        f.fee_lamports = fee
        f.fee_usd = fee / LAMPORTS_PER_SOL * sol_price
        f.price_impact_pct = impact_vs_mid(spent_usd, tokens, mid_price)
        f.slippage_cost_usd = max(0.0, spent_usd - tokens * mid_price) if mid_price else 0.0
        f.error = None if f.ok else "no tokens received"
        return f

    async def sell(self, mint: str, decimals: int, qty_raw: int, mid_price: float | None, sol_price: float, cfg: TradingConfig) -> Fill:
        fees = fees_for(cfg, "SELL")
        try:
            held = await self.rpc.get_token_balance_raw(self.wallet, mint)
        except Exception as e:
            return Fill(ok=False, side="SELL", in_amount_raw=qty_raw, error=f"token balance check failed: {e}", retryable=True)
        qty = min(qty_raw, held)
        if qty <= 0:
            return Fill(ok=False, side="SELL", in_amount_raw=qty_raw, error="no token balance to sell")
        try:
            q = await self.jupiter.quote(mint, SOL_MINT, qty, cfg.max_slippage_bps)
            validate_quote(q, mint, SOL_MINT, qty, cfg.max_slippage_bps)
            signed, lvbh, _ = await self._prepare(q, fees.most + 20_000, fees)  # a sell should never lose more than fees
        except Exception as e:
            return Fill(ok=False, side="SELL", in_amount_raw=qty, error=f"pre-execution check failed: {e}", retryable=True)
        sig, status, err = await self._send_and_confirm(signed, lvbh)
        f = Fill(ok=False, side="SELL", in_amount_raw=qty, quoted_out_raw=int(q["outAmount"]), signature=sig, tx_status=status,
                 last_valid_block_height=lvbh, quote=_slim(q), error=err, retryable=status in ("FAILED", "EXPIRED"))
        if status != "CONFIRMED":
            return f
        try:
            tok_delta, sol_delta, fee = await self._fill_from_chain(sig, mint)
        except Exception as e:
            f.error = f"confirmed but fill parse failed: {e}"
            f.extra["needs_reconcile"] = True
            return f
        gross_usd = (sol_delta + fee) / LAMPORTS_PER_SOL * sol_price
        tokens = -tok_delta / 10**decimals
        f.ok = tok_delta < 0
        f.in_amount_raw = -tok_delta
        f.filled_out_raw = sol_delta + fee
        f.notional_usd = gross_usd
        f.fill_price_usd = gross_usd / tokens if tokens else None
        f.fee_lamports = fee
        f.fee_usd = fee / LAMPORTS_PER_SOL * sol_price
        f.slippage_cost_usd = max(0.0, tokens * mid_price - gross_usd) if mid_price else 0.0
        return f


async def _safe_status(rpc: SolanaRpc, sig: str) -> dict[str, Any] | None:
    try:
        return await rpc.signature_status(sig)
    except Exception:
        return None
