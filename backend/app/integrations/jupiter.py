"""Jupiter adapter. Verified 2026-12-17 against lite-api.jup.ag:
GET /swap/v1/quote, POST /swap/v1/swap, GET /price/v3?ids=."""
from __future__ import annotations

from typing import Any

from app.integrations.http import HttpClient

SOL_MINT = "So11111111111111111111111111111111111111112"
LAMPORTS_PER_SOL = 1_000_000_000


class JupiterClient:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    async def quote(self, input_mint: str, output_mint: str, amount_raw: int, slippage_bps: int) -> dict[str, Any]:
        if amount_raw <= 0:
            raise ValueError("amount must be positive")
        q = await self.http.get(
            "/swap/v1/quote",
            params={
                "inputMint": input_mint,
                "outputMint": output_mint,
                "amount": str(amount_raw),
                "slippageBps": str(slippage_bps),
                "restrictIntermediateTokens": "true",
            },
        )
        if not q or "outAmount" not in q:
            raise ValueError(f"no route: {str(q)[:200]}")
        return q

    async def build_swap(self, quote: dict[str, Any], user_pubkey: str, max_priority_lamports: int, level: str = "high",
                         tip_lamports: int = 0) -> dict[str, Any]:
        """Priority fee up to the maximum, or a Jito tip of exactly `tip_lamports`: the API accepts one or the other."""
        return await self.http.post(
            "/swap/v1/swap",
            json={
                "quoteResponse": quote,
                "userPublicKey": user_pubkey,
                "wrapAndUnwrapSol": True,
                "dynamicComputeUnitLimit": True,
                "prioritizationFeeLamports": {"jitoTipLamports": tip_lamports} if tip_lamports else {
                    "priorityLevelWithMaxLamports": {"maxLamports": max_priority_lamports, "priorityLevel": level}
                } if max_priority_lamports else 0,
            },
        )

    async def prices(self, mints: list[str]) -> dict[str, dict[str, Any]]:
        """mint -> {usdPrice, decimals, liquidity, ...}. Missing mints are simply absent."""
        out: dict[str, dict[str, Any]] = {}
        for i in range(0, len(mints), 50):
            chunk = mints[i : i + 50]
            data = await self.http.get("/price/v3", params={"ids": ",".join(chunk)})
            for k, v in (data or {}).items():
                if isinstance(v, dict) and v.get("usdPrice") is not None:
                    out[k] = v
        return out

    async def sol_price(self) -> float:
        p = await self.prices([SOL_MINT])
        if SOL_MINT not in p:
            raise ValueError("SOL price unavailable")
        return float(p[SOL_MINT]["usdPrice"])
