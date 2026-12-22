"""Copy trading: buy what the followed wallets buy, with the user's own amount, and optionally sell when they sell.

- A buy is copied when it is new (never an old trade), large enough (`min_trade_sol`) and still held once the delay is over.
  It passes the safety checks and every money limit like any other buy, and each coin is bought once.
- A sell is copied in the same proportion: they sell 40% of what they hold, 40% of the position is sold. Only the wallet
  whose buy opened the position counts. The position's own stop-loss and take-profit keep working next to it.
- Sells are followed while their position is open, even when buying is stopped, the source is off or the wallet was taken
  off the list. After a lost connection or a restart, the wallet's transactions since the last one read are caught up.
"""
from __future__ import annotations

import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.db.models import Position, Token, TradeProposal
from app.engine.portfolio import position_value
from app.engine.sources import LABELS
from app.integrations.solana_rpc import RpcError
from app.integrations.wallet_watch import WalletTrade, WalletWatcher, read_trade
from app.schemas.config import Source, wallet_address

if TYPE_CHECKING:
    from app.agents.supervisor import Supervisor

MAX_TRADE_AGE_S = 60  # an older buy is history: the price has moved on
CATCH_UP_LIMIT = 100  # transactions read back per wallet
CATCH_UP_EVERY_S = 60  # a notification can get lost even while connected
SELL_RETRY_S = 3.0
MAX_SELL_TRIES = 20
READ_WAITS_S = (0.4, 0.4, 0.8, 1.5, 3, 5, 10, 15, 30, 30, 30)  # a node can be a little behind, or down for a while
INBOX_SIZE = 500
ALL = 0.97  # selling this much of a holding is selling all of it
COPIED_SELL = "COPIED_SELL"


@dataclass
class _Buy:
    wallet: str
    mint: str
    signature: str
    due: float


@dataclass
class _Sell:
    wallet: str
    mint: str
    share: float
    tries: int = 0
    due: float = field(default_factory=time.monotonic)


class CopyDesk:
    def __init__(self, sup: Supervisor) -> None:
        self.sup = sup
        self.inbox: deque[tuple[str, str, int, float]] = deque()  # wallet, signature, tries, not before
        self.seen: OrderedDict[tuple[str, str], None] = OrderedDict()
        self.buys: list[_Buy] = []
        self.sells: list[_Sell] = []
        self.buying: _Buy | None = None
        self.sold_meanwhile: list[_Sell] = []  # sells of the coin whose copied buy is running right now
        self.followed: set[str] = set()  # wallets with an open position copied from them
        self.cursor: dict[str, list[Any]] = {}  # wallet -> [last signature read, its slot]
        self.recent: deque[dict[str, Any]] = deque(maxlen=50)
        self._state = ""
        self._refreshed = self._caught_up = 0.0
        self._catch_up = False
        self.dropped = 0
        self.watcher = WalletWatcher(sup.svc.settings.ws_url, self.wallets, self._on_signature, self._on_connect)

    def wallets(self) -> list[str]:
        r = self.sup.cfg.sources.copy_wallets
        return list(dict.fromkeys([*(r.wallets if r.enabled else []), *(sorted(self.followed) if r.copy_sells else [])]))

    def _on_connect(self) -> None:
        self._catch_up = True

    def _on_signature(self, wallet: str, signature: str) -> None:
        if (wallet, signature) in self.seen:
            return
        self.seen[(wallet, signature)] = None
        while len(self.seen) > 5000:
            self.seen.popitem(last=False)
        if len(self.inbox) >= INBOX_SIZE and wallet not in self.followed:  # never drop what may be a sell of an open position
            self.dropped += 1
            return
        self.inbox.append((wallet, signature, 0, 0.0))

    # ---------------------------------------------------------------- reading trades (one loop) and selling
    async def cycle(self) -> None:
        w, now = self.watcher, time.monotonic()
        if w.state != self._state:
            self._state = w.state
            await self.sup.svc.logger.log("WARNING" if w.state == "ERROR" else "INFO", "SCOUT", "wallet_watcher", f"Copy trading: {w.state} {w.detail}".strip())
        if now - self._refreshed > 5:
            await self._refresh()
        if self._catch_up or now - self._caught_up > CATCH_UP_EVERY_S:
            self._catch_up, self._caught_up = False, now
            await self._read_back()
            if self.dropped:
                n, self.dropped = self.dropped, 0
                await self.sup.svc.logger.log("WARNING", "SCOUT", "copy_trade", f"{n} transactions were not read: the copied wallets are too busy for this RPC")
        for _ in range(len(self.inbox)):
            if any(s.due <= time.monotonic() for s in self.sells):
                break  # a sell that is due goes first
            item = self.inbox.popleft()
            if item[3] > time.monotonic():
                self.inbox.append(item)
            else:
                await self._read(*item[:3])
        for s in [s for s in self.sells if s.due <= time.monotonic()]:
            self.sells.remove(s)
            await self._sell(s)

    async def _refresh(self) -> None:
        self._refreshed = time.monotonic()
        if not self.cursor:
            self.cursor = dict(self.sup.svc.config.runtime.get("copy_cursor") or {})
        async with self.sup.svc.db.session() as s:
            refs = (await s.execute(select(Position.source_ref).where(Position.source == Source.COPY.value, Position.status != "CLOSED"))).scalars()
            self.followed = {r["wallet"] for r in refs if r}

    async def _save_cursor(self) -> None:
        """Only for wallets with an open position: after a restart their missed sells are read from here."""
        keep = {w: c for w, c in self.cursor.items() if w in self.followed}
        if keep != (self.sup.svc.config.runtime.get("copy_cursor") or {}):
            await self.sup.svc.config.set_runtime(copy_cursor=keep)

    async def _read_back(self) -> None:
        for w in sorted(self.followed & set(self.wallets())):
            if w not in self.cursor:
                continue
            try:
                rows = await self.sup.svc.rpc.get_signatures_for_address(w, CATCH_UP_LIMIT, until=self.cursor[w][0])
            except RpcError:
                self._catch_up = True
                continue
            if len(rows) >= CATCH_UP_LIMIT:
                await self._note(w, "", f"more than {CATCH_UP_LIMIT} transactions were missed: an older sell may not have been copied", "WARNING")
            for r in reversed(rows):
                if r.get("err") is None:
                    self._on_signature(w, r["signature"])

    async def _read(self, wallet: str, signature: str, tries: int) -> None:
        try:
            tx = await self.sup.svc.rpc.get_transaction(signature)
        except RpcError:
            tx = None
        if tx is None:
            if tries < len(READ_WAITS_S):
                self.inbox.append((wallet, signature, tries + 1, time.monotonic() + READ_WAITS_S[tries]))
            else:
                await self._note(wallet, "", f"transaction {signature[:12]}… could not be read", "WARNING")
            return
        t = read_trade(tx, wallet)
        if t is not None and t.side == "SELL":
            await self._saw_sell(wallet, t)
        elif t is not None:
            await self._saw_buy(wallet, t, signature)
        slot = int(tx.get("slot") or 0)
        if slot >= int(self.cursor.get(wallet, ["", 0])[1]):
            self.cursor[wallet] = [signature, slot]
            await self._save_cursor()

    async def _saw_buy(self, wallet: str, t: WalletTrade, signature: str) -> None:
        r = self.sup.cfg.sources.copy_wallets
        if not r.enabled or wallet not in r.wallets:
            return
        if t.at is None or (datetime.now(UTC) - t.at).total_seconds() > MAX_TRADE_AGE_S:
            return
        paid = t.sol + (t.usd / self.sup.sol_price if self.sup.sol_price else 0.0)
        if paid < r.min_trade_sol:
            return await self._note(wallet, t.mint, f"skipped: they paid {paid:.3g} SOL, below the minimum of {r.min_trade_sol:g}")
        if any(b.mint == t.mint for b in self.buys) or (self.buying and self.buying.mint == t.mint):
            return
        self.buys.append(_Buy(wallet, t.mint, signature, time.monotonic() + r.delay_seconds))
        if r.delay_seconds:
            await self._note(wallet, t.mint, f"bought {paid:.3g} SOL of it: copying in {r.delay_seconds:g} s")

    async def _saw_sell(self, wallet: str, t: WalletTrade) -> None:
        waiting = [b for b in self.buys if (b.wallet, b.mint) == (wallet, t.mint)]
        if waiting:
            self.buys = [b for b in self.buys if b not in waiting]
            return await self._note(wallet, t.mint, "skipped: they sold again before the delay was over")
        if not self.sup.cfg.sources.copy_wallets.copy_sells:
            return
        sell = _Sell(wallet, t.mint, t.share)
        if self.buying and (self.buying.wallet, self.buying.mint) == (wallet, t.mint):
            self.sold_meanwhile.append(sell)
        else:
            self.sells.append(sell)

    async def _sell(self, s: _Sell) -> None:
        async with self.sup.svc.db.session() as db:
            rows = [p for p in (await db.execute(select(Position).where(Position.source == Source.COPY.value, Position.status != "CLOSED"))).scalars()
                    if p.token.mint == s.mint and (p.source_ref or {}).get("wallet") == s.wallet]
            asked = [q.id for q in (await db.execute(select(TradeProposal).join(Token, Token.id == TradeProposal.token_id).where(
                TradeProposal.status == "PENDING", TradeProposal.side == "BUY", Token.mint == s.mint))).scalars()
                if ((q.risk_decision or {}).get("ref") or {}).get("wallet") == s.wallet]
        for prop_id in asked:  # still waiting for the user's approval: nothing left to copy
            await self.sup.decide_proposal(prop_id, False, "RISK")
            await self._note(s.wallet, s.mint, "they sold before you approved: the buy was cancelled")
        for p in rows:  # at most one per mode
            share = 1.0 if s.share >= ALL else s.share
            if share < 1 and position_value(p) * share < self.sup.MIN_PARTIAL_USD:
                await self._note(s.wallet, s.mint, f"they sold {share:.0%}: too small a part of this position to sell")
                continue
            if p.status == "OPEN" and await self.sup.copy_sell(p.id, share):
                await self._note(s.wallet, s.mint, "they sold: position closed" if share == 1 else f"they sold {share:.0%}: sold the same part")
                continue
            async with self.sup.svc.db.session() as db:
                now = (await db.get(Position, p.id)).status
            if now == "CLOSING" and p.status == "OPEN":
                continue  # sent, outcome unknown: the supervisor settles it, a second sell must never go out
            if now != "CLOSED":
                s.tries, s.due = s.tries + 1, time.monotonic() + SELL_RETRY_S
                if s.tries < MAX_SELL_TRIES:
                    self.sells.append(s)
                else:
                    await self._note(s.wallet, s.mint, "their sell could not be copied: the stop-loss still protects the position", "ERROR")
        await self._refresh()

    # ---------------------------------------------------------------- buying (its own loop: checks take seconds, sells must not wait)
    async def buy_cycle(self) -> None:
        due = next((b for b in self.buys if b.due <= time.monotonic()), None)
        if due is None:
            return
        self.buys.remove(due)
        r = self.sup.cfg.sources.copy_wallets
        if not r.enabled or due.wallet not in r.wallets:
            return await self._note(due.wallet, due.mint, "skipped: the wallet or the source was switched off during the delay")
        self.buying = due
        try:
            result = await self.sup.buy_signal(due.mint, Source.COPY, f"{LABELS[Source.COPY]}: {due.wallet}", {"wallet": due.wallet, "signature": due.signature})
        except Exception as e:  # noqa: BLE001 - one bad coin must not stop the next
            result = f"failed: {type(e).__name__}: {e}"[:200]
        finally:
            await self._refresh()
            await self._save_cursor()
            self.buying = None
            self.sells += self.sold_meanwhile
            self.sold_meanwhile = []
        await self._note(due.wallet, due.mint, result, "ERROR" if result.startswith("failed") else "INFO")

    async def _note(self, wallet: str, mint: str, result: str, level: str = "INFO") -> None:
        self.recent.appendleft({"at": datetime.now(UTC).isoformat(), "channel": wallet, "title": f"{wallet[:4]}…{wallet[-4:]}", "source": Source.COPY.value,
                                "mint": mint, "result": result})
        await self.sup.svc.logger.log(level, "SCOUT", "copy_trade", f"{wallet[:4]}…{wallet[-4:]}: {mint[:8] + ' ' if mint else ''}{result}",
                                      {"wallet": wallet, "source": Source.COPY.value, "mint": mint})

    # ---------------------------------------------------------------- settings and status
    async def set_wallet(self, address: str, listed: bool, by: str) -> str:
        w = wallet_address(address)
        if listed and w == getattr(self.sup.live_broker, "wallet", None):
            raise ValueError("this is the bot's own wallet")
        have = self.sup.saved_cfg.sources.copy_wallets.wallets
        if listed == (w in have):
            raise ValueError("this wallet is already in the list" if listed else "this wallet is not in the list")
        new = [*have, w] if listed else [x for x in have if x != w]
        await self.sup.svc.config.update_trading({"sources": {"copy_wallets": {"wallets": new}}}, by)
        await self.sup.svc.logger.log("WARNING", "SUPERVISOR", "wallets_changed", f"{w} {'added to' if listed else 'removed from'} copy trading by {by}")
        return w

    def status(self) -> dict[str, Any]:
        r, w = self.sup.cfg.sources.copy_wallets, self.watcher
        rows = [{"source": Source.COPY.value, "ref": a, "title": None, "ok": a in w.listening, "last_message_at": None,
                 "note": "source is off" if not r.enabled else w.problems.get(a) or ("listening" if a in w.listening else "not connected")} for a in r.wallets]
        return {"reader": {"state": w.state, "detail": w.detail}, "channels": rows, "recent": list(self.recent)}
