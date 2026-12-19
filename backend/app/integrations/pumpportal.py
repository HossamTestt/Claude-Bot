"""PumpPortal WebSocket client (public stream, no API key required).

Subscribes to live Pump.fun token creations (`subscribeNewToken`) and
Raydium/PumpSwap migrations (`subscribeMigration`) on wss://pumpportal.fun/api/data.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections import deque
from datetime import UTC, datetime
from typing import Any

import websockets

from app.integrations.http import IntegrationHealth

log = logging.getLogger(__name__)

DEFAULT_PUMPPORTAL_WS_URL = "wss://pumpportal.fun/api/data"


def parse_pumpportal_event(payload: dict[str, Any], received_at: datetime | None = None) -> dict[str, Any] | None:
    """Normalize a PumpPortal WebSocket message into a dashboard/scout event."""
    mint = payload.get("mint")
    if not isinstance(mint, str) or not mint.strip():
        return None
    tx_type = str(payload.get("txType") or "create").lower()
    if tx_type not in {"create", "migrate"} and "marketCapSol" not in payload and "initialBuy" not in payload:
        return None
    kind = "migrate" if tx_type == "migrate" else "create"
    now = received_at or datetime.now(UTC)
    return {
        "mint": mint.strip(),
        "symbol": payload.get("symbol") or None,
        "name": payload.get("name") or None,
        "tx_type": kind,
        "source": "pumpportal_migrate" if kind == "migrate" else "pumpportal_create",
        "pool": payload.get("pool") or ("raydium" if kind == "migrate" else "pump"),
        "market_cap_sol": _num(payload.get("marketCapSol")),
        "sol_amount": _num(payload.get("solAmount")),
        "initial_buy": _num(payload.get("initialBuy")),
        "v_sol_in_bonding_curve": _num(payload.get("vSolInBondingCurve")),
        "trader": payload.get("traderPublicKey") or None,
        "signature": payload.get("signature") or None,
        "received_at": now.isoformat(),
    }


def _num(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


class PumpPortalClient:
    """Background WebSocket listener for live Pump.fun creations and migrations."""

    def __init__(
        self,
        health: IntegrationHealth,
        ws_url: str = DEFAULT_PUMPPORTAL_WS_URL,
        max_events: int = 250,
    ) -> None:
        self.health = health
        self.source: Any = None  # optional engine.discovery_health.SourceHealth (connection / events / errors)
        self.ws_url = ws_url
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._stopping = asyncio.Event()
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def ingest_payload(self, payload: dict[str, Any], received_at: datetime | None = None) -> dict[str, Any] | None:
        """Parse and store a single JSON payload; returns the normalized event if accepted."""
        ev = parse_pumpportal_event(payload, received_at=received_at)
        if ev is not None:
            self._events.appendleft(ev)
        return ev

    def recent_events(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return newest Pump.fun events (most recent first)."""
        return list(self._events)[: max(0, limit)]

    def recent_mints(self, limit: int = 30, graduated_only: bool = False) -> list[tuple[str, str]]:
        """Return unique (mint, source) pairs from recent events, newest first."""
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for ev in self._events:
            if graduated_only and ev.get("tx_type") != "migrate":
                continue
            m = ev["mint"]
            if m in seen:
                continue
            seen.add(m)
            out.append((m, ev["source"]))
            if len(out) >= limit:
                break
        return out

    def start(self) -> None:
        if self.running:
            return
        self._stopping.clear()
        self._task = asyncio.create_task(self._run(), name="pumpportal-ws")

    async def stop(self) -> None:
        self._stopping.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None

    async def _run(self) -> None:
        backoff = 2.0
        while not self._stopping.is_set():
            try:
                async with websockets.connect(
                    self.ws_url,
                    ping_interval=20,
                    ping_timeout=20,
                    open_timeout=15,
                ) as ws:
                    await ws.send(json.dumps({"method": "subscribeNewToken"}))
                    await ws.send(json.dumps({"method": "subscribeMigration"}))
                    self.health.ok(0)
                    if self.source is not None:
                        self.source.on_connect()
                    backoff = 2.0
                    async for raw in ws:
                        if self._stopping.is_set():
                            break
                        try:
                            data = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(data, dict):
                            ev = self.ingest_payload(data)
                            if ev is not None:
                                self.health.ok(0)
                                if self.source is not None:
                                    self.source.event()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.health.fail(f"{type(exc).__name__}: {exc}"[:200])
                if self.source is not None:
                    self.source.on_disconnect(f"{type(exc).__name__}: {exc}"[:200])
                log.debug("PumpPortal WS error: %s", exc)
            if self._stopping.is_set():
                break
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=backoff)
            except TimeoutError:
                pass
            backoff = min(backoff * 2, 30.0)
