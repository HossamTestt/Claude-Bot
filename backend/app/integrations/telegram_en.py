"""English for the Telegram bot. The messages are written in Arabic where they are made; a chat that chose English (/lang)
gets them through to_english() just before they are sent.

Each line of PHRASES is one fixed piece of a message: "Arabic | English". The names of settings come from the settings catalog.
tests/test_telegram_language.py fails when a message has a piece that is missing here.
"""
from __future__ import annotations

import html
import re

from app.schemas import settings_catalog as cat

PHRASES = """
القائمة الرئيسية | Main menu
الحالة والرصيد | Status and balance
الصفقات المفتوحة | Open trades
آخر الصفقات المقفولة | Last closed trades
نتيجة الديمو | Demo result
ابدأ ديمو: /demo_start 300 6 | Start a demo: /demo_start 300 6
أنهِ الديمو الآن | End the demo now
استراتيجية انتش واجري | Snipe strategy: quick in and out
الاستراتيجية العادية | Standard strategy
إيقاف البحث عن عملات | Stop looking for coins
تشغيل البحث عن عملات | Start looking for coins
آخر قرارات البوت | The bot's last decisions
نتيجة كل الإشارات: القواعد القديمة والجديدة | Results of all signals: old and new rules
اقفل صفقة: /close 12 | Close a trade: /close 12
حلّل عقد عملة: /check العنوان (أو ابعت العنوان بس) | Analyse a coin: /check ADDRESS (or just send the address)
اشتري عملة: /buy العنوان 20 (المبلغ بالدولار) | Buy a coin: /buy ADDRESS 20 (amount in dollars)
كل الإعدادات (نفس الداشبورد) | All settings (same as the dashboard)
صفقات مستنية موافقتك | Trades waiting for your approval
شراء الـ pools الجديدة: /newpool on أو off | Buy new pools: /newpool on or off
قنوات وجروبات الـ calls | Channels and call groups
ضيف قناة: /channel add calls @name | Add a channel: /channel add calls @name
المحافظ اللي بتنسخها | The wallets you copy
ضيف محفظة: /wallet add العنوان | Add a wallet: /wallet add ADDRESS
إعداداتك المحفوظة: حمّل واحدة | Your saved presets: load one
احفظ أو غيّر: /preset save my-scalp | Save or change: /preset save my-scalp
غيّر إعداد: /set amount 20 | Change a setting: /set amount 20
اسكالب عملة بعينها: /scalp العنوان | Scalp one coin: /scalp ADDRESS
شيل عملة من الاسكالب: /unscalp العنوان | Stop scalping a coin: /unscalp ADDRESS
العملات اللي اخترتها للاسكالب | Coins you picked to scalp
عنوان الإيداع (SOL) | Deposit address (SOL)
الرصيد وآخر الإيداعات والسحوبات | Balance, last deposits and withdrawals
سحب SOL لمحفظتك: /withdraw 0.5 أو /withdraw all | Withdraw SOL to your wallet: /withdraw 0.5 or /withdraw all
تأكيد السحب بالكود: /withdraw_confirm 123456 | Confirm a withdrawal with the code: /withdraw_confirm 123456
وقّف أي شراء جديد فورًا (الصفقات المفتوحة تفضل متراقبة) | Stop all new buys now (open trades stay watched)
إيقاف طوارئ وقفل كل الصفقات | Emergency stop, closes all trades
احظر عملة أو محفظة مطوّر: /block token العنوان أو /block dev العنوان | Block a coin or dev wallet: /block token ADDRESS or /block dev ADDRESS
شيل من الحظر: /unblock العنوان | Unblock: /unblock ADDRESS
قائمة المحظورين | Blocked list
استئناف التداول بعد الإيقاف | Resume trading after a stop
شرح الأوامر | List of commands
اللغة: عربي أو إنجليزي | Language: Arabic or English
🤖 <b>GROK BOT</b> شغال. اكتب /menu للتحكم. | 🤖 <b>GROK BOT</b> is running. Send /menu to control it.
📊 الحالة | 📊 Status
📈 المفتوح | 📈 Open
🧾 آخر الصفقات | 🧾 Last trades
🎮 الديمو | 🎮 Demo
⏹ أنهِ الديمو | ⏹ End demo
▶️ ديمو $300 / 6 ساعات | ▶️ Demo $300 / 6 hours
🧠 آخر القرارات | 🧠 Last decisions
▶️ شغّل البحث | ▶️ Start scanning
⏸ وقّف البحث | ⏸ Pause scanning
💰 الرصيد | 💰 Balance
📥 إيداع | 📥 Deposit
⚙️ الإعدادات | ⚙️ Settings
🎯 عملاتي | 🎯 My coins
🆕 Pools جديدة ✅ | 🆕 New pools ✅
🆕 Pools جديدة ❌ | 🆕 New pools ❌
📝 طلبات الموافقة | 📝 Approvals
🛑 إيقاف طوارئ | 🛑 Emergency stop
✋ وقّف الشراء | ✋ Stop buying
✅ استئناف التداول | ✅ Resume trading
Chat ID بتاعك: <code> | Your chat ID: <code>
ضيفه في <code>TELEGRAM_ALLOWED_CHAT_IDS</code> في ملف <code>backend/.env</code> وأعد تشغيل البوت. | Add it to <code>TELEGRAM_ALLOWED_CHAT_IDS</code> in <code>backend/.env</code> and restart the bot.
أمر مش معروف. اكتب /help | Unknown command. Send /help
⚠️ حصل خطأ: | ⚠️ Something went wrong:
🛑 التداول متوقف: | 🛑 Trading is stopped:
<b>الأوامر</b> | <b>Commands</b>
البوت ده مش بيقدر يشغّل التداول بفلوس حقيقية (LIVE). ده من الداشبورد بس. | This chat cannot switch on real-money trading (LIVE). Only the dashboard can.
السحب بيروح لعنوان محفظتك المحدد في إعدادات السيرفر بس، ومحدش يقدر يغيّره من هنا. | Withdrawals only go to your wallet address set on the server. Nobody can change it from here.
⏸ البحث متوقف | ⏸ Scanning paused
🟢 شغال | 🟢 Running
<b>الحالة</b>: | <b>Status</b>:
الوضع: <b> | Mode: <b>
</b> · الاستراتيجية: <b> | </b> · Strategy: <b>
الرصيد: <b> | Balance: <b>
</b> (كاش | </b> (cash
· في صفقات | · in trades
ربح/خسارة مفتوحة: | Open profit/loss:
· اليوم المقفول: | · closed today:
صفقات مفتوحة: | Open trades:
· صفقات النهارده: | · trades today:
آخر مسح: | Last scan:
· عدد المسحات: | · scans:
🔥 سخن | 🔥 Hot
عادي | Normal
🥶 بارد (البوت ماسك الكاش ومش بيدخل صفقات جديدة) | 🥶 Cold (the bot keeps its cash and opens no new trades)
لسه مفيش بيانات كفاية | Not enough data yet
مزاج السوق: | Market mood:
% من العملات طالعة الساعة دي | % of coins are up this hour
الديمو: | Demo:
· بدأ بـ | · started with
لمدة | for
ساعة | hours
مفيش صفقات مفتوحة دلوقتي. | No open trades right now.
<b>الصفقات المفتوحة</b> | <b>Open trades</b>
) · حجم | ) · size
· من | · open for
· اتباع جزء | · partly sold
لقفل صفقة: /close رقمها | To close a trade: /close NUMBER
لسه مفيش صفقات مقفولة. | No closed trades yet.
<b>آخر الصفقات</b> | <b>Last trades</b>
مفيش ديمو. ابدأ واحد: /demo_start 300 6 | No demo. Start one: /demo_start 300 6
خلص | finished
باقي | time left:
دقيقة | min
<b>الديمو</b> · | <b>Demo</b> ·
البداية | Start
← الآن <b> | → now <b>
صفقات مقفولة: | Closed trades:
· كسب | · won
/ خسارة | / lost
· نسبة الكسب | · win rate
مفتوح: | Open:
) · رسوم | ) · fees
اتفحص | Checked
عملة · عدّى الفلتر | coins · passed the filter
(الـ Snipe بيحكم بقواعده) · اتفتح | (Snipe uses its own rules) · opened
صفقة | trades
أحسن: | Best:
· أسوأ: | · worst:
الصيغة: /demo_start 300 6  (الرصيد بالدولار، والمدة بالساعات) | Format: /demo_start 300 6  (balance in dollars, time in hours)
✅ بدأ ديمو بـ | ✅ Demo started with
ساعة (PAPER · | hours (PAPER ·
هبعتلك كل صفقة تتفتح أو تتقفل، والنتيجة في الآخر. | I will send you every trade that opens or closes, and the result at the end.
🎯 <b>SNIPE</b>: عملات حقيقية بس، دخول بإشارة شارت + زخم شراء، ربح سريع وخروج، ويرجع يدخل لو ظهرت فرصة جديدة. | 🎯 <b>SNIPE</b>: only real coins, enters on a signal with buying momentum, takes a quick profit, and enters again on a new chance.
🛡 <b>STANDARD</b>: فلتر أمان كامل وسكور 80+ قبل أي دخول. | 🛡 <b>STANDARD</b>: full safety filter and a high score before every entry.
الصفقات المفتوحة بتكمّل بقواعدها. | Open trades keep their own rules.
⏸ البحث عن عملات جديدة وقف. الصفقات المفتوحة لسه بتتراقب (stop / take profit). | ⏸ Stopped looking for new coins. Open trades are still watched (stop / take profit).
▶️ البحث عن عملات اشتغل. | ▶️ Looking for coins again.
لسه مفيش قرارات. | No decisions yet.
<b>آخر القرارات</b> | <b>Last decisions</b>
✅ إيجابي | ✅ positive
🔴 خسران | 🔴 losing
مش واضح | unclear
لسه أقل من | still fewer than
: مفيش نتايج لسه | : no results yet
% في المتوسط · كسب | % on average · won
🧪 <b>معمل الإشارات</b> | 🧪 <b>Signal lab</b>
بيتابع السعر | Follows the price for
دقيقة بعد كل إشارة، حتى اللي متشترتش. | min after every signal, even the ones not bought.
خلصت: | Finished:
· شغالة: | · running:
· ناقصة: | · incomplete:
الكل | All
القديم | Old
الجديد | New
محاكاة بعد خصم | Simulated, after
% تكلفة. مش ضمان لأي ربح. | % costs. Not a promise of profit.
الصيغة: /scalp عنوان_العملة [عدد الساعات، افتراضي 24] | Format: /scalp ADDRESS [hours, default 24]
ده مش عنوان عملة سولانا صحيح. | That is not a valid Solana coin address.
غيّر الاستراتيجية لـ SNIPE الأول (/snipe): الاسكالب على عملة بعينها شغال من خلالها. | Switch the strategy to SNIPE first (/snipe): scalping a picked coin works through it.
عدد الساعات لازم يكون بين 0 و 168. | Hours must be between 0 and 168.
🎯 هراقب <code> | 🎯 Watching <code>
</code> كل لفة لمدة | </code> on every scan for
ساعة وأدخل اسكالب لما يحصل pullback وارتداد بشراء قوي. | hours. I will scalp it on a pullback and a bounce with strong buying.
كل فحوص الأمان وحدود المخاطرة لسه شغالة. /scalps يوريك آخر قرار. | All safety checks and risk limits still apply. /scalps shows the last decision.
الصيغة: /unscalp عنوان_العملة | Format: /unscalp ADDRESS
✅ اتشالت من قائمة الاسكالب. لو فيه صفقة مفتوحة عليها هتكمّل بقواعدها. | ✅ Removed from the scalp list. An open trade on it keeps its own rules.
مفيش عملات مختارة. ابعت /scalp وبعده العنوان. | No coins picked. Send /scalp followed by the address.
بيراقب | watching
مستني إشارة | waiting for a signal
مرفوضة | rejected
دخل | bought
الإشارة اتمنعت | signal blocked
<b>العملات اللي اخترتها للاسكالب</b> | <b>Coins you picked to scalp</b>
الصيغة: /close رقم_الصفقة (شوف الأرقام في /positions) | Format: /close NUMBER (see the numbers in /positions)
✅ اتقفلت. | ✅ Closed.
⚠️ مقدرتش أقفلها (مش مفتوحة أو البيع فشل، هيتعاد المحاولة). | ⚠️ Could not close it (not open, or the sell failed and will be tried again).
🛑 متأكد؟ ده هيوقف أي دخول جديد ويقفل <b>كل</b> الصفقات المفتوحة بسعر السوق. | 🛑 Are you sure? This stops all new entries and closes <b>all</b> open trades at the market price.
أيوه، وقّف كل حاجة | Yes, stop everything
لأ | No
🛑 التداول متوقف. اتقفل | 🛑 Trading is stopped. Closed trades:
صفقة. للرجوع: /resume | . To go back: /resume
✋ الشراء وقف. الصفقات المفتوحة لسه متراقبة وهتقفل عند الربح أو وقف الخسارة. للرجوع: /resume | ✋ Buying is stopped. Open trades are still watched and will close at take-profit or stop-loss. To go back: /resume
الصيغة: /block token العنوان  أو  /block dev العنوان | Format: /block token ADDRESS  or  /block dev ADDRESS
العنوان مش صحيح. | The address is not valid.
⛔ اتحظر. البوت مش هيشتري | ⛔ Blocked. The bot will not buy
العملة دي | this coin
أي عملة من المطوّر ده | any coin from this dev
العنوان ده مش في قائمة الحظر. شوف /blocked | This address is not on the blocked list. See /blocked
✅ اتشال من الحظر. | ✅ Unblocked.
عملات | Coins
مطوّرين | Devs
مفيش حاجة محظورة. | Nothing is blocked.
⛔ المحظورين | ⛔ Blocked
📢 قنوات | 📢 Channels
📣 جروبات calls | 📣 Call groups
📡 القارئ: <b> | 📡 Reader: <b>
مفيش قنوات. ضيف واحدة: /channel add calls @name | No channels. Add one: /channel add calls @name
<b>آخر الـ calls</b> | <b>Last calls</b>
الصيغة: /channel add telegram @name  أو  /channel add calls الرابط  أو  /channel remove calls @name | Format: /channel add telegram @name  or  /channel add calls LINK  or  /channel remove calls @name
اتضافت. الحساب اللي بيقرا لازم يكون مشترك فيها. المصدر تجريبي (PAPER) لحد ما تغيّره من /settings | Added. The reading account must be a member of it. This source stays on PAPER until you change it in /settings
اتشالت. | Removed.
👥 نسخ المحافظ: <b> | 👥 Copy trading: <b>
مفيش محافظ. ضيف واحدة: /wallet add العنوان | No wallets. Add one: /wallet add ADDRESS
الصيغة: /wallet add العنوان  أو  /wallet remove العنوان | Format: /wallet add ADDRESS  or  /wallet remove ADDRESS
اتضافت. النسخ تجريبي (PAPER) لحد ما تغيّره من /settings | Added. Copying stays on PAPER until you change it in /settings
اتشالت. لو فيه صفقة مفتوحة منها، بيعها لسه بيتنسخ. | Removed. If a trade copied from it is open, its sell is still copied.
مفيش إعدادات محفوظة. احفظ الحالية كده: /preset save my-scalp | No saved presets. Save the current settings: /preset save my-scalp
(آخر واحدة اتحملت) | (last loaded)
📦 حمّل | 📦 Load
التحميل بيغيّر كل الإعدادات وبيرجّع الوضع PAPER. | Loading changes all settings and sets the mode back to PAPER.
📦 <b>إعداداتك المحفوظة</b> | 📦 <b>Your saved presets</b>
🏠 القائمة | 🏠 Menu
تحميل <b> | Loading <b>
</b> هيبدّل كل إعداداتك الحالية ويرجّع الوضع PAPER. متأكد؟ | </b> replaces all your current settings and sets the mode back to PAPER. Are you sure?
✅ حمّل | ✅ Load
✅ اتحملت <b> | ✅ Loaded <b>
</b> في وضع PAPER. الصفقات المفتوحة بتكمّل بقواعدها. | </b> in PAPER mode. Open trades keep their own rules.
✅ اتحفظت الإعدادات الحالية باسم | ✅ Current settings saved as
بقى اسمها | is now called
🗑 اتمسحت | 🗑 Deleted
الصيغة: /preset save الاسم · /preset save الاسم replace · /preset load الاسم · /preset rename القديم الجديد · /preset delete الاسم | Format: /preset save NAME · /preset save NAME replace · /preset load NAME · /preset rename OLD NEW · /preset delete NAME
✅ التداول رجع يشتغل. | ✅ Trading is on again.
🔎 بحلل العملة… (ثواني) | 🔎 Analysing the coin… (a few seconds)
الصيغة: /check عنوان_العملة (أو ابعت العنوان في رسالة عادية) | Format: /check ADDRESS (or send the address as a normal message)
💸 اشتري $ | 💸 Buy $
🟢 اشتري $ | 🟢 Buy $
🎯 راقبها واشتري لما الإشارة تيجي | 🎯 Watch it and buy on a signal
❌ تجاهل | ❌ Ignore
⚠️ فلوس حقيقية | ⚠️ Real money
(فلوس تجريبية) | (virtual money)
✅ اتفتحت صفقة على <b> | ✅ Trade opened on <b>
</b> بـ $ | </b> for $
البوت هيراقبها ويقفلها عند الربح أو وقف الخسارة. /positions | The bot watches it and closes it at take-profit or stop-loss. /positions
🛟 فحوصات الأمان رفضت العملة: | 🛟 The safety checks refused this coin:
⚠️ الشراء ماتمش (السعر اتحرك أو السوق مش قادر ينفذ). شوف /log وجرب تاني. | ⚠️ The buy did not go through (the price moved, or the market could not fill it). See /log and try again.
الصيغة: /buy عنوان_العملة المبلغ_بالدولار  (مثال: /buy <العنوان> 20) | Format: /buy ADDRESS DOLLARS  (example: /buy <ADDRESS> 20)
المبلغ لازم يكون رقم، مثال: /buy العنوان 20 | The amount must be a number, for example: /buy ADDRESS 20
التحليل اتمسح. ابعت عنوان العملة تاني. | The analysis is gone. Send the coin address again.
غيّر الاستراتيجية لـ SNIPE الأول (/snipe). | Switch the strategy to SNIPE first (/snipe).
🎯 هراقب | 🎯 Watching
24 ساعة وأشتري لما الإشارة تيجي. /scalps | for 24 hours, and I will buy on a signal. /scalps
مفيش صفقات مستنية موافقة. | No trades are waiting for approval.
📝 شراء <b> | 📝 Buy <b>
</b> بـ | </b> for
✅ موافق | ✅ Approve
❌ ارفض | ❌ Reject
استخدم الزراير في /proposals | Use the buttons in /proposals
الطلب مش موجود. | That request does not exist.
✅ اتنفذت الصفقة. | ✅ Trade done.
❌ اترفضت. | ❌ Rejected.
⚠️ التنفيذ فشل. شوف /log | ⚠️ The order failed. See /log
⚠️ إدارة المخاطر رفضتها: | ⚠️ Risk management refused it:
ده إعداد متقدم. في الوضع البسيط اختار Snipe من /settings (بيشمل الـ pools الجديدة). | This is an advanced setting. In Basic mode choose Snipe in /settings (it includes new pools).
🆕 <b>شراء الـ pools الجديدة: شغال</b> | 🆕 <b>Buying new pools: on</b>
بيدوّر على pools عمرها أقل من | Looks for pools younger than
دقيقة على | min on
، liquidity ≥ $ | , liquidity ≥ $
، الـ LP محروق/مقفول ≥ | , LP burned/locked ≥
جني الربح + | Take-profit +
% · وقف الخسارة - | % · stop-loss -
% · أقصى مدة | % · max time
دقيقة. | min.
⚠️ أغلب الـ pools الجديدة rug. جرّبها على الديمو الأول. | ⚠️ Most new pools are rugs. Try them in the demo first.
🆕 شراء الـ pools الجديدة: <b>متوقف</b>. الصفقات المفتوحة بتكمّل بقواعدها. | 🆕 Buying new pools: <b>off</b>. Open trades keep their own rules.
وحدة الفلوس مش متاحة | The funds module is not available
المحفظة مش متعملة لسه. على جهازك شغّل: python scripts/create_wallet.py وأعد تشغيل البوت. | There is no wallet yet. On your computer run: python scripts/create_wallet.py and restart the bot.
مش قادر أقراه دلوقتي | cannot be read right now
📥 <b>إيداع</b> | 📥 <b>Deposit</b>
ابعت <b>SOL فقط</b> على شبكة <b>Solana</b> لعنوان محفظة البوت: | Send <b>only SOL</b> on the <b>Solana</b> network to the bot's wallet address:
الرصيد الحالي: <b> | Current balance: <b>
⚠️ أي عملة تانية أو شبكة تانية (ETH / BSC / USDC ...) هتضيع. الإيداع بيتسجل لوحده خلال دقيقة تقريباً، وهيجيلك إشعار. | ⚠️ Any other coin or network (ETH / BSC / USDC ...) will be lost. The deposit is recorded by itself in about a minute, and you get a message.
💡 ابدأ بمبلغ صغير تجريبي الأول. | 💡 Start with a small test amount.
المحفظة مش متعملة لسه. على جهازك شغّل: python scripts/create_wallet.py | There is no wallet yet. On your computer run: python scripts/create_wallet.py
💰 <b>الرصيد</b> | 💰 <b>Balance</b>
مش قادر أقرا الرصيد | The balance cannot be read
المتاح للسحب: | Available to withdraw:
محجوز لصفقات مفتوحة ( | Reserved for open trades (
السحب: | Withdrawals:
مفعّل ✅ | on ✅
مقفول (WITHDRAW_ADDRESS مش متحدد) | off (WITHDRAW_ADDRESS is not set)
<b>آخر الحركات</b> | <b>Last transfers</b>
السحب من تيليجرام مقفول. استخدم الداشبورد. | Withdrawing from Telegram is off. Use the dashboard.
اكتب المبلغ: /withdraw 0.5 أو /withdraw all | Write the amount: /withdraw 0.5 or /withdraw all
كل المتاح | Everything available
المبلغ | Amount
📤 <b>طلب سحب</b> | 📤 <b>Withdrawal request</b>
رسوم الشبكة: ~ | Network fee: ~
هيتبقى في المحفظة: | Left in the wallet:
إلى (عنوان محفظتك المحدد في السيرفر): | To (your wallet address set on the server):
للتأكيد خلال | To confirm, within
ثانية ابعت: | seconds send:
❌ إلغاء | ❌ Cancel
اكتب الكود: /withdraw_confirm 123456 | Write the code: /withdraw_confirm 123456
السحب: <b> | Withdrawal: <b>
تم إلغاء طلب السحب. | Withdrawal request cancelled.
مفيش طلب سحب معلّق. | No withdrawal request is pending.
د | min
ث | s
س | h
PAPER (تجريبي) | PAPER (virtual money)
APPROVAL (بموافقتك) | APPROVAL (asks you first)
LIVE (فلوس حقيقية) | LIVE (real money)
🚀 Pump.fun جديد | 🚀 New Pump.fun
⚡ اسكالب DEX | ⚡ DEX scalping
🆕 Pools جديدة | 🆕 New pools
✨ بسيط | ✨ Basic
🧰 متقدم | 🧰 Advanced
🛡 تداول | 🛡 Trade
⚡ اسكالب | ⚡ Scalp
يقفل كل الصفقات | Close all trades
يوقف الشراء بس | Only stop buying
شغال ✅ | on ✅
مقفول ❌ | off ❌
شغالين | on
مقفول | off
القيمة لازم تكون on أو off. | The value must be on or off.
اختيار غير متاح. | That choice is not available.
اكتبها كده: 50:25, 100:50 (عند ربح 50% بيع 25%، وعند 100% بيع 50%). | Write it like this: 50:25, 100:50 (at +50% sell 25%, at +100% sell 50%).
غيّرها من الزراير في /settings | Change it with the buttons in /settings
القيمة لازم تكون رقم. | The value must be a number.
: القيمة لازم تكون بين | : the value must be between
و | and
✨ <b>الوضع البسيط</b> · | ✨ <b>Basic mode</b> ·
فحوصات الأمان شغالة دايمًا بقيمها الافتراضية. | The safety checks are always on, with their default values.
التغييرات بتتطبق على الصفقات الجديدة بس. | Changes apply to new trades only.
وضع التداول | Trading mode
📦 إعداداتي | 📦 My presets
⚙️ <b>الإعدادات</b> | ⚙️ <b>Settings</b>
الصفقة: | Trade size:
من الرصيد، بحد أقصى | of the balance, at most
الربح + | Take-profit +
% · الوقف - | % · stop -
% · المدة | % · time
اختار قسم. التغييرات بتتطبق على الصفقات الجديدة، وLIVE مش بيتفعّل من هنا. | Choose a section. Changes apply to new trades, and LIVE cannot be switched on here.
📦 إعدادات جاهزة | 📦 Ready-made settings
💾 إعداداتي | 💾 My presets
القنوات نفسها: /channels | The channels themselves: /channels
المحافظ نفسها: /wallets | The wallets themselves: /wallets
اضغط على أي إعداد لتغييره. | Tap a setting to change it.
⬅️ رجوع | ⬅️ Back
القيمة الحالية: <b> | Current value: <b>
✏️ اكتب القيمة | ✏️ Type a value
❌ اقفلها | ❌ Switch off
المسموح: | Allowed:
⚠️ ده بيزوّد المخاطرة أو بيقفل حماية. متأكد؟ | ⚠️ This raises the risk or switches off a protection. Are you sure?
التغيير: | Change:
✅ أيوه، طبّق | ✅ Yes, apply
📦 <b>إعدادات جاهزة</b> | 📦 <b>Ready-made settings</b>
بتغيّر مجموعة إعدادات مرة واحدة، وبترجّع الوضع PAPER. | Changes a group of settings at once and sets the mode back to PAPER.
كمان | more
مطابقة لإعداداتك الحالية. | Same as your current settings.
✅ طبّق | ✅ Apply
انت في الوضع البسيط، والإعداد ده بيشتغل في المتقدم بس. غيّر الوضع من /settings | You are in Basic mode, and this setting only works in Advanced. Change the mode in /settings
القيمة اترفضت: | The value was refused:
الحالي: | Current:
مثال: 50:25, 100:50 يعني عند ربح 50% بيع 25%، وعند 100% بيع 50%. | Example: 50:25, 100:50 means at +50% sell 25%, at +100% sell 50%.
ابعت الرقم الجديد ( | Send the new number (
الصيغة: /set الإعداد القيمة  (مثال: /set amount 20). الاختصارات: | Format: /set SETTING VALUE  (example: /set amount 20). Short names:
، أو افتح /settings | , or open /settings
إعداد مش معروف. الاختصارات: | Unknown setting. Short names:
ده بيزوّد المخاطرة في | This raises the risk in
إعدادات. للتأكيد: /set | settings. To confirm: /set
📝 <b>صفقة مستنية موافقتك: | 📝 <b>Trade waiting for your approval:
الحجم $ | Size $
· الطلب ينتهي بعد | · expires in
🟢 <b>شراء | 🟢 <b>Bought
بسعر $ | at $
هدف الربح + | Take-profit +
السبب: | Reason:
💰 <b>بيع جزء من | 💰 <b>Partly sold
] بـ $ | ] for $
الباقي لسه مفتوح | The rest is still open
، ووقف الخسارة اتنقل لسعر الدخول. | , and the stop-loss moved to the entry price.
هدف الربح | take-profit
وقف الخسارة | stop-loss
انتهى وقت الصفقة | time limit reached
قفل يدوي | closed by hand
المحفظة المنسوخة باعت | the copied wallet sold
وقف عند سعر الدخول | stopped at the entry price
الصفقة واقفة | the trade went nowhere
إيقاف طوارئ | emergency stop
السيولة انهارت | liquidity collapsed
نهاية الديمو | end of the demo
بداية ديمو جديد | a new demo started
<b>بيع | <b>Sold
النتيجة | Result
· بعد | · after
🛑 <b>التداول اتوقف</b> ( | 🛑 <b>Trading stopped</b> (
للرجوع: /resume | To go back: /resume
🏁 <b>الديمو خلص</b>: $ | 🏁 <b>Demo finished</b>: $
التفاصيل: /demo | Details: /demo
المبلغ لازم يكون رقم (مثال: 0.5) أو all | The amount must be a number (example: 0.5) or all
المبلغ لازم يكون أكبر من صفر | The amount must be more than zero
أقصى دقة 9 أرقام عشرية (1 lamport) | At most 9 decimals (1 lamport)
مشكلة في ملف المحفظة: | Problem with the wallet file:
المحفظة مش متعملة لسه. شغّل: python scripts/create_wallet.py | There is no wallet yet. Run: python scripts/create_wallet.py
مقدرتش أقرا الرصيد من الشبكة ( | Could not read the balance from the network (
). جرّب تاني. | ). Try again.
السحب مقفول: حط عنوان محفظتك في WITHDRAW_ADDRESS في ملف .env وأعد تشغيل البوت. | Withdrawals are off: put your wallet address in WITHDRAW_ADDRESS in the .env file and restart the bot.
عنوان السحب لازم يكون غير عنوان محفظة البوت. | The withdrawal address must differ from the bot's wallet address.
أقل مبلغ للسحب | The smallest withdrawal is
SOL. المتاح دلوقتي | SOL. Available now:
(محجوز | (reserved:
SOL لصفقات مفتوحة) | SOL for open trades)
المتاح للسحب | Available to withdraw: only
SOL بس | SOL
المبلغ ده هيسيب | This amount would leave only
SOL بس، والشبكة بترفض أقل من | SOL, and the network refuses less than
. اسحب all أو قلّل المبلغ. | . Withdraw all, or a smaller amount.
مفيش طلب سحب معلّق. ابدأ بـ /withdraw | No withdrawal request is pending. Start with /withdraw
الكود انتهت صلاحيته. ابدأ من جديد بـ /withdraw | The code has expired. Start again with /withdraw
كود غلط 3 مرات. الطلب اتلغى. | Wrong code 3 times. The request is cancelled.
الكود غلط. | Wrong code.
فشل تجهيز التحويل ( | Preparing the transfer failed (
). مفيش فلوس اتحركت. | ). No money was moved.
محاكاة التحويل فشلت: | The transfer simulation failed:
. مفيش فلوس اتحركت. | . No money was moved.
SAFETY: المحاكاة مرجعتش الرصيد. اتلغى التحويل. | SAFETY: the simulation did not return the balance. Transfer cancelled.
SAFETY: نتيجة المحاكاة مش مطابقة للمبلغ. اتلغى التحويل. | SAFETY: the simulation does not match the amount. Transfer cancelled.
💸 تم سحب | 💸 Withdrawn:
SOL إلى محفظتك | SOL to your wallet
⏳ السحب اتبعت بس لسه متأكدش ( | ⏳ The withdrawal was sent but is not confirmed yet (
SOL). هتابعه تلقائي. | SOL). I will keep checking it.
⚠️ السحب فشل ( | ⚠️ The withdrawal failed (
. الفلوس لسه في المحفظة. | . The money is still in the wallet.
الرصيد: | Balance:
💰 إيداع جديد: | 💰 New deposit:
مقدرتش أقرا بيانات العملة من السلسلة: | Could not read the coin's data from the chain:
مش لاقي العملة دي في السوق (لا على الـ bonding curve ولا في أي pool). اتأكد من العنوان. | This coin was not found on the market (not on the bonding curve, not in any pool). Check the address.
على الـ bonding curve | on the bonding curve
على DEX | on a DEX
السعر $ | Price $
الماركت كاب $ | Market cap $
السيولة $ | Liquidity $
سكور التحليل: | Analysis score:
⛔ <b>مينفعش تتشترى</b> (مش هتقدر تخرج منها): | ⛔ <b>Cannot be bought</b> (you could not get out of it):
⚠️ <b>مش مطابقة لقواعد البوت</b> (تقدر تشتري على مسؤوليتك): | ⚠️ <b>Does not meet the bot's rules</b> (you can buy at your own risk):
✅ عدّت كل قواعد البوت. | ✅ Passed all of the bot's rules.
حجم الشراء الافتراضي: $ | Default buy size: $
التداول متوقف بسبب حد المخاطرة: | Trading is stopped by a risk limit:
(من الإعدادات). | (from the settings).
عندك صفقة مفتوحة على العملة دي بالفعل. | You already have an open trade on this coin.
وصلت لأقصى عدد صفقات مفتوحة ( | You reached the maximum number of open trades (
وصلت لأقصى عدد صفقات مفتوحة لـ | You reached the maximum number of open trades for
وصلت لحد الصفقات اليومي ( | You reached the daily trade limit (
العملة دي مينفعش تتشترى: | This coin cannot be bought:
التحليل قديم (أكتر من 10 دقايق). ابعت العنوان تاني. | The analysis is old (more than 10 minutes). Send the address again.
التداول متوقف: | Trading is stopped:
مفيش broker مسموح دلوقتي (LIVE مش متفعّل من الداشبورد). | No broker is allowed right now (LIVE is not switched on in the dashboard).
وقت الديمو خلص. | The demo time is over.
أقل مبلغ 1 دولار. | The smallest amount is 1 dollar.
الكاش المتاح $ | Available cash: only $
بس. | .
فيه طلب تنفيذ معلّق على العملة دي. استنى لحظة. | An order for this coin is still running. Wait a moment.
شراء يدوي من تيليجرام | Manual buy from Telegram
🌐 English | 🌐 العربية
← | →
دوس على واحدة تشوف تفاصيلها. | Tap one to see its details.
⚙️ كل الإعدادات | ⚙️ All settings
🧰 <b>إعدادات متقدمة</b> | 🧰 <b>Advanced settings</b>
كل الإعدادات التفصيلية هنا. لما تختار Snipe أو Standard، البوت بيتداول بيها بدل الكابتن معتمد و انتش واجري. | Every detailed setting is here. When you choose Snipe or Standard, the bot trades with it instead of Captain Moatamed or Snatch & run.
🧰 إعدادات متقدمة ✅ | 🧰 Advanced settings ✅
🧰 إعدادات متقدمة | 🧰 Advanced settings
🧰 الإعدادات المتقدمة | 🧰 Advanced settings
🧢 الكابتن معتمد ✅ | 🧢 Captain Moatamed ✅
🎯 انتش واجري ✅ | 🎯 Snatch & run ✅
بيشتري أي عملة مش نصب وفيها بيع وشرا، من أي مصدر. | Buys any coin that is not a scam and has real buyers and sellers, from any source.
بيوقف الشراء لو خسر $ | Stops buying after losing $
 في اليوم. |  in a day.
% · الـ trailing من + | % · trailing stop from +
% · يرجع للعملة بعد المكسب، وبعد الخسارة لأ | % · buys a coin again after a win, never after a loss
بيبيع عند + | Sells at +
مش شغال | not running
مفيش حد | no limit
⏹ اقفل الطريقة دي | ⏹ Switch this way off
▶️ شغّل | ▶️ Start
الإجمالي: | Total:
 · بتتقفل… |  · closing…
 · قيمتها دلوقتي |  · worth now
 مقدرتش أقفلهم دلوقتي، هيتعاد المحاولة. |  could not be closed now, will retry.
دخلت بـ | bought for
</b> بكام دولار؟ اكتب المبلغ (مثال: 20). | </b> for how many dollars? Type the amount (example: 20).
</b> صفقة مفتوحة بسعر السوق دلوقتي. البوت هيكمل يشتري عادي. | </b> open trades at market price now. The bot keeps buying as usual.
المبلغ لازم يكون بين 1 و 100,000 دولار. | The amount must be between 1 and 100,000 dollars.
المبلغ لازم يكون رقم بالدولار، مثال: 20 | The amount must be a number in dollars, example: 20
خسرانة | losing
كسبانة | winning
ده مش عقد عملة. ابعت عنوان العملة، أو دوس إلغاء. | That is not a coin contract. Send the coin address, or tap Cancel.
✅ أيوه، اقفلهم | ✅ Yes, close them
✅ الصفقات اللي اتقفلت: | ✅ Trades closed:
✏️ اكتب المبلغ | ✏️ Type the amount
❌ اقفل # | ❌ Close #
💵 عايز تشتري <b> | 💵 Buy <b>
📈 <b>صفقاتي المفتوحة</b> | 📈 <b>My open trades</b>
📈 صفقاتي | 📈 My trades
🔄 تحديث | 🔄 Refresh
🛒 ابعت عقد العملة (العنوان أو لينك فيه العنوان). | 🛒 Send the coin contract (the address, or a link with it).
🛒 اشتري عملة | 🛒 Buy a coin
🧹 إنهاء الصفقات المفتوحة | 🧹 Close all open trades
🧹 اقفل كل الصفقات | 🧹 Close all trades
🧹 متأكد؟ هبيع <b> | 🧹 Sure? I will sell <b>
% أو أكتر في 5 دقايق · | % or more in 5 minutes ·
بيشتري وهي نازلة | Buys while it is going down
 · ⏳ العمر: |  · ⏳ Age:
 · 📊 الماركت كاب: |  · 📊 Market cap:
 يوم |  days
LP محروق/مقفول: | LP burnt/locked:
المطوّر: | Dev:
☠️ RugCheck بيقول إنها اتسرقت | ☠️ RugCheck flags it as rugged
⛔ مفتوح | ⛔ active
❓ مش معروف | ❓ unknown
🌐 مفيش سوشيال ميديا | 🌐 No social media
💧 السيولة: | 💧 Liquidity:
💵 السعر: $ | 💵 Price: $
💸 ضريبة: | 💸 Tax:
📈 التغير: 5د | 📈 Change: 5m
📊 الماركت كاب: | 📊 Market cap:
🔁 حجم التداول: 1س | 🔁 Volume: 1h
🛒 شرا / بيع (1س): | 🛒 Buys / sells (1h):
🎯 الاستراتيجية: | 🎯 Strategy:
🧭 بيدوّر في: | 🧭 Looks in:
مفيش | none
💵 الشراء: | 💵 Buy:
 (بحد أقصى |  (at most
% من الرصيد) | % of the balance)
 · لحد |  · up to
 صفقات مفتوحة |  open trades
 · 🛑 ستوب لوز: |  · 🛑 Stop-loss:
📈 Trailing: يبدأ من + | 📈 Trailing: starts at +
% ويبيع لو نزل | % and sells on a drop of
% · ⏱ أقصى مدة: | % · ⏱ Max time:
🔎 المصادر: | 🔎 Sources:
 (ماركت كاب ≥ $ |  (market cap ≥ $
🛡 الأمان: ماركت كاب ≥ $ | 🛡 Safety: market cap ≥ $
 (على Pump.fun: |  (on Pump.fun:
 مشتري مختلف) |  different buyers)
 · المطوّر ≤ |  · dev ≤
🔁 يرجع لنفس العملة: لحد | 🔁 Back into the same coin: up to
 مرات بعد المكسب · بعد الخسارة يستنى |  times after a win · after a loss it waits
وقف الخسارة: متوقف | stop-loss: off
الوقف - | stop -
الوقف: متوقف | stop: off
 · المدة |  · time
 · أقصى مدة |  · max time
مكسب · 🔴 | wins · 🔴
خسارة | losses
البوت هيراقبها ويقفلها عند الربح أو وقف الخسارة. | The bot watches it and closes it at take-profit or stop-loss.
المحفظة الحقيقية | Real wallet
الطريقة: | Way:
المجموع: | Total:
فلوس تجريبية (PAPER) | paper money (PAPER)
💵 كاش: | 💵 Cash:
📅 النهارده: | 📅 Today:
📈 في صفقات: | 📈 In trades:
 في اليوم |  in a day
% أو أكتر في 5 دقايق. | % or more in 5 minutes.
المطّلعين ≤ | insiders ≤
بيشتري أي عملة مش نصب وفيها بيع وشرا. | Buys any coin that is not a scam and has buyers and sellers.
بيشتري العملات اللي فيها مشترين كتير والشرا أكتر من البيع. | Buys coins with many buyers and more buying than selling.
بيشتري العملة وهي نازلة | Buys the coin while it is falling
سيولة $ | liquidity $
عمر العملة | coin age
لازم ✅ | required ✅
مش لازم | not required
⚖️ شرا÷بيع | ⚖️ buys÷sells
⬆️ أقصى ماركت كاب | ⬆️ Max market cap
🌐 سوشيال ميديا | 🌐 Social media
🎯 الربح | 🎯 Profit
📉 يشتري لما تنزل | 📉 Buys when it falls
🛒 مشترين/ساعة | 🛒 Buyers/hour
🛡 الحماية: | 🛡 Protection:
💧 أقل سيولة | 💧 Min liquidity
⏳ أقل عمر | ⏳ Min age
⌛ أقصى عمر | ⌛ Max age
"""


def _table() -> dict[str, str]:
    out: dict[str, str] = {}
    for s in cat.SECTIONS:
        out[s.ar], out[f"{s.icon} {s.ar}"] = s.en, f"{s.icon} {s.en}"
        for x in s.settings:
            out.setdefault(x.ar, x.en)
            out.setdefault(f"<b>{x.ar}</b>", f"<b>{x.en}</b>")  # a whole title, before a shorter phrase can match its start
    out |= dict(line.split(" | ", 1) for line in PHRASES.strip().split("\n"))
    out["… و"] = "… and "
    # texts of errors are HTML-escaped before they are sent
    return out | {html.escape(k, quote=False): html.escape(v, quote=False) for k, v in out.items() if "<" in k and "<b>" not in k and "<code>" not in k}


TABLE = _table()
_AR = "\u0600-\u06ff"


def _pattern() -> re.Pattern[str]:
    def edge(k: str) -> str:  # a piece never matches inside a longer Arabic word
        start = f"(?<![{_AR}])" if re.match(f"[{_AR}]", k) and k[0] != "،" else ""
        return start + re.escape(k) + (f"(?![{_AR}])" if re.search(f"[{_AR}]$", k) else "")

    return re.compile("|".join(edge(k) for k in sorted(TABLE, key=len, reverse=True)))


_PATTERN = _pattern()


def to_english(text: str) -> str:
    out = _PATTERN.sub(lambda m: TABLE[m.group()], text)
    return re.sub(r"<b>([^<]+)</b>\n<i>\1</i>", r"<b>\1</b>", out)  # setting screens show both names in Arabic


__all__ = ["to_english"]
