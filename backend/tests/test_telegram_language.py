"""The Telegram bot in English: every message has a translation, and each chat keeps its own language."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app.integrations.telegram import COMMANDS
from app.integrations.telegram_en import PHRASES, to_english
from app.schemas import settings_catalog as cat
from tests.test_telegram import OWNER, msg, tg  # noqa: F401 - fixture

APP = Path(__file__).resolve().parents[1] / "app"
FILES = ("integrations/telegram.py", "integrations/telegram_settings.py", "agents/supervisor.py", "engine/funds.py", "engine/manual.py")
ARABIC = re.compile("[\u0600-\u06ff]")
NOT_SHOWN = {"كله"}  # a word the user may type


def pieces(path: Path) -> set[str]:
    """Fixed parts of the messages: string constants (and the parts of f-strings) with Arabic, without docstrings."""
    tree = ast.parse(path.read_text("utf-8"))
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.body and isinstance(n.body[0], ast.Expr)}
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs and ARABIC.search(n.value)}


@pytest.mark.parametrize("name", FILES)
def test_every_message_is_translated(name):
    missing = {p: to_english(p) for p in pieces(APP / name) - NOT_SHOWN if ARABIC.search(to_english(p))}
    assert not missing


def test_every_setting_name_is_translated():
    for s in cat.SECTIONS:
        assert not ARABIC.search(to_english(s.ar)) and not any(ARABIC.search(to_english(x.ar)) for x in s.settings)


def test_no_phrase_is_listed_twice():
    keys = [line.split(" | ")[0] for line in PHRASES.strip().split("\n")]
    assert len(keys) == len(set(keys))


@pytest.mark.asyncio
async def test_each_chat_has_its_own_language(tg, supervisor):  # noqa: F811
    bot, fake = tg
    bot.allowed.add(222)
    await bot.handle_update(msg(OWNER, "/lang en"))
    for cmd in ("/menu", "/status", "/positions", "/trades", "/demo", "/help", "/settings", "/signals", "/scalps", "/channels", "/wallets",
                "/presets", "/blocked", "/proposals", "/deposit", "/balance", "/set", "/buy", "/nonsense", "/kill", "/set sl 11"):
        n = len(fake.sent)
        await bot.handle_update(msg(OWNER, cmd))
        assert len(fake.sent) > n
        for m in fake.sent[n:]:
            texts = [m["text"], *(b["text"] for row in m.get("reply_markup", {}).get("inline_keyboard", []) for b in row)]
            assert [t for t in texts if ARABIC.search(t) and t != "🌐 العربية"] == [], cmd
    await bot.handle_update(msg(222, "/menu"))
    assert "اختار من القائمة" in fake.sent[-1]["text"]
    await bot.handle_update(msg(OWNER, "/lang"))
    assert "اختار من القائمة" in fake.sent[-1]["text"]
    with pytest.raises(KeyError):
        _ = supervisor.svc.config.runtime["telegram_lang"]["999"]


@pytest.mark.asyncio
async def test_every_settings_screen_is_english(tg):  # noqa: F811
    bot, _ = tg
    screens = [bot.home_screen(), bot.presets_screen(), *(bot.presets_screen(i) for i in range(4))]
    screens += [bot.section_screen(s.id, p) for s in cat.SECTIONS for p in range((len(s.settings) - 1) // 10 + 1)]
    screens += [bot.setting_screen(k) for k in cat.BY_KEY]
    left = {t: to_english(t) for text, kb in screens for t in (text, *(b[0] for row in kb for b in row)) if ARABIC.search(to_english(t))}
    assert not left


def test_command_descriptions_fit_telegram():
    assert all(1 <= len(to_english(d)) <= 256 and not ARABIC.search(to_english(d)) for _, d in COMMANDS)


def test_coin_names_and_numbers_stay():
    t = to_english("🟢 <b>شراء PEPE</b> [NEW_POOL · PAPER]\nالحجم $14.70 بسعر $0.001\nهدف الربح +50% · وقف الخسارة -10%")
    assert t == "🟢 <b>Bought PEPE</b> [NEW_POOL · PAPER]\nSize $14.70 at $0.001\nTake-profit +50% · stop-loss -10%"
    assert to_english("• <b>محمد</b>") == "• <b>محمد</b>"
