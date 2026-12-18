"""Test fixtures: an in-process fake of DexScreener / RugCheck / Jupiter / Solana RPC.

All external HTTP is served by httpx.MockTransport — tests never touch the network.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("API_KEY", "test-key-" + "x" * 40)

from app.config import Settings  # noqa: E402
from app.db.models import Base  # noqa: E402
from app.db.session import Database  # noqa: E402
from app.integrations.jupiter import SOL_MINT  # noqa: E402
from app.schemas.agents import Candidate, MarketData  # noqa: E402

API_KEY = os.environ["API_KEY"]
GOOD = "GoodToken1111111111111111111111111111111pump"
BAD = "BadToken11111111111111111111111111111111pump"


@dataclass
class FakeToken:
    mint: str
    symbol: str
    price: float = 0.001
    decimals: int = 6
    liquidity: float | None = 200_000
    mcap: float = 2_000_000
    vol_m5: float = 30_000
    vol_h1: float = 120_000
    buys_m5: int = 120
    sells_m5: int = 60
    buys_h1: int = 900
    sells_h1: int = 500
    chg_m5: float = 3
    chg_h1: float = 40
    age_minutes: float = 180
    mint_authority: str | None = None
    freeze_authority: str | None = None
    top_holders: list[float] = field(default_factory=lambda: [3, 2, 2, 2, 1.5, 1.5, 1, 1, 0.5, 0.5])
    holders: int = 3000
    risks: list[dict[str, Any]] = field(default_factory=list)
    lp_locked: float = 100
    rugged: bool = False
    closes: list[float] | None = None  # 1-minute closes served as GeckoTerminal OHLCV (None → no chart)


def uptrend_closes(price: float, n: int = 40, step: float = 0.004) -> list[float]:
    """Steady climb with small pullbacks, ending at `price` (EMA9 > EMA21, RSI healthy, not overbought)."""
    out = []
    p = price / (1 + step * 0.6) ** n
    for i in range(n):
        p *= (1 + step) if i % 3 else (1 - step * 0.8)
        out.append(p)
    scale = price / out[-1]
    return [x * scale for x in out]


class FakeMarket:
    def __init__(self) -> None:
        self.tokens: dict[str, FakeToken] = {}
        self.sol_price = 150.0
        self.fail: set[str] = set()  # hosts to fail with 503: {"rugcheck", "rpc", "jupiter", "dex"}
        self.calls: list[str] = []
        self.quote_impact = 0.003  # 0.3% route impact

    def add(self, t: FakeToken) -> FakeToken:
        self.tokens[t.mint] = t
        return t

    # ---------------------------------------------------------------- handler
    def handler(self, req: httpx.Request) -> httpx.Response:
        host = req.url.host
        path = req.url.path
        self.calls.append(f"{req.method} {host}{path}")
        key = {"api.dexscreener.com": "dex", "api.rugcheck.xyz": "rugcheck", "lite-api.jup.ag": "jupiter",
               "api.geckoterminal.com": "gecko"}.get(host, "rpc")
        if key in self.fail:
            return httpx.Response(503, text="unavailable")
        if key == "dex":
            return self._dex(path)
        if key == "rugcheck":
            return self._rug(path)
        if key == "jupiter":
            return self._jup(req)
        if key == "gecko":
            return self._gecko(path)
        return self._rpc(json.loads(req.content))

    def _pair(self, t: FakeToken) -> dict[str, Any]:
        created = int((datetime.now(UTC) - timedelta(minutes=t.age_minutes)).timestamp() * 1000)
        return {
            "chainId": "solana", "dexId": "raydium", "pairAddress": f"pair-{t.mint[:10]}",
            "baseToken": {"address": t.mint, "symbol": t.symbol, "name": t.symbol},
            "quoteToken": {"address": SOL_MINT, "symbol": "SOL"}, "priceUsd": str(t.price),
            "txns": {"m5": {"buys": t.buys_m5, "sells": t.sells_m5}, "h1": {"buys": t.buys_h1, "sells": t.sells_h1},
                     "h24": {"buys": t.buys_h1 * 5, "sells": t.sells_h1 * 5}},
            "volume": {"m5": t.vol_m5, "h1": t.vol_h1, "h24": t.vol_h1 * 10},
            "priceChange": {"m5": t.chg_m5, "h1": t.chg_h1, "h24": t.chg_h1},
            "liquidity": {"usd": t.liquidity} if t.liquidity is not None else {}, "marketCap": t.mcap, "fdv": t.mcap,
            "pairCreatedAt": created,
        }

    def _dex(self, path: str) -> httpx.Response:
        if path.startswith("/token-profiles/latest") or path.startswith("/token-boosts/latest"):
            return httpx.Response(200, json=[{"chainId": "solana", "tokenAddress": m} for m in self.tokens])
        if path.startswith("/tokens/v1/solana/"):
            mints = path.rsplit("/", 1)[1].split(",")
            return httpx.Response(200, json=[self._pair(self.tokens[m]) for m in mints if m in self.tokens])
        return httpx.Response(404)

    def _gecko(self, path: str) -> httpx.Response:
        pair = path.split("/pools/")[1].split("/")[0]
        t = next((x for x in self.tokens.values() if f"pair-{x.mint[:10]}" == pair), None)
        rows = []
        if t and t.closes:
            t0 = int(datetime.now(UTC).timestamp()) - 60 * len(t.closes)
            prev = t.closes[0]
            for i, c in enumerate(t.closes):
                o = prev
                rows.append([t0 + 60 * i, o, max(o, c) * 1.001, min(o, c) * 0.999, c, 1000.0])
                prev = c
        return httpx.Response(200, json={"data": {"attributes": {"ohlcv_list": rows}}})

    def _rug(self, path: str) -> httpx.Response:
        mint = path.split("/")[3]
        t = self.tokens.get(mint)
        if not t:
            return httpx.Response(404, json={"error": "not found"})
        supply = 1_000_000_000 * 10**t.decimals
        pair = f"pair-{t.mint[:10]}"
        holders = [{"address": f"acct{i}", "owner": f"owner{i}", "pct": p} for i, p in enumerate(t.top_holders)]
        holders.insert(0, {"address": "poolvault", "owner": pair, "pct": 40.0})  # AMM pool — must be excluded
        return httpx.Response(200, json={
            "mint": mint, "token": {"mintAuthority": t.mint_authority, "freezeAuthority": t.freeze_authority, "supply": supply, "decimals": t.decimals},
            "topHolders": holders, "knownAccounts": {pair: {"name": "AMM", "type": "AMM"}}, "risks": t.risks, "rugged": t.rugged,
            "totalHolders": t.holders, "score_normalised": 1, "transferFee": {"pct": 0},
            "markets": [{"pubkey": pair, "lp": {"lpLockedPct": t.lp_locked}}], "insiderNetworks": [],
        })

    def _jup(self, req: httpx.Request) -> httpx.Response:
        if req.url.path == "/price/v3":
            ids = req.url.params["ids"].split(",")
            out = {}
            for m in ids:
                if m == SOL_MINT:
                    out[m] = {"usdPrice": self.sol_price, "decimals": 9}
                elif m in self.tokens:
                    out[m] = {"usdPrice": self.tokens[m].price, "decimals": self.tokens[m].decimals}
            return httpx.Response(200, json=out)
        if req.url.path == "/swap/v1/quote":
            p = req.url.params
            amt = int(p["amount"])
            inm, outm = p["inputMint"], p["outputMint"]
            if inm == SOL_MINT:
                t = self.tokens[outm]
                usd = amt / 1e9 * self.sol_price
                out = int(usd / t.price * 10**t.decimals * (1 - self.quote_impact))
            else:
                t = self.tokens[inm]
                usd = amt / 10**t.decimals * t.price
                out = int(usd / self.sol_price * 1e9 * (1 - self.quote_impact))
            return httpx.Response(200, json={"inputMint": inm, "outputMint": outm, "inAmount": str(amt), "outAmount": str(out),
                                             "otherAmountThreshold": str(out), "slippageBps": int(p["slippageBps"]), "priceImpactPct": "0.003",
                                             "routePlan": [{"swapInfo": {"label": "FakeAMM"}}]})
        return httpx.Response(404)

    def _rpc(self, body: dict[str, Any]) -> httpx.Response:
        method, params = body["method"], body.get("params") or []
        if method == "getAccountInfo":
            t = self.tokens.get(params[0])
            if not t:
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"value": None}})
            info = {"decimals": t.decimals, "mintAuthority": t.mint_authority, "freezeAuthority": t.freeze_authority,
                    "supply": str(10**15), "isInitialized": True}
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"value": {
                "data": {"parsed": {"type": "mint", "info": info}, "program": "spl-token"}}}})
        if method == "getBlockHeight":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": 100})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32601, "message": "not mocked"}})


@pytest.fixture
def market() -> FakeMarket:
    return FakeMarket()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}", api_key=API_KEY, log_json=False,
                    supervisor_autostart=False, solana_rpc_urls="https://rpc1.test,https://rpc2.test", live_trading_enabled=False)


@pytest_asyncio.fixture
async def db(settings: Settings):
    d = Database(settings.database_url)
    async with d.engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    yield d
    await d.dispose()


@pytest_asyncio.fixture
async def services(settings: Settings, db: Database, market: FakeMarket):
    from app.services import build_services

    svc = build_services(settings, db=db, transport=httpx.MockTransport(market.handler))
    for c in svc.http_clients:
        c.backoff_base = 0.001  # fast retries in tests
    svc.executor.retry_delay_s = 0.001
    yield svc
    await svc.aclose()


@pytest_asyncio.fixture
async def supervisor(services):
    from app.agents.supervisor import Supervisor

    sup = Supervisor(services)
    await sup.start(run_loops=False)
    yield sup
    await sup.stop()


def make_candidate(**kw: Any) -> Candidate:
    now = datetime.now(UTC)
    md = dict(source="test", fetched_at=now, price_usd=0.001, liquidity_usd=200_000, market_cap_usd=2_000_000, volume_m5=30_000,
              volume_h1=120_000, buys_m5=120, sells_m5=60, buys_h1=900, sells_h1=500, price_change_m5=3, price_change_h1=40,
              pair_created_at=now - timedelta(minutes=180), pair_address="pair-x")
    md.update(kw.pop("market", {}))
    return Candidate(mint=kw.pop("mint", GOOD), symbol=kw.pop("symbol", "GOOD"), discovery_source="test", market=MarketData(**md), **kw)
