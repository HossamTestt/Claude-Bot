"""Coins called in Telegram channels and call groups: from a message to a buy, or to a logged reason not to.

A message counts when it names exactly one coin (the addresses in it are checked on-chain, so pool, wallet and program
addresses do not confuse it). A call source buys a coin on the safety checks and the limits alone, without the strategy's
entry signals, and only ONCE: channels repeat an address in every "up 3x" post, and that must not buy it again.
"""
from __future__ import annotations

import re
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.engine.sources import LABELS, rules_for
from app.integrations.telegram_reader import ChannelMessage, TelegramReader
from app.schemas.config import Source, channel_ref

if TYPE_CHECKING:
    from app.agents.supervisor import Supervisor

_B58 = "1-9A-HJ-NP-Za-km-z"
_ADDRESS = re.compile(rf"(?<![{_B58}])[{_B58}]{{32,44}}(?![{_B58}])")
NOT_COINS = {
    "So11111111111111111111111111111111111111112", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # wrapped SOL, USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}
MAX_ADDRESSES = 8  # more than this is a list, not a call
MAX_WAIT_S = 90  # a call that waited longer than this in the queue is dropped
RETRY_AFTER_S = 60  # the same coin is not checked again sooner than this


def find_addresses(text: str) -> list[str]:
    """The different Solana addresses in a message, in order."""
    from solders.pubkey import Pubkey

    out: dict[str, None] = {}
    for a in _ADDRESS.findall(text):
        try:
            Pubkey.from_string(a)
        except ValueError:
            continue
        if a not in NOT_COINS:
            out[a] = None
    return list(out)


class CallDesk:
    def __init__(self, sup: Supervisor) -> None:
        self.sup = sup
        self.queue: deque[ChannelMessage] = deque(maxlen=200)
        self.calls: dict[str, dict[str, datetime]] = {}  # coin -> call group -> when it called it
        self.tried: dict[tuple[Source, str], float] = {}
        self.recent: deque[dict[str, Any]] = deque(maxlen=50)
        self._state = ""
        self.reader = TelegramReader(sup.svc.settings, sup.svc.health.get("telegram_reader", requires_credentials=True), self.refs, self.queue.append)

    def refs(self) -> list[str]:
        """The channels to listen to: only those of a source that is switched on."""
        s = self.sup.cfg.sources
        return [c for r in (s.telegram, s.calls) if r.enabled for c in r.channels]

    async def cycle(self) -> None:
        r = self.reader
        if r.state != self._state:
            self._state = r.state
            bad = r.state in ("ERROR", "LOGIN_NEEDED", "NOT_CONFIGURED")
            await self.sup.svc.logger.log("WARNING" if bad else "INFO", "SCOUT", "telegram_reader", f"Telegram channel reader: {r.state} {r.detail}".strip())
        while self.queue:
            m = self.queue.popleft()
            if (datetime.now(UTC) - m.at).total_seconds() > MAX_WAIT_S:
                continue
            try:
                await self.handle(m)
            except Exception as e:  # noqa: BLE001 - one message must not stop the next
                await self._note(m, None, "", f"failed: {type(e).__name__}: {e}"[:200], level="ERROR")

    async def handle(self, m: ChannelMessage) -> None:
        cfg = self.sup.cfg
        source = next((s for s in (Source.TELEGRAM, Source.CALLS) if m.ref in rules_for(cfg, s).channels), None)
        if source is None or not rules_for(cfg, source).enabled:
            return
        found = find_addresses(m.text)
        if not found or (rules_for(cfg, source).admins_only and not m.by_admin):
            return  # ordinary chat
        if len(found) > MAX_ADDRESSES:
            return await self._note(m, source, "", f"skipped: {len(found)} addresses in one message")
        coins = [a for a in found if await self.sup.svc.rpc.get_mint_info(a) is not None]
        if len(coins) != 1:
            return await self._note(m, source, "", "skipped: names several coins" if coins else "skipped: no coin address in it")
        await self._call(m, source, coins[0])

    async def _call(self, m: ChannelMessage, source: Source, mint: str) -> None:
        why = f"{LABELS[source]}: {m.title}"
        if source == Source.CALLS:
            r = self.sup.cfg.sources.calls
            now = datetime.now(UTC)
            horizon = now - timedelta(minutes=r.window_minutes)
            self.calls = {k: kept for k, v in self.calls.items() if (kept := {ref: at for ref, at in v.items() if at >= horizon})}
            by = self.calls.setdefault(mint, {})
            by[m.ref] = now
            if len(by) < r.min_channels:
                return await self._note(m, source, mint, f"waiting: {len(by)} of {r.min_channels} groups in {r.window_minutes:g} min")
            why = f"{LABELS[source]}: {', '.join(by)}"
        last = self.tried.get((source, mint))
        if last is not None and time.monotonic() - last < RETRY_AFTER_S:
            return
        self.tried = {k: t for k, t in self.tried.items() if time.monotonic() - t < RETRY_AFTER_S}
        self.tried[(source, mint)] = time.monotonic()
        result = await self.sup.buy_signal(mint, source, why)
        await self._note(m, source, mint, result)

    async def _note(self, m: ChannelMessage, source: Source | None, mint: str, result: str, level: str = "INFO") -> None:
        self.recent.appendleft({"at": datetime.now(UTC).isoformat(), "channel": m.ref, "title": m.title, "source": source, "mint": mint, "result": result})
        await self.sup.svc.logger.log(level, "SCOUT", "call", f"{m.title}: {mint[:8] + ' ' if mint else ''}{result}",
                                      {"channel": m.ref, "source": source, "mint": mint})

    # ---------------------------------------------------------------- settings and status
    async def set_channel(self, source: Source, channel: str, listed: bool, by: str) -> str:
        """Add or remove one channel. Returns it the way it is stored."""
        ref = channel_ref(channel)
        have = getattr(self.sup.saved_cfg.sources, source.value).channels
        if listed == (ref in have):
            raise ValueError(f"{ref} is already in the list" if listed else f"{ref} is not in the list")
        new = [*have, ref] if listed else [c for c in have if c != ref]
        await self.sup.svc.config.update_trading({"sources": {source.value: {"channels": new}}}, by)
        await self.sup.svc.logger.log("WARNING", "SUPERVISOR", "channels_changed", f"{ref} {'added to' if listed else 'removed from'} {LABELS[source]} by {by}")
        return ref

    def status(self) -> dict[str, Any]:
        r, titles = self.reader, {c.ref: c.title for c in self.reader.chats.values()}
        rows = []
        for s in (Source.TELEGRAM, Source.CALLS):
            rules = getattr(self.sup.cfg.sources, s.value)
            for ref in rules.channels:
                at = r.last_message_at.get(ref)
                note = "source is off" if not rules.enabled else r.problems.get(ref) or ("listening" if ref in titles else "not connected")
                rows.append({"source": s.value, "ref": ref, "title": titles.get(ref), "ok": ref in titles, "note": note,
                             "last_message_at": at.isoformat() if at else None})
        return {"reader": {"state": r.state, "detail": r.detail}, "channels": rows, "recent": list(self.recent)}


