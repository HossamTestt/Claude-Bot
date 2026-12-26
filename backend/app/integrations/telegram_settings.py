"""Telegram settings screens, built from app/schemas/settings_catalog.py (the same list the dashboard uses).

Everything happens in ONE message that is edited in place:  home -> section -> setting.
Callback data (64 bytes max):
  sh                 settings home
  sc:<section>[:p]   one section (page p)
  ss:<key>           one setting
  sp:<key>:<value>   propose a value: applied at once, or shown as old -> new when it raises the risk
  sv:<key>:<value>   confirmed value
  sm:<key>:<choice>  switch one item of a multi-choice setting
  si:<key>           ask for a typed value
  sr / sr:<n>[:y]    presets: list / preview / apply
LIVE is never offered here and ConfigStore refuses it as well.
"""
from __future__ import annotations

import html
import time
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from app.schemas import settings_catalog as cat
from app.schemas.config import BASIC_KEYS, OPERATIONAL_KEYS, PRESETS, SettingsMode, SimpleStyle, TradingMode, parse_tp_levels, simple_style

Keyboard = list[list[tuple[str, str]]]
PAGE = 10
INPUT_TTL_S = 300

# short names for /set -> the settings they change (the first one is the one shown)
ALIASES: dict[str, tuple[str, ...]] = {
    "amount": ("snipe_max_position_usd",), "pct": ("snipe_position_pct",), "open": ("snipe_max_open_positions",),
    "exposure": ("snipe_max_exposure_pct",), "tp": ("snipe_take_profit_pct",), "sl": ("snipe_stop_loss_pct",),
    "hold": ("snipe_max_hold_minutes",), "mcap": ("early_min_market_cap_usd",), "mcapmax": ("early_max_market_cap_usd",),
    "maxage": ("early_max_age_minutes",), "age": ("early_min_age_minutes",), "buyers": ("early_min_unique_buyers",),
    "holders": ("snipe_min_holders",), "top10": ("early_max_top10_pct", "snipe_max_top10_holder_pct", "new_pool_max_top10_pct"),
    "pool_tp": ("new_pool_take_profit_pct",), "pool_sl": ("new_pool_stop_loss_pct",), "pool_liq": ("new_pool_min_liquidity_usd",),
    "pool_age": ("new_pool_max_age_minutes",), "pool_hold": ("new_pool_max_hold_minutes",),
}
UNITS = {"min": " د", "s": " ث", "h": " س", "SOL": " SOL", "bps": " bps", "ms": " ms"}
CHOICES = {
    "PAPER": "PAPER (تجريبي)", "APPROVAL": "APPROVAL (بموافقتك)", "LIVE": "LIVE (فلوس حقيقية)", "STANDARD": "🛡 Standard", "SNIPE": "🎯 Snipe",
    "PUMP_FUN_EARLY_LAUNCH": "🚀 Pump.fun جديد", "PUMPSWAP_DEX": "🎓 PumpSwap", "DEX_SCALPING": "⚡ اسكالب DEX",
    "NEW_POOL": "🆕 Pools جديدة", "OFF": "🧰 الإعدادات المتقدمة", "CAPTAIN": "🧢 الكابتن معتمد", "SNATCH": "🎯 انتش واجري", "BASIC": "✨ بسيط", "ADVANCED": "🧰 متقدم", "TRADE": "🛡 تداول", "SCALP": "⚡ اسكالب", "CLOSE_ALL": "يقفل كل الصفقات", "HOLD": "يوقف الشراء بس",
}


def _e(v: Any) -> str:
    return html.escape(str(v), quote=False)


def fmt(key: str, v: Any) -> str:
    if isinstance(v, bool):
        return "شغال ✅" if v else "مقفول ❌"
    if isinstance(v, list):
        return f"{len(v)} شغالين"
    if isinstance(v, str):
        return CHOICES.get(v, v) if v else "مقفول"
    unit = cat.BY_KEY[key].unit
    s = f"{v:,.0f}" if float(v).is_integer() else f"{v:g}"
    return f"${s}" if unit == "$" else f"{s}{UNITS.get(unit, unit)}"


def _n(v: float) -> str:
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:g}"


def _hold(minutes: float) -> str:
    return f"{_n(minutes / 60)} س" if minutes >= 120 else f"{_n(minutes)} د"


def _exits(sp: dict, buy_sol: float, tp_levels: str) -> list[str]:
    amount = f"{_n(buy_sol)} SOL" if buy_sol else f"${_n(sp['max_position_usd'])} (بحد أقصى {_n(sp['position_pct'])}% من الرصيد)"
    tp = tp_levels or f"+{_n(sp['take_profit_pct'])}%"
    sl = f"-{_n(sp['stop_loss_pct'])}%" if sp["stop_loss_enabled"] else "مقفول ❌"
    return [f"💵 الشراء: {amount} · لحد {sp['max_open_positions']} صفقات مفتوحة",
            f"✅ جني الربح: {tp} · 🛑 ستوب لوز: {sl}",
            f"📈 Trailing: يبدأ من +{_n(sp['trailing_activation_pct'])}% ويبيع لو نزل {_n(sp['trailing_distance_pct'])}% · ⏱ أقصى مدة: {_hold(sp['max_hold_minutes'])}"]


def preset_details(saved: Any) -> list[str]:
    """What a preset trades with, in a few lines: the effective settings (Basic mode resolved), not the raw file."""
    from app.schemas.config import SnipeProfile, Strategy, effective_config, strategy_params

    cfg = effective_config(saved)
    lines = [f"🎯 الاستراتيجية: {CHOICES[cfg.settings_mode.value]} · {CHOICES[cfg.strategy.value]}"]
    if cfg.strategy == Strategy.SNIPE:
        lines.append("🧭 بيدوّر في: " + (" · ".join(CHOICES[p.value] for p in cfg.snipe_profiles) or "مفيش"))
        main = [p for p in cfg.snipe_profiles if p != SnipeProfile.DEX_SCALPING]
        lines += _exits(strategy_params(cfg, Strategy.SNIPE, main[0] if main else SnipeProfile.DEX_SCALPING), cfg.buy_amount_sol, cfg.tp_levels)
        if main and SnipeProfile.DEX_SCALPING in cfg.snipe_profiles:
            own = _exits(strategy_params(cfg, Strategy.SNIPE, SnipeProfile.DEX_SCALPING), cfg.buy_amount_sol, cfg.tp_levels)
            if own != lines[-3:]:
                lines += [f"{CHOICES['DEX_SCALPING']}:", *own]
    else:
        lines += _exits(strategy_params(cfg, Strategy.STANDARD), cfg.buy_amount_sol, cfg.tp_levels)
    src = cfg.sources
    on = [(name, r) for name, r in (("Pump.fun", src.pumpfun), ("DEX", src.dex), ("Telegram", src.telegram), ("Calls", src.calls),
                                     ("Copy", src.copy_wallets)) if r.enabled]
    lines.append("🔎 المصادر: " + (" · ".join(name + (f" (ماركت كاب ≥ ${_n(r.min_market_cap_usd)})" if r.min_market_cap_usd else "")
                                             for name, r in on) or "مفيش"))
    curve = cfg.strategy == Strategy.SNIPE and SnipeProfile.PUMP_FUN_EARLY_LAUNCH in cfg.snipe_profiles
    lines.append(f"🛡 الأمان: ماركت كاب ≥ ${_n(cfg.safety_min_market_cap_usd)} · holders ≥ {cfg.snipe_min_holders}"
                 + (f" (على Pump.fun: {cfg.early_min_unique_buyers} مشتري مختلف)" if curve else "")
                 + f" · المطوّر ≤ {_n(cfg.safety_max_dev_pct)}% · Top 10 ≤ {_n(cfg.safety_max_top10_pct)}%")
    if cfg.strategy == Strategy.SNIPE:
        lines.append(f"🔁 يرجع لنفس العملة: لحد {cfg.scalp_max_reentries} مرات بعد المكسب · بعد الخسارة يستنى {_hold(cfg.snipe_loss_cooldown_minutes)}")
    return lines


def clean(x: float) -> str:
    """Compact number for callback data, without float noise (0.1 + 0.2)."""
    x = round(x, 6)
    return str(int(x)) if float(x).is_integer() else repr(x)


def parse_value(key: str, raw: str) -> Any:
    """Text -> validated value for one setting (Telegram limits included)."""
    k = cat.kind(key)
    if k == "bool":
        v = {"on": True, "1": True, "true": True, "off": False, "0": False, "false": False}.get(raw.strip().lower())
        if v is None:
            raise ValueError("القيمة لازم تكون on أو off.")
        return v
    if k == "choice":
        if raw not in cat.choices(key):
            raise ValueError("اختيار غير متاح.")
        return raw
    if k == "text":
        raw = "" if raw.strip().lower() in ("off", "0", "-") else raw
        try:
            parse_tp_levels(raw)
        except ValueError as e:
            raise ValueError(f"اكتبها كده: 50:25, 100:50 (عند ربح 50% بيع 25%، وعند 100% بيع 50%). {e}") from None
        return raw
    if k == "multi":
        raise ValueError("غيّرها من الزراير في /settings")
    try:
        x = float(raw.strip().replace("%", "").replace("$", "").replace(",", ""))
    except ValueError:
        raise ValueError("القيمة لازم تكون رقم.") from None
    lo, hi = cat.tg_limits(key)
    if not lo <= x <= hi:  # also refuses nan
        raise ValueError(f"{cat.BY_KEY[key].ar}: القيمة لازم تكون بين {lo:g} و {hi:g}")
    return int(round(x)) if k == "int" else x


# The two simple ways to trade: the few settings their screen shows (the rest are in the advanced settings).
SIMPLE = {
    "captain": (SimpleStyle.CAPTAIN, "🧢 الكابتن معتمد", ("captain_min_holders", "captain_min_buys_h1", "captain_min_buy_ratio",
                                                       "captain_min_market_cap_usd", "captain_max_market_cap_usd", "captain_min_liquidity_usd",
                                                       "captain_min_age_minutes", "captain_max_age_hours", "captain_require_socials",
                                                       "captain_buy_usd", "captain_take_profit_pct", "captain_stop_loss_enabled")),
    "snatch": (SimpleStyle.SNATCH, "🎯 انتش واجري", ("snatch_min_holders", "snatch_buy_dip_pct", "snatch_min_market_cap_usd",
                                                    "snatch_max_market_cap_usd", "snatch_buy_usd", "snatch_take_profit_pct",
                                                    "snatch_stop_loss_enabled")),
}
# Short button labels for the simple screens (the full names stay on the screen that changes the value)
SHORT = {"min_holders": "👥 Holders", "min_buys_h1": "🛒 مشترين/ساعة", "min_buy_ratio": "⚖️ شرا÷بيع", "min_market_cap_usd": "⬇️ أقل ماركت كاب",
         "max_market_cap_usd": "⬆️ أقصى ماركت كاب", "require_socials": "🌐 سوشيال ميديا", "buy_usd": "💵 ادخل بـ",
         "take_profit_pct": "🎯 الربح", "stop_loss_enabled": "🛑 الستوب لوز", "buy_dip_pct": "📉 يشتري لما تنزل",
         "min_liquidity_usd": "💧 أقل سيولة", "min_age_minutes": "⏳ أقل عمر", "max_age_hours": "⌛ أقصى عمر"}
SIMPLE_OF = {k: name for name, (_, _, keys) in SIMPLE.items() for k in keys}
SIMPLE_KEY_PREFIXES = ("captain_", "snatch_", "simple_")


class SettingsMenu:
    """Mixin for TelegramBot (uses its sup / send / edit)."""

    CALLBACKS = ("sh", "sc", "ss", "sp", "sv", "sm", "si", "sr", "st")

    def _init_settings(self) -> None:
        self.awaiting: dict[int, tuple[str, float]] = {}  # chat -> (setting waiting for a typed value, deadline)
        self.buy_wait: dict[int, tuple[str, float]] = {}  # chat -> (mint key, or "" while the contract is awaited; deadline)

    async def _show(self, chat_id: int, message_id: int, text: str, kb: Keyboard) -> None:
        if message_id:
            await self.edit(chat_id, message_id, text, kb)  # type: ignore[attr-defined]
        else:
            await self.send(chat_id, text, kb)  # type: ignore[attr-defined]

    # ---------------------------------------------------------------- screens
    def simple_screen(self, name: str) -> tuple[str, Keyboard]:
        """الكابتن معتمد / انتش واجري: its few settings, and the button that makes the bot trade this way."""
        style, title, keys = SIMPLE[name]
        c = self.sup.saved_cfg  # type: ignore[attr-defined]
        on = simple_style(c) == style and c.settings_mode == SettingsMode.ADVANCED
        p = name + "_"
        btns: list[tuple[str, str]] = []
        for k in keys:
            v, short = cat.get(c, k), SHORT[k.removeprefix(p)]
            if k.endswith("stop_loss_enabled"):
                pct = getattr(c, f"{name}_stop_loss_pct")
                btns.append((f"{short}: {f'-{pct:g}% ✅' if v else 'مقفول ❌'}", f"sp:{k}:{'off' if v else 'on'}"))
            elif isinstance(v, bool):
                btns.append((f"{short}: {'لازم ✅' if v else 'مش لازم'}", f"sp:{k}:{'off' if v else 'on'}"))
            else:
                shown = "مفيش حد" if k.endswith(("market_cap_usd", "max_age_hours")) and not v else "مقفول" if not v else fmt(k, v)
                btns.append((f"{short}: {shown}", f"ss:{k}"))
        kb: Keyboard = [btns[i:i + 2] for i in range(0, len(btns), 2)]
        kb.append([("⏹ اقفل الطريقة دي", f"st:{name}:off")] if on else [(f"▶️ شغّل {title}", f"st:{name}:on")])
        kb.append([("🏠 القائمة", "home")])
        if style == SimpleStyle.CAPTAIN:
            buy = "بيشتري العملات اللي فيها مشترين كتير والشرا أكتر من البيع."
            plan = (f"🎯 بيبيع عند +{c.captain_take_profit_pct:g}% · الـ trailing من +{c.captain_trailing_activation_pct:g}%"
                    f" ويبيع لو نزل {c.captain_trailing_distance_pct:g}%")
        else:
            buy = (f"بيشتري العملة وهي نازلة {c.snatch_buy_dip_pct:g}% أو أكتر في 5 دقايق." if c.snatch_buy_dip_pct
                   else "بيشتري أي عملة مش نصب وفيها بيع وشرا.")
            plan = f"🎯 بيبيع عند +{c.snatch_take_profit_pct:g}% · يرجع للعملة بعد المكسب، وبعد الخسارة لأ"
        guard = ["RugCheck"] if c.simple_reject_danger_risks else []
        if style == SimpleStyle.SNATCH and c.simple_min_liquidity_usd:  # the captain shows its own as buttons
            guard.append(f"سيولة ${c.simple_min_liquidity_usd:,.0f}+")
        if style == SimpleStyle.SNATCH and c.simple_min_pair_age_minutes:
            guard.append(f"عمر العملة {c.simple_min_pair_age_minutes:g} د+")
        if c.simple_max_insider_pct < 100:
            guard.append(f"المطّلعين ≤ {c.simple_max_insider_pct:g}%")
        lines = [f"<b>{_e(title)}</b> · {'🟢 شغال' if on else '⚪️ مش شغال'}", "", _e(buy), _e(plan)]
        if guard:
            lines.append("🛡 الحماية: " + _e(" · ".join(guard)))
        if c.simple_daily_loss_usd:
            lines.append(f"✋ بيوقف الشراء لو خسر ${c.simple_daily_loss_usd:,.0f} في اليوم")
        lines += ["", f"الوضع: <b>{_e(fmt('mode', str(c.mode)))}</b> · اضغط على أي إعداد لتغييره."]
        return "\n".join(lines), kb

    async def set_simple(self, name: str, on: bool) -> None:
        """Make the bot trade one simple way (any coin source, Snipe engine, advanced settings), or go back to the detailed settings."""
        style = SIMPLE[name][0]
        patch: dict[str, Any] = ({"simple_style": style.value, "strategy": "SNIPE", "settings_mode": "ADVANCED",
                                  "sources": {"pumpfun": {"enabled": True}, "dex": {"enabled": True}}} if on else {"simple_style": "OFF"})
        await self.sup.svc.config.update_trading(patch, "TELEGRAM")  # type: ignore[attr-defined]
        await self.sup.svc.logger.log("WARNING", "SUPERVISOR", "config_updated",  # type: ignore[attr-defined]
                                      f"Simple style {style.value if on else 'OFF'} from Telegram", {"keys": list(patch)})

    def home_screen(self) -> tuple[str, Keyboard]:
        c = self.sup.saved_cfg  # type: ignore[attr-defined]
        if c.settings_mode == SettingsMode.BASIC:
            rows = [[(f"{s.ar}: {fmt(s.key, cat.get(c, s.key))}", f"ss:{s.key}")] for s in cat.SECTION_BY_ID["basic"].settings]
            return (f"✨ <b>الوضع البسيط</b> · {_e(fmt('mode', str(c.mode)))}\nفحوصات الأمان شغالة دايمًا بقيمها الافتراضية.\n"
                    "التغييرات بتتطبق على الصفقات الجديدة بس.",
                    [*rows, *[[(f"{s.icon} {s.ar}", f"sc:{s.id}")] for s in cat.SECTIONS if s.id.startswith("src_")], [("وضع التداول", "ss:mode"), ("📦 إعداداتي", "presets")], [("🏠 القائمة", "home")]])
        text = (f"⚙️ <b>الإعدادات</b>\nالوضع: <b>{_e(fmt('mode', str(c.mode)))}</b> · الاستراتيجية: <b>{_e(fmt('strategy', str(c.strategy)))}</b>\n"
                f"الصفقة: {fmt('snipe_position_pct', c.snipe_position_pct)} من الرصيد، بحد أقصى {fmt('snipe_max_position_usd', c.snipe_max_position_usd)}\n"
                f"الربح +{c.snipe_take_profit_pct:g}% · "
                + (f"الوقف -{c.snipe_stop_loss_pct:g}%" if c.stop_loss_enabled else "الوقف: متوقف")
                + f" · المدة {c.snipe_max_hold_minutes:g} د\n\n"
                "اختار قسم. التغييرات بتتطبق على الصفقات الجديدة، وLIVE مش بيتفعّل من هنا.")
        btns = [(f"{s.icon} {s.ar}", f"sc:{s.id}") for s in cat.SECTIONS]
        kb = [btns[i:i + 2] for i in range(0, len(btns), 2)]
        kb.append([("📦 إعدادات جاهزة", "sr"), ("💾 إعداداتي", "presets"), ("🏠 القائمة", "home")])
        return text, kb

    def section_screen(self, sid: str, page: int = 0) -> tuple[str, Keyboard]:
        sec, cfg = cat.SECTION_BY_ID[sid], self.sup.saved_cfg  # type: ignore[attr-defined]
        pages = (len(sec.settings) - 1) // PAGE + 1
        page = max(0, min(page, pages - 1))
        kb: Keyboard = []
        for s in sec.settings[page * PAGE:(page + 1) * PAGE]:
            v = cat.get(cfg, s.key)
            if isinstance(v, bool):  # one tap switches it
                kb.append([(f"{'✅' if v else '❌'} {s.ar}", f"sp:{s.key}:{'off' if v else 'on'}")])
            else:
                kb.append([(f"{s.ar}: {fmt(s.key, v)}", f"ss:{s.key}")])
        if pages > 1:
            kb.append([(f"{'• ' if i == page else ''}{i + 1}", f"sc:{sid}:{i}") for i in range(pages)])
        kb.append([("⬅️ رجوع", "sh"), ("🏠 القائمة", "home")])
        hint = "\nالقنوات نفسها: /channels" if sid in ("src_telegram", "src_calls") else "\nالمحافظ نفسها: /wallets" if sid == "src_copy" else ""
        return f"{sec.icon} <b>{_e(sec.ar)}</b>\nاضغط على أي إعداد لتغييره.{hint}", kb

    def setting_screen(self, key: str, proposed: Any = None) -> tuple[str, Keyboard]:
        s, k, cur = cat.BY_KEY[key], cat.kind(key), cat.get(self.sup.saved_cfg, key)  # type: ignore[attr-defined]
        back = [("⬅️ رجوع", f"st:{SIMPLE_OF[key]}" if key in SIMPLE_OF else f"sc:{cat.SECTION_OF[key]}:{self._page_of(key)}"), ("🏠 القائمة", "home")]
        lines = [f"<b>{_e(s.ar)}</b>", f"<i>{_e(s.en)}</i>", "", f"القيمة الحالية: <b>{_e(fmt(key, cur))}</b>"]
        kb: Keyboard = []
        if k == "multi":
            kb += [[(f"{'✅' if c in cur else '❌'} {CHOICES.get(c, c)}", f"sm:{key}:{c}")] for c in cat.choices(key)]
        elif k == "choice":
            kb += [[(f"{'✅ ' if c == cur else ''}{CHOICES.get(c, c)}", f"sp:{key}:{c}")] for c in cat.choices(key)]
        elif k == "text":
            kb.append([("✏️ اكتب القيمة", f"si:{key}"), ("❌ اقفلها", f"sp:{key}:off")])
        elif k in ("int", "float"):
            lo, hi = cat.tg_limits(key)
            lines.append(f"المسموح: {fmt(key, lo)} – {fmt(key, hi)}")
            base = cur if proposed is None else proposed
            row = []
            for label, mult in (("➖➖", -5), ("➖", -1), ("➕", 1), ("➕➕", 5)):
                row.append((f"{label} {abs(s.step * mult):g}", f"sp:{key}:{clean(min(hi, max(lo, base + s.step * mult)))}"))
            kb += [row, [("✏️ اكتب القيمة", f"si:{key}")]]
        if proposed is not None:
            lines += ["", f"التغيير: {_e(fmt(key, cur))} ← <b>{_e(fmt(key, proposed))}</b>", "⚠️ ده بيزوّد المخاطرة أو بيقفل حماية. متأكد؟"]
            raw = ("on" if proposed else "off") if isinstance(proposed, bool) else proposed if isinstance(proposed, str) else clean(proposed)
            kb.insert(0, [("✅ أيوه، طبّق", f"sv:{key}:{raw}"), ("❌ إلغاء", f"ss:{key}")])
        kb.append(back)
        return "\n".join(lines), kb

    @staticmethod
    def _page_of(key: str) -> int:
        keys = [s.key for s in cat.SECTION_BY_ID[cat.SECTION_OF[key]].settings]
        return keys.index(key) // PAGE

    def presets_screen(self, n: int | None = None) -> tuple[str, Keyboard]:
        items = list(PRESETS.items())
        if n is None or not 0 <= n < len(items):
            return ("📦 <b>إعدادات جاهزة</b>\nبتغيّر مجموعة إعدادات مرة واحدة، وبترجّع الوضع PAPER.",
                    [*[[(p["title"], f"sr:{i}")] for i, (_, p) in enumerate(items)], [("⬅️ رجوع", "sh")]])
        cfg, title = self.sup.saved_cfg, items[n][1]["title"]  # type: ignore[attr-defined]
        diffs = []
        for key, new in items[n][1]["values"].items():
            if key in cat.BY_KEY and (cur := cat.get(cfg, key)) != new:
                diffs.append(f"• {_e(cat.BY_KEY[key].ar)}: {_e(fmt(key, cur))} ← <b>{_e(fmt(key, new))}</b>")
        more = f"\n… و{len(diffs) - 25} كمان" if len(diffs) > 25 else ""
        return (f"📦 <b>{_e(title)}</b>\n" + ("\n".join(diffs[:25]) + more if diffs else "مطابقة لإعداداتك الحالية."),
                [[("✅ طبّق", f"sr:{n}:y"), ("❌ إلغاء", "sr")]])

    # ---------------------------------------------------------------- changes
    async def apply_setting(self, keys: tuple[str, ...], value: Any) -> None:
        sup = self.sup  # type: ignore[attr-defined]
        if keys == ("mode",):
            await sup.set_mode(TradingMode(value), actor="TELEGRAM")
            return
        own = {k.split(".")[0] for k in keys if not k.startswith(SIMPLE_KEY_PREFIXES)}  # the simple ways keep their own settings
        if sup.saved_cfg.settings_mode == SettingsMode.BASIC and not own <= BASIC_KEYS | OPERATIONAL_KEYS:
            raise ValueError("انت في الوضع البسيط، والإعداد ده بيشتغل في المتقدم بس. غيّر الوضع من /settings")
        values: dict[str, Any] = {}
        for k in keys:
            values.update(cat.patch(k, value))
        try:
            await sup.svc.config.update_trading(values, "TELEGRAM")
        except ValidationError as e:
            raise ValueError(f"القيمة اترفضت: {e.errors()[0]['msg'][:140]}") from None
        await sup.svc.logger.log("WARNING", "SUPERVISOR", "config_updated", f"{', '.join(keys)} = {value} from Telegram", {"keys": list(keys)})

    async def on_settings_callback(self, chat_id: int, message_id: int, cmd: str, args: list[str]) -> None:
        self.awaiting.pop(chat_id, None)
        self.buy_wait.pop(chat_id, None)
        key = args[0] if args else ""
        if cmd == "sc" and key in cat.SECTION_BY_ID:
            page = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
            screen = self.section_screen(key, page)
        elif cmd == "sr":
            n = int(key) if key.isdigit() and int(key) < len(PRESETS) else None
            if n is not None and args[1:] == ["y"]:
                pid = list(PRESETS)[n]
                await self.sup.set_mode(TradingMode.PAPER, actor="TELEGRAM")  # type: ignore[attr-defined]  # also revokes LIVE
                await self.sup.svc.config.apply_preset(pid, "TELEGRAM")  # type: ignore[attr-defined]
                await self.sup.svc.logger.log("WARNING", "SUPERVISOR", "config_preset_applied", f"Preset {pid} applied from Telegram (PAPER)")  # type: ignore[attr-defined]
                screen = self.home_screen()
            else:
                screen = self.presets_screen(n)
        elif cmd == "st" and key in SIMPLE:
            if args[1:2] in (["on"], ["off"]):
                await self.set_simple(key, args[1] == "on")
            screen = self.simple_screen(key)
        elif cmd in ("ss", "sp", "sv", "sm", "si") and key in cat.BY_KEY:
            screen = await self._setting_action(chat_id, cmd, key, args[1] if len(args) > 1 else "")
        else:
            screen = self.home_screen()
        await self._show(chat_id, message_id, *screen)

    async def _setting_action(self, chat_id: int, cmd: str, key: str, raw: str) -> tuple[str, Keyboard]:
        cur = cat.get(self.sup.saved_cfg, key)  # type: ignore[attr-defined]
        if cmd == "si" and cat.kind(key) == "text":
            self.awaiting[chat_id] = (key, time.monotonic() + INPUT_TTL_S)
            return (f"✏️ <b>{_e(cat.BY_KEY[key].ar)}</b>\nالحالي: {_e(fmt(key, cur))}\nمثال: 50:25, 100:50 يعني عند ربح 50% بيع 25%، وعند 100% بيع 50%.",
                    [[("❌ إلغاء", f"ss:{key}")]])
        if cmd == "si" and cat.kind(key) in ("int", "float"):
            self.awaiting[chat_id] = (key, time.monotonic() + INPUT_TTL_S)
            lo, hi = cat.tg_limits(key)
            return (f"✏️ <b>{_e(cat.BY_KEY[key].ar)}</b>\nالحالي: {_e(fmt(key, cur))}\nابعت الرقم الجديد ({lo:g} – {hi:g}).",
                    [[("❌ إلغاء", f"ss:{key}")]])
        if cmd == "sm" and raw in cat.choices(key):
            await self.apply_setting((key,), [c for c in cat.choices(key) if (c in cur) != (c == raw)])
        elif cmd in ("sp", "sv"):
            v = parse_value(key, raw)
            if v != cur:
                if cmd == "sp" and cat.is_risky(key, cur, v):
                    return self.setting_screen(key, v)
                await self.apply_setting((key,), v)
            if cat.kind(key) == "bool":
                return self.simple_screen(SIMPLE_OF[key]) if key in SIMPLE_OF else self.section_screen(cat.SECTION_OF[key], self._page_of(key))
        return self.setting_screen(key)

    async def on_typed_value(self, chat_id: int, text: str) -> bool:
        """A plain message while a value is expected. Returns False when nothing was expected."""
        key, deadline = self.awaiting.get(chat_id, ("", 0.0))
        if not key or time.monotonic() > deadline:
            self.awaiting.pop(chat_id, None)
            return False
        parse_value(key, text)  # a bad value raises here and keeps waiting for a correct one
        self.awaiting.pop(chat_id, None)
        await self._show(chat_id, 0, *await self._setting_action(chat_id, "sp", key, text))
        return True

    async def cmd_settings(self, chat_id: int, _: list[str]) -> None:
        await self._show(chat_id, 0, *self.home_screen())

    async def cmd_set(self, chat_id: int, args: list[str]) -> None:
        if len(args) < 2:
            raise ValueError("الصيغة: /set الإعداد القيمة  (مثال: /set amount 20). الاختصارات: " + ", ".join(ALIASES))
        name = args[0].lower()
        keys = ALIASES.get(name) or ((name,) if name in cat.BY_KEY else None)
        if keys is None:
            raise ValueError("إعداد مش معروف. الاختصارات: " + ", ".join(ALIASES) + "، أو افتح /settings")
        values = [parse_value(k, args[1].upper() if cat.kind(k) == "choice" else " ".join(args[1:]) if cat.kind(k) == "text" else args[1]) for k in keys]
        if len(keys) == 1 and cat.is_risky(keys[0], cat.get(self.sup.saved_cfg, keys[0]), values[0]):  # type: ignore[attr-defined]
            await self._show(chat_id, 0, *self.setting_screen(keys[0], values[0]))
            return
        if len(keys) > 1 and args[2:] != ["yes"] and any(cat.is_risky(k, cat.get(self.sup.saved_cfg, k), v) for k, v in zip(keys, values, strict=True)):  # type: ignore[attr-defined]
            raise ValueError(f"ده بيزوّد المخاطرة في {len(keys)} إعدادات. للتأكيد: /set {name} {args[1]} yes")
        await self.apply_setting(keys, values[0])
        await self._show(chat_id, 0, *self.setting_screen(keys[0]))
