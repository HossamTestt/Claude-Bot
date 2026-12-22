"""Your own named presets, kept in a JSON file (PRESETS_FILE, default backend/presets.json).

- A preset holds every trading setting except the trading mode: loading one always lands in PAPER, and LIVE still needs its
  authorization phrase.
- The whole preset is validated before anything changes. An unknown setting or a value out of range refuses the preset with
  the reason; it is never half-loaded. A setting that is missing (a file written by hand) uses its default.
- The blacklist is not part of a preset: it applies to all of them.

`python -m app.engine.presets` is the question start-bot.ps1 asks before the bot starts.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from app.schemas.config import TradingConfig, TradingMode

if TYPE_CHECKING:
    from app.engine.config_store import ConfigStore

NOT_STORED = ("mode", "paper_starting_balance_usd")  # the balance belongs to the paper account / demo, not to a style of trading
NAME = re.compile(r"[A-Za-z0-9_-]{1,30}")
MAX_PRESETS = 50


def check_name(name: str) -> str:
    name = name.strip()
    if not NAME.fullmatch(name):
        raise ValueError("a preset name is 1-30 letters, digits, - or _ (for example my-scalp)")
    return name


def validate(name: str, values: Any) -> TradingConfig:
    if not isinstance(values, dict):
        raise ValueError(f"preset {name!r} is not a list of settings")
    refused = [k for k in NOT_STORED if k in values]
    if refused:
        raise ValueError(f"preset {name!r}: {', '.join(refused)} cannot be set by a preset")
    try:
        return TradingConfig.model_validate({**values, "mode": TradingMode.PAPER.value})
    except ValidationError as e:
        why = "; ".join(f"{'.'.join(str(x) for x in er['loc']) or 'settings'}: {er['msg']}" for er in e.errors()[:3])
        raise ValueError(f"preset {name!r} is not valid. {why}") from None


class PresetFile:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))  # -sig: Notepad may add a BOM
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            raise ValueError(f"{self.path.name} cannot be read: {e}") from None
        presets = data.get("presets") if isinstance(data, dict) else None
        if not isinstance(presets, dict) or not all(isinstance(p, dict) for p in presets.values()):
            raise ValueError(f'{self.path.name} must look like {{"presets": {{"my-scalp": {{"values": {{...}}}}}}}}')
        return presets

    def _write(self, presets: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"presets": presets}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)  # all or nothing: a crash cannot leave half a file

    def list(self) -> list[dict[str, Any]]:
        out = []
        for name, p in sorted(self._read().items()):
            row: dict[str, Any] = {"name": name, "saved_at": p.get("saved_at"), "error": None, "settings_mode": None}
            try:
                check_name(name)
                row["settings_mode"] = validate(name, p.get("values")).settings_mode.value
            except ValueError as e:
                row["error"] = str(e)
            out.append(row)
        return out

    def get(self, name: str) -> TradingConfig:
        presets = self._read()
        if name not in presets:
            raise ValueError(f"no preset named {name!r}")
        return validate(name, presets[name].get("values"))

    def save(self, name: str, cfg: TradingConfig, overwrite: bool = False) -> None:
        name, presets = check_name(name), self._read()
        if name in presets and not overwrite:
            raise ValueError(f"preset {name!r} already exists")
        if name not in presets and len(presets) >= MAX_PRESETS:
            raise ValueError(f"at most {MAX_PRESETS} presets: delete one first")
        values = cfg.model_dump(mode="json", exclude=set(NOT_STORED))
        presets[name] = {"saved_at": datetime.now(UTC).isoformat(timespec="seconds"), "values": values}
        self._write(presets)

    def rename(self, old: str, new: str) -> None:
        new, presets = check_name(new), self._read()
        if old not in presets:
            raise ValueError(f"no preset named {old!r}")
        if new in presets:
            raise ValueError(f"preset {new!r} already exists")
        presets[new] = presets.pop(old)
        self._write(presets)

    def delete(self, name: str) -> None:
        presets = self._read()
        if presets.pop(name, None) is None:
            raise ValueError(f"no preset named {name!r}")
        self._write(presets)


async def load_preset(store: ConfigStore, presets: PresetFile, name: str, by: str) -> TradingConfig:
    """Validate, then replace all trading settings at once. Always PAPER, which also revokes LIVE."""
    cfg = presets.get(name)
    cfg = cfg.model_copy(update={"paper_starting_balance_usd": store.trading.paper_starting_balance_usd})
    await store.replace_trading(cfg, by)
    await store.set_runtime(last_user_preset=name)
    return cfg


async def choose(store: ConfigStore, presets: PresetFile, ask: Any = input, say: Any = print) -> str | None:
    """The start-up question. Enter keeps the settings the bot last ran with. Returns the preset that was loaded."""
    rows = presets.list()
    c = store.trading
    say(f"\nCurrent settings: {c.settings_mode.value.lower()}, {c.mode.value}"
        + (f" (last preset loaded: {store.runtime['last_user_preset']})" if store.runtime.get("last_user_preset") else ""))
    if not rows:
        return None
    for i, r in enumerate(rows, 1):
        say(f"  {i}. {r['name']}" + (f"   NOT USABLE: {r['error']}" if r["error"] else ""))
    while True:
        try:
            answer = ask("Load a preset? Type its number or name, or press Enter to keep the current settings: ").strip()
        except EOFError:  # started without a keyboard (a scheduled task)
            return None
        if not answer:
            return None
        names = [r["name"] for r in rows]
        name = names[int(answer) - 1] if answer.isdecimal() and answer not in names and 1 <= int(answer) <= len(names) else answer
        try:
            await load_preset(store, presets, name, "start-up")
        except ValueError as e:
            say(f"Not loaded: {e}")
            continue
        say(f"Loaded {name}. The bot starts in PAPER.")
        return name


async def _main() -> None:
    from app.config import get_settings
    from app.db.session import Database
    from app.engine.config_store import ConfigStore

    settings = get_settings()
    db = Database(settings.database_url)
    try:
        store = ConfigStore(db)
        await store.load()
        await choose(store, PresetFile(settings.presets_file))
    finally:
        await db.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except ValueError as e:
        raise SystemExit(str(e)) from None
