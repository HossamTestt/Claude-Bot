"""Follow other wallets on-chain (read-only): new transactions over a WebSocket, and what each one bought or sold.

One `logsSubscribe` per wallet (the endpoint accepts one address per subscription, see solana_logs.py). A trade is read from
the balances before and after the transaction, not from the instructions, so it works for every exchange and aggregator:

- BUY: the wallet signed, one coin went up, and it paid SOL, USDC or USDT for it.
- SELL: the wallet signed, one coin went down, and it received SOL, USDC or USDT, or another coin.

Anything else is not a trade: airdrops and transfers (nothing paid, or not signed by the wallet), adding or removing
liquidity (both sides move the same way), failed transactions. Orders that a keeper fills later for the wallet (limit orders,
DCA) are not signed by it and are not seen.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import websockets

from app.integrations.solana_logs import QUOTE_MINTS, WSOL

log = logging.getLogger(__name__)

# Opening a token account locks 0.00204 SOL and closing one gives it back: smaller amounts than this are not a payment
MIN_PAYMENT_SOL = 0.005
MIN_PAYMENT_USD = 0.5


@dataclass
class WalletTrade:
    side: str  # BUY | SELL
    mint: str
    share: float  # SELL: part of the wallet's holding that was sold. BUY: 1
    sol: float  # paid or received, network fee excluded
    usd: float  # same, in USDC / USDT
    at: datetime | None


def read_trade(tx: dict[str, Any], wallet: str) -> WalletTrade | None:
    """The trade `wallet` made in a getTransaction(jsonParsed) result, or None."""
    meta = tx.get("meta") or {}
    keys = ((tx.get("transaction") or {}).get("message") or {}).get("accountKeys") or []
    i = next((n for n, k in enumerate(keys) if isinstance(k, dict) and k.get("pubkey") == wallet), None)
    if meta.get("err") is not None or i is None or not keys[i].get("signer"):
        return None

    def held(side: str) -> dict[str, tuple[int, int]]:
        out: dict[str, tuple[int, int]] = {}
        for b in meta.get(side) or []:
            if b.get("owner") == wallet and b.get("mint"):
                amount = b.get("uiTokenAmount") or {}
                out[b["mint"]] = (out.get(b["mint"], (0, 0))[0] + int(amount.get("amount") or 0), int(amount.get("decimals") or 0))
        return out

    pre, post = held("preTokenBalances"), held("postTokenBalances")
    delta = {m: post.get(m, (0, 0))[0] - pre.get(m, (0, 0))[0] for m in pre.keys() | post.keys()}
    try:
        lamports = meta["postBalances"][i] - meta["preBalances"][i] + (meta.get("fee") or 0 if i == 0 else 0)
    except (KeyError, IndexError, TypeError):
        return None
    sol = (lamports + delta.get(WSOL, 0)) / 1e9
    usd = sum(d / 10 ** (post.get(m) or pre[m])[1] for m, d in delta.items() if m in QUOTE_MINTS and m != WSOL)
    coins = {m: d for m, d in delta.items() if d and m not in QUOTE_MINTS}
    paid = sol <= -MIN_PAYMENT_SOL or usd <= -MIN_PAYMENT_USD
    received = sol >= MIN_PAYMENT_SOL or usd >= MIN_PAYMENT_USD
    bt = tx.get("blockTime")
    at = datetime.fromtimestamp(bt, UTC) if isinstance(bt, int | float) else None
    down = [m for m, d in coins.items() if d < 0]
    if len(coins) == 2 and len(down) == 1 and not paid:  # swapped into another coin: out of this one all the same
        return WalletTrade("SELL", down[0], min(1.0, -coins[down[0]] / pre[down[0]][0]), max(0.0, sol), max(0.0, usd), at)
    if len(coins) != 1:
        return None
    (mint, d), = coins.items()
    if d > 0 and paid and not received:
        return WalletTrade("BUY", mint, 1.0, max(0.0, -sol), max(0.0, -usd), at)
    if d < 0 and received and not paid:
        return WalletTrade("SELL", mint, min(1.0, -d / pre[mint][0]), max(0.0, sol), max(0.0, usd), at)
    return None


class WalletWatcher:
    """Reports every new transaction signature of the wanted wallets. Reconnects by itself, and when the list changes."""

    def __init__(self, ws_url: str, wallets: Callable[[], list[str]], on_signature: Callable[[str, str], None],
                 on_connect: Callable[[], None], connect: Callable[..., Any] | None = None) -> None:
        self.ws_url, self.wallets, self.on_signature, self.on_connect = ws_url, wallets, on_signature, on_connect
        self._connect = connect or (lambda url: websockets.connect(url, max_size=2**23, ping_interval=20, ping_timeout=20, open_timeout=15))
        self._task: asyncio.Task | None = None
        self.state, self.detail = "OFF", ""
        self.listening: set[str] = set()
        self.problems: dict[str, str] = {}
        self.poll_s = 1.0
        self.max_backoff = 60.0

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
        self.state, self.detail = "OFF", ""

    async def _run(self) -> None:
        backoff = 1.0
        while True:
            wanted = self.wallets()
            if not wanted:
                self.state, self.detail = "IDLE", "no wallets in the settings"
                await asyncio.sleep(self.poll_s)
                continue
            try:
                async with self._connect(self.ws_url) as ws:
                    await self._session(ws, wanted)
                backoff = 1.0  # the list changed: connect again at once
                continue
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                if self.state == "CONNECTED":
                    backoff = 1.0
                self.state = "ERROR"
                self.detail = f"{type(e).__name__}: {e}".replace(self.ws_url, "<ws-url>")[:160]  # the URL may carry an API key
                log.warning("wallet watcher: %s", self.detail)
            finally:
                self.listening = set()
            await asyncio.sleep(min(backoff, self.max_backoff) * (0.8 + 0.4 * random.random()))
            backoff = min(backoff * 2, self.max_backoff)

    async def _session(self, ws: Any, wanted: list[str]) -> None:
        """Until the wanted wallets change (returns) or the connection is lost (raises)."""
        self.problems = {}
        subs: dict[int, str] = {}
        for n, w in enumerate(wanted, start=1):
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": n, "method": "logsSubscribe", "params": [{"mentions": [w]}, {"commitment": "confirmed"}]}))
        answered = 0
        while self.wallets() == wanted:
            try:
                raw = await asyncio.wait_for(ws.recv(), self.poll_s)
            except TimeoutError:
                continue
            m = json.loads(raw)
            if isinstance(m.get("id"), int) and 1 <= m["id"] <= len(wanted):
                w = wanted[m["id"] - 1]
                answered += 1
                if "result" in m:
                    subs[int(m["result"])] = w
                    self.listening.add(w)
                else:
                    self.problems[w] = f"refused: {(m.get('error') or {}).get('message')}"[:160]
                if answered == len(wanted):
                    if not subs:
                        raise ConnectionError(next(iter(self.problems.values())))
                    self.state, self.detail = "CONNECTED", f"{len(subs)} of {len(wanted)} wallets"
                    self.on_connect()
            elif m.get("method") == "logsNotification":
                p = m.get("params") or {}
                v = (p.get("result") or {}).get("value") or {}
                wallet = subs.get(p.get("subscription"))
                if wallet and v.get("signature") and v.get("err") is None:
                    self.on_signature(wallet, v["signature"])
