"""Resilient HTTP client: retries w/ exponential backoff + jitter, 429/Retry-After handling,
per-integration rate limiting and health tracking."""
from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


class IntegrationError(Exception):
    def __init__(self, integration: str, message: str, status: int | None = None) -> None:
        super().__init__(f"{integration}: {message}")
        self.integration = integration
        self.status = status


@dataclass
class IntegrationHealth:
    name: str
    requires_credentials: bool = False
    configured: bool = True
    status: str = "UNKNOWN"
    last_ok_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error: str | None = None
    last_latency_ms: int | None = None
    success_count: int = 0
    error_count: int = 0
    consecutive_errors: int = 0

    def ok(self, latency_ms: int) -> None:
        self.status = "OK"
        self.last_ok_at = datetime.now(UTC)
        self.last_latency_ms = latency_ms
        self.success_count += 1
        self.consecutive_errors = 0

    def fail(self, err: str) -> None:
        self.error_count += 1
        self.consecutive_errors += 1
        self.last_error_at = datetime.now(UTC)
        self.last_error = err[:500]
        self.status = "DOWN" if self.consecutive_errors >= 3 else "DEGRADED"


class HealthRegistry:
    def __init__(self) -> None:
        self.items: dict[str, IntegrationHealth] = {}

    def get(self, name: str, **kw: Any) -> IntegrationHealth:
        if name not in self.items:
            self.items[name] = IntegrationHealth(name=name, **kw)
        return self.items[name]


@dataclass
class RateLimiter:
    """Simple token bucket (requests per second)."""
    rate: float
    burst: int = 5
    _tokens: float = field(init=False)
    _last: float = field(init=False)
    _lock: asyncio.Lock = field(init=False, default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        self._tokens = float(self.burst)
        self._last = time.monotonic()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self._tokens = min(self.burst, self._tokens + (now - self._last) * self.rate)
                self._last = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return
                await asyncio.sleep((1 - self._tokens) / self.rate)


class HttpClient:
    def __init__(
        self,
        name: str,
        base_url: str,
        health: IntegrationHealth,
        *,
        rate_per_sec: float = 4.0,
        timeout: float = 15.0,
        max_retries: int = 3,
        backoff_base: float = 0.5,
        headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = name
        self.health = health
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.limiter = RateLimiter(rate=rate_per_sec, burst=max(1, int(rate_per_sec * 2)))
        self.client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout,
            headers={"User-Agent": "grokbot/1.0", "Accept": "application/json", **(headers or {})},
            transport=transport,
        )

    async def request(self, method: str, path: str, **kw: Any) -> Any:
        last_err = "unknown"
        status: int | None = None
        for attempt in range(self.max_retries + 1):
            await self.limiter.acquire()
            t0 = time.monotonic()
            try:
                resp = await self.client.request(method, path, **kw)
                status = resp.status_code
                if status in RETRYABLE_STATUS:
                    last_err = f"HTTP {status}"
                    retry_after = resp.headers.get("retry-after")
                    delay = float(retry_after) if retry_after and retry_after.isdigit() else None
                    await self._sleep(attempt, delay)
                    continue
                if status >= 400:
                    msg = f"HTTP {status}: {resp.text[:200]}"
                    self.health.fail(msg)
                    raise IntegrationError(self.name, msg, status)
                self.health.ok(int((time.monotonic() - t0) * 1000))
                if not resp.content:
                    return None
                return resp.json()
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_err = f"{type(e).__name__}: {e}"
                await self._sleep(attempt, None)
            except ValueError as e:  # invalid JSON
                self.health.fail(f"invalid JSON: {e}")
                raise IntegrationError(self.name, "invalid JSON response") from e
        self.health.fail(last_err)
        raise IntegrationError(self.name, f"failed after {self.max_retries + 1} attempts: {last_err}", status)

    async def _sleep(self, attempt: int, hint: float | None) -> None:
        if attempt >= self.max_retries:
            return
        delay = hint if hint is not None else self.backoff_base * (2**attempt) + random.uniform(0, self.backoff_base)
        await asyncio.sleep(min(delay, 20.0))

    async def get(self, path: str, **kw: Any) -> Any:
        return await self.request("GET", path, **kw)

    async def post(self, path: str, **kw: Any) -> Any:
        return await self.request("POST", path, **kw)

    async def aclose(self) -> None:
        await self.client.aclose()
