"""Discovery source health: one record per source (WebSocket streams and polled APIs).

Every discovery source reports into a `SourceHealth`: connection state, the last event, a rolling
events-per-minute rate, processed / rejected / duplicate counts, API and rate-limit errors and
reconnects. `DiscoveryHealth.alerts()` turns a disconnected WebSocket (or a polled source that has
not succeeded for a while) into one alert per outage, and one "restored" notice when it recovers.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any


def _iso(t: datetime | None) -> str | None:
    return t.isoformat() if t else None


@dataclass
class SourceHealth:
    name: str
    kind: str  # "websocket" | "poll"
    description: str = ""
    enabled: bool = True
    connected: bool = False
    connected_since: datetime | None = None
    disconnected_since: datetime | None = None
    last_event_at: datetime | None = None
    last_success_at: datetime | None = None  # a poll that returned, or a WebSocket message
    last_error: str | None = None
    last_error_at: datetime | None = None
    events_total: int = 0
    processed: int = 0
    rejected: int = 0
    duplicates: int = 0
    api_errors: int = 0
    rate_limit_errors: int = 0
    reconnects: int = 0
    alerting: bool = False
    _recent: deque[datetime] = field(default_factory=lambda: deque(maxlen=20_000), repr=False)

    # ---- connection
    def on_connect(self, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        if self.connected_since is not None and not self.connected:
            self.reconnects += 1
        self.connected, self.connected_since, self.disconnected_since = True, now, None
        self.last_success_at = now

    def on_disconnect(self, err: str | None = None, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        if self.connected or self.disconnected_since is None:
            self.disconnected_since = now
        self.connected = False
        if err:
            self.error(err, now=now)

    # ---- traffic
    def event(self, now: datetime | None = None, n: int = 1) -> None:
        now = now or datetime.now(UTC)
        self.events_total += n
        self.last_event_at = self.last_success_at = now
        for _ in range(min(n, 1000)):
            self._recent.append(now)

    def success(self, now: datetime | None = None) -> None:
        self.last_success_at = now or datetime.now(UTC)
        if self.kind == "poll":
            self.connected, self.disconnected_since = True, None

    def error(self, err: str, rate_limited: bool = False, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        self.last_error, self.last_error_at = err[:300], now
        if rate_limited:
            self.rate_limit_errors += 1
        else:
            self.api_errors += 1
        if self.kind == "poll" and self.disconnected_since is None and (self.last_success_at is None or now - self.last_success_at > timedelta(minutes=1)):
            self.connected, self.disconnected_since = False, self.last_success_at or now

    def events_per_minute(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        cut = now - timedelta(minutes=1)
        while self._recent and self._recent[0] < cut:
            self._recent.popleft()
        return len(self._recent)

    def to_dict(self, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now(UTC)
        return {
            "name": self.name, "kind": self.kind, "description": self.description, "enabled": self.enabled,
            "connected": self.connected, "connected_since": _iso(self.connected_since), "disconnected_since": _iso(self.disconnected_since),
            "last_event_at": _iso(self.last_event_at), "last_success_at": _iso(self.last_success_at),
            "events_per_minute": self.events_per_minute(now), "events_total": self.events_total,
            "processed": self.processed, "rejected": self.rejected, "duplicates": self.duplicates,
            "api_errors": self.api_errors, "rate_limit_errors": self.rate_limit_errors, "reconnects": self.reconnects,
            "last_error": self.last_error, "last_error_at": _iso(self.last_error_at), "alerting": self.alerting,
        }


class DiscoveryHealth:
    def __init__(self, alert_after_seconds: int = 120, poll_stale_minutes: int = 10) -> None:
        self.sources: dict[str, SourceHealth] = {}
        self.alert_after = timedelta(seconds=alert_after_seconds)
        self.poll_stale = timedelta(minutes=poll_stale_minutes)
        self.backlog: dict[str, int] = {}

    def source(self, name: str, kind: str = "poll", description: str = "") -> SourceHealth:
        if name not in self.sources:
            self.sources[name] = SourceHealth(name=name, kind=kind, description=description)
        return self.sources[name]

    def _down_since(self, s: SourceHealth, now: datetime) -> datetime | None:
        if not s.enabled:
            return None
        if s.kind == "websocket":
            return None if s.connected else (s.disconnected_since or s.connected_since)
        last = s.last_success_at
        if last is None:
            return s.disconnected_since
        return last if now - last > self.poll_stale else None

    def alerts(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Edge-triggered: 'down' once per outage after alert_after, then 'restored' once."""
        now = now or datetime.now(UTC)
        out: list[dict[str, Any]] = []
        for s in self.sources.values():
            since = self._down_since(s, now)
            down = since is not None and now - since >= (self.alert_after if s.kind == "websocket" else timedelta(0))
            if down and not s.alerting:
                s.alerting = True
                out.append({"source": s.name, "state": "down", "since": _iso(since), "last_error": s.last_error})
            elif since is None and s.alerting:
                s.alerting = False
                out.append({"source": s.name, "state": "restored", "since": _iso(now)})
        return out

    def snapshot(self, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now(UTC)
        items = [s.to_dict(now) for s in self.sources.values()]
        return {
            "sources": sorted(items, key=lambda d: d["name"]),
            "backlog": dict(self.backlog),
            "active": sum(1 for d in items if d["enabled"] and d["connected"]),
            "down": [d["name"] for d in items if d["alerting"]],
            "at": now.isoformat(),
        }


__all__ = ["DiscoveryHealth", "SourceHealth"]
