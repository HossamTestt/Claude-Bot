"""Writes SETTINGS.md, the list of every setting, from the settings catalog.  python -m app.schemas.settings_doc"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.schemas.config import TradingConfig
from app.schemas.settings_catalog import SECTIONS, bounds, choices, get, kind

PATH = Path(__file__).resolve().parents[3] / "SETTINGS.md"
INTRO = """# All settings

Generated from the code by `python -m app.schemas.settings_doc` (run it in `backend`): do not edit by hand. The most important ones are
explained in [README.md](README.md#settings), the details are in [CONFIGURATION.md](CONFIGURATION.md).

"Default" is the value of a fresh install; your bot may have others saved. The limits are what the bot accepts.
"""


def _text(v: Any) -> str:
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, list):
        return ", ".join(_text(x) for x in v) or "none"
    if isinstance(v, float):
        return f"{v:.10f}".rstrip("0").rstrip(".")
    return str(getattr(v, "value", v)) or "empty"


def _allowed(key: str) -> str:
    k = kind(key)
    if k in ("choice", "multi"):
        return ", ".join(choices(key))
    if k == "bool":
        return "on, off"
    b = bounds(key)
    words = (("ge", "from {}"), ("gt", "above {}"), ("le", "up to {}"), ("lt", "below {}"))
    return ", ".join(w.format(_text(float(b[op]))) for op, w in words if op in b)


def render() -> str:
    cfg, out = TradingConfig(), [INTRO]
    for sec in SECTIONS:
        out += [f"## {sec.en}\n", "| Setting | Arabic | Default | Allowed | Name in the API |", "|---|---|---|---|---|"]
        for s in sec.settings:
            unit = f" {s.unit}" if s.unit and kind(s.key) in ("int", "float") else ""
            out.append(f"| {s.en} | {s.ar} | {_text(get(cfg, s.key))}{unit} | {_allowed(s.key)} | `{s.key}` |")
        out.append("")
    return "\n".join(out)


if __name__ == "__main__":
    PATH.write_text(render(), encoding="utf-8", newline="\n")
    print(f"wrote {PATH}")
