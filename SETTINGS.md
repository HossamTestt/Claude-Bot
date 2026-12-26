# All settings

Generated from the code by `python -m app.schemas.settings_doc` (run it in `backend`): do not edit by hand. The most important ones are
explained in [README.md](README.md#settings), the details are in [CONFIGURATION.md](CONFIGURATION.md).

"Default" is the value of a fresh install; your bot may have others saved. The limits are what the bot accepts.

## Basic mode

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Settings mode | وضع الإعدادات | ADVANCED | BASIC, ADVANCED | `settings_mode` |
| What to trade | بيتداول إيه | SNIPE | SNIPE, TRADE, SCALP | `basic_mode` |
| Buy amount | مبلغ الشراء | 0.05 SOL | above 0, up to 10 | `basic_buy_sol` |
| Take-profit | جني الربح | 25 % | from 1, up to 500 | `basic_take_profit_pct` |
| Stop-loss | وقف الخسارة | 12 % | from 1, up to 50 | `basic_stop_loss_pct` |
| Stop-loss enabled | تفعيل وقف الخسارة | on | on, off | `stop_loss_enabled` |
| Max open positions | أقصى صفقات مفتوحة | 2 | from 1, up to 20 | `basic_max_open_positions` |

## Captain Moatamed

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Simple way of trading in use | طريقة التداول البسيطة الشغالة | OFF | OFF, CAPTAIN, SNATCH | `simple_style` |
| Min holders | أقل عدد holders | 250 | from 0 | `captain_min_holders` |
| Min market cap | أقل ماركت كاب | 10000 $ | from 0 | `captain_min_market_cap_usd` |
| Max market cap (0 = no limit) | أقصى ماركت كاب (0 = مفيش حد) | 0 $ | from 0 | `captain_max_market_cap_usd` |
| Buy amount | ادخل بـ | 50 $ | above 0 | `captain_buy_usd` |
| Stop-loss enabled | الستوب لوز شغال | on | on, off | `captain_stop_loss_enabled` |
| Stop-loss | الستوب لوز | 30 % | above 0, up to 90 | `captain_stop_loss_pct` |
| Take-profit | جني الربح | 200 % | above 0, up to 1000 | `captain_take_profit_pct` |
| Trailing stop starts at | الـ trailing يبدأ من | 100 % | above 0, up to 1000 | `captain_trailing_activation_pct` |
| Trailing stop distance | مسافة الـ trailing | 25 % | above 0, up to 90 | `captain_trailing_distance_pct` |
| Max holding time | أقصى مدة للصفقة | 720 min | above 0 | `captain_max_hold_minutes` |
| Max open trades | أقصى صفقات مفتوحة | 5 | from 1, up to 50 | `captain_max_open_positions` |
| Min buys in the last hour (0 = off) | أقل عدد مشترين في الساعة (0 = مقفول) | 100 | from 0 | `captain_min_buys_h1` |
| Min buys / sells (0 = off) | الشرا أكتر من البيع بـ (0 = مقفول) | 1.2 x | from 0, up to 20 | `captain_min_buy_ratio` |
| Only coins with a website or social media | لازم يكون ليها سوشيال ميديا | off | on, off | `captain_require_socials` |
| Min liquidity (0 = off) | أقل سيولة (0 = مقفول) | 10000 $ | from 0 | `captain_min_liquidity_usd` |
| Min coin age (0 = off) | أقل عمر للعملة (0 = مقفول) | 15 min | from 0 | `captain_min_age_minutes` |
| Max coin age (0 = no limit) | أقصى عمر للعملة (0 = مفيش حد) | 0 h | from 0 | `captain_max_age_hours` |
| Simple ways: stop buying at daily loss (0 = off) | الطرق البسيطة: وقّف الشراء عند خسارة يومية (0 = مقفول) | 100 $ | from 0 | `simple_daily_loss_usd` |
| Snatch & run: min liquidity (0 = off) | انتش واجري: أقل سيولة (0 = مقفول) | 10000 $ | from 0 | `simple_min_liquidity_usd` |
| Snatch & run: min coin age (0 = off) | انتش واجري: أقل عمر للعملة (0 = مقفول) | 15 min | from 0 | `simple_min_pair_age_minutes` |
| Simple ways: max insider groups share (100 = off) | الطرق البسيطة: أقصى نسبة لمجموعات المطّلعين (100 = مقفول) | 30 % | from 0, up to 100 | `simple_max_insider_pct` |
| Simple ways: skip RugCheck danger (e.g. creator rugged before) | الطرق البسيطة: ارفض تحذيرات RugCheck الخطيرة (زي صاحب عملة نصب قبل كده) | on | on, off | `simple_reject_danger_risks` |

## Snatch & run

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Min holders | أقل عدد holders | 50 | from 0 | `snatch_min_holders` |
| Min market cap | أقل ماركت كاب | 0 $ | from 0 | `snatch_min_market_cap_usd` |
| Max market cap (0 = no limit) | أقصى ماركت كاب (0 = مفيش حد) | 0 $ | from 0 | `snatch_max_market_cap_usd` |
| Buy amount | ادخل بـ | 20 $ | above 0 | `snatch_buy_usd` |
| Buy while going down: 5-min drop at least (0 = off) | يشتري وهي نازلة: نزلت في 5 دقايق (0 = مقفول) | 5 % | from 0, up to 50 | `snatch_buy_dip_pct` |
| Take profit at | اكسب كام % | 30 % | above 0, up to 1000 | `snatch_take_profit_pct` |
| Stop-loss enabled | الستوب لوز شغال | off | on, off | `snatch_stop_loss_enabled` |
| Stop-loss | الستوب لوز | 15 % | above 0, up to 90 | `snatch_stop_loss_pct` |
| Max holding time | أقصى مدة للصفقة | 60 min | above 0 | `snatch_max_hold_minutes` |
| Max open trades | أقصى صفقات مفتوحة | 10 | from 1, up to 50 | `snatch_max_open_positions` |

## Amounts in SOL & profit levels

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Buy amount (0 = use % and $ sizes) | مبلغ الشراء (0 = استخدم النسبة والدولار) | 0 SOL | from 0, up to 100 | `buy_amount_sol` |
| Max total in open trades (0 = off) | أقصى إجمالي في الصفقات (0 = مقفول) | 0 SOL | from 0 | `max_total_exposure_sol` |
| Stop buying at daily loss (0 = off) | وقّف الشراء عند خسارة يومية (0 = مقفول) | 0 SOL | from 0 | `daily_loss_limit_sol` |
| Take-profit levels: gain%:sell% | مستويات الربح: الربح%:نسبة البيع% | empty |  | `tp_levels` |
| Buy retries | إعادة محاولة الشراء | 1 | from 0, up to 5 | `buy_retries` |
| Priority fee level | مستوى رسوم السرعة | high | medium, high, veryHigh | `priority_level` |
| Max priority fee per transaction | أقصى رسوم سرعة للعملية | 0.0002 SOL | from 0, up to 0.02 | `max_priority_fee_sol` |
| Jito tip per buy (0 = off) | بقشيش Jito لكل شراء (0 = مقفول) | 0 SOL | from 0, up to 0.02 | `jito_tip_sol` |

## Safety checks (always on)

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Max top-10 holders | أقصى نسبة لأكبر 10 محافظ | 40 % | from 5, up to 70 | `safety_max_top10_pct` |
| Max dev wallet | أقصى نسبة لمحفظة صاحب العملة | 10 % | from 0, up to 30 | `safety_max_dev_pct` |
| Min pool liquidity | أقل سيولة للـ pool | 5000 $ | from 1000 | `safety_min_liquidity_usd` |
| Min real SOL in curve | أقل SOL حقيقي في الـ curve | 2 SOL | from 0.5, up to 85 | `safety_min_curve_sol` |
| Min market cap | أقل ماركت كاب | 6000 $ | from 1000 | `safety_min_market_cap_usd` |
| Min LP burned/locked | أقل LP محروق/مقفول | 90 % | from 50, up to 100 | `safety_min_lp_locked_pct` |
| Max token tax | أقصى ضريبة على العملة | 0 % | from 0, up to 10 | `safety_max_tax_pct` |
| Max buy + sell cost | أقصى تكلفة شراء + بيع | 10 % | from 1, up to 25 | `safety_max_round_trip_loss_pct` |

## Source: Pump.fun launches

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Buy from this source | اشتري من المصدر ده | on | on, off | `sources.pumpfun.enabled` |
| Paper only (no real money) | تجريبي بس (من غير فلوس حقيقية) | on | on, off | `sources.pumpfun.paper` |
| Buy amount (0 = the general one) | مبلغ الشراء (0 = المبلغ العام) | 0 SOL | from 0, up to 100 | `sources.pumpfun.buy_sol` |
| Min liquidity (0 = no extra limit) | أقل سيولة (0 = من غير حد إضافي) | 0 $ | from 0 | `sources.pumpfun.min_liquidity_usd` |
| Min market cap (0 = no extra limit) | أقل ماركت كاب (0 = من غير حد إضافي) | 0 $ | from 0 | `sources.pumpfun.min_market_cap_usd` |
| Max market cap (0 = no limit) | أقصى ماركت كاب (0 = من غير حد) | 0 $ | from 0 | `sources.pumpfun.max_market_cap_usd` |
| Max top-10 holders (0 = the safety limit) | أقصى نسبة لأكبر 10 (0 = حد الأمان) | 0 % | from 0, up to 100 | `sources.pumpfun.max_top10_pct` |

## Source: DEX coins

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Buy from this source | اشتري من المصدر ده | on | on, off | `sources.dex.enabled` |
| Paper only (no real money) | تجريبي بس (من غير فلوس حقيقية) | on | on, off | `sources.dex.paper` |
| Buy amount (0 = the general one) | مبلغ الشراء (0 = المبلغ العام) | 0 SOL | from 0, up to 100 | `sources.dex.buy_sol` |
| Min liquidity (0 = no extra limit) | أقل سيولة (0 = من غير حد إضافي) | 0 $ | from 0 | `sources.dex.min_liquidity_usd` |
| Min market cap (0 = no extra limit) | أقل ماركت كاب (0 = من غير حد إضافي) | 0 $ | from 0 | `sources.dex.min_market_cap_usd` |
| Max market cap (0 = no limit) | أقصى ماركت كاب (0 = من غير حد) | 0 $ | from 0 | `sources.dex.max_market_cap_usd` |
| Max top-10 holders (0 = the safety limit) | أقصى نسبة لأكبر 10 (0 = حد الأمان) | 0 % | from 0, up to 100 | `sources.dex.max_top10_pct` |

## Source: Telegram channels

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Buy from this source | اشتري من المصدر ده | on | on, off | `sources.telegram.enabled` |
| Paper only (no real money) | تجريبي بس (من غير فلوس حقيقية) | on | on, off | `sources.telegram.paper` |
| In groups, only admins' messages count | في الجروبات: رسائل الأدمن بس | on | on, off | `sources.telegram.admins_only` |
| Buy amount (0 = the general one) | مبلغ الشراء (0 = المبلغ العام) | 0 SOL | from 0, up to 100 | `sources.telegram.buy_sol` |
| Min liquidity (0 = no extra limit) | أقل سيولة (0 = من غير حد إضافي) | 0 $ | from 0 | `sources.telegram.min_liquidity_usd` |
| Min market cap (0 = no extra limit) | أقل ماركت كاب (0 = من غير حد إضافي) | 0 $ | from 0 | `sources.telegram.min_market_cap_usd` |
| Max market cap (0 = no limit) | أقصى ماركت كاب (0 = من غير حد) | 0 $ | from 0 | `sources.telegram.max_market_cap_usd` |
| Max top-10 holders (0 = the safety limit) | أقصى نسبة لأكبر 10 (0 = حد الأمان) | 0 % | from 0, up to 100 | `sources.telegram.max_top10_pct` |

## Source: Call groups

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Buy from this source | اشتري من المصدر ده | on | on, off | `sources.calls.enabled` |
| Paper only (no real money) | تجريبي بس (من غير فلوس حقيقية) | on | on, off | `sources.calls.paper` |
| In groups, only admins' messages count | في الجروبات: رسائل الأدمن بس | on | on, off | `sources.calls.admins_only` |
| Buy when this many groups call the coin | اشتري لما العدد ده من الجروبات يذكر العملة | 1 | from 1, up to 20 | `sources.calls.min_channels` |
| ...within this time | ...خلال المدة دي | 10 min | above 0, up to 1440 | `sources.calls.window_minutes` |
| Buy amount (0 = the general one) | مبلغ الشراء (0 = المبلغ العام) | 0 SOL | from 0, up to 100 | `sources.calls.buy_sol` |
| Min liquidity (0 = no extra limit) | أقل سيولة (0 = من غير حد إضافي) | 0 $ | from 0 | `sources.calls.min_liquidity_usd` |
| Min market cap (0 = no extra limit) | أقل ماركت كاب (0 = من غير حد إضافي) | 0 $ | from 0 | `sources.calls.min_market_cap_usd` |
| Max market cap (0 = no limit) | أقصى ماركت كاب (0 = من غير حد) | 0 $ | from 0 | `sources.calls.max_market_cap_usd` |
| Max top-10 holders (0 = the safety limit) | أقصى نسبة لأكبر 10 (0 = حد الأمان) | 0 % | from 0, up to 100 | `sources.calls.max_top10_pct` |

## Source: Copy trading

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Copy their buys | انسخ شراء المحافظ | on | on, off | `sources.copy_wallets.enabled` |
| Paper only (no real money) | تجريبي بس (من غير فلوس حقيقية) | on | on, off | `sources.copy_wallets.paper` |
| Copy their sells too | انسخ بيعهم كمان | on | on, off | `sources.copy_wallets.copy_sells` |
| Buy amount (0 = the general one) | مبلغ الشراء (0 = المبلغ العام) | 0 SOL | from 0, up to 100 | `sources.copy_wallets.buy_sol` |
| Max per trade (0 = no extra cap) | أقصى مبلغ للصفقة (0 = من غير حد إضافي) | 0 SOL | from 0, up to 100 | `sources.copy_wallets.max_buy_sol` |
| Wait after their buy | استنى بعد شرائهم | 0 s | from 0, up to 600 | `sources.copy_wallets.delay_seconds` |
| Ignore their buys below | تجاهل شراء أقل من | 0.05 SOL | from 0, up to 1000 | `sources.copy_wallets.min_trade_sol` |
| Min liquidity (0 = no extra limit) | أقل سيولة (0 = من غير حد إضافي) | 0 $ | from 0 | `sources.copy_wallets.min_liquidity_usd` |
| Min market cap (0 = no extra limit) | أقل ماركت كاب (0 = من غير حد إضافي) | 0 $ | from 0 | `sources.copy_wallets.min_market_cap_usd` |
| Max market cap (0 = no limit) | أقصى ماركت كاب (0 = من غير حد) | 0 $ | from 0 | `sources.copy_wallets.max_market_cap_usd` |
| Max top-10 holders (0 = the safety limit) | أقصى نسبة لأكبر 10 (0 = حد الأمان) | 0 % | from 0, up to 100 | `sources.copy_wallets.max_top10_pct` |

## Strategy & switches

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Trading mode | وضع التداول | PAPER | PAPER, APPROVAL | `mode` |
| Strategy | الاستراتيجية | STANDARD | STANDARD, SNIPE | `strategy` |
| Snipe profiles | أنواع الـ Snipe | PUMP_FUN_EARLY_LAUNCH, PUMPSWAP_DEX, DEX_SCALPING, NEW_POOL | PUMP_FUN_EARLY_LAUNCH, PUMPSWAP_DEX, DEX_SCALPING, NEW_POOL | `snipe_profiles` |
| Autonomous execution | تنفيذ تلقائي | on | on, off | `autonomous` |
| Scalping mode | وضع الاسكالب | on | on, off | `scalp_enabled` |
| Pump.fun graduated movers only | عملات Pump.fun المتخرجة بس | on | on, off | `pump_graduated_only` |
| Emergency stop action | إيقاف الطوارئ بيعمل إيه | CLOSE_ALL | CLOSE_ALL, HOLD | `emergency_action` |

## Snipe: size & limits

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Position % of equity | نسبة الصفقة من الرصيد | 1 % | above 0, up to 100 | `snipe_position_pct` |
| Max position | أقصى مبلغ للصفقة | 10 $ | above 0 | `snipe_max_position_usd` |
| Max open positions | أقصى صفقات مفتوحة | 2 | from 0, up to 50 | `snipe_max_open_positions` |
| Max exposure | أقصى مبلغ في صفقات مفتوحة | 5 % | above 0, up to 100 | `snipe_max_exposure_pct` |
| Halt after losses in a row | وقّف بعد خسائر متتالية | 3 | from 1 | `snipe_max_consecutive_losses` |
| Halt at daily drawdown | وقّف عند خسارة يومية | 5 % | above 0, up to 100 | `snipe_max_daily_drawdown_pct` |

## Snipe: exits

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Take-profit | جني الربح | 15 % | above 0, up to 1000 | `snipe_take_profit_pct` |
| Stop-loss | وقف الخسارة | 10 % | above 0, up to 90 | `snipe_stop_loss_pct` |
| Trailing activation | تشغيل الـ trailing عند | 8 % | above 0, up to 1000 | `snipe_trailing_activation_pct` |
| Trailing distance | مسافة الـ trailing | 4 % | above 0, up to 90 | `snipe_trailing_distance_pct` |
| Max hold | أقصى مدة احتفاظ | 20 min | above 0 | `snipe_max_hold_minutes` |
| Trail fires early by | الـ trailing يسبق بـ | 0.5 % | from 0, up to 10 | `trailing_exec_buffer_pct` |
| Trail ≥ N × move per check | الـ trailing مع التذبذب | 2 x | from 0, up to 10 | `trailing_volatility_mult` |
| Exit if liquidity drops | اخرج لو السيولة نزلت | 40 % | above 0, up to 100 | `liquidity_drop_exit_pct` |

## Sharper entries & exits (scalp v2)

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Wait for a dip before buying | استنى نزول بسيط قبل الشراء | off | on, off | `entry_confirm_enabled` |
| Dip to wait for | حجم النزول المطلوب | 1.5 % | above 0, up to 20 | `entry_pullback_pct` |
| Give up waiting after | ألغي الانتظار بعد | 120 s | from 20, up to 900 | `entry_confirm_seconds` |
| Max gap: real vs displayed price (0 = off) | أقصى فرق بين السعر الحقيقي والمعروض (0 = مقفول) | 0 % | from 0, up to 50 | `max_quote_deviation_pct` |
| Max loss per trade, % of balance (0 = off) | أقصى خسارة للصفقة من الرصيد (0 = مقفول) | 0 % | from 0, up to 5 | `risk_per_trade_pct` |
| Take partial profit at (0 = off) | بيع جزء عند ربح (0 = مقفول) | 0 % | from 0, up to 300 | `partial_tp_trigger_pct` |
| Share to sell | نسبة الجزء المباع | 50 % | from 10, up to 90 | `partial_tp_sell_pct` |
| Move stop to entry at (0 = off) | انقل الوقف لسعر الدخول عند (0 = مقفول) | 0 % | from 0, up to 300 | `breakeven_trigger_pct` |
| Leave a flat trade after (0 = off) | اخرج من صفقة واقفة بعد (0 = مقفول) | 0 min | from 0, up to 240 | `stall_exit_minutes` |
| Flat means it never gained | واقفة يعني مكسبتش | 3 % | from 0, up to 100 | `stall_min_gain_pct` |

## Pump.fun early launch

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Watch before buying | راقب قبل الشراء | 60 s | from 10, up to 3600 | `early_observation_seconds` |
| Min launch age (0 = off) | أقل عمر للعملة (0 = مقفول) | 0 min | from 0, up to 240 | `early_min_age_minutes` |
| Max launch age | أقصى عمر للعملة | 15 min | above 0, up to 240 | `early_max_age_minutes` |
| Min market cap (0 = off) | أقل ماركت كاب (0 = مقفول) | 0 $ | from 0 | `early_min_market_cap_usd` |
| Max market cap to enter (0 = off) | أقصى ماركت كاب (0 = مقفول) | 0 $ | from 0 | `early_max_market_cap_usd` |
| Min curve progress | أقل تقدم للـ curve | 3 % | from 0, up to 100 | `early_min_progress_pct` |
| Max curve progress | أقصى تقدم للـ curve | 60 % | from 0, up to 100 | `early_max_progress_pct` |
| Min real SOL in curve | أقل SOL حقيقي في الـ curve | 2 SOL | from 0 | `early_min_real_sol` |
| Max buy + sell cost | أقصى تكلفة شراء + بيع | 6 % | above 0, up to 50 | `early_max_roundtrip_cost_pct` |
| Assumed curve fee | رسوم الـ curve المفترضة | 125 bps | from 0, up to 1000 | `early_curve_fee_bps` |
| Min trades | أقل عدد صفقات | 20 | from 0 | `early_min_txns` |
| Min buys | أقل عدد شراء | 15 | from 0 | `early_min_buys` |
| Min sells | أقل عدد بيع | 3 | from 0 | `early_min_sells` |
| Min buy/sell ratio | أقل نسبة شراء للبيع | 1.3 x | from 0.5, up to 20 | `early_min_buy_ratio` |
| Min unique buyers | أقل مشترين مختلفين | 12 | from 0 | `early_min_unique_buyers` |
| Max creator holding | أقصى نسبة لصاحب العملة | 10 % | from 0, up to 100 | `early_max_creator_hold_pct` |
| Max top-10 wallets | أقصى نسبة لأكبر 10 محافظ | 35 % | from 0, up to 100 | `early_max_top10_pct` |
| Max single wallet | أقصى نسبة لمحفظة واحدة | 10 % | from 0, up to 100 | `early_max_single_holder_pct` |
| Max bundled buys | أقصى شراء مجمّع | 3 | from 0 | `early_max_bundle_buys` |
| Max one buyer's volume | أقصى حجم لمشتري واحد | 30 % | above 0, up to 100 | `early_max_top_buyer_volume_pct` |
| Max buy-and-sell wallets | أقصى محافظ اشترت وباعت | 40 % | above 0, up to 100 | `early_max_round_trip_wallet_pct` |
| Min price change in window | أقل تغير سعر في المراقبة | 3 % | from -50, up to 1000 | `early_min_momentum_pct` |
| Max price change in window | أقصى تغير سعر في المراقبة | 80 % | from 0, up to 5000 | `early_max_momentum_pct` |
| Launches checked / scan | عملات تتفحص كل لفة | 3 | from 1, up to 50 | `early_max_new_per_scan` |
| Transactions read / check | معاملات تتقرا كل فحص | 30 | from 5, up to 200 | `early_tx_sample` |
| Reject if creator sold | ارفض لو صاحبها باع | on | on, off | `early_reject_creator_sold` |

## PumpSwap & DEX filters

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| PumpSwap: max pool age | PumpSwap: أقصى عمر للـ pool | 24 h | above 0, up to 720 | `pumpswap_max_pair_age_hours` |
| Min liquidity | أقل سيولة | 10000 $ | from 0 | `snipe_min_liquidity_usd` |
| Min pair age | أقل عمر للزوج | 3 min | from 0 | `snipe_min_age_minutes` |
| Min trades / 1h | أقل صفقات في الساعة | 50 | from 0 | `snipe_min_txns_h1` |
| Min 1h volume | أقل حجم تداول في الساعة | 5000 $ | from 0 | `snipe_min_volume_h1_usd` |
| Min sellers % of trades | أقل نسبة بيع | 20 % | from 0, up to 50 | `snipe_min_sell_share_pct` |
| Max 1h volume ÷ liquidity | أقصى حجم ÷ سيولة | 10 x | above 0 | `snipe_max_turnover_h1` |
| Max average trade | أقصى متوسط صفقة | 2500 $ | above 0 | `snipe_max_avg_trade_usd` |
| Min holders | أقل عدد holders | 50 | from 0 | `snipe_min_holders` |
| Max top-10 holders | أقصى نسبة لأكبر 10 holders | 40 % | from 0, up to 100 | `snipe_max_top10_holder_pct` |
| Max single holder | أقصى نسبة لـ holder واحد | 15 % | from 0, up to 100 | `snipe_max_single_holder_pct` |
| Require holder data | لازم بيانات الـ holders | on | on, off | `snipe_require_holder_data` |
| Reject mint authority | ارفض لو الـ mint مفتوح | on | on, off | `snipe_reject_mint_authority` |
| Require a working sell route | لازم يكون البيع ممكن | on | on, off | `snipe_require_exit_route` |

## Entry signal

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Min 5m buys | أقل شراء في 5 دقايق | 10 | from 1 | `snipe_min_buys_m5` |
| Min buy/sell ratio | أقل نسبة شراء للبيع | 1.3 x | from 1, up to 20 | `snipe_min_buy_ratio` |
| Min 5m momentum | أقل صعود في 5 دقايق | 2 % | from -50, up to 500 | `snipe_min_m5_change_pct` |
| Max 5m rise (skip tops) | أقصى صعود في 5 دقايق | 15 % | from 0, up to 1000 | `snipe_max_m5_change_pct` |
| Require chart analysis | لازم تحليل الشارت | on | on, off | `snipe_require_ta` |
| Min chart score | أقل سكور للشارت | 65 | from 0, up to 100 | `snipe_min_ta_score` |
| Max RSI | أقصى RSI | 75 | from 1, up to 100 | `snipe_max_rsi` |
| Min room to resistance | أقل مسافة للمقاومة | 8 % | from 0, up to 500 | `snipe_min_room_to_resistance_pct` |

## New pools

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Take-profit | جني الربح | 25 % | above 0, up to 1000 | `new_pool_take_profit_pct` |
| Stop-loss | وقف الخسارة | 12 % | above 0, up to 90 | `new_pool_stop_loss_pct` |
| Max hold | أقصى مدة احتفاظ | 10 min | above 0, up to 240 | `new_pool_max_hold_minutes` |
| Min pool age | أقل عمر للـ pool | 1 min | from 0, up to 60 | `new_pool_min_age_minutes` |
| Max pool age | أقصى عمر للـ pool | 15 min | above 0, up to 240 | `new_pool_max_age_minutes` |
| Min liquidity | أقل سيولة | 5000 $ | from 0 | `new_pool_min_liquidity_usd` |
| Min LP locked/burnt | أقل LP محروق/مقفول | 90 % | from 0, up to 100 | `new_pool_min_lp_locked_pct` |
| Max top-10 holders | أقصى نسبة لأكبر 10 holders | 40 % | from 0, up to 100 | `new_pool_max_top10_pct` |
| Min 5m buys | أقل شراء في 5 دقايق | 8 | from 0 | `new_pool_min_buys_m5` |
| Min 5m sells | أقل بيع في 5 دقايق | 2 | from 0 | `new_pool_min_sells_m5` |
| Min buy/sell ratio | أقل نسبة شراء للبيع | 1.2 x | from 0.5, up to 20 | `new_pool_min_buy_ratio` |
| Max 5m rise (too late) | أقصى صعود في 5 دقايق | 40 % | from 0, up to 5000 | `new_pool_max_m5_change_pct` |
| Exit if liquidity drops | اخرج لو السيولة نزلت | 25 % | above 0, up to 100 | `new_pool_liquidity_drop_exit_pct` |

## DEX scalping

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Min pullback | أقل نزول قبل الدخول | 5 % | from 1, up to 80 | `scalp_pullback_pct` |
| Max pullback (else breakdown) | أقصى نزول (بعده انهيار) | 25 % | above 0, up to 90 | `scalp_dex_max_pullback_pct` |
| Min 5m buys on bounce | أقل شراء مع الارتداد | 10 | from 1 | `scalp_min_buys_m5` |
| Min buy/sell ratio | أقل نسبة شراء للبيع | 1.3 x | from 1, up to 10 | `scalp_min_buy_ratio` |
| Min pair age | أقل عمر للزوج | 60 min | from 0 | `scalp_dex_min_pair_age_minutes` |
| Min liquidity | أقل سيولة | 25000 $ | from 0 | `scalp_dex_min_liquidity_usd` |
| Min 5m volume vs hourly pace | حجم 5 دقايق مقابل الساعة | 1.2 x | from 0, up to 50 | `scalp_dex_min_volume_ratio` |
| Min reward/risk | أقل ربح مقابل المخاطرة | 0.8 x | from 0, up to 20 | `scalp_dex_min_reward_risk` |

## Re-entry

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Max re-entries / token | أقصى مرات دخول لنفس العملة | 2 | from 1, up to 20 | `scalp_max_reentries` |
| Wait after a win | انتظار بعد المكسب | 5 min | from 0, up to 60 | `scalp_reentry_cooldown_minutes` |
| Wait after a loss | انتظار بعد الخسارة | 30 min | from 0, up to 1440 | `snipe_loss_cooldown_minutes` |
| Re-check token every | إعادة فحص العملة كل | 2 min | from 0.5, up to 120 | `snipe_recheck_minutes` |
| Re-entry window | مدة متابعة العملة | 6 h | above 0, up to 72 | `snipe_token_window_hours` |
| Max dip (else deteriorated) | أقصى نزول | 30 % | above 0, up to 95 | `reentry_max_pullback_pct` |
| Min liquidity vs last entry | أقل سيولة مقابل آخر دخول | 0.7 x | above 0, up to 2 | `reentry_min_liquidity_ratio` |
| Extra chart score after a stop | سكور زيادة بعد الخسارة | 10 | from 0, up to 50 | `reentry_stop_loss_extra_ta` |
| Max score drop | أقصى نزول للسكور | 10 | from 0, up to 100 | `reentry_max_score_drop` |

## Standard & scalp: size & exits

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Max position % of equity | نسبة الصفقة من الرصيد | 1 % | above 0, up to 100 | `max_position_pct` |
| Max position | أقصى مبلغ للصفقة | 10 $ | above 0 | `max_position_usd` |
| Stop-loss | وقف الخسارة | 10 % | above 0, up to 90 | `stop_loss_pct` |
| Take-profit | جني الربح | 20 % | above 0, up to 1000 | `take_profit_pct` |
| Trailing activation | تشغيل الـ trailing عند | 8 % | above 0, up to 1000 | `trailing_activation_pct` |
| Trailing distance | مسافة الـ trailing | 4 % | above 0, up to 90 | `trailing_distance_pct` |
| Max hold | أقصى مدة احتفاظ | 30 min | above 0 | `max_hold_minutes` |
| Cooldown per token | انتظار لكل عملة | 120 min | from 0 | `token_cooldown_minutes` |

## Risk limits

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Standard: max open positions | Standard: أقصى صفقات مفتوحة | 3 | from 0, up to 50 | `max_open_positions` |
| Standard: max exposure | Standard: أقصى مبلغ في صفقات | 10 % | above 0, up to 100 | `max_portfolio_exposure_pct` |
| Standard: max daily drawdown | Standard: أقصى خسارة يومية | 5 % | above 0, up to 100 | `max_daily_drawdown_pct` |
| Standard: max losses in a row | Standard: أقصى خسائر متتالية | 4 | from 1 | `max_consecutive_losses` |
| Max trades / day | أقصى صفقات في اليوم | 20 | from 0 | `max_daily_trades` |
| Max slippage | أقصى slippage | 300 bps | from 1, up to 5000 | `max_slippage_bps` |
| Max price impact | أقصى تأثير على السعر | 3 % | above 0, up to 50 | `max_price_impact_pct` |
| Max % of pool liquidity | أقصى نسبة من سيولة الـ pool | 1 % | above 0, up to 100 | `max_pool_share_pct` |
| SOL kept for fees | SOL محجوز للرسوم | 0.05 SOL | from 0 | `min_sol_reserve` |

## Security filter

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Min liquidity | أقل سيولة | 15000 $ | from 0 | `filters.min_liquidity_usd` |
| Max top-10 holders | أقصى نسبة لأكبر 10 holders | 35 % | from 0, up to 100 | `filters.max_top10_holder_pct` |
| Max single holder | أقصى نسبة لـ holder واحد | 12 % | from 0, up to 100 | `filters.max_single_holder_pct` |
| Min LP locked/burnt | أقل LP محروق/مقفول | 80 % | from 0, up to 100 | `filters.min_lp_locked_pct` |
| Min token age | أقل عمر للعملة | 10 min | from 0 | `filters.min_token_age_minutes` |
| Max token age | أقصى عمر للعملة | 336 h | from 0 | `filters.max_token_age_hours` |
| Min 1h sells (honeypot check) | أقل بيع في الساعة (فحص honeypot) | 5 | from 0 | `filters.min_h1_sells_if_buys` |
| Reject mint authority | ارفض لو الـ mint مفتوح | on | on, off | `filters.reject_mint_authority` |
| Reject freeze authority | ارفض لو الـ freeze مفتوح | on | on, off | `filters.reject_freeze_authority` |
| Reject transfer fee | ارفض لو فيه ضريبة بيع | on | on, off | `filters.reject_transfer_fee` |
| Reject RugCheck danger flags | ارفض تحذيرات RugCheck | on | on, off | `filters.reject_danger_risks` |
| Review insider networks | راجع شبكات الـ insiders | on | on, off | `filters.review_on_insider_network` |

## Scoring

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Min score to trade | أقل سكور للدخول | 80 | from 0, up to 100 | `min_score` |
| Watchlist score | سكور المتابعة | 65 | from 0, up to 100 | `watchlist_score` |
| High-priority score | سكور الأولوية | 90 | from 0, up to 100 | `high_priority_score` |
| Min confidence (0–1) | أقل ثقة (0–1) | 0.7 | from 0, up to 1 | `min_confidence` |

## Market mood

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Stop buying in a cold market | وقّف الشراء لو السوق بارد | on | on, off | `mood_gate_enabled` |
| Min coins for a reading | أقل عملات للقراءة | 30 | from 5, up to 1000 | `mood_min_sample` |
| Cold below % of coins up | بارد لو الطالع أقل من | 30 % | from 0, up to 100 | `mood_cold_breadth_pct` |
| Cold at typical 1h change | بارد عند تغير الساعة | -5 % | from -100, up to 100 | `mood_cold_median_h1_pct` |
| Hot above % of coins up | سخن لو الطالع أكتر من | 55 % | from 0, up to 100 | `mood_hot_breadth_pct` |
| Hot at typical 1h change | سخن عند تغير الساعة | 5 % | from -100, up to 1000 | `mood_hot_median_h1_pct` |

## Scheduling & simulation

| Setting | Arabic | Default | Allowed | Name in the API |
|---|---|---|---|---|
| Scan interval | البحث كل | 10 s | from 10, up to 3600 | `scan_interval_seconds` |
| Position check interval | مراقبة الصفقات كل | 10 s | from 3, up to 600 | `monitor_interval_seconds` |
| Coins / scan | عملات كل لفة | 15 | from 1, up to 100 | `max_candidates_per_scan` |
| Standard: re-check token after | Standard: إعادة الفحص بعد | 30 min | from 1 | `reprocess_after_minutes` |
| Max data age | أقصى عمر للبيانات | 90 s | from 10 | `stale_data_seconds` |
| Approval request expires after | طلب الموافقة ينتهي بعد | 300 s | from 30 | `proposal_ttl_seconds` |
| New-pool pages / scan | صفحات الـ pools كل لفة | 1 | from 1, up to 10 | `discovery_new_pool_pages` |
| Discovery queue max age | أقصى عمر لقائمة الاكتشاف | 60 min | from 5, up to 1440 | `discovery_queue_max_age_minutes` |
| Queued coins re-checked / scan | عملات من القائمة كل لفة | 10 | from 0, up to 50 | `discovery_backlog_per_scan` |
| Launches tracked at once | عملات جديدة تتراقب | 500 | from 10, up to 5000 | `launch_max_tracked` |
| Paper: extra slippage | Paper: slippage زيادة | 50 bps | from 0, up to 2000 | `paper_extra_slippage_bps` |
| Paper: network fee (lamports) | Paper: رسوم الشبكة (lamports) | 105000 | from 0 | `network_fee_lamports` |
| Paper: execution delay | Paper: تأخير التنفيذ | 0 ms | from 0, up to 10000 | `paper_execution_delay_ms` |
| Paper: failed swaps | Paper: نسبة فشل التنفيذ | 0 % | from 0, up to 50 | `paper_swap_failure_pct` |
