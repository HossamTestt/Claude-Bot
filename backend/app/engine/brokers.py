"""Execution brokers.

PaperBroker — real Jupiter quotes, simulated fills, never signs or broadcasts.
LiveBroker  — Jupiter swap build → pre-sign safety checks → sign → send → confirm → parse fill.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from solders.transaction import VersionedTransaction

from app.engine.wallet import WalletSigner
from app.integrations.jupiter import LAMPORTS_PER_SOL, SOL_MINT, JupiterClient
from app.integrations.solana_rpc import SolanaRpc
from app.schemas.config import TradingConfig

log = logging.getLogger(__name__)

# Upper bound for SOL the wallet may lose on top of the swap input (fees + ATA rent).
ATA_RENT_BUFFER_LAMPORTS = 2_100_000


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

    def __init__(self, jupiter: JupiterClient) -> None:
        self.jupiter = jupiter

    async def buy(self, mint: str, decimals: int, size_usd: float, mid_price: float, sol_price: float, cfg: TradingConfig) -> Fill:
        lamports = int(size_usd / sol_price * LAMPORTS_PER_SOL)
        try:
            q = await self.jupiter.quote(SOL_MINT, mint, lamports, cfg.max_slippage_bps)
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
        fee_usd = cfg.network_fee_lamports / LAMPORTS_PER_SOL * sol_price
        return Fill(
            ok=True, side="BUY", in_amount_raw=lamports, quoted_out_raw=out_raw, filled_out_raw=filled,
            notional_usd=size_usd, fill_price_usd=size_usd / tokens, fee_usd=fee_usd,
            slippage_cost_usd=max(0.0, size_usd - tokens * mid_price) if mid_price else 0.0,
            price_impact_pct=impact, signature=f"paper-{uuid.uuid4().hex}", tx_status="SIMULATED", quote=_slim(q),
        )

    async def sell(self, mint: str, decimals: int, qty_raw: int, mid_price: float | None, sol_price: float, cfg: TradingConfig) -> Fill:
        try:
            q = await self.jupiter.quote(mint, SOL_MINT, qty_raw, cfg.max_slippage_bps)
        except Exception as e:
            return Fill(ok=False, side="SELL", in_amount_raw=qty_raw, error=f"quote failed: {e}", retryable=True)
        out_raw = int(q["outAmount"])
        filled = int(out_raw * (1 - cfg.paper_extra_slippage_bps / 10_000))
        gross_usd = filled / LAMPORTS_PER_SOL * sol_price
        tokens = qty_raw / 10**decimals
        fee_usd = cfg.network_fee_lamports / LAMPORTS_PER_SOL * sol_price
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

    def __init__(self, jupiter: JupiterClient, rpc: SolanaRpc, signer: WalletSigner, *, max_priority_lamports: int = 200_000,
                 confirm_timeout_s: float = 90.0, poll_s: float = 2.0) -> None:
        self.jupiter = jupiter
        self.rpc = rpc
        self.signer = signer
        self.max_priority_lamports = max_priority_lamports
        self.confirm_timeout_s = confirm_timeout_s
        self.poll_s = poll_s

    @property
    def wallet(self) -> str:
        return str(self.signer.pubkey)

    async def sol_balance(self) -> int:
        return await self.rpc.get_balance_lamports(self.wallet)

    async def _prepare(self, q: dict[str, Any], max_sol_loss_lamports: int) -> tuple[VersionedTransaction, int, int]:
        """Build, verify and simulate the swap. Returns (signed_tx, lastValidBlockHeight, prio_fee)."""
        swap = await self.jupiter.build_swap(q, self.wallet, self.max_priority_lamports)
        if not swap or "swapTransaction" not in swap:
            raise RuntimeError(f"swap build failed: {str(swap)[:200]}")
        if swap.get("simulationError"):
            raise RuntimeError(f"Jupiter simulation error: {swap['simulationError']}")
        tx = VersionedTransaction.from_bytes(base64.b64decode(swap["swapTransaction"]))
        keys = tx.message.account_keys
        if not keys or str(keys[0]) != self.wallet:
            raise RuntimeError("SAFETY: transaction fee payer is not the trading wallet — refusing to sign")
        if q.get("inputMint") not in (SOL_MINT,) and q.get("outputMint") not in (SOL_MINT,):
            raise RuntimeError("SAFETY: only SOL<->token swaps are permitted")
        # independent simulation with our RPC: verify success + bounded SOL loss
        pre = await self.sol_balance()
        sim = await self.rpc.simulate(swap["swapTransaction"], self.wallet)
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

    async def _send_and_confirm(self, signed: VersionedTransaction, lvbh: int) -> tuple[str, str, str | None]:
        """Returns (signature, status CONFIRMED|FAILED|EXPIRED|SUBMITTED, error)."""
        sig = str(signed.signatures[0])
        raw = base64.b64encode(bytes(signed)).decode()
        try:
            await self.rpc.send(raw)
        except Exception as e:
            # Preflight rejection: the tx did not land. Still check status in case of a network
            # error after acceptance.
            st = await _safe_status(self.rpc, sig)
            if not st:
                return sig, "FAILED", f"send failed: {e}"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.confirm_timeout_s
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
                        return sig, "EXPIRED", "blockhash expired before confirmation"
                except Exception:
                    pass
            await asyncio.sleep(self.poll_s)
        return sig, "SUBMITTED", "confirmation timeout — will reconcile"

    async def _fill_from_chain(self, sig: str, mint: str) -> tuple[int, int, int]:
        """(token_delta_raw, sol_delta_lamports, fee_lamports) for our wallet."""
        tx = await self.rpc.get_transaction(sig)
        if not tx:
            raise RuntimeError("transaction not found")
        meta = tx["meta"]
        keys = [k["pubkey"] if isinstance(k, dict) else k for k in tx["transaction"]["message"]["accountKeys"]]
        idx = keys.index(self.wallet)
        sol_delta = int(meta["postBalances"][idx]) - int(meta["preBalances"][idx])

        def tok(bal: list[dict[str, Any]]) -> int:
            return sum(int(b["uiTokenAmount"]["amount"]) for b in bal or [] if b.get("owner") == self.wallet and b.get("mint") == mint)

        return tok(meta.get("postTokenBalances")) - tok(meta.get("preTokenBalances")), sol_delta, int(meta.get("fee") or 0)

    async def buy(self, mint: str, decimals: int, size_usd: float, mid_price: float, sol_price: float, cfg: TradingConfig) -> Fill:
        lamports = int(size_usd / sol_price * LAMPORTS_PER_SOL)
        reserve = int(cfg.min_sol_reserve * LAMPORTS_PER_SOL)
        try:
            bal = await self.sol_balance()
        except Exception as e:
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, error=f"balance check failed: {e}", retryable=True)
        if bal < lamports + reserve + self.max_priority_lamports + ATA_RENT_BUFFER_LAMPORTS:
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, error=f"insufficient SOL balance ({bal} lamports)")
        try:
            q = await self.jupiter.quote(SOL_MINT, mint, lamports, cfg.max_slippage_bps)
            expected_tokens = int(q["outAmount"]) / 10**decimals
            impact = impact_vs_mid(size_usd, expected_tokens, mid_price)
            if impact is not None and impact > cfg.max_price_impact_pct:
                return Fill(ok=False, side="BUY", in_amount_raw=lamports, quote=_slim(q), price_impact_pct=impact,
                            error=f"price impact {impact:.2f}% exceeds max")
            signed, lvbh, prio = await self._prepare(q, lamports + self.max_priority_lamports + ATA_RENT_BUFFER_LAMPORTS + 10_000)
        except Exception as e:
            return Fill(ok=False, side="BUY", in_amount_raw=lamports, error=f"pre-execution check failed: {e}", retryable=True)
        sig, status, err = await self._send_and_confirm(signed, lvbh)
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
        try:
            held = await self.rpc.get_token_balance_raw(self.wallet, mint)
        except Exception as e:
            return Fill(ok=False, side="SELL", in_amount_raw=qty_raw, error=f"token balance check failed: {e}", retryable=True)
        qty = min(qty_raw, held)
        if qty <= 0:
            return Fill(ok=False, side="SELL", in_amount_raw=qty_raw, error="no token balance to sell")
        try:
            q = await self.jupiter.quote(mint, SOL_MINT, qty, cfg.max_slippage_bps)
            signed, lvbh, _ = await self._prepare(q, self.max_priority_lamports + 20_000)  # a sell should never lose more than fees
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
