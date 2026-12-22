"""Solana JSON-RPC client with multi-endpoint failover (raw JSON-RPC over httpx)."""
from __future__ import annotations

import itertools
import logging
from typing import Any

from app.integrations.http import HttpClient, IntegrationError

log = logging.getLogger(__name__)


class RpcError(Exception):
    pass


class RpcRejected(RpcError):
    """The node answered and refused, and no other node was asked before: a transaction sent this way did not go out."""


class SolanaRpc:
    def __init__(self, clients: list[HttpClient]) -> None:
        if not clients:
            raise ValueError("at least one RPC endpoint required")
        self.clients = clients
        self._ids = itertools.count(1)
        self._primary = 0

    async def call(self, method: str, params: list[Any] | None = None) -> Any:
        errors: list[str] = []
        n = len(self.clients)
        for k in range(n):
            idx = (self._primary + k) % n
            client = self.clients[idx]
            try:
                resp = await client.post("", json={"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params or []})
            except IntegrationError as e:
                errors.append(str(e))
                continue
            if resp is None:
                errors.append("empty response")
                continue
            if "error" in resp:
                err = resp["error"]
                # rate-limit style errors → try next endpoint; semantic errors → raise
                if isinstance(err, dict) and err.get("code") in (429, -32005, -32429):
                    errors.append(f"rate limited: {err}")
                    continue
                raise (RpcError if errors or "already" in str(err).lower() else RpcRejected)(f"{method}: {err}")
            if idx != self._primary:
                log.warning("RPC failover: switching primary to endpoint #%d", idx)
                self._primary = idx
            return resp.get("result")
        raise RpcError(f"{method}: all RPC endpoints failed: {errors[-3:]}")

    async def get_mint_info(self, mint: str) -> dict[str, Any] | None:
        res = await self.call("getAccountInfo", [mint, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        val = (res or {}).get("value")
        if not val:
            return None
        parsed = (val.get("data") or {}).get("parsed") if isinstance(val.get("data"), dict) else None
        if not parsed or parsed.get("type") != "mint":
            return None
        info = parsed["info"]
        info["_program"] = (val.get("data") or {}).get("program")
        return info

    async def largest_holders(self, mint: str) -> list[tuple[str | None, int]]:
        """(owner wallet, raw amount) of the largest token accounts, at most 20. Owner None = could not be read."""
        res = await self.call("getTokenLargestAccounts", [mint, {"commitment": "confirmed"}])
        accts = (res or {}).get("value") or []
        if not accts:
            return []
        info = await self.call("getMultipleAccounts", [[a["address"] for a in accts], {"encoding": "jsonParsed", "commitment": "confirmed"}])
        owners: list[str | None] = []
        for v in (info or {}).get("value") or []:
            parsed = ((v or {}).get("data") or {}).get("parsed") if isinstance((v or {}).get("data"), dict) else None
            owners.append(((parsed or {}).get("info") or {}).get("owner"))
        if len(owners) != len(accts):
            return []
        return [(o, int(a["amount"])) for o, a in zip(owners, accts, strict=True)]

    async def system_balances(self, wallets: list[str]) -> dict[str, int]:
        """Lamports of the addresses that are ordinary wallets (owned by the System program); others are left out."""
        res = await self.call("getMultipleAccounts", [wallets, {"encoding": "base64", "commitment": "confirmed"}])
        vals = (res or {}).get("value") or []
        return {w: int(v["lamports"]) for w, v in zip(wallets, vals, strict=False) if v and v.get("owner") == "1" * 32}

    async def get_balance_lamports(self, pubkey: str) -> int:
        res = await self.call("getBalance", [pubkey, {"commitment": "confirmed"}])
        return int(res["value"])

    async def get_latest_blockhash(self) -> tuple[str, int]:
        """(blockhash, lastValidBlockHeight) for building a transaction."""
        res = await self.call("getLatestBlockhash", [{"commitment": "confirmed"}])
        v = res["value"]
        return str(v["blockhash"]), int(v["lastValidBlockHeight"])

    async def get_signatures_for_address(self, address: str, limit: int = 25, *, before: str | None = None,
                                         until: str | None = None) -> list[dict[str, Any]]:
        """Newest first. `before`: start below this signature (paging back); `until`: stop at this one (exclusive)."""
        opts: dict[str, Any] = {"limit": limit, "commitment": "confirmed"}
        if before:
            opts["before"] = before
        if until:
            opts["until"] = until
        res = await self.call("getSignaturesForAddress", [address, opts])
        return list(res or [])

    async def get_block_height(self) -> int:
        return int(await self.call("getBlockHeight", [{"commitment": "confirmed"}]))

    async def get_token_balance_raw(self, owner: str, mint: str) -> int:
        res = await self.call("getTokenAccountsByOwner", [owner, {"mint": mint}, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        total = 0
        for acc in (res or {}).get("value", []):
            amt = acc["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"]
            total += int(amt)
        return total

    async def simulate(self, tx_b64: str, account: str) -> dict[str, Any]:
        res = await self.call(
            "simulateTransaction",
            [tx_b64, {"encoding": "base64", "commitment": "processed", "sigVerify": False, "replaceRecentBlockhash": True,
                      "accounts": {"encoding": "base64", "addresses": [account]}}],
        )
        return (res or {}).get("value") or {}

    async def send(self, tx_b64: str) -> str:
        return await self.call("sendTransaction", [tx_b64, {"encoding": "base64", "skipPreflight": False, "maxRetries": 2, "preflightCommitment": "confirmed"}])

    async def signature_status(self, sig: str) -> dict[str, Any] | None:
        res = await self.call("getSignatureStatuses", [[sig], {"searchTransactionHistory": True}])
        vals = (res or {}).get("value") or [None]
        return vals[0]

    async def get_transaction(self, sig: str) -> dict[str, Any] | None:
        return await self.call("getTransaction", [sig, {"encoding": "jsonParsed", "commitment": "confirmed", "maxSupportedTransactionVersion": 1}])  # v1 transactions exist on mainnet (seen live 2026-12)
