"""API authentication and rate limiting."""
from __future__ import annotations

import hmac
import time
from collections import defaultdict

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import get_settings

_bearer = HTTPBearer(auto_error=False)


def require_api_key(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> str:
    expected = get_settings().api_key.get_secret_value()
    if not expected or creds is None or not hmac.compare_digest(creds.credentials.encode(), expected.encode()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid or missing API key",
                            headers={"WWW-Authenticate": "Bearer"})
    return "api_user"


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_s: float) -> None:
        self.limit = limit
        self.window = window_s
        self.hits: dict[str, list[float]] = defaultdict(list)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        q = [t for t in self.hits[key] if now - t < self.window]
        if len(q) >= self.limit:
            self.hits[key] = q
            return False
        q.append(now)
        self.hits[key] = q
        if len(self.hits) > 10_000:  # bound memory
            self.hits.clear()
        return True


general_limiter = SlidingWindowLimiter(limit=240, window_s=60)
control_limiter = SlidingWindowLimiter(limit=20, window_s=60)


def _client(req: Request) -> str:
    return req.client.host if req.client else "unknown"


def rate_limit(req: Request) -> None:
    if not general_limiter.allow(_client(req)):
        raise HTTPException(status_code=429, detail="rate limit exceeded")


def control_rate_limit(req: Request) -> None:
    if not control_limiter.allow(_client(req)):
        raise HTTPException(status_code=429, detail="rate limit exceeded for control actions")
