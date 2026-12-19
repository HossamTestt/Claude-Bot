"""Funds over the REST API and Telegram: auth, fixed destination, confirmation gates."""
from __future__ import annotations

import base64

import httpx
import pytest
import pytest_asyncio
from solders.transaction import VersionedTransaction

from app.agents.logger import LoggerAgent
from app.agents.supervisor import Supervisor
from app.config import Settings
from app.engine.funds import WITHDRAW_CONFIRMATION_PHRASE, FundsManager
from app.engine.wallet import WalletSigner
from app.integrations.telegram import TelegramBot
from app.main import create_app
from tests.conftest import API_KEY
from tests.test_funds import DEST, SOL, FakeRpc
from tests.test_telegram import OWNER, STRANGER, TOKEN, FakeTelegram, msg

H = {"Authorization": f"Bearer {API_KEY}"}


def _fund_settings(settings: Settings, wallet_path: str, **kw) -> Settings:
    return settings.model_copy(update={"wallet_keypair_path": wallet_path, "withdraw_address": DEST, **kw})


@pytest_asyncio.fixture
async def wired(settings, services, db, tmp_path):
    p = tmp_path / "w.json"
    WalletSigner.generate_file(str(p))
    st = _fund_settings(settings, str(p))
    services.settings = st
    services.funds = FundsManager(st, db, FakeRpc(), LoggerAgent(db), services.config)
    services.funds.poll_s, services.funds.confirm_timeout_s = 0.001, 0.2
    return services


@pytest_asyncio.fixture
async def client(wired, monkeypatch):
    import app.security as sec

    monkeypatch.setattr(sec, "get_settings", lambda: wired.settings)
    app = create_app(wired.settings, services=wired, run_loops=False)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            yield c


@pytest.mark.asyncio
async def test_funds_endpoints_require_auth(client):
    assert (await client.get("/api/v1/funds")).status_code == 401
    assert (await client.post("/api/v1/funds/withdraw", json={"amount_sol": "0.5", "confirmation": WITHDRAW_CONFIRMATION_PHRASE})).status_code == 401


@pytest.mark.asyncio
async def test_overview_shows_deposit_address_and_balance(client, wired):
    d = (await client.get("/api/v1/funds", headers=H)).json()
    assert d["address"] == wired.funds.address and d["balance_sol"] == 2.0 and d["withdraw_enabled"] is True
    assert d["withdraw_address"] == DEST and d["network"].startswith("Solana")
    assert "secret" not in str(d).lower() and "keypair" not in str(d).lower()  # nothing sensitive is exposed


@pytest.mark.asyncio
async def test_api_withdraw_needs_phrase_and_always_goes_to_the_whitelist(client, wired):
    bad = await client.post("/api/v1/funds/withdraw", headers=H, json={"amount_sol": "0.5", "confirmation": "yes"})
    assert bad.status_code == 403 and wired.funds.rpc.sent == []
    ok = await client.post("/api/v1/funds/withdraw", headers=H,
                           json={"amount_sol": "0.5", "confirmation": WITHDRAW_CONFIRMATION_PHRASE, "destination": "AttackerAddr1111111111111111111111111111111"})
    assert ok.status_code == 200 and ok.json()["status"] == "CONFIRMED" and ok.json()["destination"] == DEST
    tx = VersionedTransaction.from_bytes(base64.b64decode(wired.funds.rpc.sent[0]))
    assert DEST in [str(k) for k in tx.message.account_keys]  # a client-supplied destination is ignored
    assert (await client.post("/api/v1/funds/withdraw", headers=H, json={"amount_sol": "abc", "confirmation": WITHDRAW_CONFIRMATION_PHRASE})).status_code == 400
    assert (await client.post("/api/v1/funds/withdraw", headers=H, json={"amount_sol": "99", "confirmation": WITHDRAW_CONFIRMATION_PHRASE})).status_code == 400
    assert len(wired.funds.rpc.sent) == 1


# ---------------------------------------------------------------- Telegram
@pytest_asyncio.fixture
async def tg(wired):
    sup = Supervisor(wired)
    await sup.start(run_loops=False)
    fake = FakeTelegram()
    bot = TelegramBot(TOKEN, {OWNER}, sup, transport=httpx.MockTransport(fake.handler))
    sup.notifier = bot
    yield bot, fake, wired
    sup.notifier = None
    await bot.stop()
    await sup.stop()


@pytest.mark.asyncio
async def test_telegram_strangers_cannot_see_address_or_withdraw(tg):
    bot, fake, svc = tg
    for cmd in ("/deposit", "/balance", "/withdraw 1", "/withdraw_confirm 123456"):
        await bot.handle_update(msg(STRANGER, cmd))
    assert all(svc.funds.address not in t for t in fake.texts(STRANGER)) and svc.funds.rpc.sent == []


@pytest.mark.asyncio
async def test_telegram_deposit_and_balance(tg):
    bot, fake, svc = tg
    await bot.handle_update(msg(OWNER, "/deposit"))
    assert svc.funds.address in fake.texts(OWNER)[-1] and "SOL" in fake.texts(OWNER)[-1]
    await bot.handle_update(msg(OWNER, "/balance"))
    assert "2.000000 SOL" in fake.texts(OWNER)[-1]


@pytest.mark.asyncio
async def test_telegram_withdraw_two_steps(tg):
    bot, fake, svc = tg
    await bot.handle_update(msg(OWNER, "/withdraw 0.5"))
    text = fake.texts(OWNER)[-1]
    assert DEST in text and "/withdraw_confirm" in text and svc.funds.rpc.sent == []
    code = text.split("/withdraw_confirm ")[1].split("<")[0].strip()
    await bot.handle_update(msg(OWNER, "/withdraw_confirm 000000" if code != "000000" else "/withdraw_confirm 111111"))
    assert svc.funds.rpc.sent == []
    await bot.handle_update(msg(OWNER, f"/withdraw_confirm {code}"))
    assert len(svc.funds.rpc.sent) == 1 and "CONFIRMED" in fake.texts(OWNER)[-1]


@pytest.mark.asyncio
async def test_telegram_withdraw_cancel_and_bad_input(tg):
    bot, fake, svc = tg
    await bot.handle_update(msg(OWNER, "/withdraw"))
    assert "/withdraw 0.5" in fake.texts(OWNER)[-1]
    await bot.handle_update(msg(OWNER, "/withdraw abc"))
    assert "رقم" in fake.texts(OWNER)[-1]
    await bot.handle_update(msg(OWNER, "/withdraw 0.5"))
    code = fake.texts(OWNER)[-1].split("/withdraw_confirm ")[1].split("<")[0].strip()
    await bot.handle_update({"update_id": 2, "callback_query": {"id": "1", "data": "withdraw_cancel", "from": {"id": OWNER}, "message": {"chat": {"id": OWNER}}}})
    await bot.handle_update(msg(OWNER, f"/withdraw_confirm {code}"))
    assert svc.funds.rpc.sent == []


@pytest.mark.asyncio
async def test_telegram_withdraw_can_be_disabled(tg):
    bot, fake, svc = tg
    svc.settings = svc.settings.model_copy(update={"withdraw_via_telegram": False})
    await bot.handle_update(msg(OWNER, "/withdraw 0.5"))
    assert "مقفول" in fake.texts(OWNER)[-1] and svc.funds.rpc.sent == []


@pytest.mark.asyncio
async def test_deposit_alert_reaches_telegram(tg):
    from datetime import UTC, datetime

    bot, fake, svc = tg
    svc.funds.rpc.sigs = [{"signature": "d1", "err": None, "blockTime": int(datetime.now(UTC).timestamp())}]
    svc.funds.rpc.txs = {"d1": {"meta": {"err": None, "innerInstructions": []}, "transaction": {"message": {"instructions": [
        {"program": "system", "parsed": {"type": "transfer", "info": {"source": DEST, "destination": svc.funds.address, "lamports": SOL}}}]}}}}
    assert await svc.funds.scan_deposits() == 1
    alert, _kb = bot.queue.get_nowait()  # the Supervisor's notifier queued it for every allowed chat
    assert "إيداع جديد" in alert and "1.000000 SOL" in alert
