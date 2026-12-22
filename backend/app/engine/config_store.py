"""Persisted runtime configuration (DB-backed, validated).

Rules (Phase 2):
- A saved configuration is never overwritten by a preset at start-up. New settings added by an upgrade get their
  default value (deep merge over the defaults); settings that no longer exist are dropped.
- Changes an upgrade must make to saved values go through CONFIG_MIGRATIONS: numbered, applied once, recorded in
  runtime["config_migrations"] and in the audit log, and written so that a value the user chose is left alone.
- Presets are applied only on request (apply_preset), always in PAPER mode.
"""
from __future__ import annotations

import copy
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.db.models import ConfigEntry
from app.db.session import Database
from app.schemas.config import (
    ALL_SNIPE_PROFILES,
    CONFIG_VERSION,
    LEGACY_PRESET_MARKERS,
    PHASE2_REFERENCE,
    PRESET_WRITTEN_PROFILE_LISTS,
    PRESETS,
    SCALP_V2,
    SCALP_V2_IF_DEFAULT,
    TradingConfig,
    TradingMode,
)

TRADING_KEY = "trading"
RUNTIME_KEY = "runtime"
BLACKLIST_KEY = "blacklist"  # {"tokens": {address: note}, "devs": {address: note}}: shared by every preset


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


# ---------------------------------------------------------------- explicit, versioned migrations of SAVED settings
def _m1_restore_profiles(values: dict[str, Any], updated_by: str) -> str | None:
    """An older automatic preset replaced the profile list with Pump.fun-only (+ NEW_POOL), switching off PUMPSWAP_DEX and
    DEX_SCALPING. Restore all four ONLY if the list is still what the preset wrote and the settings were not edited since."""
    cur = [str(p) for p in values.get("snipe_profiles") or []]
    if updated_by.startswith("preset:") and cur in PRESET_WRITTEN_PROFILE_LISTS:
        values["snipe_profiles"] = list(ALL_SNIPE_PROFILES)
        return f"snipe_profiles {cur} (written by an automatic preset, never edited) -> {ALL_SNIPE_PROFILES}"
    return None


def _m2_scalp_v2(values: dict[str, Any], updated_by: str) -> str | None:
    """Switch the new entry/exit rules on for paper testing. Skipped outside PAPER: they are not proven."""
    if values.get("mode") != TradingMode.PAPER.value:
        return None
    changed = {**SCALP_V2, **{k: new for k, (old, new) in SCALP_V2_IF_DEFAULT.items() if values.get(k) == old}}
    values.update(changed)
    return f"paper experiment switched on: {changed}"


CONFIG_MIGRATIONS: list[tuple[int, str, Callable[[dict[str, Any], str], str | None]]] = [
    (1, "restore-snipe-profiles", _m1_restore_profiles),
    (2, "scalp-v2-paper", _m2_scalp_v2),
]


class ConfigStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.trading = TradingConfig()
        self.runtime: dict[str, Any] = {"halted": False, "halt_reason": None, "live_authorized": False}
        self.migration_log: list[str] = []  # what load() changed, for the audit log
        self.blacklist: dict[str, dict[str, str]] = {"tokens": {}, "devs": {}}

    async def load(self) -> None:
        self.migration_log = []
        async with self.db.session() as s:
            t = await s.get(ConfigEntry, TRADING_KEY)
            r = await s.get(ConfigEntry, RUNTIME_KEY)
            b = await s.get(ConfigEntry, BLACKLIST_KEY)
            if b is not None:
                self.blacklist = {k: dict(b.value.get(k) or {}) for k in ("tokens", "devs")}
            if r is not None:
                self.runtime.update(r.value)
            if t is None:
                # new installation: start from the reference paper settings (nothing saved yet, so nothing is overwritten)
                self.trading = TradingConfig.model_validate(deep_merge(TradingConfig().model_dump(mode="json"), PHASE2_REFERENCE))
                self.trading = self.trading.model_copy(update={"mode": TradingMode.PAPER})
                s.add(ConfigEntry(key=TRADING_KEY, value=self.trading.model_dump(mode="json"), updated_by="system:new-install"))
                self.runtime["config_version"] = CONFIG_VERSION
            else:
                # merge stored values over current defaults (tolerates new fields after upgrades)
                values = _known_fields(deep_merge(TradingConfig().model_dump(mode="json"), t.value))
                done = int(self.runtime.get("config_version") or 0)
                applied = list(self.runtime.get("config_migrations") or [])
                new_entries: list[dict[str, Any]] = []
                for version, name, fn in CONFIG_MIGRATIONS:
                    if version <= done:
                        continue
                    change = fn(values, t.updated_by or "")
                    new_entries.append({"version": version, "name": name, "at": datetime.now(UTC).isoformat(), "change": change})
                try:
                    self.trading = TradingConfig.model_validate(values)
                except Exception as e:  # never silently reset: keep the defaults in memory, leave the saved row untouched
                    self.trading = TradingConfig()
                    # the migrated values were discarded, so the migrations are NOT recorded as done: they run again
                    # on the next load, once the saved settings are valid
                    self.migration_log.append(f"saved settings invalid ({type(e).__name__}); running on defaults, saved row kept, "
                                              f"{len(new_entries)} config migration(s) left pending")
                else:
                    for m in new_entries:
                        if m["change"]:
                            self.migration_log.append(f"config migration {m['version']} ({m['name']}): {m['change']}")
                    if any(m["change"] for m in new_entries):
                        t.value, t.updated_by = self.trading.model_dump(mode="json"), f"migration:{CONFIG_VERSION}"
                    self.runtime["config_version"] = max(done, CONFIG_VERSION)
                    self.runtime["config_migrations"] = [*applied, *new_entries][-20:]
            # automatic presets are retired: mark them so no older code path would ever apply them again
            for key, pid in LEGACY_PRESET_MARKERS.items():
                self.runtime.setdefault(key, f"{pid}:retired")
            if r is None:
                s.add(ConfigEntry(key=RUNTIME_KEY, value=dict(self.runtime), updated_by="system"))
            else:
                r.value = dict(self.runtime)

    async def apply_preset(self, preset_id: str, by: str) -> TradingConfig:
        """Apply a preset on request. Always PAPER; LIVE can only be enabled through the live-authorization endpoint."""
        if preset_id not in PRESETS:
            raise KeyError(preset_id)
        values = {**PRESETS[preset_id]["values"], "mode": TradingMode.PAPER.value}
        # not "preset:…": migration 1 reads that prefix as an old automatic preset. Who applied it is in runtime["last_preset"]
        cfg = await self.update_trading(values, f"applied:{preset_id}")
        await self.set_runtime(last_preset={"id": preset_id, "by": by, "at": datetime.now(UTC).isoformat()})
        return cfg

    async def update_trading(self, patch: dict[str, Any], by: str, allow_live: bool = False) -> TradingConfig:
        if not allow_live and patch.get("mode") == TradingMode.LIVE.value:
            raise ValueError("LIVE mode can only be enabled through the live-authorization endpoint")
        merged = deep_merge(self.trading.model_dump(mode="json"), patch)
        return await self._save(TradingConfig.model_validate(merged), by)  # raises ValidationError on bad input

    async def replace_trading(self, new: TradingConfig, by: str) -> TradingConfig:
        """Replace every trading setting at once (a preset). Never LIVE."""
        if new.mode == TradingMode.LIVE:
            raise ValueError("LIVE mode can only be enabled through the live-authorization endpoint")
        return await self._save(new, by)

    async def _save(self, new: TradingConfig, by: str) -> TradingConfig:
        by = by[:32]  # ConfigEntry.updated_by is String(32): Postgres rejects longer values (SQLite ignores the length)
        async with self.db.session() as s:
            row = await s.get(ConfigEntry, TRADING_KEY)
            if row is None:
                s.add(ConfigEntry(key=TRADING_KEY, value=new.model_dump(mode="json"), updated_by=by))
            else:
                row.value = new.model_dump(mode="json")
                row.updated_by = by
        self.trading = new
        if new.mode == TradingMode.PAPER and self.runtime.get("live_authorized"):
            # PAPER always revokes LIVE, whichever path set it (preset, PATCH /config, set_mode); otherwise a later
            # switch to APPROVAL would silently route approved trades to the live broker
            await self.set_runtime(live_authorized=False)
        return new

    async def set_blacklisted(self, address: str, kind: str, listed: bool, note: str = "", by: str = "user") -> None:
        """Add or remove a token or dev wallet. kind: "tokens" | "devs"."""
        from solders.pubkey import Pubkey

        if kind not in self.blacklist:
            raise ValueError("kind must be tokens or devs")
        try:
            Pubkey.from_string(address)
        except ValueError:
            raise ValueError("not a valid Solana address") from None
        new = {k: dict(v) for k, v in self.blacklist.items()}
        if listed:
            new[kind][address] = note[:200]
        else:
            new[kind].pop(address, None)
        async with self.db.session() as s:
            row = await s.get(ConfigEntry, BLACKLIST_KEY)
            if row is None:
                s.add(ConfigEntry(key=BLACKLIST_KEY, value=new, updated_by=by[:32]))
            else:
                row.value, row.updated_by = new, by[:32]
        self.blacklist = new

    async def set_runtime(self, **kw: Any) -> None:
        self.runtime.update(kw)
        async with self.db.session() as s:
            row = await s.get(ConfigEntry, RUNTIME_KEY)
            if row is None:
                s.add(ConfigEntry(key=RUNTIME_KEY, value=dict(self.runtime), updated_by="system"))
            else:
                row.value = dict(self.runtime)
