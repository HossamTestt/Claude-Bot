"""One list of every user-facing setting, used by BOTH the dashboard (GET /config/schema) and the Telegram bot.

Add a TradingConfig field here (or to EXCLUDED with a reason) and it appears in both places. tests/test_settings_catalog.py
fails when a field is in neither. Values are still validated by TradingConfig; `lo`/`hi` are extra, tighter limits for
Telegram only, where a typo or a stray tap is more likely.
"""
from __future__ import annotations

import typing
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.schemas.config import TradingConfig


@dataclass(frozen=True)
class Setting:
    key: str  # TradingConfig field, or a nested one: "filters.<field>", "sources.<source>.<field>"
    en: str
    ar: str
    step: float = 1
    unit: str = ""  # "$", "%", "x", "min", "s", "h", "SOL", "bps", "ms"
    lo: float | None = None
    hi: float | None = None
    risk: str = ""  # direction that puts more money at risk ("up" / "down"; for switches "on" / "off"): needs a confirmation


@dataclass(frozen=True)
class Section:
    id: str
    icon: str
    en: str
    ar: str
    settings: tuple[Setting, ...]


S = Setting
SECTIONS: tuple[Section, ...] = (
    Section("basic", "✨", "Basic mode", "الوضع البسيط", (
        S("settings_mode", "Settings mode", "وضع الإعدادات"),
        S("basic_mode", "What to trade", "بيتداول إيه"),
        S("basic_buy_sol", "Buy amount", "مبلغ الشراء", 0.01, "SOL", 0.01, 10, "up"),
        S("basic_take_profit_pct", "Take-profit", "جني الربح", 5, "%", 1, 500),
        S("basic_stop_loss_pct", "Stop-loss", "وقف الخسارة", 1, "%", 1, 50, "up"),
        S("stop_loss_enabled", "Stop-loss enabled", "تفعيل وقف الخسارة", risk="off"),
        S("basic_max_open_positions", "Max open positions", "أقصى صفقات مفتوحة", 1, "", 1, 20, "up"),
    )),
    Section("captain", "🧢", "Captain Moatamed", "الكابتن معتمد", (
        S("simple_style", "Simple way of trading in use", "طريقة التداول البسيطة الشغالة"),
        S("captain_min_holders", "Min holders", "أقل عدد holders", 25, "", 0, 5000),
        S("captain_min_market_cap_usd", "Min market cap", "أقل ماركت كاب", 1000, "$", 0, 10_000_000, "down"),
        S("captain_max_market_cap_usd", "Max market cap (0 = no limit)", "أقصى ماركت كاب (0 = مفيش حد)", 10_000, "$", 0, 100_000_000),
        S("captain_buy_usd", "Buy amount", "ادخل بـ", 5, "$", 1, 10_000, "up"),
        S("captain_stop_loss_enabled", "Stop-loss enabled", "الستوب لوز شغال", risk="off"),
        S("captain_stop_loss_pct", "Stop-loss", "الستوب لوز", 1, "%", 1, 90, "up"),
        S("captain_take_profit_pct", "Take-profit", "جني الربح", 10, "%", 1, 1000),
        S("captain_trailing_activation_pct", "Trailing stop starts at", "الـ trailing يبدأ من", 10, "%", 1, 1000),
        S("captain_trailing_distance_pct", "Trailing stop distance", "مسافة الـ trailing", 1, "%", 1, 90),
        S("captain_max_hold_minutes", "Max holding time", "أقصى مدة للصفقة", 30, "min", 1, 10_080),
        S("captain_max_open_positions", "Max open trades", "أقصى صفقات مفتوحة", 1, "", 1, 50, "up"),
        S("captain_min_buys_h1", "Min buys in the last hour (0 = off)", "أقل عدد مشترين في الساعة (0 = مقفول)", 10, "", 0, 10_000, "down"),
        S("captain_min_buy_ratio", "Min buys / sells (0 = off)", "الشرا أكتر من البيع بـ (0 = مقفول)", 0.1, "x", 0, 10, "down"),
        S("captain_require_socials", "Only coins with a website or social media", "لازم يكون ليها سوشيال ميديا"),
        S("captain_min_liquidity_usd", "Min liquidity (0 = off)", "أقل سيولة (0 = مقفول)", 1000, "$", 0, 10_000_000, "up0"),
        S("captain_min_age_minutes", "Min coin age (0 = off)", "أقل عمر للعملة (0 = مقفول)", 5, "min", 0, 100_000, "up0"),
        S("captain_max_age_hours", "Max coin age (0 = no limit)", "أقصى عمر للعملة (0 = مفيش حد)", 1, "h", 0, 100_000, "up0"),
        S("simple_daily_loss_usd", "Simple ways: stop buying at daily loss (0 = off)", "الطرق البسيطة: وقّف الشراء عند خسارة يومية (0 = مقفول)", 10, "$", 0, 100_000, "up0"),
        S("simple_min_liquidity_usd", "Snatch & run: min liquidity (0 = off)", "انتش واجري: أقل سيولة (0 = مقفول)", 1000, "$", 0, 10_000_000, "up0"),
        S("simple_min_pair_age_minutes", "Snatch & run: min coin age (0 = off)", "انتش واجري: أقل عمر للعملة (0 = مقفول)", 5, "min", 0, 100_000, "up0"),
        S("simple_max_insider_pct", "Simple ways: max insider groups share (100 = off)", "الطرق البسيطة: أقصى نسبة لمجموعات المطّلعين (100 = مقفول)", 5, "%", 0, 100, "down"),
        S("simple_reject_danger_risks", "Simple ways: skip RugCheck danger (e.g. creator rugged before)", "الطرق البسيطة: ارفض تحذيرات RugCheck الخطيرة (زي صاحب عملة نصب قبل كده)"),
    )),
    Section("snatch", "🎯", "Snatch & run", "انتش واجري", (
        S("snatch_min_holders", "Min holders", "أقل عدد holders", 25, "", 0, 5000),
        S("snatch_min_market_cap_usd", "Min market cap", "أقل ماركت كاب", 1000, "$", 0, 10_000_000, "down"),
        S("snatch_max_market_cap_usd", "Max market cap (0 = no limit)", "أقصى ماركت كاب (0 = مفيش حد)", 10_000, "$", 0, 100_000_000),
        S("snatch_buy_usd", "Buy amount", "ادخل بـ", 5, "$", 1, 10_000, "up"),
        S("snatch_buy_dip_pct", "Buy while going down: 5-min drop at least (0 = off)", "يشتري وهي نازلة: نزلت في 5 دقايق (0 = مقفول)", 1, "%", 0, 50),
        S("snatch_take_profit_pct", "Take profit at", "اكسب كام %", 5, "%", 1, 1000),
        S("snatch_stop_loss_enabled", "Stop-loss enabled", "الستوب لوز شغال", risk="off"),
        S("snatch_stop_loss_pct", "Stop-loss", "الستوب لوز", 1, "%", 1, 90, "up"),
        S("snatch_max_hold_minutes", "Max holding time", "أقصى مدة للصفقة", 5, "min", 1, 10_080),
        S("snatch_max_open_positions", "Max open trades", "أقصى صفقات مفتوحة", 1, "", 1, 50, "up"),
    )),
    Section("sol", "🪙", "Amounts in SOL & profit levels", "المبالغ بالـ SOL ومستويات الربح", (
        S("buy_amount_sol", "Buy amount (0 = use % and $ sizes)", "مبلغ الشراء (0 = استخدم النسبة والدولار)", 0.01, "SOL", 0, 10, "up"),
        S("max_total_exposure_sol", "Max total in open trades (0 = off)", "أقصى إجمالي في الصفقات (0 = مقفول)", 0.1, "SOL", 0, 1000, "up0"),
        S("daily_loss_limit_sol", "Stop buying at daily loss (0 = off)", "وقّف الشراء عند خسارة يومية (0 = مقفول)", 0.1, "SOL", 0, 1000, "up0"),
        S("tp_levels", "Take-profit levels: gain%:sell%", "مستويات الربح: الربح%:نسبة البيع%"),
        S("buy_retries", "Buy retries", "إعادة محاولة الشراء", 1, "", 0, 5),
        S("priority_level", "Priority fee level", "مستوى رسوم السرعة"),
        S("max_priority_fee_sol", "Max priority fee per transaction", "أقصى رسوم سرعة للعملية", 0.0001, "SOL", 0, 0.02, "up"),
        S("jito_tip_sol", "Jito tip per buy (0 = off)", "بقشيش Jito لكل شراء (0 = مقفول)", 0.0001, "SOL", 0, 0.02, "up"),
    )),
    Section("safety", "🛟", "Safety checks (always on)", "فحوصات الأمان (شغالة دايمًا)", (
        S("safety_max_top10_pct", "Max top-10 holders", "أقصى نسبة لأكبر 10 محافظ", 1, "%", 5, 70, "up"),
        S("safety_max_dev_pct", "Max dev wallet", "أقصى نسبة لمحفظة صاحب العملة", 1, "%", 0, 30, "up"),
        S("safety_min_liquidity_usd", "Min pool liquidity", "أقل سيولة للـ pool", 1000, "$", 1000, 5_000_000, "down"),
        S("safety_min_curve_sol", "Min real SOL in curve", "أقل SOL حقيقي في الـ curve", 0.5, "SOL", 0.5, 85, "down"),
        S("safety_min_market_cap_usd", "Min market cap", "أقل ماركت كاب", 1000, "$", 1000, 10_000_000, "down"),
        S("safety_min_lp_locked_pct", "Min LP burned/locked", "أقل LP محروق/مقفول", 5, "%", 50, 100, "down"),
        S("safety_max_tax_pct", "Max token tax", "أقصى ضريبة على العملة", 0.5, "%", 0, 10, "up"),
        S("safety_max_round_trip_loss_pct", "Max buy + sell cost", "أقصى تكلفة شراء + بيع", 1, "%", 1, 25, "up"),
    )),
    Section("src_pumpfun", "🚀", "Source: Pump.fun launches", "المصدر: عملات Pump.fun الجديدة", (
        S("sources.pumpfun.enabled", "Buy from this source", "اشتري من المصدر ده"),
        S("sources.pumpfun.paper", "Paper only (no real money)", "تجريبي بس (من غير فلوس حقيقية)", risk="off"),
        S("sources.pumpfun.buy_sol", "Buy amount (0 = the general one)", "مبلغ الشراء (0 = المبلغ العام)", 0.01, "SOL", 0, 10, "up"),
        S("sources.pumpfun.min_liquidity_usd", "Min liquidity (0 = no extra limit)", "أقل سيولة (0 = من غير حد إضافي)", 1000, "$", 0, 5_000_000, "down"),
        S("sources.pumpfun.min_market_cap_usd", "Min market cap (0 = no extra limit)", "أقل ماركت كاب (0 = من غير حد إضافي)", 1000, "$", 0, 100_000_000, "down"),
        S("sources.pumpfun.max_market_cap_usd", "Max market cap (0 = no limit)", "أقصى ماركت كاب (0 = من غير حد)", 10_000, "$", 0, 1_000_000_000),
        S("sources.pumpfun.max_top10_pct", "Max top-10 holders (0 = the safety limit)", "أقصى نسبة لأكبر 10 (0 = حد الأمان)", 1, "%", 0, 100, "up0"),
    )),
    Section("src_dex", "🔎", "Source: DEX coins", "المصدر: عملات الـ DEX", (
        S("sources.dex.enabled", "Buy from this source", "اشتري من المصدر ده"),
        S("sources.dex.paper", "Paper only (no real money)", "تجريبي بس (من غير فلوس حقيقية)", risk="off"),
        S("sources.dex.buy_sol", "Buy amount (0 = the general one)", "مبلغ الشراء (0 = المبلغ العام)", 0.01, "SOL", 0, 10, "up"),
        S("sources.dex.min_liquidity_usd", "Min liquidity (0 = no extra limit)", "أقل سيولة (0 = من غير حد إضافي)", 1000, "$", 0, 5_000_000, "down"),
        S("sources.dex.min_market_cap_usd", "Min market cap (0 = no extra limit)", "أقل ماركت كاب (0 = من غير حد إضافي)", 1000, "$", 0, 100_000_000, "down"),
        S("sources.dex.max_market_cap_usd", "Max market cap (0 = no limit)", "أقصى ماركت كاب (0 = من غير حد)", 10_000, "$", 0, 1_000_000_000),
        S("sources.dex.max_top10_pct", "Max top-10 holders (0 = the safety limit)", "أقصى نسبة لأكبر 10 (0 = حد الأمان)", 1, "%", 0, 100, "up0"),
    )),
    Section("src_telegram", "📢", "Source: Telegram channels", "المصدر: قنوات تيليجرام", (
        S("sources.telegram.enabled", "Buy from this source", "اشتري من المصدر ده"),
        S("sources.telegram.paper", "Paper only (no real money)", "تجريبي بس (من غير فلوس حقيقية)", risk="off"),
        S("sources.telegram.admins_only", "In groups, only admins' messages count", "في الجروبات: رسائل الأدمن بس", risk="off"),
        S("sources.telegram.buy_sol", "Buy amount (0 = the general one)", "مبلغ الشراء (0 = المبلغ العام)", 0.01, "SOL", 0, 10, "up"),
        S("sources.telegram.min_liquidity_usd", "Min liquidity (0 = no extra limit)", "أقل سيولة (0 = من غير حد إضافي)", 1000, "$", 0, 5_000_000, "down"),
        S("sources.telegram.min_market_cap_usd", "Min market cap (0 = no extra limit)", "أقل ماركت كاب (0 = من غير حد إضافي)", 1000, "$", 0, 100_000_000, "down"),
        S("sources.telegram.max_market_cap_usd", "Max market cap (0 = no limit)", "أقصى ماركت كاب (0 = من غير حد)", 10_000, "$", 0, 1_000_000_000),
        S("sources.telegram.max_top10_pct", "Max top-10 holders (0 = the safety limit)", "أقصى نسبة لأكبر 10 (0 = حد الأمان)", 1, "%", 0, 100, "up0"),
    )),
    Section("src_calls", "📣", "Source: Call groups", "المصدر: جروبات الـ calls", (
        S("sources.calls.enabled", "Buy from this source", "اشتري من المصدر ده"),
        S("sources.calls.paper", "Paper only (no real money)", "تجريبي بس (من غير فلوس حقيقية)", risk="off"),
        S("sources.calls.admins_only", "In groups, only admins' messages count", "في الجروبات: رسائل الأدمن بس", risk="off"),
        S("sources.calls.min_channels", "Buy when this many groups call the coin", "اشتري لما العدد ده من الجروبات يذكر العملة", 1, "", 1, 20, "down"),
        S("sources.calls.window_minutes", "...within this time", "...خلال المدة دي", 5, "min", 1, 1440, "up"),
        S("sources.calls.buy_sol", "Buy amount (0 = the general one)", "مبلغ الشراء (0 = المبلغ العام)", 0.01, "SOL", 0, 10, "up"),
        S("sources.calls.min_liquidity_usd", "Min liquidity (0 = no extra limit)", "أقل سيولة (0 = من غير حد إضافي)", 1000, "$", 0, 5_000_000, "down"),
        S("sources.calls.min_market_cap_usd", "Min market cap (0 = no extra limit)", "أقل ماركت كاب (0 = من غير حد إضافي)", 1000, "$", 0, 100_000_000, "down"),
        S("sources.calls.max_market_cap_usd", "Max market cap (0 = no limit)", "أقصى ماركت كاب (0 = من غير حد)", 10_000, "$", 0, 1_000_000_000),
        S("sources.calls.max_top10_pct", "Max top-10 holders (0 = the safety limit)", "أقصى نسبة لأكبر 10 (0 = حد الأمان)", 1, "%", 0, 100, "up0"),
    )),
    Section("src_copy", "👥", "Source: Copy trading", "المصدر: نسخ المحافظ", (
        S("sources.copy_wallets.enabled", "Copy their buys", "انسخ شراء المحافظ"),
        S("sources.copy_wallets.paper", "Paper only (no real money)", "تجريبي بس (من غير فلوس حقيقية)", risk="off"),
        S("sources.copy_wallets.copy_sells", "Copy their sells too", "انسخ بيعهم كمان", risk="off"),
        S("sources.copy_wallets.buy_sol", "Buy amount (0 = the general one)", "مبلغ الشراء (0 = المبلغ العام)", 0.01, "SOL", 0, 10, "up"),
        S("sources.copy_wallets.max_buy_sol", "Max per trade (0 = no extra cap)", "أقصى مبلغ للصفقة (0 = من غير حد إضافي)", 0.01, "SOL", 0, 10, "up0"),
        S("sources.copy_wallets.delay_seconds", "Wait after their buy", "استنى بعد شرائهم", 1, "s", 0, 600),
        S("sources.copy_wallets.min_trade_sol", "Ignore their buys below", "تجاهل شراء أقل من", 0.05, "SOL", 0, 100),
        S("sources.copy_wallets.min_liquidity_usd", "Min liquidity (0 = no extra limit)", "أقل سيولة (0 = من غير حد إضافي)", 1000, "$", 0, 5_000_000, "down"),
        S("sources.copy_wallets.min_market_cap_usd", "Min market cap (0 = no extra limit)", "أقل ماركت كاب (0 = من غير حد إضافي)", 1000, "$", 0, 100_000_000, "down"),
        S("sources.copy_wallets.max_market_cap_usd", "Max market cap (0 = no limit)", "أقصى ماركت كاب (0 = من غير حد)", 10_000, "$", 0, 1_000_000_000),
        S("sources.copy_wallets.max_top10_pct", "Max top-10 holders (0 = the safety limit)", "أقصى نسبة لأكبر 10 (0 = حد الأمان)", 1, "%", 0, 100, "up0"),
    )),
    Section("main", "🎛", "Strategy & switches", "الاستراتيجية والتشغيل", (
        S("mode", "Trading mode", "وضع التداول"),
        S("strategy", "Strategy", "الاستراتيجية"),
        S("snipe_profiles", "Snipe profiles", "أنواع الـ Snipe"),
        S("autonomous", "Autonomous execution", "تنفيذ تلقائي", risk="on"),
        S("scalp_enabled", "Scalping mode", "وضع الاسكالب"),
        S("pump_graduated_only", "Pump.fun graduated movers only", "عملات Pump.fun المتخرجة بس"),
        S("emergency_action", "Emergency stop action", "إيقاف الطوارئ بيعمل إيه"),
    )),
    Section("size", "💵", "Snipe: size & limits", "Snipe: الحجم والحدود", (
        S("snipe_position_pct", "Position % of equity", "نسبة الصفقة من الرصيد", 1, "%", 0.5, 25, "up"),
        S("snipe_max_position_usd", "Max position", "أقصى مبلغ للصفقة", 5, "$", 1, 500, "up"),
        S("snipe_max_open_positions", "Max open positions", "أقصى صفقات مفتوحة", 1, "", 1, 10, "up"),
        S("snipe_max_exposure_pct", "Max exposure", "أقصى مبلغ في صفقات مفتوحة", 5, "%", 5, 100, "up"),
        S("snipe_max_consecutive_losses", "Halt after losses in a row", "وقّف بعد خسائر متتالية", 1, "", 1, 10, "up"),
        S("snipe_max_daily_drawdown_pct", "Halt at daily drawdown", "وقّف عند خسارة يومية", 0.5, "%", 0.5, 25, "up"),
    )),
    Section("exits", "🚪", "Snipe: exits", "Snipe: الخروج", (
        S("snipe_take_profit_pct", "Take-profit", "جني الربح", 5, "%", 5, 200),
        S("snipe_stop_loss_pct", "Stop-loss", "وقف الخسارة", 1, "%", 2, 50, "up"),
        S("snipe_trailing_activation_pct", "Trailing activation", "تشغيل الـ trailing عند", 1, "%", 1, 200),
        S("snipe_trailing_distance_pct", "Trailing distance", "مسافة الـ trailing", 0.5, "%", 0.5, 50),
        S("snipe_max_hold_minutes", "Max hold", "أقصى مدة احتفاظ", 5, "min", 1, 240),
        S("trailing_exec_buffer_pct", "Trail fires early by", "الـ trailing يسبق بـ", 0.1, "%"),
        S("trailing_volatility_mult", "Trail ≥ N × move per check", "الـ trailing مع التذبذب", 0.5, "x"),
        S("liquidity_drop_exit_pct", "Exit if liquidity drops", "اخرج لو السيولة نزلت", 5, "%", 5, 90, "up"),
    )),
    Section("smart", "🧠", "Sharper entries & exits (scalp v2)", "دخول وخروج أذكى", (
        S("entry_confirm_enabled", "Wait for a dip before buying", "استنى نزول بسيط قبل الشراء", risk="off"),
        S("entry_pullback_pct", "Dip to wait for", "حجم النزول المطلوب", 0.5, "%"),
        S("entry_confirm_seconds", "Give up waiting after", "ألغي الانتظار بعد", 30, "s"),
        S("max_quote_deviation_pct", "Max gap: real vs displayed price (0 = off)", "أقصى فرق بين السعر الحقيقي والمعروض (0 = مقفول)", 1, "%"),
        S("risk_per_trade_pct", "Max loss per trade, % of balance (0 = off)", "أقصى خسارة للصفقة من الرصيد (0 = مقفول)", 0.1, "%", 0, 3, "up"),
        S("partial_tp_trigger_pct", "Take partial profit at (0 = off)", "بيع جزء عند ربح (0 = مقفول)", 1, "%"),
        S("partial_tp_sell_pct", "Share to sell", "نسبة الجزء المباع", 5, "%"),
        S("breakeven_trigger_pct", "Move stop to entry at (0 = off)", "انقل الوقف لسعر الدخول عند (0 = مقفول)", 1, "%"),
        S("stall_exit_minutes", "Leave a flat trade after (0 = off)", "اخرج من صفقة واقفة بعد (0 = مقفول)", 1, "min"),
        S("stall_min_gain_pct", "Flat means it never gained", "واقفة يعني مكسبتش", 0.5, "%"),
    )),
    Section("early", "🚀", "Pump.fun early launch", "Pump.fun: إطلاق جديد", (
        S("early_observation_seconds", "Watch before buying", "راقب قبل الشراء", 10, "s"),
        S("early_min_age_minutes", "Min launch age (0 = off)", "أقل عمر للعملة (0 = مقفول)", 1, "min", 0, 60),
        S("early_max_age_minutes", "Max launch age", "أقصى عمر للعملة", 1, "min", 1, 240),
        S("early_min_market_cap_usd", "Min market cap (0 = off)", "أقل ماركت كاب (0 = مقفول)", 1000, "$", 0, 1_000_000),
        S("early_max_market_cap_usd", "Max market cap to enter (0 = off)", "أقصى ماركت كاب (0 = مقفول)", 5000, "$", 0, 5_000_000),
        S("early_min_progress_pct", "Min curve progress", "أقل تقدم للـ curve", 1, "%"),
        S("early_max_progress_pct", "Max curve progress", "أقصى تقدم للـ curve", 1, "%"),
        S("early_min_real_sol", "Min real SOL in curve", "أقل SOL حقيقي في الـ curve", 0.5, "SOL", 0, 85),
        S("early_max_roundtrip_cost_pct", "Max buy + sell cost", "أقصى تكلفة شراء + بيع", 0.5, "%", 0.5, 20, "up"),
        S("early_curve_fee_bps", "Assumed curve fee", "رسوم الـ curve المفترضة", 5, "bps"),
        S("early_min_txns", "Min trades", "أقل عدد صفقات", 1, "", 0, 200),
        S("early_min_buys", "Min buys", "أقل عدد شراء", 1, "", 0, 200),
        S("early_min_sells", "Min sells", "أقل عدد بيع", 1, "", 0, 100, "down"),
        S("early_min_buy_ratio", "Min buy/sell ratio", "أقل نسبة شراء للبيع", 0.05, "x"),
        S("early_min_unique_buyers", "Min unique buyers", "أقل مشترين مختلفين", 2, "", 0, 200),
        S("early_max_creator_hold_pct", "Max creator holding", "أقصى نسبة لصاحب العملة", 1, "%"),
        S("early_max_top10_pct", "Max top-10 wallets", "أقصى نسبة لأكبر 10 محافظ", 1, "%", 10, 90, "up"),
        S("early_max_single_holder_pct", "Max single wallet", "أقصى نسبة لمحفظة واحدة", 1, "%", 1, 50, "up"),
        S("early_max_bundle_buys", "Max bundled buys", "أقصى شراء مجمّع", 1, "", 0, 50),
        S("early_max_top_buyer_volume_pct", "Max one buyer's volume", "أقصى حجم لمشتري واحد", 1, "%"),
        S("early_max_round_trip_wallet_pct", "Max buy-and-sell wallets", "أقصى محافظ اشترت وباعت", 1, "%"),
        S("early_min_momentum_pct", "Min price change in window", "أقل تغير سعر في المراقبة", 0.5, "%"),
        S("early_max_momentum_pct", "Max price change in window", "أقصى تغير سعر في المراقبة", 5, "%"),
        S("early_max_new_per_scan", "Launches checked / scan", "عملات تتفحص كل لفة", 1),
        S("early_tx_sample", "Transactions read / check", "معاملات تتقرا كل فحص", 5),
        S("early_reject_creator_sold", "Reject if creator sold", "ارفض لو صاحبها باع", risk="off"),
    )),
    Section("dex", "🔎", "PumpSwap & DEX filters", "فلاتر PumpSwap و DEX", (
        S("pumpswap_max_pair_age_hours", "PumpSwap: max pool age", "PumpSwap: أقصى عمر للـ pool", 1, "h"),
        S("snipe_min_liquidity_usd", "Min liquidity", "أقل سيولة", 1000, "$", 1000, 5_000_000, "down"),
        S("snipe_min_age_minutes", "Min pair age", "أقل عمر للزوج", 1, "min", 0, 1440),
        S("snipe_min_txns_h1", "Min trades / 1h", "أقل صفقات في الساعة", 5, "", 0, 5000),
        S("snipe_min_volume_h1_usd", "Min 1h volume", "أقل حجم تداول في الساعة", 1000, "$", 0, 5_000_000),
        S("snipe_min_sell_share_pct", "Min sellers % of trades", "أقل نسبة بيع", 1, "%", 0, 50, "down"),
        S("snipe_max_turnover_h1", "Max 1h volume ÷ liquidity", "أقصى حجم ÷ سيولة", 1, "x", 1, 100),
        S("snipe_max_avg_trade_usd", "Max average trade", "أقصى متوسط صفقة", 100, "$", 10, 100_000),
        S("snipe_min_holders", "Min holders", "أقل عدد holders", 10, "", 0, 2000),
        S("snipe_max_top10_holder_pct", "Max top-10 holders", "أقصى نسبة لأكبر 10 holders", 1, "%", 10, 90, "up"),
        S("snipe_max_single_holder_pct", "Max single holder", "أقصى نسبة لـ holder واحد", 1, "%", 1, 50, "up"),
        S("snipe_require_holder_data", "Require holder data", "لازم بيانات الـ holders", risk="off"),
        S("snipe_reject_mint_authority", "Reject mint authority", "ارفض لو الـ mint مفتوح", risk="off"),
        S("snipe_require_exit_route", "Require a working sell route", "لازم يكون البيع ممكن", risk="off"),
    )),
    Section("entry", "🎯", "Entry signal", "إشارة الدخول", (
        S("snipe_min_buys_m5", "Min 5m buys", "أقل شراء في 5 دقايق", 1, "", 1, 500),
        S("snipe_min_buy_ratio", "Min buy/sell ratio", "أقل نسبة شراء للبيع", 0.05, "x"),
        S("snipe_min_m5_change_pct", "Min 5m momentum", "أقل صعود في 5 دقايق", 0.5, "%"),
        S("snipe_max_m5_change_pct", "Max 5m rise (skip tops)", "أقصى صعود في 5 دقايق", 1, "%"),
        S("snipe_require_ta", "Require chart analysis", "لازم تحليل الشارت", risk="off"),
        S("snipe_min_ta_score", "Min chart score", "أقل سكور للشارت", 5),
        S("snipe_max_rsi", "Max RSI", "أقصى RSI", 1),
        S("snipe_min_room_to_resistance_pct", "Min room to resistance", "أقل مسافة للمقاومة", 0.5, "%"),
    )),
    Section("pool", "🆕", "New pools", "الـ pools الجديدة", (
        S("new_pool_take_profit_pct", "Take-profit", "جني الربح", 5, "%", 5, 300),
        S("new_pool_stop_loss_pct", "Stop-loss", "وقف الخسارة", 1, "%", 2, 50, "up"),
        S("new_pool_max_hold_minutes", "Max hold", "أقصى مدة احتفاظ", 1, "min", 1, 240),
        S("new_pool_min_age_minutes", "Min pool age", "أقل عمر للـ pool", 0.5, "min"),
        S("new_pool_max_age_minutes", "Max pool age", "أقصى عمر للـ pool", 5, "min", 5, 240),
        S("new_pool_min_liquidity_usd", "Min liquidity", "أقل سيولة", 1000, "$", 1000, 1_000_000, "down"),
        S("new_pool_min_lp_locked_pct", "Min LP locked/burnt", "أقل LP محروق/مقفول", 5, "%", 50, 100, "down"),
        S("new_pool_max_top10_pct", "Max top-10 holders", "أقصى نسبة لأكبر 10 holders", 1, "%", 10, 90, "up"),
        S("new_pool_min_buys_m5", "Min 5m buys", "أقل شراء في 5 دقايق", 1, "", 0, 500),
        S("new_pool_min_sells_m5", "Min 5m sells", "أقل بيع في 5 دقايق", 1, "", 0, 500, "down"),
        S("new_pool_min_buy_ratio", "Min buy/sell ratio", "أقل نسبة شراء للبيع", 0.05, "x"),
        S("new_pool_max_m5_change_pct", "Max 5m rise (too late)", "أقصى صعود في 5 دقايق", 5, "%"),
        S("new_pool_liquidity_drop_exit_pct", "Exit if liquidity drops", "اخرج لو السيولة نزلت", 5, "%", 5, 90, "up"),
    )),
    Section("scalp", "⚡", "DEX scalping", "اسكالب الـ DEX", (
        S("scalp_pullback_pct", "Min pullback", "أقل نزول قبل الدخول", 1, "%"),
        S("scalp_dex_max_pullback_pct", "Max pullback (else breakdown)", "أقصى نزول (بعده انهيار)", 1, "%"),
        S("scalp_min_buys_m5", "Min 5m buys on bounce", "أقل شراء مع الارتداد", 1, "", 1, 500),
        S("scalp_min_buy_ratio", "Min buy/sell ratio", "أقل نسبة شراء للبيع", 0.05, "x"),
        S("scalp_dex_min_pair_age_minutes", "Min pair age", "أقل عمر للزوج", 10, "min", 0, 10_080),
        S("scalp_dex_min_liquidity_usd", "Min liquidity", "أقل سيولة", 5000, "$", 1000, 10_000_000, "down"),
        S("scalp_dex_min_volume_ratio", "Min 5m volume vs hourly pace", "حجم 5 دقايق مقابل الساعة", 0.1, "x"),
        S("scalp_dex_min_reward_risk", "Min reward/risk", "أقل ربح مقابل المخاطرة", 0.1, "x"),
    )),
    Section("reentry", "🔁", "Re-entry", "إعادة الدخول", (
        S("scalp_max_reentries", "Max re-entries / token", "أقصى مرات دخول لنفس العملة", 1),
        S("scalp_reentry_cooldown_minutes", "Wait after a win", "انتظار بعد المكسب", 1, "min"),
        S("snipe_loss_cooldown_minutes", "Wait after a loss", "انتظار بعد الخسارة", 5, "min"),
        S("snipe_recheck_minutes", "Re-check token every", "إعادة فحص العملة كل", 0.5, "min"),
        S("snipe_token_window_hours", "Re-entry window", "مدة متابعة العملة", 1, "h"),
        S("reentry_max_pullback_pct", "Max dip (else deteriorated)", "أقصى نزول", 1, "%"),
        S("reentry_min_liquidity_ratio", "Min liquidity vs last entry", "أقل سيولة مقابل آخر دخول", 0.05, "x"),
        S("reentry_stop_loss_extra_ta", "Extra chart score after a stop", "سكور زيادة بعد الخسارة", 1),
        S("reentry_max_score_drop", "Max score drop", "أقصى نزول للسكور", 1),
    )),
    Section("standard", "🛡", "Standard & scalp: size & exits", "Standard والاسكالب: الحجم والخروج", (
        S("max_position_pct", "Max position % of equity", "نسبة الصفقة من الرصيد", 0.5, "%", 0.5, 25, "up"),
        S("max_position_usd", "Max position", "أقصى مبلغ للصفقة", 5, "$", 1, 500, "up"),
        S("stop_loss_pct", "Stop-loss", "وقف الخسارة", 0.5, "%", 1, 50, "up"),
        S("take_profit_pct", "Take-profit", "جني الربح", 1, "%", 1, 300),
        S("trailing_activation_pct", "Trailing activation", "تشغيل الـ trailing عند", 0.5, "%", 0.5, 200),
        S("trailing_distance_pct", "Trailing distance", "مسافة الـ trailing", 0.5, "%", 0.5, 50),
        S("max_hold_minutes", "Max hold", "أقصى مدة احتفاظ", 5, "min", 1, 1440),
        S("token_cooldown_minutes", "Cooldown per token", "انتظار لكل عملة", 10, "min", 0, 1440),
    )),
    Section("risk", "🧯", "Risk limits", "حدود المخاطرة", (
        S("max_open_positions", "Standard: max open positions", "Standard: أقصى صفقات مفتوحة", 1, "", 1, 10, "up"),
        S("max_portfolio_exposure_pct", "Standard: max exposure", "Standard: أقصى مبلغ في صفقات", 5, "%", 1, 100, "up"),
        S("max_daily_drawdown_pct", "Standard: max daily drawdown", "Standard: أقصى خسارة يومية", 0.5, "%", 0.5, 25, "up"),
        S("max_consecutive_losses", "Standard: max losses in a row", "Standard: أقصى خسائر متتالية", 1, "", 1, 10, "up"),
        S("max_daily_trades", "Max trades / day", "أقصى صفقات في اليوم", 5, "", 0, 200, "up"),
        S("max_slippage_bps", "Max slippage", "أقصى slippage", 50, "bps", 10, 1500, "up"),
        S("max_price_impact_pct", "Max price impact", "أقصى تأثير على السعر", 0.5, "%", 0.5, 15, "up"),
        S("max_pool_share_pct", "Max % of pool liquidity", "أقصى نسبة من سيولة الـ pool", 0.5, "%", 0.1, 10, "up"),
        S("min_sol_reserve", "SOL kept for fees", "SOL محجوز للرسوم", 0.01, "SOL", 0.01, 5, "down"),
    )),
    Section("security", "🔒", "Security filter", "فلتر الأمان", (
        S("filters.min_liquidity_usd", "Min liquidity", "أقل سيولة", 1000, "$", 1000, 10_000_000, "down"),
        S("filters.max_top10_holder_pct", "Max top-10 holders", "أقصى نسبة لأكبر 10 holders", 1, "%", 10, 90, "up"),
        S("filters.max_single_holder_pct", "Max single holder", "أقصى نسبة لـ holder واحد", 1, "%", 1, 50, "up"),
        S("filters.min_lp_locked_pct", "Min LP locked/burnt", "أقل LP محروق/مقفول", 5, "%", 0, 100, "down"),
        S("filters.min_token_age_minutes", "Min token age", "أقل عمر للعملة", 5, "min", 0, 10_080),
        S("filters.max_token_age_hours", "Max token age", "أقصى عمر للعملة", 24, "h", 1, 8760),
        S("filters.min_h1_sells_if_buys", "Min 1h sells (honeypot check)", "أقل بيع في الساعة (فحص honeypot)", 1, "", 0, 200, "down"),
        S("filters.reject_mint_authority", "Reject mint authority", "ارفض لو الـ mint مفتوح", risk="off"),
        S("filters.reject_freeze_authority", "Reject freeze authority", "ارفض لو الـ freeze مفتوح", risk="off"),
        S("filters.reject_transfer_fee", "Reject transfer fee", "ارفض لو فيه ضريبة بيع", risk="off"),
        S("filters.reject_danger_risks", "Reject RugCheck danger flags", "ارفض تحذيرات RugCheck", risk="off"),
        S("filters.review_on_insider_network", "Review insider networks", "راجع شبكات الـ insiders", risk="off"),
    )),
    Section("score", "🧮", "Scoring", "السكور", (
        S("min_score", "Min score to trade", "أقل سكور للدخول", 1, "", None, None, "down"),
        S("watchlist_score", "Watchlist score", "سكور المتابعة", 1),
        S("high_priority_score", "High-priority score", "سكور الأولوية", 1),
        S("min_confidence", "Min confidence (0–1)", "أقل ثقة (0–1)", 0.05),
    )),
    Section("mood", "🌡", "Market mood", "مزاج السوق", (
        S("mood_gate_enabled", "Stop buying in a cold market", "وقّف الشراء لو السوق بارد", risk="off"),
        S("mood_min_sample", "Min coins for a reading", "أقل عملات للقراءة", 5),
        S("mood_cold_breadth_pct", "Cold below % of coins up", "بارد لو الطالع أقل من", 5, "%"),
        S("mood_cold_median_h1_pct", "Cold at typical 1h change", "بارد عند تغير الساعة", 1, "%"),
        S("mood_hot_breadth_pct", "Hot above % of coins up", "سخن لو الطالع أكتر من", 5, "%"),
        S("mood_hot_median_h1_pct", "Hot at typical 1h change", "سخن عند تغير الساعة", 1, "%"),
    )),
    Section("system", "⏱", "Scheduling & simulation", "التوقيت والمحاكاة", (
        S("scan_interval_seconds", "Scan interval", "البحث كل", 5, "s"),
        S("monitor_interval_seconds", "Position check interval", "مراقبة الصفقات كل", 1, "s", 3, 60, "up"),
        S("max_candidates_per_scan", "Coins / scan", "عملات كل لفة", 5),
        S("reprocess_after_minutes", "Standard: re-check token after", "Standard: إعادة الفحص بعد", 5, "min", 1, 1440),
        S("stale_data_seconds", "Max data age", "أقصى عمر للبيانات", 10, "s", 10, 600, "up"),
        S("proposal_ttl_seconds", "Approval request expires after", "طلب الموافقة ينتهي بعد", 30, "s", 30, 3600),
        S("discovery_new_pool_pages", "New-pool pages / scan", "صفحات الـ pools كل لفة", 1),
        S("discovery_queue_max_age_minutes", "Discovery queue max age", "أقصى عمر لقائمة الاكتشاف", 10, "min"),
        S("discovery_backlog_per_scan", "Queued coins re-checked / scan", "عملات من القائمة كل لفة", 5),
        S("launch_max_tracked", "Launches tracked at once", "عملات جديدة تتراقب", 50),
        S("paper_extra_slippage_bps", "Paper: extra slippage", "Paper: slippage زيادة", 10, "bps"),
        S("network_fee_lamports", "Paper: network fee (lamports)", "Paper: رسوم الشبكة (lamports)", 5000, "", 0, 10_000_000),
        S("paper_execution_delay_ms", "Paper: execution delay", "Paper: تأخير التنفيذ", 250, "ms"),
        S("paper_swap_failure_pct", "Paper: failed swaps", "Paper: نسبة فشل التنفيذ", 1, "%"),
    )),
)

# Deliberately not editable from the settings screens (reason shown to whoever trips the test).
EXCLUDED: dict[str, str] = {
    "weights": "scoring internals: 11 interdependent numbers, API only",
    "filters": "its fields are listed one by one as filters.*",
    "sources": "listed one by one as sources.<source>.*",
    "sources.telegram.channels": "a list with its own screen: dashboard, Telegram /channels",
    "sources.copy_wallets.wallets": "a list with its own screen: dashboard, Telegram /wallets",
    "sources.calls.channels": "a list with its own screen: dashboard, Telegram /channels",
    "paper_starting_balance_usd": "set by starting a demo",
    "new_pool_dex_ids": "exchange ids, API only",
    "pumpswap_dex_ids": "exchange ids, API only",
    "snipe_profile_max_open": "per-profile budget map, presets / API only",
    "snipe_profile_max_exposure_pct": "per-profile budget map, presets / API only",
}

BY_KEY: dict[str, Setting] = {s.key: s for sec in SECTIONS for s in sec.settings}
SECTION_BY_ID: dict[str, Section] = {sec.id: sec for sec in SECTIONS}
SECTION_OF: dict[str, str] = {s.key: sec.id for sec in SECTIONS for s in sec.settings}


def _field(key: str):  # noqa: ANN202
    model: Any = TradingConfig
    *parents, name = key.split(".")
    for p in parents:
        model = model.model_fields[p].annotation
    return model.model_fields[name]


def kind(key: str) -> str:
    """bool | int | float | choice | multi | text"""
    ann = _field(key).annotation
    if typing.get_origin(ann) is list:
        return "multi"
    if isinstance(ann, type) and issubclass(ann, StrEnum):
        return "choice"
    return {bool: "bool", int: "int", str: "text"}.get(ann, "float")


def choices(key: str) -> list[str]:
    """LIVE is never offered: it needs the authorization phrase on the dashboard."""
    ann = _field(key).annotation
    enum = typing.get_args(ann)[0] if typing.get_origin(ann) is list else ann
    return [e.value for e in enum if not (key == "mode" and e.value == "LIVE")]


def bounds(key: str) -> dict[str, float]:
    """The validation limits of the config model: any of ge / gt / le / lt."""
    out: dict[str, float] = {}
    for m in _field(key).metadata:
        for op in ("ge", "gt", "le", "lt"):
            if getattr(m, op, None) is not None:
                out[op] = getattr(m, op)
    return out


def tg_limits(key: str) -> tuple[float, float]:
    """Telegram range: the catalog's own limits inside the model's (an exclusive bound moves in by one step)."""
    s, b = BY_KEY[key], bounds(key)
    lo = max(x for x in (s.lo, b.get("ge"), b["gt"] + s.step if "gt" in b else None, -1e12) if x is not None)
    hi = min(x for x in (s.hi, b.get("le"), b["lt"] - s.step if "lt" in b else None, 1e12) if x is not None)
    return lo, hi


def get(cfg: TradingConfig, key: str) -> Any:
    v: Any = cfg
    for part in key.split("."):
        v = getattr(v, part)
    if isinstance(v, list):
        return [str(x) for x in v]
    return str(v) if isinstance(v, StrEnum) else v


def patch(key: str, value: Any) -> dict[str, Any]:
    for part in reversed(key.split(".")):
        value = {part: value}
    return value


def is_risky(key: str, old: Any, new: Any) -> bool:
    """Does this change put more money at risk or switch a protection off?"""
    r = BY_KEY[key].risk
    if key == "risk_per_trade_pct" or r == "up0":  # 0 switches the cap off, which is the riskiest value
        old, new = old or float("inf"), new or float("inf")
    return {"up": lambda: new > old, "up0": lambda: new > old, "down": lambda: new < old, "on": lambda: bool(new) and not old, "off": lambda: bool(old) and not new}.get(r, lambda: False)()


def schema() -> list[dict[str, Any]]:
    """What the dashboard needs to draw the whole settings page."""
    out = []
    for sec in SECTIONS:
        rows = []
        for s in sec.settings:
            k, b = kind(s.key), bounds(s.key)
            rows.append({"key": s.key, "label": s.en, "label_ar": s.ar, "kind": k, "unit": s.unit, "step": s.step, "risk": s.risk,
                         "min": b.get("ge", b.get("gt")), "max": b.get("le", b.get("lt")),
                         "choices": choices(s.key) if k in ("choice", "multi") else None})
        out.append({"id": sec.id, "title": sec.en, "title_ar": sec.ar, "settings": rows})
    return out
