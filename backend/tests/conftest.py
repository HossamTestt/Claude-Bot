"""Test fixtures: an in-process fake of DexScreener / RugCheck / Jupiter / Solana RPC.

All external HTTP is served by httpx.MockTransport — tests never touch the network.
"""
from __future__ import annotations

import base64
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
from app.integrations.http import RateLimiter  # noqa: E402
from app.integrations.jupiter import SOL_MINT  # noqa: E402
from app.schemas.agents import Candidate, MarketData  # noqa: E402

API_KEY = os.environ["API_KEY"]
GOOD = "GoodToken1111111111111111111111111111111pump"
BAD = "BadToken11111111111111111111111111111111pump"


def wallet_address() -> str:
    """An ordinary wallet (on the ed25519 curve), unlike Pubkey.new_unique(), which may look like a program address."""
    from solders.keypair import Keypair
    return str(Keypair().pubkey())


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
    insider_pct: float = 0  # share of the supply held by RugCheck insider wallet networks
    lp_locked: float = 100
    rugged: bool = False
    closes: list[float] | None = None  # 1-minute closes served as GeckoTerminal OHLCV (None → no chart)
    dex_id: str = "raydium"
    listed: bool = True  # appears in DexScreener's latest/boosted lists (launch tokens don't)
    creator: str | None = field(default_factory=lambda: wallet_address())  # RugCheck's creator; None = unknown
    creator_pct: float = 1.0
    hidden_tax_pct: float = 0.0  # what a real sell loses although the quote looks fine
    sell_blocked: bool = False  # honeypot: quotes work, the sell transaction fails on-chain
    wallets: list[str] = field(default_factory=lambda: [wallet_address() for _ in range(4)])  # ordinary holders
    extensions: list[dict[str, Any]] = field(default_factory=list)  # Token-2022, as jsonParsed
    new_pool: bool = False  # listed by GeckoTerminal's new_pools feed (a pool that just got liquidity)
    socials: list[str] = field(default_factory=list)  # DexScreener "info": website / X / Telegram links


def uptrend_closes(price: float, n: int = 40, step: float = 0.004) -> list[float]:
    """Steady climb with small pullbacks, ending at `price` (EMA9 > EMA21, RSI healthy, not overbought)."""
    out = []
    p = price / (1 + step * 0.6) ** n
    for i in range(n):
        p *= (1 + step) if i % 3 else (1 - step * 0.8)
        out.append(p)
    scale = price / out[-1]
    return [x * scale for x in out]


def pullback_bounce_closes(price: float, drop_pct: float = 0.15, rise: int = 30, drop: int = 8, bounce: int = 4) -> list[float]:
    """Rally, a ~13% pullback from the high, then green candles: a healthy dip that is bouncing (ends at `price`)."""
    xs = [1.0]
    for i in range(rise):
        xs.append(xs[-1] * (1.006 if i % 3 else 0.997))
    for _ in range(drop):
        xs.append(xs[-1] * (1 - drop_pct) ** (1 / drop))
    for _ in range(bounce):
        xs.append(xs[-1] * 1.006)
    k = price / xs[-1]
    return [x * k for x in xs]


@dataclass
class FakeLaunch:
    """A Pump.fun bonding curve served through fake Solana RPC (account data, curve transactions, largest holders)."""
    mint: str
    creator: str
    sol_bought: float = 12.0  # net SOL that went into the curve so far (sets reserves → price, progress)
    trades: list[tuple[str, float, int]] = field(default_factory=list)  # (trader, curve SOL delta, slot), oldest first
    holders: list[tuple[str, float]] = field(default_factory=list)  # (owner, % of supply), curve account added automatically
    complete: bool = False

    @property
    def curve(self) -> str:
        from app.integrations.pumpfun import bonding_curve_address
        return bonding_curve_address(self.mint)

    def reserves(self) -> tuple[int, int, int, int]:
        vs0, vt0 = 30_000_000_000, 1_073_000_000_000_000
        vs = vs0 + int(self.sol_bought * 1e9)
        vt = vt0 * vs0 // vs
        rt = 793_100_000_000_000 - (vt0 - vt)
        return vt, vs, rt, int(self.sol_bought * 1e9)

    def price_usd(self, sol_usd: float) -> float:
        vt, vs, _, _ = self.reserves()
        return (vs / 1e9) / (vt / 1e6) * sol_usd

    def account_data(self) -> str:
        import base64
        import struct

        from solders.pubkey import Pubkey
        vt, vs, rt, rs = self.reserves()
        raw = b"\x17" * 8 + struct.pack("<QQQQQ?", vt, vs, rt, rs, 1_000_000_000_000_000, self.complete) + bytes(Pubkey.from_string(self.creator))
        return base64.b64encode(raw).decode()


def healthy_launch_trades(creator: str, n_buyers: int = 24, n_sellers: int = 6) -> list[tuple[str, float, int]]:
    from solders.pubkey import Pubkey
    out = [(creator, 0.5, 100)]  # creator's dev buy in the creation slot
    for i in range(n_buyers):
        out.append((str(Pubkey.new_unique()), 0.4 + (i % 3) * 0.1, 101 + i))
    for i in range(n_sellers):
        out.append((str(Pubkey.new_unique()), -0.2, 101 + n_buyers + i))
    return out


class FakeMarket:
    def __init__(self) -> None:
        self.tokens: dict[str, FakeToken] = {}
        self.sol_price = 150.0
        self.fail: set[str] = set()  # hosts to fail with 503: {"rugcheck", "rpc", "jupiter", "dex"}
        self.calls: list[str] = []
        self.quote_impact = 0.003  # 0.3% route impact
        self.no_sell_route: set[str] = set()  # mints Jupiter cannot quote a sell for
        self.launches: dict[str, FakeLaunch] = {}

    def add_launch(self, launch: FakeLaunch, symbol: str = "LAUNCH") -> FakeLaunch:
        self.launches[launch.mint] = launch
        if not launch.holders:
            launch.holders = [(launch.creator, 3.0)] + [(wallet_address(), 1.5) for _ in range(15)]
        self.tokens[launch.mint] = FakeToken(launch.mint, symbol, price=launch.price_usd(self.sol_price), dex_id="pumpfun", listed=False,
                                             age_minutes=3, liquidity=launch.sol_bought * self.sol_price)
        return launch

    def sync_launch(self, launch: FakeLaunch) -> None:
        """Keep the token's quoted price in line with the curve after changing reserves."""
        self.tokens[launch.mint].price = launch.price_usd(self.sol_price)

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
            "chainId": "solana", "dexId": t.dex_id, "pairAddress": f"pair-{t.mint[:10]}",
            "baseToken": {"address": t.mint, "symbol": t.symbol, "name": t.symbol},
            "quoteToken": {"address": SOL_MINT, "symbol": "SOL"}, "priceUsd": str(t.price),
            "txns": {"m5": {"buys": t.buys_m5, "sells": t.sells_m5}, "h1": {"buys": t.buys_h1, "sells": t.sells_h1},
                     "h24": {"buys": t.buys_h1 * 5, "sells": t.sells_h1 * 5}},
            "volume": {"m5": t.vol_m5, "h1": t.vol_h1, "h24": t.vol_h1 * 10},
            "priceChange": {"m5": t.chg_m5, "h1": t.chg_h1, "h24": t.chg_h1},
            "liquidity": {"usd": t.liquidity} if t.liquidity is not None else {}, "marketCap": t.mcap, "fdv": t.mcap,
            "pairCreatedAt": created,
            **({"info": {"websites": [{"url": u} for u in t.socials if "t.me" not in u and "x.com" not in u],
                         "socials": [{"type": "x" if "x.com" in u else "telegram", "url": u} for u in t.socials if "t.me" in u or "x.com" in u]}}
               if t.socials else {}),
        }

    def _dex(self, path: str) -> httpx.Response:
        if path.startswith("/token-profiles/latest") or path.startswith("/token-boosts/latest"):
            return httpx.Response(200, json=[{"chainId": "solana", "tokenAddress": m} for m, t in self.tokens.items() if t.listed])
        if path.startswith("/tokens/v1/solana/"):
            mints = path.rsplit("/", 1)[1].split(",")
            return httpx.Response(200, json=[self._pair(self.tokens[m]) for m in mints if m in self.tokens])
        return httpx.Response(404)

    def _gecko(self, path: str) -> httpx.Response:
        if path.endswith("/new_pools"):
            data = [{"id": f"solana_pair-{t.mint[:10]}", "type": "pool",
                     "attributes": {"pool_created_at": (datetime.now(UTC) - timedelta(minutes=t.age_minutes)).isoformat()},
                     "relationships": {"base_token": {"data": {"id": f"solana_{t.mint}"}}, "dex": {"data": {"id": t.dex_id}}}}
                    for t in self.tokens.values() if t.new_pool]
            return httpx.Response(200, json={"data": data})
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
        holders = [{"address": f"acct{i}", "owner": t.wallets[i] if i < len(t.wallets) else f"owner{i}", "pct": p, "amount": int(supply * p / 100)}
                   for i, p in enumerate(t.top_holders)]
        holders.insert(0, {"address": "poolvault", "owner": pair, "pct": 40.0})  # AMM pool — must be excluded
        return httpx.Response(200, json={
            "mint": mint, "token": {"mintAuthority": t.mint_authority, "freezeAuthority": t.freeze_authority, "supply": supply, "decimals": t.decimals},
            "topHolders": holders, "knownAccounts": {pair: {"name": "AMM", "type": "AMM"}}, "risks": t.risks, "rugged": t.rugged,
            "totalHolders": t.holders, "score_normalised": 1, "transferFee": {"pct": 0},
            "creator": t.creator, "creatorBalance": int(supply * t.creator_pct / 100),
            "markets": [{"pubkey": pair, "lp": {"lpLockedPct": t.lp_locked}}],
            "insiderNetworks": [{"currentHolding": supply * t.insider_pct / 100}] if t.insider_pct else [],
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
                if inm in self.no_sell_route:
                    return httpx.Response(400, json={"error": "No routes found"})
                t = self.tokens[inm]
                usd = amt / 10**t.decimals * t.price
                out = int(usd / self.sol_price * 1e9 * (1 - self.quote_impact))
            return httpx.Response(200, json={"inputMint": inm, "outputMint": outm, "inAmount": str(amt), "outAmount": str(out),
                                             "otherAmountThreshold": str(out), "slippageBps": int(p["slippageBps"]), "priceImpactPct": "0.003",
                                             "routePlan": [{"swapInfo": {"label": "FakeAMM"}}]})
        if req.url.path == "/swap/v1/swap":
            b = json.loads(req.content)
            q = b["quoteResponse"]
            tx = {"mint": q["inputMint"], "out": int(q["outAmount"]), "user": b["userPublicKey"]}
            return httpx.Response(200, json={"swapTransaction": base64.b64encode(json.dumps(tx).encode()).decode()})
        return httpx.Response(404)

    def _rpc(self, body: dict[str, Any]) -> httpx.Response:
        method, params = body["method"], body.get("params") or []
        ok = lambda result: httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})  # noqa: E731
        curves = {la.curve: la for la in self.launches.values()}
        if method == "getAccountInfo" and params[0] in curves:
            from app.integrations.pumpfun import PUMP_PROGRAM_ID
            return ok({"value": {"owner": PUMP_PROGRAM_ID, "data": [curves[params[0]].account_data(), "base64"]}})
        if method == "getSignaturesForAddress":
            la = curves.get(params[0])
            trades = list(reversed(la.trades))[: params[1]["limit"]] if la else []
            return ok([{"signature": f"{la.mint[:6]}-{la.trades.index(t)}", "slot": t[2], "err": None} for t in trades] if la else [])
        if method == "getTransaction":
            sig = params[0]
            la = next((x for x in self.launches.values() if sig.startswith(x.mint[:6] + "-")), None)
            if la is None:
                return ok(None)
            trader, delta, slot = la.trades[int(sig.rsplit("-", 1)[1])]
            pre = 10_000_000_000
            return ok({"slot": slot, "blockTime": int(datetime.now(UTC).timestamp()) - 120 + slot % 100,
                       "meta": {"err": None, "preBalances": [5_000_000_000, pre], "postBalances": [5_000_000_000, pre + int(delta * 1e9)]},
                       "transaction": {"message": {"accountKeys": [{"pubkey": trader}, {"pubkey": la.curve}]}}})
        if method == "getTokenLargestAccounts":
            la = self.launches.get(params[0])
            if la is None:
                t = self.tokens.get(params[0])
                return ok({"value": [{"address": f"wallet:{w}", "amount": str(10**15 // 100)} for w in (t.wallets if t else [])]})
            rows = [(la.curve, 100 - sum(p for _, p in la.holders))] + list(la.holders)
            rows.sort(key=lambda r: r[1], reverse=True)
            return ok({"value": [{"address": f"ta{i}-{owner[:8]}", "amount": str(int(pct / 100 * 1e15))} for i, (owner, pct) in enumerate(rows[:20])]})
        if method == "simulateTransaction":
            tx = json.loads(base64.b64decode(params[0]))
            t = self.tokens[tx["mint"]]
            if t.sell_blocked:
                return ok({"value": {"err": {"InstructionError": [3, {"Custom": 6005}]}, "logs": [], "accounts": None}})
            got = int(tx["out"] * (1 - t.hidden_tax_pct / 100)) - 100_000  # minus the priority fee
            return ok({"value": {"err": None, "logs": [], "accounts": [{"lamports": 1_000_000_000 + got}]}})
        if method == "getMultipleAccounts" and params[1].get("encoding") == "base64":
            return ok({"value": [{"owner": "1" * 32, "lamports": 1_000_000_000} for _ in params[0]]})
        if method == "getMultipleAccounts" and params[0] and params[0][0].startswith("wallet:"):
            return ok({"value": [{"data": {"parsed": {"info": {"owner": a.split(":", 1)[1]}}}} for a in params[0]]})
        if method == "getMultipleAccounts":
            owners = {}
            for la in self.launches.values():
                for i, (owner, _) in enumerate([(la.curve, 0)] + list(la.holders)):
                    owners[owner[:8]] = owner
            vals = [{"data": {"parsed": {"info": {"owner": owners.get(a.split("-", 1)[1])}}}} for a in params[0]]
            return ok({"value": vals})
        if method == "getAccountInfo":
            t = self.tokens.get(params[0])
            if not t:
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"value": None}})
            info = {"decimals": t.decimals, "mintAuthority": t.mint_authority, "freezeAuthority": t.freeze_authority,
                    "supply": str(10**15), "isInitialized": True, "extensions": t.extensions}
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
                    supervisor_autostart=False, solana_rpc_urls="https://rpc1.test,https://rpc2.test", live_trading_enabled=False,
                    presets_file=str(tmp_path / "presets.json"))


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
    from app.schemas.config import PAPER_TEST_PRESET_2_ID, PAPER_TEST_PRESET_3_ID

    svc.config.runtime["preset2_applied"] = PAPER_TEST_PRESET_2_ID  # tests pin their own values; preset 2 has its own test
    svc.config.runtime["preset3_applied"] = PAPER_TEST_PRESET_3_ID
    svc.config.runtime["preset4_applied"] = "paper-test-2026-12-18d"
    for c in svc.http_clients:
        c.backoff_base = 0.001  # fast retries in tests
        c.limiter = RateLimiter(rate=10_000, burst=10_000)  # no real endpoint to protect in tests
    svc.executor.retry_delay_s = 0.001
    svc.gecko.cache_ttl_s = 0  # tests change the chart between scans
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
