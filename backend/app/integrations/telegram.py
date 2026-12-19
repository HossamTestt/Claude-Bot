"""Telegram control & alerts bot (long polling, no extra dependencies).

* Only chats listed in TELEGRAM_ALLOWED_CHAT_IDS can see data or control the bot. Any other chat
  only gets its own chat id back (so the owner can add it to .env) — nothing else.
* It can switch strategy, pause/resume scanning, run demos, close a position and press the kill
  switch. It can NOT enable LIVE trading: that stays on the dashboard/server. It can show the deposit
  address/balance and withdraw SOL, but ONLY to the WITHDRAW_ADDRESS fixed in the server .env, and
  only after a one-time confirmation code.
* Alerts (entries, exits, halts, demo results) are queued and sent in the background, so a slow or
  unreachable Telegram never delays trading.
"""
from __future__ import annotations

import asyncio
import contextlib
import html
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import select

from app.db.models import Position, SystemLog
from app.schemas.config import Strategy

if TYPE_CHECKING:
    from app.agents.supervisor import Supervisor
    from app.integrations.http import IntegrationHealth

log = logging.getLogger(__name__)

API = "https://api.telegram.org"

COMMANDS = [
    ("menu", "القائمة الرئيسية"),
    ("status", "الحالة والرصيد"),
    ("positions", "الصفقات المفتوحة"),
    ("trades", "آخر الصفقات المقفولة"),
    ("demo", "نتيجة الديمو"),
    ("demo_start", "ابدأ ديمو: /demo_start 300 6"),
    ("demo_stop", "أنهِ الديمو الآن"),
    ("snipe", "استراتيجية انتش واجري"),
    ("standard", "الاستراتيجية العادية"),
    ("pause", "إيقاف البحث عن عملات"),
    ("scan_on", "تشغيل البحث عن عملات"),
    ("log", "آخر قرارات البوت"),
    ("close", "اقفل صفقة: /close 12"),
    ("check", "حلّل عقد عملة: /check العنوان (أو ابعت العنوان بس)"),
    ("buy", "اشتري عملة: /buy العنوان 20 (المبلغ بالدولار)"),
    ("settings", "إعدادات التداول (زراير + / )"),
    ("newpool", "شراء الـ pools الجديدة: /newpool on أو off"),
    ("set", "غيّر إعداد: /set amount 20"),
    ("scalp", "اسكالب عملة بعينها: /scalp العنوان"),
    ("unscalp", "شيل عملة من الاسكالب: /unscalp العنوان"),
    ("scalps", "العملات اللي اخترتها للاسكالب"),
    ("deposit", "عنوان الإيداع (SOL)"),
    ("balance", "الرصيد وآخر الإيداعات والسحوبات"),
    ("withdraw", "سحب SOL لمحفظتك: /withdraw 0.5 أو /withdraw all"),
    ("withdraw_confirm", "تأكيد السحب بالكود: /withdraw_confirm 123456"),
    ("kill", "إيقاف طوارئ وقفل كل الصفقات"),
    ("resume", "استئناف التداول بعد الإيقاف"),
    ("help", "شرح الأوامر"),
]


# alias -> (fields, Arabic label, step, min, max, is_int, unit). The first field is the one shown. Hard limits here protect against a
# typo or a stray tap (for example 90% of the balance in one coin); TradingConfig validates everything again.
SETTINGS: dict[str, tuple[tuple[str, ...], str, float, float, float, bool, str]] = {
    "amount": (("snipe_max_position_usd",), "أقصى مبلغ للصفقة", 5, 1, 500, False, "$"),
    "pct": (("snipe_position_pct",), "نسبة الصفقة من الرصيد", 1, 0.5, 25, False, "%"),
    "open": (("snipe_max_open_positions",), "أقصى صفقات مفتوحة", 1, 1, 10, True, ""),
    "exposure": (("snipe_max_exposure_pct",), "أقصى مبلغ في صفقات مفتوحة", 5, 5, 100, False, "%"),
    "tp": (("snipe_take_profit_pct",), "جني الربح", 5, 5, 200, False, "%"),
    "sl": (("snipe_stop_loss_pct",), "وقف الخسارة", 2, 2, 50, False, "%"),
    "hold": (("snipe_max_hold_minutes",), "أقصى مدة احتفاظ", 5, 5, 240, False, " د"),
    "mcap": (("early_min_market_cap_usd",), "أقل ماركت كاب (curve)", 1000, 0, 1_000_000, False, "$"),
    "mcapmax": (("early_max_market_cap_usd",), "أقصى ماركت كاب (curve، 0 = مقفول)", 5000, 0, 5_000_000, False, "$"),
    "maxage": (("early_max_age_minutes",), "أقصى عمر للعملة (curve)", 1, 1, 240, False, " min"),
    "age": (("early_min_age_minutes",), "أقل عمر للعملة (curve)", 1, 0, 60, False, " د"),
    "buyers": (("early_min_unique_buyers",), "أقل مشترين مختلفين (curve)", 2, 0, 200, True, ""),
    "holders": (("snipe_min_holders",), "أقل holders (DEX)", 10, 0, 2000, True, ""),
    "top10": (("early_max_top10_pct", "snipe_max_top10_holder_pct", "new_pool_max_top10_pct"), "أقصى نسبة لأكبر 10 holders", 5, 10, 90, False, "%"),
    "pool_tp": (("new_pool_take_profit_pct",), "Pool جديد: جني الربح", 5, 5, 300, False, "%"),
    "pool_sl": (("new_pool_stop_loss_pct",), "Pool جديد: وقف الخسارة", 2, 2, 50, False, "%"),
    "pool_liq": (("new_pool_min_liquidity_usd",), "Pool جديد: أقل liquidity", 1000, 1000, 1_000_000, False, "$"),
    "pool_age": (("new_pool_max_age_minutes",), "Pool جديد: أقصى عمر", 5, 5, 240, False, " د"),
    "pool_hold": (("new_pool_max_hold_minutes",), "Pool جديد: أقصى مدة", 5, 5, 240, False, " د"),
}


def _num(v: float, unit: str) -> str:
    s = f"{v:,.0f}" if float(v).is_integer() else f"{v:g}"
    return f"${s}" if unit == "$" else f"{s}{unit}"


def _e(v: Any) -> str:
    return html.escape(str(v), quote=False)


def _usd(v: float | None) -> str:
    if v is None:
        return "n/a"
    sign = "-" if v < 0 else ""
    return f"{sign}${abs(v):,.2f}"


def _signed(v: float | None) -> str:
    if v is None:
        return "n/a"
    return ("+" if v >= 0 else "-") + f"${abs(v):,.2f}"


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:+.1f}%"


def _ago(dt: datetime | None, now: datetime) -> str:
    if dt is None:
        return "—"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    m = (now - dt).total_seconds() / 60
    return f"{m:.0f}m" if m < 120 else f"{m / 60:.1f}h"


def parse_chat_ids(raw: str) -> set[int]:
    out: set[int] = set()
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return out


class TelegramBot:
    def __init__(self, token: str, allowed_chat_ids: set[int], supervisor: Supervisor, health: IntegrationHealth | None = None,
                 transport: httpx.AsyncBaseTransport | None = None, poll_timeout: int = 25, allowed_user_ids: set[int] | None = None) -> None:
        self._token = token
        self.allowed = allowed_chat_ids
        self.allowed_users = allowed_user_ids or set()
        self.sup = supervisor
        self.health = health
        self.poll_timeout = poll_timeout
        self.client = httpx.AsyncClient(base_url=f"{API}/bot{token}/", timeout=poll_timeout + 15, transport=transport)
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=200)
        self.offset = 0
        self._tasks: list[asyncio.Task] = []
        self.bot_username: str | None = None
        self.analyses: dict[str, Any] = {}  # short mint key -> manual.Analysis (for the buy buttons)

    def authorized(self, chat_id: int, user_id: int | None) -> bool:
        """The chat must be allowed AND the sender must be its owner (private chat: user id == chat id) or an allowed user.
        In a group chat every member could otherwise press the buttons, so groups need TELEGRAM_ALLOWED_USER_IDS."""
        if chat_id not in self.allowed or not user_id:
            return False
        return user_id == chat_id or user_id in self.allowed_users

    # ------------------------------------------------------------------ plumbing
    def _clean(self, msg: str) -> str:
        return msg.replace(self._token, "<token>") if self._token else msg

    async def call(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        r = await self.client.post(method, json=payload or {})
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200 or not body.get("ok"):
            raise RuntimeError(f"telegram {method} failed: HTTP {r.status_code} {self._clean(str(body.get('description') or ''))[:200]}")
        if self.health is not None:
            self.health.ok(0)
        return body.get("result")

    async def edit(self, chat_id: int, message_id: int, text: str, keyboard: list[list[tuple[str, str]]] | None = None) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text[:4000], "parse_mode": "HTML"}
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in keyboard]}
        try:
            await self.call("editMessageText", payload)
        except RuntimeError as e:  # "message is not modified" etc.: not an error worth showing
            if "not modified" not in str(e):
                await self.send(chat_id, text, keyboard)

    async def send(self, chat_id: int, text: str, keyboard: list[list[tuple[str, str]]] | None = None) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in keyboard]}
        await self.call("sendMessage", payload)

    def notify(self, text: str) -> None:
        """Queue an alert for every allowed chat. Never blocks or raises."""
        if not self.allowed:
            return
        with contextlib.suppress(asyncio.QueueFull):
            self.queue.put_nowait(text)

    def start(self) -> None:
        self._tasks = [asyncio.create_task(self._poll_loop()), asyncio.create_task(self._send_loop())]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._tasks = []
        await self.client.aclose()

    async def setup(self) -> None:
        me = await self.call("getMe")
        self.bot_username = me.get("username")
        await self.call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in COMMANDS]})
        await self.call("deleteWebhook", {"drop_pending_updates": False})

    async def _poll_loop(self) -> None:
        backoff = 1.0
        ready = False
        while True:
            try:
                if not ready:
                    await self.setup()
                    ready = True
                    log.info("telegram bot @%s ready, %d allowed chat(s)", self.bot_username, len(self.allowed))
                    for cid in self.allowed:
                        with contextlib.suppress(Exception):
                            await self.send(cid, "🤖 <b>GROK BOT</b> شغال. اكتب /menu للتحكم.", self.menu_keyboard())
                updates = await self.call("getUpdates", {"offset": self.offset, "timeout": self.poll_timeout,
                                                         "allowed_updates": ["message", "callback_query"]})
                for u in updates or []:
                    self.offset = max(self.offset, int(u["update_id"]) + 1)
                    try:
                        await self.handle_update(u)
                    except Exception as e:  # one bad update must not stop the bot
                        log.warning("telegram update failed: %s", self._clean(f"{type(e).__name__}: {e}"))
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if self.health is not None:
                    self.health.fail(self._clean(f"{type(e).__name__}: {e}")[:200])
                log.warning("telegram polling error: %s", self._clean(f"{type(e).__name__}: {e}"))
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def _send_loop(self) -> None:
        while True:
            text = await self.queue.get()
            for cid in self.allowed:
                for attempt in range(3):
                    try:
                        await self.send(cid, text)
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        log.warning("telegram alert failed: %s", self._clean(str(e)))
                        await asyncio.sleep(2 * (attempt + 1))

    # ------------------------------------------------------------------ routing
    def menu_keyboard(self) -> list[list[tuple[str, str]]]:
        st = self.sup.status()
        snipe = st.get("strategy") == Strategy.SNIPE.value
        demo = st.get("demo") or {}
        demo_running = demo.get("phase") in ("RUNNING", "ENDING")
        return [
            [("📊 الحالة", "status"), ("📈 المفتوح", "positions"), ("🧾 آخر الصفقات", "trades")],
            [("🎮 الديمو", "demo"), ("⏹ أنهِ الديمو", "demo_stop") if demo_running else ("▶️ ديمو $300 / 6 ساعات", "demo_start:300:6")],
            [("🎯 Snipe ✅" if snipe else "🎯 Snipe", "snipe"), ("🛡 Standard ✅" if not snipe else "🛡 Standard", "standard")],
            [("▶️ شغّل البحث", "scan_on") if st.get("scan_paused") else ("⏸ وقّف البحث", "pause"), ("🧠 آخر القرارات", "log")],
            [("💰 الرصيد", "balance"), ("📥 إيداع", "deposit")],
            [("⚙️ الإعدادات", "settings"), ("🎯 عملاتي", "scalps")],
            [("🆕 Pools جديدة ✅" if "NEW_POOL" in [str(p) for p in self.sup.cfg.snipe_profiles] else "🆕 Pools جديدة ❌", "newpool:toggle")],
            [("🛑 إيقاف طوارئ", "kill")],
        ]

    async def handle_update(self, u: dict[str, Any]) -> None:
        if "callback_query" in u:
            cq = u["callback_query"]
            chat_id = int(((cq.get("message") or {}).get("chat") or {}).get("id", 0))
            user_id = int((cq.get("from") or {}).get("id", 0) or 0)
            with contextlib.suppress(Exception):
                await self.call("answerCallbackQuery", {"callback_query_id": cq["id"]})
            if not self.authorized(chat_id, user_id):
                return
            data = str(cq.get("data") or "")
            cmd, *args = data.split(":")
            if cmd == "adj":
                await self.guarded(chat_id, self.cmd_adjust(chat_id, args, int((cq.get("message") or {}).get("message_id") or 0)))
                return
            await self.dispatch(chat_id, cmd, args)
            return
        msg = u.get("message") or {}
        chat_id = int((msg.get("chat") or {}).get("id", 0))
        text = (msg.get("text") or "").strip()
        if not chat_id or not text:
            return
        user_id = int((msg.get("from") or {}).get("id", 0) or 0)
        if chat_id in self.allowed and not self.authorized(chat_id, user_id):
            return  # an allowed group, but this member may not control the bot
        if chat_id not in self.allowed:
            await self.send(chat_id, f"Chat ID بتاعك: <code>{chat_id}</code>\n"
                                     "ضيفه في <code>TELEGRAM_ALLOWED_CHAT_IDS</code> في ملف <code>backend/.env</code> وأعد تشغيل البوت.")
            return
        if not text.startswith("/"):
            mint = self.find_mint(text)
            await self.dispatch(chat_id, "check" if mint else "menu", [mint] if mint else [])
            return
        parts = text.split()
        cmd = parts[0][1:].split("@")[0].lower()
        await self.dispatch(chat_id, cmd, parts[1:])

    async def dispatch(self, chat_id: int, cmd: str, args: list[str]) -> None:
        handlers = {
            "start": self.cmd_menu, "menu": self.cmd_menu, "help": self.cmd_help, "status": self.cmd_status,
            "positions": self.cmd_positions, "trades": self.cmd_trades, "demo": self.cmd_demo, "demo_start": self.cmd_demo_start,
            "demo_stop": self.cmd_demo_stop, "snipe": self.cmd_snipe, "standard": self.cmd_standard, "pause": self.cmd_pause,
            "scan_on": self.cmd_scan_on, "log": self.cmd_log, "close": self.cmd_close, "scalp": self.cmd_scalp, "unscalp": self.cmd_unscalp, "scalps": self.cmd_scalps, "kill": self.cmd_kill,
            "kill_yes": self.cmd_kill_yes, "resume": self.cmd_resume,
            "check": self.cmd_check, "buy": self.cmd_buy, "mb": self.cmd_buy_button, "settings": self.cmd_settings, "set": self.cmd_set,
            "noop": self.cmd_noop, "newpool": self.cmd_newpool,
            "deposit": self.cmd_deposit, "balance": self.cmd_balance, "withdraw": self.cmd_withdraw,
            "withdraw_confirm": self.cmd_withdraw_confirm, "withdraw_cancel": self.cmd_withdraw_cancel,
        }
        h = handlers.get(cmd)
        if h is None:
            await self.send(chat_id, "أمر مش معروف. اكتب /help", self.menu_keyboard())
            return
        await self.guarded(chat_id, h(chat_id, args), cmd)

    async def guarded(self, chat_id: int, coro: Any, name: str = "command") -> None:
        try:
            await coro
        except ValueError as e:
            await self.send(chat_id, f"⚠️ {_e(e)}")
        except Exception as e:
            log.exception("telegram %s failed", name)
            await self.send(chat_id, f"⚠️ حصل خطأ: {_e(type(e).__name__)}")

    @staticmethod
    def find_mint(text: str) -> str | None:
        """A Solana address (or a link containing one) in a plain message."""
        import re

        from solders.pubkey import Pubkey

        for m in re.findall(r"[1-9A-HJ-NP-Za-km-z]{32,44}", text):
            try:
                Pubkey.from_string(m)
            except ValueError:
                continue
            return m
        return None

    # ------------------------------------------------------------------ commands
    async def cmd_menu(self, chat_id: int, _: list[str]) -> None:
        st = self.sup.status()
        await self.send(chat_id, f"🤖 <b>GROK BOT</b> · {_e(st['mode'])} · {_e(st.get('strategy'))}\nاختار من القائمة:", self.menu_keyboard())

    async def cmd_help(self, chat_id: int, _: list[str]) -> None:
        lines = ["<b>الأوامر</b>"] + [f"/{c} — {_e(d)}" for c, d in COMMANDS]
        lines.append("\nالبوت ده مش بيقدر يشغّل التداول بفلوس حقيقية (LIVE). ده من الداشبورد بس."
                     "\nالسحب بيروح لعنوان محفظتك المحدد في إعدادات السيرفر بس، ومحدش يقدر يغيّره من هنا.")
        await self.send(chat_id, "\n".join(lines), self.menu_keyboard())

    async def status_text(self) -> str:
        sup = self.sup
        st = sup.status()
        mode = (sup.execution_broker() or sup.svc.paper_broker).mode
        pf, extra = await sup._portfolio(mode)
        state = "🛑 HALTED: " + _e(st["halt_reason"]) if st["halted"] else ("⏸ البحث متوقف" if st.get("scan_paused") else "🟢 شغال")
        lines = [
            f"<b>الحالة</b>: {state}",
            f"الوضع: <b>{_e(st['mode'])}</b> · الاستراتيجية: <b>{_e(st.get('strategy'))}</b>",
            f"الرصيد: <b>{_usd(pf.equity_usd)}</b> (كاش {_usd(pf.cash_usd)} · في صفقات {_usd(pf.exposure_usd)})",
            f"ربح/خسارة مفتوحة: {_signed(extra['unrealized_pnl_usd'])} · اليوم المقفول: {_signed(extra['realized_today_usd'])}",
            f"صفقات مفتوحة: {pf.open_positions} · صفقات النهارده: {pf.trades_today}",
            f"آخر مسح: {_ago(datetime.fromisoformat(st['last_scan_at']), datetime.now(UTC)) if st.get('last_scan_at') else '—'} · عدد المسحات: {st['scan_count']}",
        ]
        mm = st.get("market_mood") or {}
        mood_ar = {"HOT": "🔥 سخن", "NORMAL": "عادي", "COLD": "🥶 بارد (البوت ماسك الكاش ومش بيدخل صفقات جديدة)", "UNKNOWN": "لسه مفيش بيانات كفاية"}
        lines.append(f"مزاج السوق: {mood_ar.get(mm.get('mood', 'UNKNOWN'), '—')}" + (f" · {mm['breadth_pct']:.0f}% من العملات طالعة الساعة دي" if mm.get("breadth_pct") is not None else ""))
        d = st.get("demo")
        if d:
            lines.append(f"الديمو: {_e(d['phase'])} · بدأ بـ {_usd(d['starting_balance_usd'])} لمدة {d['hours']:g} ساعة")
        return "\n".join(lines)

    async def cmd_status(self, chat_id: int, _: list[str]) -> None:
        await self.send(chat_id, await self.status_text(), self.menu_keyboard())

    async def cmd_positions(self, chat_id: int, _: list[str]) -> None:
        now = datetime.now(UTC)
        async with self.sup.svc.db.session() as s:
            rows = list((await s.execute(select(Position).where(Position.status.in_(("OPEN", "CLOSING"))).order_by(Position.created_at))).scalars())
        if not rows:
            await self.send(chat_id, "مفيش صفقات مفتوحة دلوقتي.", self.menu_keyboard())
            return
        lines = ["<b>الصفقات المفتوحة</b>"]
        for p in rows:
            last = p.last_price_usd or p.entry_price_usd
            pnl_pct = (last / p.entry_price_usd - 1) * 100 if p.entry_price_usd else None
            value = int(p.qty_raw) / 10**p.decimals * last
            lines.append(f"#{p.id} <b>{_e(p.token.symbol or p.token.mint[:6])}</b> [{_e(p.strategy)}] {_pct(pnl_pct)} "
                         f"({_signed(value - p.cost_usd)}) · حجم {_usd(p.cost_usd)} · من {_ago(p.created_at, now)}"
                         f"{' · trailing' if p.trailing_active else ''}")
        lines.append("\nلقفل صفقة: /close رقمها")
        await self.send(chat_id, "\n".join(lines), self.menu_keyboard())

    async def cmd_trades(self, chat_id: int, _: list[str]) -> None:
        async with self.sup.svc.db.session() as s:
            rows = list((await s.execute(select(Position).where(Position.status == "CLOSED")
                                         .order_by(Position.closed_at.desc()).limit(12))).scalars())
        if not rows:
            await self.send(chat_id, "لسه مفيش صفقات مقفولة.", self.menu_keyboard())
            return
        lines = ["<b>آخر الصفقات</b>"]
        for p in rows:
            pnl = p.realized_pnl_usd or 0.0
            pct = pnl / p.cost_usd * 100 if p.cost_usd else None
            icon = "🟢" if pnl > 0 else "🔴"
            lines.append(f"{icon} <b>{_e(p.token.symbol or p.token.mint[:6])}</b> {_signed(pnl)} ({_pct(pct)}) · {_e(p.exit_reason)} · {_e(p.mode)}")
        await self.send(chat_id, "\n".join(lines), self.menu_keyboard())

    def demo_text(self, rep: dict[str, Any]) -> str:
        d = rep.get("demo")
        if not d:
            return "مفيش ديمو. ابدأ واحد: /demo_start 300 6"
        m = rep["metrics"]
        now = datetime.now(UTC)
        ends = datetime.fromisoformat(d["ends_at"])
        left = "خلص" if d["phase"] == "FINISHED" else (f"باقي {max(0, (ends - now).total_seconds()) / 60:.0f} دقيقة")
        wr = f"{m['win_rate'] * 100:.0f}%" if m.get("win_rate") is not None else "—"
        f = rep["funnel"]
        lines = [
            f"<b>الديمو</b> · {_e(d['phase'])} · {left}",
            f"البداية {_usd(d['starting_balance_usd'])} ← الآن <b>{_usd(rep['equity_usd'])}</b> ({_signed(rep['pnl_usd'])}, {rep['pnl_pct']:+.2f}%)",
            f"صفقات مقفولة: {m['total_trades']} · كسب {m['wins']} / خسارة {m['losses']} · نسبة الكسب {wr}",
            f"مفتوح: {rep['open_positions']} ({_signed(rep['unrealized_pnl_usd'])}) · رسوم {_usd(m['total_fees_usd'])}",
            f"اتفحص {f['checked']} عملة · عدّى الفلتر {f['filter'].get('PASS', 0)} (الـ Snipe بيحكم بقواعده) · اتفتح {f['entries']} صفقة",
        ]
        if m.get("best_trade"):
            lines.append(f"أحسن: {_e(m['best_trade']['symbol'])} {_signed(m['best_trade']['pnl_usd'])} · أسوأ: "
                         f"{_e(m['worst_trade']['symbol'])} {_signed(m['worst_trade']['pnl_usd'])}")
        if rep.get("halted"):
            lines.append(f"🛑 التداول متوقف: {_e(rep['halt_reason'])}")
        return "\n".join(lines)

    async def cmd_demo(self, chat_id: int, _: list[str]) -> None:
        await self.send(chat_id, self.demo_text(await self.sup.demo_report()), self.menu_keyboard())

    async def cmd_demo_start(self, chat_id: int, args: list[str]) -> None:
        try:
            balance = float(args[0]) if args else 300.0
            hours = float(args[1]) if len(args) > 1 else 6.0
        except ValueError:
            raise ValueError("الصيغة: /demo_start 300 6  (الرصيد بالدولار، والمدة بالساعات)") from None
        await self.sup.start_demo(balance, hours, actor="TELEGRAM")
        await self.send(chat_id, f"✅ بدأ ديمو بـ {_usd(balance)} لمدة {hours:g} ساعة (PAPER · {_e(str(self.sup.cfg.strategy))}).\n"
                                 "هبعتلك كل صفقة تتفتح أو تتقفل، والنتيجة في الآخر.", self.menu_keyboard())

    async def cmd_demo_stop(self, chat_id: int, _: list[str]) -> None:
        await self.sup.stop_demo(actor="TELEGRAM")
        await self.send(chat_id, self.demo_text(await self.sup.demo_report()), self.menu_keyboard())

    async def _set_strategy(self, chat_id: int, strategy: Strategy) -> None:
        await self.sup.svc.config.update_trading({"strategy": strategy.value}, "TELEGRAM")
        await self.sup.svc.logger.log("WARNING", "SUPERVISOR", "config_updated", f"Strategy set to {strategy.value} from Telegram")
        note = ("🎯 <b>SNIPE</b>: عملات حقيقية بس، دخول بإشارة شارت + زخم شراء، ربح سريع وخروج، ويرجع يدخل لو ظهرت فرصة جديدة."
                if strategy == Strategy.SNIPE else "🛡 <b>STANDARD</b>: فلتر أمان كامل وسكور 80+ قبل أي دخول.")
        await self.send(chat_id, note + "\nالصفقات المفتوحة بتكمّل بقواعدها.", self.menu_keyboard())

    async def cmd_snipe(self, chat_id: int, _: list[str]) -> None:
        await self._set_strategy(chat_id, Strategy.SNIPE)

    async def cmd_standard(self, chat_id: int, _: list[str]) -> None:
        await self._set_strategy(chat_id, Strategy.STANDARD)

    async def cmd_pause(self, chat_id: int, _: list[str]) -> None:
        await self.sup.pause_scan()
        await self.send(chat_id, "⏸ البحث عن عملات جديدة وقف. الصفقات المفتوحة لسه بتتراقب (stop / take profit).", self.menu_keyboard())

    async def cmd_scan_on(self, chat_id: int, _: list[str]) -> None:
        await self.sup.resume_scan()
        await self.send(chat_id, "▶️ البحث عن عملات اشتغل.", self.menu_keyboard())

    async def cmd_log(self, chat_id: int, _: list[str]) -> None:
        events = ("snipe_signal", "snipe_no_signal", "snipe_reject", "position_opened", "position_closed", "trade_rejected",
                  "token_reject", "token_review", "token_pass", "snipe_pass")
        async with self.sup.svc.db.session() as s:
            rows = list((await s.execute(select(SystemLog).where(SystemLog.event.in_(events))
                                         .order_by(SystemLog.id.desc()).limit(10))).scalars())
        if not rows:
            await self.send(chat_id, "لسه مفيش قرارات.", self.menu_keyboard())
            return
        lines = ["<b>آخر القرارات</b>"] + [f"• {_e(r.message[:220])}" for r in reversed(rows)]
        await self.send(chat_id, "\n".join(lines), self.menu_keyboard())

    async def cmd_scalp(self, chat_id: int, args: list[str]) -> None:
        from solders.pubkey import Pubkey
        if not args:
            raise ValueError("الصيغة: /scalp عنوان_العملة [عدد الساعات، افتراضي 24]")
        try:
            Pubkey.from_string(args[0])
        except ValueError as e:
            raise ValueError("ده مش عنوان عملة سولانا صحيح.") from e
        if str(self.sup.cfg.strategy) != "SNIPE":
            raise ValueError("غيّر الاستراتيجية لـ SNIPE الأول (/snipe): الاسكالب على عملة بعينها شغال من خلالها.")
        hours = float(args[1]) if len(args) > 1 else 24.0
        if not 0 < hours <= 168:
            raise ValueError("عدد الساعات لازم يكون بين 0 و 168.")
        await self.sup.pin_scalp(args[0], hours)
        await self.send(chat_id, f"🎯 هراقب <code>{_e(args[0])}</code> كل لفة لمدة {hours:g} ساعة وأدخل اسكالب لما يحصل pullback وارتداد بشراء قوي."
                        "\nكل فحوص الأمان وحدود المخاطرة لسه شغالة. /scalps يوريك آخر قرار.", self.menu_keyboard())

    async def cmd_unscalp(self, chat_id: int, args: list[str]) -> None:
        if not args:
            raise ValueError("الصيغة: /unscalp عنوان_العملة")
        await self.sup.unpin_scalp(args[0])
        await self.send(chat_id, "✅ اتشالت من قائمة الاسكالب. لو فيه صفقة مفتوحة عليها هتكمّل بقواعدها.", self.menu_keyboard())

    async def cmd_scalps(self, chat_id: int, _: list[str]) -> None:
        rows = self.sup.pinned_status()
        if not rows:
            await self.send(chat_id, "مفيش عملات مختارة. ابعت /scalp وبعده العنوان.", self.menu_keyboard())
            return
        state = {"watching": "بيراقب", "waiting": "مستني إشارة", "rejected": "مرفوضة", "bought": "دخل", "blocked": "الإشارة اتمنعت"}
        lines = ["<b>العملات اللي اخترتها للاسكالب</b>"]
        for r in rows:
            n = r.get("note") or {}
            lines.append(f"• {_e(r.get('symbol') or r['mint'][:8])}: {state.get(n.get('state', ''), 'بيراقب')} {_e(n.get('text', ''))[:180]}")
        await self.send(chat_id, "\n".join(lines), self.menu_keyboard())

    async def cmd_close(self, chat_id: int, args: list[str]) -> None:
        if not args or not args[0].isdigit():
            raise ValueError("الصيغة: /close رقم_الصفقة (شوف الأرقام في /positions)")
        ok = await self.sup.close_position(int(args[0]), "MANUAL")
        await self.send(chat_id, "✅ اتقفلت." if ok else "⚠️ مقدرتش أقفلها (مش مفتوحة أو البيع فشل، هيتعاد المحاولة).", self.menu_keyboard())

    async def cmd_kill(self, chat_id: int, _: list[str]) -> None:
        await self.send(chat_id, "🛑 متأكد؟ ده هيوقف أي دخول جديد ويقفل <b>كل</b> الصفقات المفتوحة بسعر السوق.",
                        [[("أيوه، وقّف كل حاجة", "kill_yes"), ("لأ", "menu")]])

    async def cmd_kill_yes(self, chat_id: int, _: list[str]) -> None:
        res = await self.sup.kill_switch("emergency stop from Telegram", actor="TELEGRAM", emergency=True)
        await self.send(chat_id, f"🛑 التداول متوقف. اتقفل {res.get('closed_positions', 0)} صفقة. للرجوع: /resume", self.menu_keyboard())

    async def cmd_resume(self, chat_id: int, _: list[str]) -> None:
        await self.sup.resume(actor="TELEGRAM")
        await self.send(chat_id, "✅ التداول رجع يشتغل.", self.menu_keyboard())

    # ------------------------------------------------------------------ check / buy a coin by contract address
    async def _analysis(self, chat_id: int, mint: str):  # noqa: ANN202
        from app.engine.manual import analyze_mint

        await self.send(chat_id, "🔎 بحلل العملة… (ثواني)")
        a = await analyze_mint(self.sup, mint)
        self.analyses[mint[:12]] = a
        while len(self.analyses) > 30:
            self.analyses.pop(next(iter(self.analyses)))
        return a

    async def cmd_check(self, chat_id: int, args: list[str]) -> None:
        from app.engine.manual import default_size_usd, describe

        if not args:
            raise ValueError("الصيغة: /check عنوان_العملة (أو ابعت العنوان في رسالة عادية)")
        a = await self._analysis(chat_id, args[0])
        size = await default_size_usd(self.sup, a.profile)
        kb: list[list[tuple[str, str]]] = []
        if a.can_buy:
            amounts = sorted({round(size, 2), 10.0, 25.0, 50.0})[:4]
            live = (self.sup.execution_broker() or self.sup.svc.paper_broker).mode == "LIVE"
            kb.append([((f"💸 اشتري ${x:g}" if live else f"🟢 اشتري ${x:g}"), f"mb:{a.mint[:12]}:{x:g}") for x in amounts])
            kb.append([("🎯 راقبها واشتري لما الإشارة تيجي", f"mb:{a.mint[:12]}:watch")])
        kb.append([("❌ تجاهل", "menu")])
        mode = (self.sup.execution_broker() or self.sup.svc.paper_broker).mode
        await self.send(chat_id, describe(a, size) + f"\nالوضع: <b>{_e(mode)}</b>" + ("  ⚠️ فلوس حقيقية" if mode == "LIVE" else "  (فلوس تجريبية)"), kb)

    async def _do_buy(self, chat_id: int, a: Any, usd: float) -> None:
        from app.engine.manual import manual_buy

        res = await manual_buy(self.sup, a, usd, by="TELEGRAM")
        if res["ok"]:
            await self.send(chat_id, f"✅ اتفتحت صفقة على <b>{_e(a.symbol or a.mint[:6])}</b> بـ ${usd:,.2f} ({_e(res['mode'])}).\n"
                                     "البوت هيراقبها ويقفلها عند الربح أو وقف الخسارة. /positions", self.menu_keyboard())
        else:
            await self.send(chat_id, "⚠️ الشراء ماتمش (السعر اتحرك أو السوق مش قادر ينفذ). شوف /log وجرب تاني.", self.menu_keyboard())

    async def cmd_buy(self, chat_id: int, args: list[str]) -> None:
        if not args:
            raise ValueError("الصيغة: /buy عنوان_العملة المبلغ_بالدولار  (مثال: /buy <العنوان> 20)")
        if len(args) < 2:
            await self.cmd_check(chat_id, args[:1])
            return
        try:
            usd = float(args[1])
        except ValueError:
            raise ValueError("المبلغ لازم يكون رقم، مثال: /buy العنوان 20") from None
        await self._do_buy(chat_id, await self._analysis(chat_id, args[0]), usd)

    async def cmd_buy_button(self, chat_id: int, args: list[str]) -> None:
        if len(args) < 2:
            return
        a = self.analyses.get(args[0])
        if a is None:
            raise ValueError("التحليل اتمسح. ابعت عنوان العملة تاني.")
        if args[1] == "watch":
            if str(self.sup.cfg.strategy) != "SNIPE":
                raise ValueError("غيّر الاستراتيجية لـ SNIPE الأول (/snipe).")
            await self.sup.pin_scalp(a.mint, 24.0, a.symbol)
            await self.send(chat_id, f"🎯 هراقب {_e(a.symbol or a.mint[:6])} 24 ساعة وأشتري لما الإشارة تيجي. /scalps", self.menu_keyboard())
            return
        await self._do_buy(chat_id, a, float(args[1]))

    async def cmd_newpool(self, chat_id: int, args: list[str]) -> None:
        cur = [str(p) for p in self.sup.cfg.snipe_profiles]
        on = "NEW_POOL" in cur
        want = {"on": True, "off": False}.get((args[0] if args else "toggle").lower(), not on)
        new = [p for p in cur if p != "NEW_POOL"] + (["NEW_POOL"] if want else [])
        patch: dict[str, Any] = {"snipe_profiles": new}
        if want and str(self.sup.cfg.strategy) != "SNIPE":
            patch["strategy"] = "SNIPE"
        await self.sup.svc.config.update_trading(patch, "TELEGRAM")
        await self.sup.svc.logger.log("WARNING", "SUPERVISOR", "config_updated", f"NEW_POOL profile {'on' if want else 'off'} from Telegram")
        c = self.sup.cfg
        if want:
            txt = (f"🆕 <b>شراء الـ pools الجديدة: شغال</b>\nبيدوّر على pools عمرها أقل من {c.new_pool_max_age_minutes:g} دقيقة "
                   f"على {', '.join(c.new_pool_dex_ids)}، liquidity ≥ ${c.new_pool_min_liquidity_usd:,.0f}، الـ LP محروق/مقفول ≥ {c.new_pool_min_lp_locked_pct:g}%.\n"
                   f"جني الربح +{c.new_pool_take_profit_pct:g}% · وقف الخسارة -{c.new_pool_stop_loss_pct:g}% · أقصى مدة {c.new_pool_max_hold_minutes:g} دقيقة.\n"
                   "⚠️ أغلب الـ pools الجديدة rug. جرّبها على الديمو الأول.")
        else:
            txt = "🆕 شراء الـ pools الجديدة: <b>متوقف</b>. الصفقات المفتوحة بتكمّل بقواعدها."
        await self.send(chat_id, txt, self.menu_keyboard())

    # ------------------------------------------------------------------ trading settings
    def _setting_value(self, alias: str) -> float:
        return float(getattr(self.sup.cfg, SETTINGS[alias][0][0]))

    def settings_text(self) -> str:
        c = self.sup.cfg
        lines = [f"⚙️ <b>إعدادات التداول</b> · {_e(c.mode.value)} · {_e(str(c.strategy))}",
                 "اضغط ➖ / ➕ أو اكتب: <code>/set amount 20</code>", ""]
        for alias, (fields, label, *_rest, unit) in SETTINGS.items():
            lines.append(f"• {label}: <b>{_num(self._setting_value(alias), unit)}</b>  <code>{alias}</code>")
        lines.append("\nبتتطبق على الصفقات الجديدة. الصفقات المفتوحة بتكمّل بقواعدها. LIVE ماينفعش يتفعّل من هنا.")
        return "\n".join(lines)

    def settings_keyboard(self) -> list[list[tuple[str, str]]]:
        rows = []
        for alias, (_f, label, _s, _lo, _hi, _i, unit) in SETTINGS.items():
            rows.append([("➖", f"adj:{alias}:-"), (f"{label.split(' (')[0]}: {_num(self._setting_value(alias), unit)}", "noop"), ("➕", f"adj:{alias}:+")])
        rows.append([("🏠 القائمة", "menu")])
        return rows

    async def cmd_noop(self, chat_id: int, _: list[str]) -> None:
        return

    async def cmd_settings(self, chat_id: int, _: list[str]) -> None:
        await self.send(chat_id, self.settings_text(), self.settings_keyboard())

    async def _apply_setting(self, alias: str, value: float) -> float:
        if alias not in SETTINGS:
            raise ValueError("إعداد مش معروف. الموجود: " + ", ".join(SETTINGS))
        fields, label, _step, lo, hi, is_int, _unit = SETTINGS[alias]
        if not lo <= value <= hi:
            raise ValueError(f"{label}: القيمة لازم تكون بين {lo:g} و {hi:g}")
        v: float | int = int(round(value)) if is_int else value
        try:
            await self.sup.svc.config.update_trading({f: v for f in fields}, "TELEGRAM")
        except ValueError as e:  # pydantic ValidationError is a ValueError
            first = str(e).splitlines()[1:3]
            raise ValueError(f"القيمة اترفضت ({' '.join(first).strip()[:140]})") from None
        await self.sup.svc.logger.log("WARNING", "SUPERVISOR", "config_updated", f"Setting {alias}={v} from Telegram")
        return float(v)

    async def cmd_set(self, chat_id: int, args: list[str]) -> None:
        if len(args) < 2:
            raise ValueError("الصيغة: /set الإعداد القيمة  (مثال: /set amount 20). الإعدادات: " + ", ".join(SETTINGS))
        try:
            value = float(args[1].replace("%", "").replace("$", ""))
        except ValueError:
            raise ValueError("القيمة لازم تكون رقم.") from None
        await self._apply_setting(args[0].lower(), value)
        await self.send(chat_id, self.settings_text(), self.settings_keyboard())

    async def cmd_adjust(self, chat_id: int, args: list[str], message_id: int) -> None:
        if len(args) < 2 or args[0] not in SETTINGS:
            return
        step = SETTINGS[args[0]][2]
        lo, hi = SETTINGS[args[0]][3], SETTINGS[args[0]][4]
        new = min(hi, max(lo, self._setting_value(args[0]) + (step if args[1] == "+" else -step)))
        await self._apply_setting(args[0], new)
        if message_id:
            await self.edit(chat_id, message_id, self.settings_text(), self.settings_keyboard())
        else:
            await self.cmd_settings(chat_id, [])

    # ------------------------------------------------------------------ funds (deposit / withdraw)
    def _funds(self):  # noqa: ANN202
        f = self.sup.svc.funds
        if f is None:
            raise ValueError("وحدة الفلوس مش متاحة")
        return f

    async def cmd_deposit(self, chat_id: int, _: list[str]) -> None:
        ov = await self._funds().overview()
        if not ov["address"]:
            raise ValueError("المحفظة مش متعملة لسه. على جهازك شغّل: python scripts/create_wallet.py وأعد تشغيل البوت.")
        bal = f"{ov['balance_sol']:.6f} SOL" if ov["balance_sol"] is not None else "مش قادر أقراه دلوقتي"
        await self.send(
            chat_id,
            "📥 <b>إيداع</b>\nابعت <b>SOL فقط</b> على شبكة <b>Solana</b> لعنوان محفظة البوت:\n\n"
            f"<code>{_e(ov['address'])}</code>\n\nالرصيد الحالي: <b>{_e(bal)}</b>\n\n"
            "⚠️ أي عملة تانية أو شبكة تانية (ETH / BSC / USDC ...) هتضيع. الإيداع بيتسجل لوحده خلال دقيقة تقريباً، "
            "وهيجيلك إشعار.\n💡 ابدأ بمبلغ صغير تجريبي الأول.",
            self.menu_keyboard(),
        )

    async def cmd_balance(self, chat_id: int, _: list[str]) -> None:
        ov = await self._funds().overview()
        if not ov["address"]:
            raise ValueError("المحفظة مش متعملة لسه. على جهازك شغّل: python scripts/create_wallet.py")
        lines = ["💰 <b>الرصيد</b>", f"<code>{_e(ov['address'])}</code>"]
        if ov["balance_sol"] is None:
            lines.append(f"⚠️ {_e(ov['error'] or 'مش قادر أقرا الرصيد')}")
        else:
            lines.append(f"الرصيد: <b>{ov['balance_sol']:.6f} SOL</b>")
            lines.append(f"المتاح للسحب: {ov['withdrawable_sol']:.6f} SOL")
            if ov["reserve_sol"]:
                lines.append(f"محجوز لصفقات مفتوحة ({ov['open_live_positions']}): {ov['reserve_sol']:.4f} SOL")
        lines.append("السحب: " + ("مفعّل ✅" if ov["withdraw_enabled"] else "مقفول (WITHDRAW_ADDRESS مش متحدد)"))
        if ov["recent"]:
            lines.append("\n<b>آخر الحركات</b>")
            for r in ov["recent"][:5]:
                icon = "📥" if r["kind"] == "DEPOSIT" else "📤"
                lines.append(f"{icon} {r['amount_sol']:.6f} SOL · {_e(r['status'])}")
        await self.send(chat_id, "\n".join(lines), self.menu_keyboard())

    async def cmd_withdraw(self, chat_id: int, args: list[str]) -> None:
        if not self.sup.svc.settings.withdraw_via_telegram:
            raise ValueError("السحب من تيليجرام مقفول. استخدم الداشبورد.")
        if not args:
            raise ValueError("اكتب المبلغ: /withdraw 0.5 أو /withdraw all")
        from app.engine.funds import parse_amount_sol

        req = await self._funds().request_withdrawal(parse_amount_sol(args[0]), actor="TELEGRAM")
        what = "كل المتاح" if req["all"] else "المبلغ"
        await self.send(
            chat_id,
            f"📤 <b>طلب سحب</b>\n{what}: <b>{req['amount_sol']:.6f} SOL</b>\nرسوم الشبكة: ~{req['fee_sol']:.6f} SOL\n"
            f"هيتبقى في المحفظة: {req['remaining_sol']:.6f} SOL\nإلى (عنوان محفظتك المحدد في السيرفر):\n"
            f"<code>{_e(req['destination'])}</code>\n\nللتأكيد خلال {req['expires_in_s']} ثانية ابعت:\n"
            f"<code>/withdraw_confirm {req['code']}</code>",
            [[("❌ إلغاء", "withdraw_cancel")]],
        )

    async def cmd_withdraw_confirm(self, chat_id: int, args: list[str]) -> None:
        if not args:
            raise ValueError("اكتب الكود: /withdraw_confirm 123456")
        res = await self._funds().confirm_withdrawal(args[0], actor="TELEGRAM")
        icon = {"CONFIRMED": "✅", "SUBMITTED": "⏳"}.get(res["status"], "⚠️")
        txt = f"{icon} السحب: <b>{_e(res['status'])}</b>\n{res['amount_sol']:.6f} SOL → <code>{_e(res['destination'])}</code>"
        if res.get("signature"):
            txt += f"\nhttps://solscan.io/tx/{_e(res['signature'])}"
        if res.get("error"):
            txt += f"\n{_e(res['error'])}"
        await self.send(chat_id, txt, self.menu_keyboard())

    async def cmd_withdraw_cancel(self, chat_id: int, _: list[str]) -> None:
        had = self._funds().cancel_pending()
        await self.send(chat_id, "تم إلغاء طلب السحب." if had else "مفيش طلب سحب معلّق.", self.menu_keyboard())
