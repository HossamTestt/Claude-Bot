from __future__ import annotations

import httpx
import pytest
import pytest_asyncio

from app.main import create_app
from tests.conftest import API_KEY, GOOD, FakeToken

H = {"Authorization": f"Bearer {API_KEY}"}


@pytest_asyncio.fixture
async def client(settings, services, monkeypatch):
    import app.security as sec

    monkeypatch.setattr(sec, "get_settings", lambda: settings)
    app = create_app(settings, services=services, run_loops=False)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            c.app = app  # type: ignore[attr-defined]
            yield c


@pytest.mark.asyncio
async def test_auth_required(client):
    assert (await client.get("/api/v1/dashboard")).status_code == 401
    assert (await client.get("/api/v1/dashboard", headers={"Authorization": "Bearer wrong"})).status_code == 401
    assert (await client.get("/health")).json()["database"] is True


@pytest.mark.asyncio
async def test_dashboard_reflects_real_backend_state(client, market):
    r = await client.get("/api/v1/dashboard", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert len(d["agents"]) == 7 and {a["code"] for a in d["agents"]} == {"01", "02", "03", "04", "05", "06", "07"}
    assert d["status"]["mode"] == "PAPER" and d["market_flow"] == [] and d["positions"] == []
    assert d["portfolio"]["equity_usd"] == 10_000
    # run a scan through the API and see data appear
    market.add(FakeToken(GOOD, "GOOD"))
    assert (await client.post("/api/v1/control/scan-now", headers=H)).json()["entries"] == 1
    d = (await client.get("/api/v1/dashboard", headers=H)).json()
    assert d["market_flow"][0]["symbol"] == "GOOD" and d["market_flow"][0]["state"] == "POSITION_OPEN"
    assert len(d["positions"]) == 1 and d["analyst"][0]["score"] >= 80
    assert d["filter"]["counts"]["PASS"] == 1 and any(l["event"] == "position_opened" for l in d["logs"])
    t = (await client.get("/api/v1/trades?search=GOO&side=BUY", headers=H)).json()
    assert t["total"] == 1 and t["items"][0]["transactions"][0]["status"] == "SIMULATED"
    tl = (await client.get(f"/api/v1/opportunities/{d['market_flow'][0]['opportunity_id']}/timeline", headers=H)).json()
    assert tl["events"][-1]["to"] == "POSITION_OPEN"
    pid = d["positions"][0]["id"]
    assert (await client.post(f"/api/v1/positions/{pid}/close", headers=H)).json()["closed"] is True
    assert (await client.post(f"/api/v1/positions/{pid}/close", headers=H)).status_code == 409


@pytest.mark.asyncio
async def test_config_validation_and_live_protection(client):
    r = await client.patch("/api/v1/config", headers=H, json={"values": {"stop_loss_pct": -5}})
    assert r.status_code == 422
    r = await client.patch("/api/v1/config", headers=H, json={"values": {"mode": "LIVE"}})
    assert r.status_code == 400
    r = await client.patch("/api/v1/config", headers=H, json={"values": {"stop_loss_pct": 7.5, "weights": {"momentum": 20}}})
    assert r.status_code == 200 and r.json()["trading"]["stop_loss_pct"] == 7.5
    assert (await client.post("/api/v1/control/mode", headers=H, json={"mode": "LIVE"})).status_code == 400
    r = await client.post("/api/v1/control/live/authorize", headers=H, json={"confirmation": "I AUTHORIZE LIVE TRADING WITH REAL FUNDS"})
    assert r.status_code == 403
    assert (await client.post("/api/v1/control/mode", headers=H, json={"mode": "APPROVAL"})).json()["mode"] == "APPROVAL"


@pytest.mark.asyncio
async def test_kill_switch_and_resume_endpoints(client):
    r = await client.post("/api/v1/control/kill-switch", headers=H, json={"reason": "test"})
    assert r.json()["halted"] is True
    assert (await client.get("/api/v1/dashboard", headers=H)).json()["status"]["halted"] is True
    await client.post("/api/v1/control/resume", headers=H)
    assert (await client.get("/api/v1/dashboard", headers=H)).json()["status"]["halted"] is False


@pytest.mark.asyncio
async def test_input_validation_and_rate_limit(client):
    assert (await client.get("/api/v1/trades?side=DROP", headers=H)).status_code == 422
    assert (await client.get("/api/v1/logs?limit=999999", headers=H)).status_code == 422
    assert (await client.post("/api/v1/proposals/999/approve", headers=H)).status_code == 404
    from app.security import control_limiter

    control_limiter.hits.clear()
    codes = [(await client.post("/api/v1/control/resume", headers=H)).status_code for _ in range(25)]
    assert 429 in codes
    control_limiter.hits.clear()


@pytest.mark.asyncio
async def test_errors_do_not_leak_internals(client):
    sup = client.app.state.supervisor

    async def boom():
        raise RuntimeError("secret internal detail")

    sup.scan_cycle = boom
    from app.security import control_limiter

    control_limiter.hits.clear()
    # ASGITransport re-raises server exceptions by default; use raise_app_exceptions=False to see the response
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app, raise_app_exceptions=False), base_url="http://t") as c:
        r = await c.post("/api/v1/control/scan-now", headers=H)
    assert r.status_code == 500 and "secret" not in r.text and "correlation_id" in r.json()


@pytest.mark.asyncio
async def test_stop_buying_and_blacklist_endpoints(client):
    r = await client.post("/api/v1/control/stop-buying", headers=H)
    assert r.status_code == 200 and r.json()["halted"] is True
    r = await client.post("/api/v1/blacklist", headers=H, json={"address": GOOD, "kind": "tokens", "note": "scam"})
    assert r.json()["tokens"] == {GOOD: "scam"} == (await client.get("/api/v1/blacklist", headers=H)).json()["tokens"]
    assert (await client.post("/api/v1/blacklist", headers=H, json={"address": "0" * 40, "kind": "tokens"})).status_code == 400
    r = await client.post("/api/v1/blacklist", headers=H, json={"address": GOOD, "kind": "tokens", "listed": False})
    assert r.json()["tokens"] == {}
    assert (await client.post("/api/v1/control/stop-buying")).status_code == 401
