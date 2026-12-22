"""Jito block engine: sends one signed transaction straight to the validators, out of reach of sandwich bots.

Verified 2026-12-22: docs.jito.wtf/lowlatencytxnsend (POST /api/v1/transactions, base64, minimum tip 1000 lamports, no
preflight) and a live getTipAccounts call for the addresses below. Jupiter puts the tip transfer inside the swap itself
(`jitoTipLamports`), so a swap that does not go through pays no tip.
"""
from __future__ import annotations

from app.integrations.http import HttpClient, IntegrationError
from app.integrations.solana_rpc import RpcError, RpcRejected

MIN_TIP_LAMPORTS = 1000
TIP_ACCOUNTS = frozenset({
    "96gYZGLnJYVFmbjzopPSU6QiEV5fGqZNyN9nmNhvrZU5", "HFqU5x63VTqvQss8hp11i4wVV8bD44PvwucfZ2bU7gRe",
    "Cw8CFyM9FkoMi7K7Crf6HNQqf4uEMzpKw6QNghXLvLkY", "ADaUMid9yfUytqMBgopwjb2DTLSokTSzL1zt6iGPaS49",
    "DfXygSm4jCyNCybVYYK6DwvWqjKee8pbDmJGcLWNDXjh", "ADuUkR4vqLUMWXxW9gh6D6L8pMSawimctcNZ5pGwDcEt",
    "DttWaMuVvTiduZRnguLF7jNxTgiMBZ1hyAumKUiL2KRL", "3AVi9Tg9Uo68tJfuvoKvqKNWKkC5wPdSSdeBnizKZ6jT",
})


class JitoClient:
    def __init__(self, http: HttpClient) -> None:
        self.http = http  # no automatic retries: after a timeout, a second answer would hide that the first one may have worked

    async def send(self, tx_b64: str) -> str:
        """RpcRejected: certainly not accepted. RpcError: unknown, it may still land."""
        try:
            r = await self.http.post("/api/v1/transactions", json={"jsonrpc": "2.0", "id": 1, "method": "sendTransaction",
                                                                   "params": [tx_b64, {"encoding": "base64"}]})
        except IntegrationError as e:
            refused = e.status is not None and 400 <= e.status < 500 and e.status != 408
            raise (RpcRejected if refused else RpcError)(str(e)) from None
        if not r or "result" not in r:
            err = str((r or {}).get("error"))
            raise (RpcError if not r or "already" in err.lower() else RpcRejected)(f"jito: {err}")
        return r["result"]
