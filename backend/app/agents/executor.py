"""AGENT 04 — EXECUTOR: idempotent order execution through the active broker.

Safety properties:
- An Order row with a UNIQUE idempotency key is committed *before* any broker call, so the same
  proposal can never be executed twice (even across restarts / concurrent calls).
- Retries happen only when the previous attempt provably did not land (no tx sent, preflight
  failure, on-chain failure, or blockhash expiry). Unknown outcomes (SUBMITTED) are never retried
  blindly; they are reconciled by signature.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.agents.base import BaseAgent
from app.db.models import Order, Transaction
from app.db.session import Database
from app.engine.brokers import Broker, Fill
from app.integrations.jupiter import SOL_MINT
from app.schemas.config import TradingConfig


class DuplicateOrder(Exception):
    pass


class ExecutorAgent(BaseAgent):
    name = "EXECUTOR"
    code = "04"
    role = "Order execution (Jupiter)"

    def __init__(self, db: Database, logger=None, max_attempts: int = 2, retry_delay_s: float = 1.5) -> None:  # noqa: ANN001
        super().__init__(logger)
        self.db = db
        self.max_attempts = max_attempts
        self.retry_delay_s = retry_delay_s
        self.filled = 0
        self.failed = 0
        # one buy and one sell at a time. Separate: a buy waiting a minute for its confirmation must not hold up a stop-loss
        self._locks = {"BUY": asyncio.Lock(), "SELL": asyncio.Lock()}

    async def _create_order(self, key: str, **fields) -> int:  # noqa: ANN003
        try:
            async with self.db.session() as s:
                o = Order(idempotency_key=key, status="PENDING", **fields)
                s.add(o)
                await s.flush()
                return o.id
        except IntegrityError:
            raise DuplicateOrder(key) from None

    async def execute(self, broker: Broker, *, key: str, side: str, token_id: int, mint: str, decimals: int, cfg: TradingConfig,
                      sol_price: float, mid_price: float | None, size_usd: float | None = None, qty_raw: int | None = None,
                      proposal_id: int | None = None, position_id: int | None = None,
                      abort: Callable[[], str | None] | None = None) -> tuple[int | None, Fill]:
        """`abort` is asked before every attempt; a reason stops the order there (the kill switch must also stop retries)."""
        async with self._locks[side], self.task(f"{side.lower()}", items_in=1) as ctx:
            in_mint, out_mint = (SOL_MINT, mint) if side == "BUY" else (mint, SOL_MINT)
            try:
                order_id = await self._create_order(
                    key, proposal_id=proposal_id, position_id=position_id, token_id=token_id, side=side, mode=broker.mode,
                    input_mint=in_mint, output_mint=out_mint, in_amount_raw=str(qty_raw or 0), slippage_bps=cfg.max_slippage_bps,
                    notional_usd=size_usd, mid_price_usd=mid_price,
                )
            except DuplicateOrder:
                return None, Fill(ok=False, side=side, error="duplicate order (idempotency key already used)", extra={"duplicate": True})

            fill: Fill | None = None
            attempts = 1 + cfg.buy_retries if side == "BUY" else self.max_attempts
            for attempt in range(1, attempts + 1):
                why = abort() if abort else None
                if why:
                    fill = Fill(ok=False, side=side, error=why)
                    await self._record(order_id, fill, attempt - 1)
                    break
                if side == "BUY":
                    assert size_usd is not None and mid_price is not None
                    fill = await broker.buy(mint, decimals, size_usd, mid_price, sol_price, cfg)
                else:
                    assert qty_raw is not None
                    fill = await broker.sell(mint, decimals, qty_raw, mid_price, sol_price, cfg)
                await self._record(order_id, fill, attempt)
                if fill.ok or not fill.retryable or fill.tx_status == "SUBMITTED" or fill.extra.get("needs_reconcile"):
                    break
                await asyncio.sleep(self.retry_delay_s * attempt)
            assert fill is not None
            if fill.ok:
                self.filled += 1
            else:
                self.failed += 1
            self.stats.extra.update({"filled": self.filled, "failed": self.failed})
            ctx["items_out"] = 1 if fill.ok else 0
            return order_id, fill

    async def _record(self, order_id: int, f: Fill, attempt: int) -> None:
        async with self.db.session() as s:
            o = await s.get(Order, order_id)
            assert o is not None
            o.attempts = attempt
            o.in_amount_raw = str(f.in_amount_raw)
            o.quoted_out_raw = str(f.quoted_out_raw) if f.quoted_out_raw is not None else None
            o.filled_out_raw = str(f.filled_out_raw) if f.filled_out_raw is not None else None
            o.price_impact_pct = f.price_impact_pct
            o.fill_price_usd = f.fill_price_usd
            o.notional_usd = f.notional_usd if f.notional_usd is not None else o.notional_usd
            o.fee_usd = f.fee_usd
            o.slippage_cost_usd = f.slippage_cost_usd
            o.quote = f.quote
            o.error = f.error
            o.status = "FILLED" if f.ok else ("SUBMITTED" if f.tx_status == "SUBMITTED" or f.extra.get("needs_reconcile") else "FAILED")
            if f.signature:
                existing = (await s.execute(select(Transaction).where(Transaction.signature == f.signature))).scalars().first()
                if existing is None:
                    s.add(Transaction(order_id=order_id, signature=f.signature, status=f.tx_status or "UNKNOWN", fee_lamports=f.fee_lamports,
                                      last_valid_block_height=f.last_valid_block_height, error=f.error,
                                      confirmed_at=datetime.now(UTC) if f.tx_status in ("CONFIRMED", "SIMULATED") else None))
