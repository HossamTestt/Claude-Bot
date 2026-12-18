"""Persisted runtime configuration (DB-backed, validated)."""
from __future__ import annotations

import copy
from typing import Any

from app.db.models import ConfigEntry
from app.db.session import Database
from app.schemas.config import (
    PAPER_TEST_PRESET,
    PAPER_TEST_PRESET_2,
    PAPER_TEST_PRESET_2_ID,
    PAPER_TEST_PRESET_3,
    PAPER_TEST_PRESET_3_ID,
    PAPER_TEST_PRESET_4,
    PAPER_TEST_PRESET_4_ID,
    PAPER_TEST_PRESET_ID,
    TradingConfig,
    TradingMode,
)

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


def _known_fields(values: dict[str, Any]) -> dict[str, Any]:
    """Drop settings that no longer exist (e.g. after an upgrade): one stale key must not reset the whole config."""
    out = {k: v for k, v in values.items() if k in TradingConfig.model_fields}
    for key in ("filters", "weights"):
        if isinstance(out.get(key), dict):
            sub = TradingConfig.model_fields[key].annotation.model_fields  # type: ignore[union-attr]
            out[key] = {k: v for k, v in out[key].items() if k in sub}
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
                merged = _known_fields(deep_merge(TradingConfig().model_dump(mode="json"), t.value))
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
            steps = [("preset_applied", PAPER_TEST_PRESET_ID, PAPER_TEST_PRESET), ("preset2_applied", PAPER_TEST_PRESET_2_ID, PAPER_TEST_PRESET_2),
                     ("preset3_applied", PAPER_TEST_PRESET_3_ID, PAPER_TEST_PRESET_3), ("preset4_applied", PAPER_TEST_PRESET_4_ID, PAPER_TEST_PRESET_4)]
            todo = [x for x in steps if self.runtime.get(x[0]) != x[1]]
            if todo:
                # one-time: move an existing installation onto the agreed paper-test values (never enables LIVE)
                for key, pid, values in todo:
                    self.trading = TradingConfig.model_validate(deep_merge(self.trading.model_dump(mode="json"), values))
                    self.runtime[key] = pid
                trow = t or await s.get(ConfigEntry, TRADING_KEY)
                if trow is not None:
                    trow.value, trow.updated_by = self.trading.model_dump(mode="json"), f"preset:{todo[-1][1]}"
                rrow = r or await s.get(ConfigEntry, RUNTIME_KEY)
                if rrow is not None:
                    rrow.value = dict(self.runtime)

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
