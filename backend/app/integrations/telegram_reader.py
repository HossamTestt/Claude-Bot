"""Reads new messages from the Telegram channels and groups the user listed, with Telethon and a separate Telegram account.

It only listens: it never posts, never joins a channel and never logs in by itself. The login is done once by hand with
scripts/telegram_login.py; the session file it writes gives full access to that account, so it stays in the git-ignored
secrets folder. The account must already be a member of every channel. Only messages that arrive while the bot is running
count: no history is read, edits are ignored, and a message that shows up late after a lost connection is dropped.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import Settings
from app.integrations.http import IntegrationHealth

log = logging.getLogger(__name__)

MAX_MESSAGE_AGE_S = 90  # older = delivered late: the price in it is history
RESOLVE_EVERY_S = 600  # titles, membership and group admins are read again this often
RETRY_S = 30


@dataclass
class ChannelMessage:
    ref: str  # the channel as written in the settings
    title: str
    text: str  # with the links hidden behind words and buttons
    by_admin: bool  # a channel post, or a group message by one of its admins
    at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class Chat:
    ref: str
    title: str
    admins: set[int] | None = None  # None = a broadcast channel: only its admins can post


class TelegramReader:
    def __init__(self, settings: Settings, health: IntegrationHealth, refs: Callable[[], list[str]],
                 on_message: Callable[[ChannelMessage], None], client_factory: Callable[[], Any] | None = None) -> None:
        self.settings, self.health, self.refs, self.on_message = settings, health, refs, on_message
        self._factory = client_factory or self._client
        self._task: asyncio.Task | None = None
        self.state, self.detail = "OFF", ""
        self.chats: dict[int, Chat] = {}  # Telegram chat id -> channel
        self.problems: dict[str, str] = {}  # ref -> why it cannot be read
        self.last_message_at: dict[str, datetime] = {}
        self.poll_s = 2.0
        health.configured = self.configured

    @property
    def configured(self) -> bool:
        return self.settings.telegram_api_id.strip().isdigit() and bool(self.settings.telegram_api_hash.get_secret_value())

    @property
    def session_file(self) -> Path:
        return Path(self.settings.telegram_reader_session).with_suffix(".session")

    def _client(self) -> Any:
        from telethon import TelegramClient

        return TelegramClient(str(self.session_file.with_suffix("")), int(self.settings.telegram_api_id), self.settings.telegram_api_hash.get_secret_value())

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
        self._set("OFF")

    def _set(self, state: str, detail: str = "") -> None:
        self.state, self.detail = state, detail

    async def _run(self) -> None:
        while True:
            try:
                await self.session()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - keep trying; trading does not depend on this source
                self._set("ERROR", f"{type(e).__name__}: {e}"[:200])
                self.health.fail(self.detail)
                log.warning("telegram reader: %s", self.detail)
            await asyncio.sleep(RETRY_S if self.state == "ERROR" else self.poll_s)

    async def session(self) -> None:
        """One connection, from connecting to losing it. Returns at once when there is nothing to read or no login yet."""
        if not self.refs():
            return self._set("IDLE", "no channels in the settings")
        if not self.configured:
            return self._set("NOT_CONFIGURED", "TELEGRAM_API_ID and TELEGRAM_API_HASH are missing in backend/.env")
        if self._factory == self._client and not self.session_file.exists():
            return self._set("LOGIN_NEEDED", "run scripts/telegram_login.py once")
        client = self._factory()
        try:
            await client.connect()
            if not await client.is_user_authorized():
                return self._set("LOGIN_NEEDED", "the login is no longer valid: run scripts/telegram_login.py again")
            from telethon import events

            client.add_event_handler(self._on_event, events.NewMessage(incoming=True))
            done: list[str] = []
            at = 0.0
            while client.is_connected():
                wanted = self.refs()
                if not wanted:
                    return self._set("IDLE", "no channels in the settings")
                if wanted != done or time.monotonic() - at > RESOLVE_EVERY_S:
                    await self._resolve(client, wanted)
                    done, at = wanted, time.monotonic()
                    self._set("CONNECTED", f"{len(self.chats)} of {len(wanted)} channels")
                    self.health.ok(0)
                await asyncio.sleep(self.poll_s)
            raise ConnectionError("connection to Telegram lost")
        finally:
            self.chats = {}
            with contextlib.suppress(Exception):
                await client.disconnect()

    # ---------------------------------------------------------------- channels
    async def _resolve(self, client: Any, refs: list[str]) -> None:
        """Match the listed channels with the chats this account is a member of."""
        by_key: dict[str, Any] = {}
        async for d in client.iter_dialogs():
            if not (d.is_channel or d.is_group):
                continue  # never private conversations
            by_key[str(d.id)] = d.entity
            names = [getattr(d.entity, "username", None), *(u.username for u in getattr(d.entity, "usernames", None) or [])]
            by_key |= {f"@{n.lower()}": d.entity for n in names if n}
        chats: dict[int, Chat] = {}
        problems: dict[str, str] = {}
        for ref in refs:
            try:
                entity = by_key.get(ref)
                if ref.startswith("+"):
                    entity = await self._from_invite(client, ref[1:])
                if entity is None:
                    problems[ref] = "the reading account is not a member of this channel"
                    continue
                chat_id = await client.get_peer_id(entity)
                chats[chat_id] = Chat(ref, getattr(entity, "title", None) or ref, await self._admins(client, entity))
            except Exception as e:  # noqa: BLE001 - one bad channel must not stop the others
                problems[ref] = f"{type(e).__name__}: {e}"[:160]
        self.chats, self.problems = chats, problems

    @staticmethod
    async def _from_invite(client: Any, invite: str) -> Any:
        from telethon.tl.functions.messages import CheckChatInviteRequest

        return getattr(await client(CheckChatInviteRequest(invite)), "chat", None)  # `chat` only comes back for a member

    @staticmethod
    async def _admins(client: Any, entity: Any) -> set[int] | None:
        from telethon.tl import types as t

        if getattr(entity, "broadcast", False):
            return None
        kinds = (t.ChannelParticipantAdmin, t.ChannelParticipantCreator, t.ChatParticipantAdmin, t.ChatParticipantCreator)
        try:
            # a basic group ignores the filter and returns every member, so the kind is checked here as well
            return {u.id async for u in client.iter_participants(entity, filter=t.ChannelParticipantsAdmins) if isinstance(u.participant, kinds)}
        except Exception:  # noqa: BLE001 - hidden member list: nobody counts as an admin
            return set()

    # ---------------------------------------------------------------- messages
    async def _on_event(self, event: Any) -> None:
        chat = self.chats.get(event.chat_id)
        if chat is None:
            return
        m = event.message
        now = datetime.now(UTC)
        self.last_message_at[chat.ref] = now
        if (now - m.date).total_seconds() > MAX_MESSAGE_AGE_S:
            return
        # an admin who posts anonymously is sent under the group's own id
        by_admin = chat.admins is None or event.sender_id in chat.admins or event.sender_id == event.chat_id
        links = [e.url for e in m.entities or [] if getattr(e, "url", None)]
        links += [b.type.url for row in getattr(m.reply_markup, "rows", None) or [] for b in row.buttons if getattr(b.type, "url", None)]
        self.on_message(ChannelMessage(chat.ref, chat.title, "\n".join([m.message or "", *links]), by_admin))
