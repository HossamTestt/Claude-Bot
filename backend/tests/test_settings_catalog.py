"""The shared settings list must stay complete: every config field is editable from both UIs or excluded on purpose."""
from __future__ import annotations

import pytest

from app.schemas import settings_catalog as cat
from app.schemas.config import FilterRules, SourcesConfig, TradingConfig


def test_every_config_field_is_listed_or_excluded_once():
    fields = set(TradingConfig.model_fields) | {f"filters.{f}" for f in FilterRules.model_fields}
    fields |= {f"sources.{s}.{f}" for s, m in SourcesConfig.model_fields.items() for f in m.annotation.model_fields}
    keys = [s.key for sec in cat.SECTIONS for s in sec.settings]
    assert len(keys) == len(set(keys)), "a setting is listed twice"
    assert fields - set(keys) - set(cat.EXCLUDED) == set(), "new field: add it to SECTIONS or EXCLUDED"
    assert (set(keys) | set(cat.EXCLUDED)) - fields == set(), "listed setting no longer exists"


@pytest.mark.parametrize("key", list(cat.BY_KEY))
def test_setting_is_well_formed(key):
    s, k, default = cat.BY_KEY[key], cat.kind(key), cat.get(TradingConfig(), key)
    assert s.en and s.ar
    if k in ("int", "float"):
        lo, hi = cat.tg_limits(key)
        assert lo < hi and s.step > 0 and lo <= default <= hi
        assert s.risk in ("", "up", "down", "up0") and (s.risk != "up0" or lo == 0)
        for v in (lo, hi):  # the ends of the Telegram range are valid on their own (cross-field rules are separate)
            f = cat.bounds(key)
            assert f.get("ge", v) <= v <= f.get("le", v) and v > f.get("gt", v - 1) and v < f.get("lt", v + 1)
    elif k == "bool":
        assert s.risk in ("", "on", "off")
    elif k == "text":
        assert key == "tp_levels"  # Telegram and the dashboard explain its format: a new text setting needs its own
    else:
        assert len(cat.choices(key)) >= 2


def test_live_is_never_offered():
    assert cat.choices("mode") == ["PAPER", "APPROVAL"]


def test_risky_changes():
    assert cat.is_risky("snipe_stop_loss_pct", 10, 12) and not cat.is_risky("snipe_stop_loss_pct", 10, 8)
    assert cat.is_risky("new_pool_min_lp_locked_pct", 90, 80)
    assert cat.is_risky("mood_gate_enabled", True, False) and not cat.is_risky("mood_gate_enabled", False, True)
    assert cat.is_risky("stop_loss_enabled", True, False) and not cat.is_risky("stop_loss_enabled", False, True)
    assert cat.is_risky("autonomous", False, True)
    assert cat.is_risky("daily_loss_limit_sol", 1, 0) and not cat.is_risky("daily_loss_limit_sol", 0, 1)  # 0 switches the limit off
    assert cat.is_risky("sources.dex.paper", True, False) and not cat.is_risky("sources.dex.paper", False, True)
    assert cat.patch("sources.dex.paper", False) == {"sources": {"dex": {"paper": False}}}
    assert cat.patch("filters.min_liquidity_usd", 5) == {"filters": {"min_liquidity_usd": 5}}


def test_settings_md_is_up_to_date():
    from app.schemas.settings_doc import PATH, render

    assert PATH.read_text(encoding="utf-8") == render(), "run: python -m app.schemas.settings_doc"
