"""AGENT 06 — LOGGER: structured, persistent, auditable operational record."""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from app.agents.base import BaseAgent
from app.db.models import AgentRun, RiskEvent, SystemLog
from app.db.session import Database
from app.logging_setup import redact

LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


class LoggerAgent(BaseAgent):
    name = "LOGGER"
    code = "06"
    role = "Audit trail & observability"

    def __init__(self, db: Database) -> None:
        super().__init__(logger=None)
        self.db = db
        self.py = logging.getLogger("grokbot")
        self.write_failures = 0

    async def log(self, level: str, agent: str, event: str, message: str, data: dict[str, Any] | None = None) -> None:
        level = level.upper() if level.upper() in LEVELS else "INFO"
        message = redact(message)
        self.py.log(getattr(logging, level), "[%s] %s: %s", agent, event, message)
        try:
            async with self.db.session() as s:
                s.add(SystemLog(level=level, agent=agent, event=event, message=message[:4000], data=_safe(data or {})))
            self.stats.tasks_completed += 1
            self.stats.last_activity = datetime.now(UTC)
            self.heartbeat()
        except Exception as e:  # DB outage must never crash the caller
            self.write_failures += 1
            self.stats.errors += 1
            self.stats.last_error = f"db write failed: {type(e).__name__}"
            self.py.error("LOGGER persistence failure (%s): %s", type(e).__name__, message)

    async def agent_run(self, agent: str, status: str, items_in: int, items_out: int, ms: int, error: str | None) -> None:
        try:
            async with self.db.session() as s:
                s.add(AgentRun(agent=agent, status=status, items_in=items_in, items_out=items_out, duration_ms=ms,
                               error=redact(error) if error else None, finished_at=datetime.now(UTC)))
        except Exception as e:
            self.write_failures += 1
            self.py.error("LOGGER could not persist agent run: %s", type(e).__name__)

    async def risk_event(self, kind: str, severity: str, message: str, position_id: int | None = None, data: dict[str, Any] | None = None) -> None:
        try:
            async with self.db.session() as s:
                s.add(RiskEvent(kind=kind, severity=severity, message=redact(message), position_id=position_id, data=_safe(data or {})))
        except Exception as e:
            self.write_failures += 1
            self.py.error("LOGGER could not persist risk event: %s", type(e).__name__)
        await self.log("WARNING" if severity != "CRITICAL" else "CRITICAL", "RISK", kind, message, data)


def _safe(d: dict[str, Any]) -> dict[str, Any]:
    """Make JSON-safe and redact string values."""
    out: dict[str, Any] = {}
    for k, v in d.items():
        if isinstance(v, str):
            out[k] = redact(v)
        elif isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
        elif isinstance(v, dict):
            out[k] = _safe(v)
        elif isinstance(v, (list, tuple)):
            out[k] = [redact(x) if isinstance(x, str) else x if isinstance(x, (int, float, bool, type(None))) else str(x) for x in v]
        else:
            out[k] = str(v)
    return out
