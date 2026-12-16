"""RugCheck adapter. Verified 2026-12-17: GET /v1/tokens/{mint}/report (no key required)."""
from __future__ import annotations

from typing import Any

from app.integrations.http import HttpClient


class RugCheckClient:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    async def report(self, mint: str) -> dict[str, Any]:
        data = await self.http.get(f"/v1/tokens/{mint}/report")
        return data or {}
