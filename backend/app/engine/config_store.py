"""Persisted runtime configuration (DB-backed, validated)."""
from __future__ import annotations

import copy
from typing import Any

from app.db.models import ConfigEntry
from app.db.session import Database
from app.schemas.config import TradingConfig, TradingMode

TRADING_KEY = "trading"
RUNTIME_KEY = "runtime"


def deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class ConfigStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.trading = TradingConfig()
        self.runtime: dict[str, Any] = {"halted": False, "halt_reason": None, "live_authorized": False}

    async def load(self) -> None:
        async with self.db.session() as s:
            t = await s.get(ConfigEntry, TRADING_KEY)
            r = await s.get(ConfigEntry, RUNTIME_KEY)
            if t is not None:
                # merge stored values over current defaults (tolerates new fields after upgrades)
                merged = deep_merge(TradingConfig().model_dump(mode="json"), t.value)
                try:
                    self.trading = TradingConfig.model_validate(merged)
                except Exception:
                    self.trading = TradingConfig()
            else:
                s.add(ConfigEntry(key=TRADING_KEY, value=self.trading.model_dump(mode="json"), updated_by="system"))
            if r is not None:
                self.runtime.update(r.value)
            else:
                s.add(ConfigEntry(key=RUNTIME_KEY, value=self.runtime, updated_by="system"))

    async def update_trading(self, patch: dict[str, Any], by: str, allow_live: bool = False) -> TradingConfig:
        if not allow_live and patch.get("mode") == TradingMode.LIVE.value:
            raise ValueError("LIVE mode can only be enabled through the live-authorization endpoint")
        merged = deep_merge(self.trading.model_dump(mode="json"), patch)
        new = TradingConfig.model_validate(merged)  # raises ValidationError on bad input
        async with self.db.session() as s:
            row = await s.get(ConfigEntry, TRADING_KEY)
            if row is None:
                s.add(ConfigEntry(key=TRADING_KEY, value=new.model_dump(mode="json"), updated_by=by))
            else:
                row.value = new.model_dump(mode="json")
                row.updated_by = by
        self.trading = new
        return new

    async def set_runtime(self, **kw: Any) -> None:
        self.runtime.update(kw)
        async with self.db.session() as s:
            row = await s.get(ConfigEntry, RUNTIME_KEY)
            if row is None:
                s.add(ConfigEntry(key=RUNTIME_KEY, value=dict(self.runtime), updated_by="system"))
            else:
                row.value = dict(self.runtime)
