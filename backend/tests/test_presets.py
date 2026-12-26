"""User presets: a JSON file with named settings, validated as a whole, always loaded in PAPER."""
from __future__ import annotations

import json

import pytest
import pytest_asyncio

from app.engine.config_store import ConfigStore
from app.engine.presets import PresetFile, choose
from app.schemas.config import TradingConfig
from tests.test_api import H, client  # noqa: F401
from tests.test_telegram import OWNER, cb, msg, tg  # noqa: F401


@pytest.fixture
def file(tmp_path) -> PresetFile:
    return PresetFile(tmp_path / "presets.json")


@pytest_asyncio.fixture
async def store(db):
    s = ConfigStore(db)
    await s.load()
    return s


def write(file: PresetFile, **presets) -> None:
    file.path.write_text(json.dumps({"presets": {k: {"values": v} for k, v in presets.items()}}), encoding="utf-8")


def test_save_rename_delete(file):
    assert file.list() == []
    file.save("my-scalp", TradingConfig(take_profit_pct=33, mode="APPROVAL"))
    assert file.get("my-scalp").take_profit_pct == 33
    with pytest.raises(ValueError, match="already exists"):
        file.save("my-scalp", TradingConfig())
    file.save("my-scalp", TradingConfig(take_profit_pct=44), overwrite=True)
    file.rename("my-scalp", "b")
    assert [r["name"] for r in file.list()] == ["b"] and file.get("b").take_profit_pct == 44
    file.save("c", TradingConfig())
    with pytest.raises(ValueError, match="already exists"):
        file.rename("c", "b")
    file.delete("b")
    for missing in (lambda: file.delete("b"), lambda: file.rename("b", "x"), lambda: file.get("b")):
        with pytest.raises(ValueError, match="no preset"):
            missing()


def test_the_trading_mode_is_never_stored(file):
    file.save("a", TradingConfig(mode="APPROVAL"))
    assert "mode" not in json.loads(file.path.read_text())["presets"]["a"]["values"]
    assert file.get("a").mode == "PAPER"


@pytest.mark.parametrize("name", ["", "a b", "../x", "a:b", "x" * 31, "a/b", "a\n"])
def test_bad_names(file, name):
    if name == "a\n":  # surrounding space is trimmed, not refused
        file.save(name, TradingConfig())
        assert file.list()[0]["name"] == "a"
        return
    with pytest.raises(ValueError):
        file.save(name, TradingConfig())


@pytest.mark.parametrize(("values", "reason"), [
    ({"take_profit_pct": -1}, "take_profit_pct"), ({"no_such_setting": 1}, "no_such_setting"), ({"tp_levels": "9:9:9"}, "gain:share"),
    ({"mode": "LIVE"}, "mode"), ({"safety_min_lp_locked_pct": 0}, "safety_min_lp_locked_pct"), ({"filters": {"x": 1}}, "filters.x"),
    ({"min_score": 95}, "high_priority_score"), ("text", "not a list"), (None, "not a list"),
])
@pytest.mark.asyncio
async def test_a_bad_preset_is_refused_whole_with_the_reason(supervisor, values, reason):
    file = supervisor.svc.presets
    write(file, bad=values if values is None or isinstance(values, str) else {"stop_loss_pct": 7, **values}, good={"stop_loss_pct": 7})
    before = supervisor.saved_cfg
    with pytest.raises(ValueError, match=reason):
        await supervisor.load_preset("bad")
    assert supervisor.saved_cfg is before
    rows = {r["name"]: r["error"] for r in file.list()}
    assert reason in rows["bad"] and rows["good"] is None  # one bad preset does not hide the others


@pytest.mark.parametrize("text", ["{", "[]", '{"presets": 5}', '{"presets": {"a": 1}}'])
def test_a_broken_file_is_reported_and_never_overwritten(file, text):
    file.path.write_text(text)
    for action in (file.list, lambda: file.save("a", TradingConfig())):
        with pytest.raises(ValueError, match="presets.json"):
            action()
    assert file.path.read_text() == text


@pytest.mark.asyncio
async def test_loading_replaces_everything_and_revokes_live(supervisor):
    store = supervisor.svc.config
    await store.update_trading({"mode": "APPROVAL", "snipe_profile_max_open": {"NEW_POOL": 1}, "take_profit_pct": 60, "paper_starting_balance_usd": 300}, "test")
    await store.set_runtime(live_authorized=True)
    write(supervisor.svc.presets, p={"stop_loss_pct": 7})
    await supervisor.load_preset("p")
    c = supervisor.saved_cfg
    assert c.mode == "PAPER" and not store.runtime["live_authorized"]
    assert c.stop_loss_pct == 7 and c.take_profit_pct == TradingConfig().take_profit_pct and c.snipe_profile_max_open == {}
    assert c.paper_starting_balance_usd == 300
    again = ConfigStore(store.db)
    await again.load()
    assert again.trading == c and again.runtime["last_user_preset"] == "p"


# ---------------------------------------------------------------- the question at start-up
def answers(*xs):
    it = iter(xs)
    return lambda _prompt: next(it)


@pytest.mark.asyncio
async def test_startup_choice(store, file):
    said: list[str] = []
    assert await choose(store, file, answers(), said.append) is None  # no presets: nothing is asked
    write(file, a={"stop_loss_pct": 7}, bad={"stop_loss_pct": -7}, c={"stop_loss_pct": 9})
    before = store.trading
    assert await choose(store, file, answers(""), said.append) is None and store.trading is before
    assert await choose(store, file, answers("bad", "7", "nope", "3"), said.append) == "c"
    assert store.trading.stop_loss_pct == 9 and sum("Not loaded" in x for x in said) == 3
    assert any("NOT USABLE" in x for x in said)

    def no_keyboard(_prompt):
        raise EOFError

    assert await choose(store, file, no_keyboard, said.append) is None


# ---------------------------------------------------------------- API and Telegram
@pytest.mark.asyncio
async def test_api(client):  # noqa: F811
    r = await client.post("/api/v1/presets/save", headers=H, json={"name": "one"})
    assert r.status_code == 200 and [p["name"] for p in r.json()["presets"]] == ["one"]
    assert (await client.post("/api/v1/presets/save", headers=H, json={"name": "one"})).status_code == 400
    assert (await client.post("/api/v1/presets/rename", headers=H, json={"name": "one", "to": "two"})).status_code == 200
    assert (await client.post("/api/v1/presets/load", headers=H, json={"name": "two"})).json()["last_loaded"] == "two"
    assert (await client.post("/api/v1/presets/load", headers=H, json={"name": "one"})).status_code == 400
    assert (await client.post("/api/v1/presets/delete", headers=H, json={"name": "two"})).json()["presets"] == []
    assert (await client.post("/api/v1/presets/save", json={"name": "x"})).status_code == 401


@pytest.mark.asyncio
async def test_telegram(tg):  # noqa: F811
    bot, fake = tg
    cfg = bot.sup.svc.config
    await cfg.update_trading({"stop_loss_pct": 7}, "test")
    await bot.handle_update(msg(OWNER, "/preset save my-scalp"))
    await cfg.update_trading({"stop_loss_pct": 9}, "test")
    await bot.handle_update(msg(OWNER, "/presets"))
    assert "pl:my-scalp" in str(fake.sent[-1]["reply_markup"])
    assert "🛑 ستوب لوز: -7%" in fake.sent[-1]["text"]  # the preset's own settings, not just its name
    await bot.handle_update(cb("pl:my-scalp"))
    assert bot.sup.saved_cfg.stop_loss_pct == 9  # asks first
    assert "🛑 ستوب لوز: -7%" in fake.sent[-1]["text"] and "💵 الشراء:" in fake.sent[-1]["text"]
    await bot.handle_update(cb("pl:my-scalp:yes"))
    assert bot.sup.saved_cfg.stop_loss_pct == 7
    await bot.handle_update(msg(OWNER, "/preset delete my-scalp"))
    assert bot.sup.svc.presets.list() == []
