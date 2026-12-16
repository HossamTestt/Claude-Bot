"""Common agent infrastructure: status, heartbeat, counters, timed runs."""
from __future__ import annotations

import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.agents.logger import LoggerAgent


class AgentStatus(StrEnum):
    IDLE = "IDLE"
    RUNNING = "RUNNING"
    ERROR = "ERROR"
    STOPPED = "STOPPED"
    HALTED = "HALTED"


@dataclass
class AgentStats:
    name: str
    code: str
    role: str
    status: AgentStatus = AgentStatus.IDLE
    last_activity: datetime | None = None
    last_heartbeat: datetime | None = None
    last_error: str | None = None
    tasks_completed: int = 0
    errors: int = 0
    consecutive_errors: int = 0
    items_processed: int = 0
    total_ms: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        runs = self.tasks_completed + self.errors
        return {
            "name": self.name,
            "code": self.code,
            "role": self.role,
            "status": self.status.value,
            "last_activity": self.last_activity.isoformat() if self.last_activity else None,
            "last_heartbeat": self.last_heartbeat.isoformat() if self.last_heartbeat else None,
            "last_error": self.last_error,
            "tasks_completed": self.tasks_completed,
            "errors": self.errors,
            "items_processed": self.items_processed,
            "success_rate": round(self.tasks_completed / runs, 4) if runs else None,
            "avg_ms": round(self.total_ms / runs) if runs else None,
            **self.extra,
        }


class BaseAgent:
    name = "BASE"
    code = "00"
    role = ""

    def __init__(self, logger: LoggerAgent | None = None) -> None:
        self.stats = AgentStats(name=self.name, code=self.code, role=self.role)
        self.logger = logger

    def heartbeat(self) -> None:
        self.stats.last_heartbeat = datetime.now(UTC)

    @asynccontextmanager
    async def task(self, label: str, items_in: int = 0):
        """Wrap one unit of work: timing, counters, status, persisted agent_run."""
        self.stats.status = AgentStatus.RUNNING
        self.heartbeat()
        t0 = time.monotonic()
        ctx: dict[str, Any] = {"items_out": 0}
        try:
            yield ctx
        except Exception as e:
            ms = int((time.monotonic() - t0) * 1000)
            self.stats.errors += 1
            self.stats.consecutive_errors += 1
            self.stats.total_ms += ms
            self.stats.last_error = f"{label}: {type(e).__name__}: {e}"[:500]
            self.stats.status = AgentStatus.ERROR
            self.stats.last_activity = datetime.now(UTC)
            if self.logger:
                await self.logger.agent_run(self.name, "error", items_in, 0, ms, self.stats.last_error)
                await self.logger.log("ERROR", self.name, "agent_failure", self.stats.last_error)
            raise
        else:
            ms = int((time.monotonic() - t0) * 1000)
            self.stats.tasks_completed += 1
            self.stats.consecutive_errors = 0
            self.stats.items_processed += items_in
            self.stats.total_ms += ms
            self.stats.status = AgentStatus.IDLE
            self.stats.last_activity = datetime.now(UTC)
            if self.logger:
                await self.logger.agent_run(self.name, "ok", items_in, ctx["items_out"], ms, None)
