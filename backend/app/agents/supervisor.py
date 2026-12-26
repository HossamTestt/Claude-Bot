"""AGENT 07 — SUPERVISOR: orchestration, lifecycle state machine, health, safety enforcement.

Only the Supervisor can turn a risk-approved opportunity into an order, and only through
`_execute_entry`, which re-checks mode/kill-switch/risk immediately before execution.
"""
from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import statistics
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.agents.base import AgentStatus, BaseAgent
from app.agents.risk import PositionView, classify_dex_profile, dex_profile_filters, dex_profile_signal, flow_precheck, position_cap_usd, simple_filters
from app.db.models import (
    AnalysisResult,
    ApiIntegration,
    LifecycleEvent,
    MarketSnapshot,
    Opportunity,
    PaperAccount,
    Order,
    PerformanceMetric,
    PortfolioSnapshot,
    Position,
    SecurityCheck,
    Token,
    TradeProposal,
    Transaction,
)
from app.engine import cleanup, entry_timing, lifecycle
from app.engine.brokers import Fill, LiveBroker, swap_cost_lamports
from app.engine.launch import LaunchTracker, TrackedLaunch, curve_issues, evaluate_launch, is_terminal
from app.engine.lifecycle import State
from app.engine.mood import MarketMood, Mood
from app.engine.portfolio import metrics_from_closed, open_pnl, paper_account, portfolio_state, position_value
from app.engine.presets import load_preset
from app.engine.reentry import IGNORED_EXITS, ClosedTrade, ReentryStage, ReentryView, reentry_decision
from app.engine.safety import SafetyResult
from app.engine.signal_lab import SignalLab
from app.engine.sources import LABELS, SIGNAL_SOURCES, cap_buy, claim, claim_issue, claimed_by, is_held, release, rules_for, source_config, source_issues, source_of
from app.engine.calls import CallDesk
from app.engine.copytrade import COPIED_SELL, CopyDesk
from app.engine.technicals import analyze_technicals
from app.engine.wallet import WalletError, WalletSigner
from app.integrations.dexscreener import parse_pair
from app.engine import market_validation
from app.integrations.jupiter import LAMPORTS_PER_SOL, SOL_MINT
from app.integrations.pumpfun import LaunchObservation
from app.schemas.agents import AnalysisReport, Candidate, FactorScore, MarketData, RiskDecisionStatus, SecurityReport, Tier, Verdict
from app.schemas.config import EmergencyAction, SnipeProfile, Source, Strategy, TradingConfig, TradingMode, effective_config, exit_rules, simple_style, strategy_params
from app.services import Services

log = logging.getLogger(__name__)

LIVE_CONFIRMATION_PHRASE = "I AUTHORIZE LIVE TRADING WITH REAL FUNDS"
PARTIAL_REASON = "PARTIAL_TP"
SIMPLE_LOSS_BLOCK_MINUTES = 24 * 60  # a simple style never buys a coin again within a day of losing on it
DEMO_MIN_BALANCE_USD = 10.0
DEMO_MAX_BALANCE_USD = 1_000_000.0
DEMO_MAX_HOURS = 48.0


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def is_scalp_bounce_ready(
    cand: Candidate,
    ref_price: float,
    cfg: TradingConfig,
    ta: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Check whether a previously exited profitable token has dipped and is bouncing with buy pressure + TA."""
    px = cand.market.price_usd
    if not px or px <= 0 or ref_price <= 0:
        return False, "price unavailable for scalp check"
    pullback_pct = (ref_price - px) / ref_price * 100
    if pullback_pct < cfg.scalp_pullback_pct:
        return False, f"pullback {pullback_pct:.1f}% < {cfg.scalp_pullback_pct:.1f}%"
    buys = cand.market.buys_m5 or 0
    sells = cand.market.sells_m5 or 0
    if buys < cfg.scalp_min_buys_m5:
        return False, f"m5 buys {buys} < {cfg.scalp_min_buys_m5}"
    if buys < cfg.scalp_min_buy_ratio * max(sells, 1):
        return False, f"buy/sell {buys}/{sells} < {cfg.scalp_min_buy_ratio:.2f}x"
    chg_m5 = cand.market.price_change_m5
    if chg_m5 is None or chg_m5 <= 0:
        return False, "m5 momentum not positive yet"
    if ta and ta.get("signal") == "AT_RESISTANCE":
        return False, f"at resistance ({ta.get('dist_to_resistance_pct')}% away)"
    if ta and ta.get("signal") == "DOWNTREND" and float(ta.get("bounce_score") or 50) < 45:
        return False, f"TA downtrend (bounce {ta.get('bounce_score')}/100)"
    ta_note = f", TA {ta.get('signal')} ({ta.get('bounce_score')}/100)" if ta and ta.get("signal") != "INSUFFICIENT_DATA" else ""
    return True, f"scalp bounce: -{pullback_pct:.1f}% dip, {buys} buys vs {sells} sells, m5 +{chg_m5:.1f}%{ta_note}"



def exit_reason_ar(reason: str | None) -> str:
    """Why a trade was closed, in plain Arabic."""
    return {"TAKE_PROFIT": "هدف الربح", "TRAILING_STOP": "trailing stop", "STOP_LOSS": "وقف الخسارة", "MAX_HOLD": "انتهى وقت الصفقة",
            "MANUAL": "قفل يدوي", COPIED_SELL: "المحفظة المنسوخة باعت", "BREAKEVEN_STOP": "وقف عند سعر الدخول", "STALLED": "الصفقة واقفة", "EMERGENCY": "إيقاف طوارئ", "LIQUIDITY_DROP": "السيولة انهارت", "DEMO_END": "نهاية الديمو", "DEMO_RESET": "بداية ديمو جديد"}.get(reason or "", reason or "—")


class Supervisor(BaseAgent):
    name = "SUPERVISOR"
    code = "07"
    role = "Orchestration & safety enforcement"

    def __init__(self, svc: Services) -> None:
        super().__init__(svc.logger)
        self.svc = svc
        self.live_broker: LiveBroker | None = None
        self.sol_price: float | None = None
        self.sol_price_at: datetime | None = None
        self.live_cash_usd: float | None = None
        self._tasks: list[asyncio.Task] = []
        self._stopping = asyncio.Event()
        self._pipeline_lock = asyncio.Lock()
        self._monitor_lock = asyncio.Lock()
        self._token_lock = asyncio.Lock()  # two sources may see the same new coin at once: only one may insert it
        self._entry_lock = asyncio.Lock()  # one entry decision at a time: two sources must not both take the last free slot
        self.calls = CallDesk(self)
        self.copy = CopyDesk(self)
        self.started_at: datetime | None = None
        self.scan_count = 0
        self.monitor_count = 0
        self.last_scan_at: datetime | None = None
        self.last_monitor_at: datetime | None = None
        self.price_fail_since: dict[int, datetime] = {}
        self.exec_fail_streak = 0
        self.scan_paused = False
        self.notifier = None  # e.g. TelegramBot: has .notify(text), must never block or raise
        self._effective: tuple[TradingConfig, TradingConfig] | None = None  # (saved, effective)
        self._entry_reason: dict[str, str] = {}
        self._buying: set[str] = set()  # coins with a buy running right now
        self.safety_skips: dict[str, list[str]] = {}  # mint -> why the safety gate last refused it
        self.launches = LaunchTracker()
        self._launches_restored = False
        self._last_chain_prune: datetime | None = None
        self.mood = MarketMood()  # breadth of the scanned market (engine/mood.py)
        self.lab = SignalLab(svc.db)  # follows the price after every signal (engine/signal_lab.py)
        self.armed: dict[str, entry_timing.ArmedEntry] = {}  # coins with a signal, waiting for a better entry
        self.pool_watch: dict[str, datetime] = {}  # fresh pools to look at again -> when they got liquidity
        self.pinned_notes: dict[str, dict[str, str]] = {}  # coin you picked → last decision, shown on the dashboard
        self.launch_stats: dict[str, int] = {"tracked": 0, "snapshots": 0, "evaluated": 0, "qualified": 0}
        self._exec_prices: dict[int, deque[float]] = {}  # recent executable prices per open SNIPE position (volatility)
        if svc.funds is not None:
            svc.funds.notify = self.notify  # deposit / withdrawal alerts reach Telegram

    MAX_EXEC_FAIL_STREAK = 3
    EXIT_DATA_TIMEOUT_S = 6.0  # a slow API must not hold up the stops: fall back to the next price source
    MIN_PARTIAL_USD = 2.0  # below this a separate sell is not worth its fee
    MAX_MOVE_BEFORE_BUY_PCT = 3.0  # price change between the decision and the order that cancels the buy

    def notify(self, text: str, keyboard: list[list[tuple[str, str]]] | None = None) -> None:
        if self.notifier is not None:
            with contextlib.suppress(Exception):
                self.notifier.notify(text, keyboard) if keyboard else self.notifier.notify(text)

    # ------------------------------------------------------------------ properties
    @property
    def cfg(self) -> TradingConfig:
        """The settings the bot trades with (Basic mode resolved)."""
        saved = self.saved_cfg
        if self._effective is None or self._effective[0] is not saved:
            self._effective = (saved, effective_config(saved))
        return self._effective[1]

    @property
    def saved_cfg(self) -> TradingConfig:
        """The settings as saved: what the settings screens show and edit."""
        return self.svc.config.trading

    @property
    def agents(self) -> list[BaseAgent]:
        s = self.svc
        return [s.scout, s.filter, s.analyst, s.executor, s.risk, s.logger, self]

    def execution_broker(self, source: Source = Source.MANUAL):  # noqa: ANN201
        """Broker used for NEW entries in the current mode. A source set to paper never gets the live one."""
        rules = rules_for(self.cfg, source)
        if rules is not None and rules.paper:
            return self.svc.paper_broker
        mode = self.cfg.mode
        if mode == TradingMode.LIVE:
            return self.live_broker if self.svc.config.runtime.get("live_authorized") else None
        if mode == TradingMode.APPROVAL and self.live_broker and self.svc.config.runtime.get("live_authorized"):
            return self.live_broker
        return self.svc.paper_broker

    def broker_for(self, mode: str):  # noqa: ANN201
        return self.live_broker if mode == "LIVE" else self.svc.paper_broker

    # ------------------------------------------------------------------ lifecycle
    async def start(self, run_loops: bool = True) -> None:
        await self.svc.config.load()
        for line in self.svc.config.migration_log:  # every change load() made to saved settings is visible in the audit log
            await self.svc.logger.log("WARNING", self.name, "config_migration", line)
        async with self.svc.db.session() as s:
            await paper_account(s, self.cfg.paper_starting_balance_usd)
        rt = self.svc.config.runtime
        if rt.get("halted"):
            self.svc.risk.halt(rt.get("halt_reason") or "halted before restart")
        if self.cfg.mode == TradingMode.LIVE or rt.get("live_authorized"):
            await self._restore_live()
        await self.reconcile()
        self.started_at = datetime.now(UTC)
        await self.svc.logger.log("INFO", self.name, "supervisor_started", f"Supervisor started in {self.cfg.mode.value} mode",
                                  {"halted": self.svc.risk.halted})
        if run_loops:
            self._stopping.clear()
            self.svc.pumpportal.start()
            if self.svc.chain_logs is not None:
                self.svc.chain_logs.start()
            self._tasks = [
                asyncio.create_task(self._loop("chain_events", self.chain_cycle, lambda: 2)),
                asyncio.create_task(self._loop("scan", self._scheduled_scan, lambda: self.cfg.scan_interval_seconds)),
                asyncio.create_task(self._loop("monitor", self.monitor_cycle, lambda: self.cfg.monitor_interval_seconds)),
                asyncio.create_task(self._loop("signal_lab", lambda: self.lab.cycle(self.svc.jupiter, self.cfg), lambda: 15)),
                asyncio.create_task(self._loop("housekeeping", self.housekeeping, lambda: 30)),
                asyncio.create_task(self._loop("cleanup", self.cleanup_cycle, lambda: 3600)),
                asyncio.create_task(self._loop("funds", self._funds_cycle, lambda: 45)),
                asyncio.create_task(self._loop("calls", self.calls.cycle, lambda: 0.5)),
                asyncio.create_task(self._loop("copy", self.copy.cycle, lambda: 0.3)),
                asyncio.create_task(self._loop("copy_buys", self.copy.buy_cycle, lambda: 0.3)),
            ]
            self.calls.reader.start()
            self.copy.watcher.start()

    async def cleanup_cycle(self) -> int:
        """Delete old scan data (engine/cleanup.py)."""
        d = self.svc.config.runtime.get("demo") or {}
        start = datetime.fromisoformat(d["started_at"]) if d.get("phase") == "RUNNING" else None
        n = await cleanup.delete_old_scans(self.svc.db, datetime.now(UTC), start)
        if n:
            await self.svc.logger.log("INFO", self.name, "old_scans_deleted", f"Deleted {n} old scan records")
        return n

    async def chain_cycle(self) -> dict[str, int]:
        """Resolve stored on-chain discovery events (rate limited) into discovery-queue entries."""
        if self.svc.chain_events is None:
            return {}
        return await self.svc.chain_events.process_pending(limit=20)

    async def discovery_watch(self, now: datetime) -> list[dict[str, Any]]:
        """Alert once when a discovery source goes down, once when it is back."""
        dh = self.svc.discovery_health
        if dh is None:
            return []
        if self.svc.chain_events is not None:
            with contextlib.suppress(Exception):
                await self.svc.chain_events.backlog()
            if self._last_chain_prune is None or now - self._last_chain_prune > timedelta(hours=1):
                self._last_chain_prune = now
                with contextlib.suppress(Exception):
                    await self.svc.chain_events.prune(now)
        alerts = dh.alerts(now)
        for a in alerts:
            if a["state"] == "down":
                msg = f"Discovery source {a['source']} is down (since {a['since']}){': ' + a['last_error'] if a.get('last_error') else ''}"
                await self.svc.logger.risk_event("DISCOVERY_SOURCE_DOWN", "WARNING", msg, None, a)
                self.notify(f"⚠️ {msg}")
            else:
                await self.svc.logger.log("INFO", self.name, "discovery_source_restored", f"Discovery source {a['source']} is back", a)
                self.notify(f"✅ Discovery source {a['source']} is back")
        return alerts

    async def exit_route_check(self, mint: str, size_usd: float) -> dict[str, Any]:
        """Executable-sell check before a DEX entry: quote the buy, then quote selling what it would buy."""
        cfg = self.cfg
        sol = await self.get_sol_price()
        lamports = int(size_usd / sol * LAMPORTS_PER_SOL)
        buy_out = sell_out = None
        try:
            q = await self.svc.jupiter.quote(SOL_MINT, mint, lamports, cfg.max_slippage_bps)
            buy_out = int(q.get("outAmount") or 0) or None
        except Exception:  # noqa: BLE001 - no buy route
            buy_out = None
        if buy_out:
            try:
                q2 = await self.svc.jupiter.quote(mint, SOL_MINT, buy_out, cfg.max_slippage_bps)
                sell_out = int(q2.get("outAmount") or 0) or None
            except Exception:  # noqa: BLE001 - no sell route
                sell_out = None
        return {**market_validation.round_trip(lamports, buy_out, sell_out), "buy_out_raw": buy_out}

    async def _funds_cycle(self) -> None:
        """Detect deposits and settle in-flight withdrawals. Idle (no RPC calls) until a wallet exists."""
        if self.svc.funds is not None:
            await self.svc.funds.housekeeping()

    async def _scheduled_scan(self) -> None:
        if self.scan_paused:
            return
        await self.scan_cycle()

    async def pause_scan(self) -> None:
        self.scan_paused = True
        await self.svc.logger.log("INFO", self.name, "scan_paused", "Automatic scanning paused by user")

    async def resume_scan(self) -> None:
        self.scan_paused = False
        await self.svc.logger.log("INFO", self.name, "scan_resumed", "Automatic scanning resumed by user")

    async def stop(self) -> None:
        self._stopping.set()
        await self.calls.reader.stop()
        await self.copy.watcher.stop()
        await self.svc.pumpportal.stop()
        if self.svc.chain_logs is not None:
            await self.svc.chain_logs.stop()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._tasks = []
        for a in self.agents:
            a.stats.status = AgentStatus.STOPPED
        with contextlib.suppress(Exception):
            await self.svc.logger.log("INFO", self.name, "supervisor_stopped", "Supervisor stopped (graceful shutdown)")

    async def _loop(self, name: str, fn, interval) -> None:  # noqa: ANN001
        backoff = 1.0
        while not self._stopping.is_set():
            try:
                await fn()
                backoff = 1.0
                self.heartbeat()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # never let a loop die
                self.stats.errors += 1
                self.stats.last_error = f"{name}: {type(e).__name__}: {e}"[:500]
                log.exception("supervisor loop %s failed", name)
                with contextlib.suppress(Exception):
                    await self.svc.logger.log("ERROR", self.name, f"{name}_loop_error", self.stats.last_error)
                backoff = min(backoff * 2, 60)
            delay = interval() if callable(interval) else interval
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=delay if backoff == 1.0 else max(delay, backoff))
            except TimeoutError:
                pass

    # ------------------------------------------------------------------ recovery
    async def reconcile(self) -> None:
        """Crash recovery: resolve orders left PENDING/SUBMITTED and positions left CLOSING."""
        confirmed: list[int] = []  # logged after the session closes (one SQLite writer at a time)
        async with self.svc.db.session() as s:
            pending = list((await s.execute(select(Order).where(Order.status.in_(("PENDING", "SUBMITTED"))))).scalars())
            for o in pending:
                txs = list((await s.execute(select(Transaction).where(Transaction.order_id == o.id))).scalars())
                if o.mode == "PAPER" or not txs:
                    # paper orders are atomic; a PENDING order with no tx never reached the chain
                    o.status = "FAILED"
                    o.error = (o.error or "") + " | interrupted before completion (recovered on restart)"
                    continue
                if self.live_broker is None:
                    o.error = "awaiting live reconciliation (wallet not authorized)"
                    continue
                st = None
                with contextlib.suppress(Exception):
                    st = await self.svc.rpc.signature_status(txs[-1].signature)
                if st and not st.get("err") and st.get("confirmationStatus") in ("confirmed", "finalized"):
                    o.error = "confirmed on-chain after restart — MANUAL REVIEW: verify position record"
                    confirmed.append(o.id)
                elif st and st.get("err"):
                    o.status = "FAILED"
                    txs[-1].status = "FAILED"
            closing = list((await s.execute(select(Position).where(Position.status == "CLOSING"))).scalars())
            for p in closing:
                unresolved = (await s.execute(select(Order.id).where(Order.position_id == p.id, Order.side == "SELL",
                                                                     Order.status == "SUBMITTED"))).first()
                if unresolved is None:
                    p.status = "OPEN"  # no sell can have landed: the exit is re-attempted by the monitor
                # else: a sell is in flight with an unknown outcome -> resolve_pending_exits() decides, never a second sell
        for oid in confirmed:
            await self.svc.logger.risk_event("ORDER_RECONCILE", "CRITICAL", f"Order {oid} confirmed after restart; review position", data={"order_id": oid})
        if pending or closing:
            await self.svc.logger.log("WARNING", self.name, "reconcile", f"Recovered {len(pending)} orders and {len(closing)} closing positions")

    async def _restore_live(self) -> None:
        st = self.svc.settings
        try:
            if not st.live_trading_enabled:
                raise RuntimeError("LIVE_TRADING_ENABLED is false")
            await self._init_live_broker()
            await self._live_preflight()
        except Exception as e:
            # Keep an initialised broker (if the wallet loaded) so existing LIVE positions can still
            # be exited, but no new entries happen until a human re-authorizes.
            await self.svc.config.set_runtime(live_authorized=False)
            reason = f"LIVE mode could not be restored after restart: {e}. Re-authorization required."
            self.svc.risk.halt(reason)
            await self.svc.config.set_runtime(halted=True, halt_reason=reason)
            await self.svc.logger.risk_event("LIVE_RESTORE_FAILED", "CRITICAL", reason)

    # ------------------------------------------------------------------ market helpers
    async def get_sol_price(self) -> float:
        now = datetime.now(UTC)
        if self.sol_price and self.sol_price_at and (now - self.sol_price_at).total_seconds() < 30:
            return self.sol_price
        self.sol_price = await self.svc.jupiter.sol_price()
        self.sol_price_at = now
        return self.sol_price

    async def cash_usd(self, mode: str) -> float:
        if mode == "LIVE":
            if not self.live_broker:
                return 0.0
            lamports = await self.live_broker.sol_balance()
            reserve = int(self.cfg.min_sol_reserve * LAMPORTS_PER_SOL)
            self.live_cash_usd = max(0, lamports - reserve) / LAMPORTS_PER_SOL * await self.get_sol_price()
            return self.live_cash_usd
        async with self.svc.db.session() as s:
            return (await paper_account(s, self.cfg.paper_starting_balance_usd)).cash_usd

    # ------------------------------------------------------------------ scan pipeline
    async def scan_cycle(self) -> dict[str, Any]:
        async with self._pipeline_lock:
            cfg = self.cfg
            now = datetime.now(UTC)
            snipe = cfg.strategy == Strategy.SNIPE
            cutoff = now - timedelta(minutes=strategy_params(cfg)["reprocess_minutes"])
            async with self.svc.db.session() as s:
                recent = set((await s.execute(select(Token.mint).where(Token.last_processed_at >= cutoff))).scalars())
                held = set((await s.execute(select(Token.mint).join(Position, Position.token_id == Token.id).where(Position.status != "CLOSED"))).scalars())
                pend = set((await s.execute(select(Token.mint).join(TradeProposal, TradeProposal.token_id == Token.id).where(TradeProposal.status == "PENDING"))).scalars())
                watch = list((await s.execute(select(Token.mint).join(Opportunity, Opportunity.token_id == Token.id)
                                              .where(Opportunity.state == State.WATCHLIST.value, Opportunity.created_at >= now - timedelta(hours=3))
                                              .distinct().limit(20))).scalars())
                scalp_targets: dict[str, float] = {}
                if cfg.scalp_enabled and not snipe:  # SNIPE re-enters through its own short cooldown
                    mode_val = b.mode if (b := self.execution_broker(Source.DEX)) else cfg.mode.value
                    closed_wins = list((await s.execute(
                        select(Position, Token.mint)
                        .join(Token, Token.id == Position.token_id)
                        .where(
                            Position.mode == mode_val,
                            Position.status == "CLOSED",
                            Position.closed_at >= now - timedelta(hours=3),
                            Position.exit_reason.in_(("TRAILING_STOP", "TAKE_PROFIT")),
                            Position.realized_pnl_usd > 0,
                        )
                        .order_by(Position.closed_at.desc())
                        .limit(30)
                    )).all())
                    win_counts: dict[str, int] = {}
                    for _, m in closed_wins:
                        win_counts[m] = win_counts.get(m, 0) + 1
                    for pos, m in closed_wins:
                        if m in held or m in pend or win_counts.get(m, 0) > cfg.scalp_max_reentries:
                            continue
                        if m not in scalp_targets:
                            scalp_targets[m] = max(pos.high_water_price_usd or 0.0, pos.last_price_usd or 0.0, pos.entry_price_usd)
                reentry_watch: list[str] = []
                if snipe:  # tokens we traded recently stay on the watch list for the re-entry engine
                    reentry_watch = list((await s.execute(
                        select(Token.mint).join(Position, Position.token_id == Token.id)
                        .where(Position.strategy == Strategy.SNIPE.value, Position.status == "CLOSED",
                               Position.closed_at >= now - timedelta(hours=cfg.snipe_token_window_hours))
                        .distinct().limit(20))).scalars())
            pinned = self.pinned_mints() if snipe else set()
            self.armed = {m: a for m, a in self.armed.items() if snipe and cfg.entry_confirm_enabled
                          and (now - a.armed_at).total_seconds() <= cfg.entry_confirm_seconds * 1.5}
            skip = (recent - set(scalp_targets) - pinned - set(self.armed)) | held | pend
            backlog: list[str] = []
            if snipe and self.svc.scout.queue is not None and cfg.discovery_backlog_per_scan:
                with contextlib.suppress(Exception):  # graduated tokens / new pools from the queue that were never evaluated
                    backlog = [m for m in await self.svc.scout.queue.dex_backlog(now, cfg.discovery_queue_max_age_minutes,
                                                                                 cfg.discovery_backlog_per_scan) if m not in held and m not in pend]
            extra = list(dict.fromkeys([*self.armed, *pinned, *(self._pools_due(cfg, now) if snipe else []), *watch, *scalp_targets.keys(), *reentry_watch, *backlog]))
            try:
                cands = await self.svc.scout.scan(cfg, skip, extra_mints=extra)
            except Exception as e:
                if not snipe:
                    raise
                # DEX discovery is down: the DEX profiles skip this scan, the on-chain launch profile still runs
                cands = []
                await self.svc.logger.log("WARNING", "SCOUT", "dex_discovery_failed", f"DEX discovery unavailable this scan: {type(e).__name__}: {e}"[:300])
            else:
                before = self.mood.reading.mood
                now_mood = self.mood.update([c.market.price_change_h1 for c in cands], cfg)
                if now_mood.mood != before:
                    await self.svc.logger.log("INFO", self.name, "market_mood", f"Market mood {before.value} → {now_mood.mood.value}: {now_mood.reason}",
                                              now_mood.to_dict())
            summary = {"candidates": len(cands), "passed": 0, "rejected": 0, "review": 0, "opportunities": 0, "entries": 0}
            if not cfg.sources.dex.enabled:  # still scanned: the market mood comes from these coins
                for c in cands:
                    if c.mint in pinned:
                        self._pin_note(c.mint, "blocked", "the DEX coins source is switched off")
                cands = []
            if self.svc.scout.queue is not None and cands:
                with contextlib.suppress(Exception):
                    await self.svc.scout.queue.mark([c.mint for c in cands], "EVALUATED")
                    got = {c.mint for c in cands}
                    await self.svc.scout.queue.no_market_data([m for m in backlog if m not in got])
            for c in cands:
                if self._stopping.is_set():
                    break
                try:
                    res = await self.process_candidate(c, scalp_ref_price=scalp_targets.get(c.mint))
                    for k in ("passed", "rejected", "review", "opportunities", "entries"):
                        summary[k] += res.get(k, 0)
                except Exception as e:
                    await self.svc.logger.log("ERROR", self.name, "pipeline_error", f"{c.symbol or c.mint[:8]}: {type(e).__name__}: {e}")
            # simple styles judge Pump.fun coins with the same rules as every other coin, in the scan above
            if (snipe and not simple_style(cfg) and SnipeProfile.PUMP_FUN_EARLY_LAUNCH in cfg.snipe_profiles and cfg.sources.pumpfun.enabled
                    and not self._stopping.is_set()):
                try:
                    res = await self.launch_cycle()
                    for k in ("passed", "rejected", "opportunities", "entries"):
                        summary[k] += res.get(k, 0)
                    summary["launches_evaluated"] = res.get("evaluated", 0)
                except Exception as e:
                    await self.svc.logger.log("ERROR", self.name, "pipeline_error", f"launch cycle: {type(e).__name__}: {e}")
            self.scan_count += 1
            self.last_scan_at = datetime.now(UTC)
            self.stats.tasks_completed += 1
            self.stats.last_activity = self.last_scan_at
            await self.svc.logger.log("INFO", "SCOUT", "scan_complete",
                                      f"Scan #{self.scan_count}: {summary['candidates']} candidates, {summary['passed']} passed filter, "
                                      f"{summary['opportunities']} opportunities, {summary['entries']} entries", summary)
            return summary

    async def _persist_candidate(self, c: Candidate) -> tuple[int, int, int]:
        """Upsert token, insert snapshot, create opportunity. Returns (token_id, snapshot_id, opp_id)."""
        async with self._token_lock, self.svc.db.session() as s:
            tok = (await s.execute(select(Token).where(Token.mint == c.mint))).scalars().first()
            if tok is None:
                tok = Token(mint=c.mint, discovery_source=c.discovery_source)
                s.add(tok)
            tok.symbol, tok.name = c.symbol or tok.symbol, c.name or tok.name
            tok.pair_address, tok.dex_id, tok.pair_created_at = c.market.pair_address, c.market.dex_id, c.market.pair_created_at
            tok.last_seen_at = tok.last_processed_at = datetime.now(UTC)
            await s.flush()
            m = c.market
            snap = MarketSnapshot(token_id=tok.id, source=m.source, price_usd=m.price_usd, liquidity_usd=m.liquidity_usd,
                                  market_cap_usd=m.market_cap_usd, fdv_usd=m.fdv_usd, volume_m5=m.volume_m5, volume_h1=m.volume_h1,
                                  volume_h24=m.volume_h24, buys_m5=m.buys_m5, sells_m5=m.sells_m5, buys_h1=m.buys_h1, sells_h1=m.sells_h1,
                                  buys_h24=m.buys_h24, sells_h24=m.sells_h24, price_change_m5=m.price_change_m5,
                                  price_change_h1=m.price_change_h1, price_change_h24=m.price_change_h24)
            s.add(snap)
            await s.flush()
            opp = await lifecycle.create(s, tok.id, "SCOUT", {"source": c.discovery_source, "signals": c.signals, "price_usd": m.price_usd})
            return tok.id, snap.id, opp.id

    async def process_candidate(self, c: Candidate, scalp_ref_price: float | None = None) -> dict[str, int]:
        cfg = self.cfg
        out = {"passed": 0, "rejected": 0, "review": 0, "opportunities": 0, "entries": 0}
        token_id, snap_id, opp_id = await self._persist_candidate(c)

        # ---- FILTER ----
        sec = await self.svc.filter.check(c, cfg.filters)
        snipe = cfg.strategy == Strategy.SNIPE
        simple = simple_style(cfg)
        profile: SnipeProfile | None = None
        snipe_blockers: list[str] = []
        is_pinned = snipe and not simple and c.mint in self.pinned_mints()
        if simple:  # الكابتن معتمد / انتش واجري: one short list of rules for every coin, whatever its source or age
            snipe_blockers = simple_filters(c, sec, cfg)
        elif snipe:
            profile, why = classify_dex_profile(c, cfg, pinned=is_pinned)
            # a coin we already sniped is scalped (chart, pullback, bounce), not sniped again; without a chart it could never re-enter
            again = (profile in (None, SnipeProfile.NEW_POOL) and cfg.scalp_enabled and (c.market.dex_id or "").lower() != "pumpfun"
                     and await self._sniped_before(token_id))
            if again:
                profile = SnipeProfile.DEX_SCALPING
            snipe_blockers = (dex_profile_filters(profile, c, sec, cfg, pinned=is_pinned or again) if profile
                              else [f"no SNIPE profile: {why}"])
            self._watch_pool(c, profile, snipe_blockers, cfg)
            if is_pinned and snipe_blockers:
                if (c.market.dex_id or "").lower() == "pumpfun":
                    self._pin_note(c.mint, "watching", "still on the Pump.fun bonding curve: judged by the on-chain launch rules")
                else:
                    self._pin_note(c.mint, "rejected", "; ".join(snipe_blockers[:3]))
        async with self.svc.db.session() as s:
            chk = SecurityCheck(token_id=token_id, verdict=sec.verdict.value, reasons=sec.reasons, risk_indicators=sec.risk_indicators,
                                verified_facts=sec.verified_facts, unavailable=sec.unavailable, sources=sec.sources)
            s.add(chk)
            await s.flush()
            snap = await s.get(MarketSnapshot, snap_id)
            if snap is not None:
                snap.holder_count = sec.holder_count
            tok = await s.get(Token, token_id)
            if tok is not None and sec.verified_facts.get("decimals") is not None:
                tok.decimals = int(sec.verified_facts["decimals"])
            opp = await s.get(Opportunity, opp_id)
            opp.security_check_id = chk.id
            if snipe:
                # SNIPE only needs to be able to get out; the normal verdict is kept for the record
                to = State.FILTER_REJECTED if snipe_blockers else State.FILTER_PASSED
                await lifecycle.transition(s, opp, to, "FILTER", {"strategy": "SNIPE", "profile": profile, "standard_verdict": sec.verdict.value,
                                                                  "exit_blockers": snipe_blockers, "reasons": sec.reasons[:10]})
            else:
                to = {Verdict.PASS: State.FILTER_PASSED, Verdict.REJECT: State.FILTER_REJECTED, Verdict.REVIEW: State.FILTER_REVIEW}[sec.verdict]
                await lifecycle.transition(s, opp, to, "FILTER", {"reasons": sec.reasons[:10]})
        label = c.symbol or c.mint[:8]
        tag = simple.value if simple else profile  # what the log calls the rules that judged the coin
        if snipe:
            if snipe_blockers:
                out["rejected"] += 1
                await self.svc.logger.log("INFO", "FILTER", "snipe_reject", f"{label}: SNIPE{f' {tag}' if tag else ''} skip — {'; '.join(snipe_blockers[:4])}",
                                          {"mint": c.mint, "reasons": snipe_blockers, "profile": profile})
                return out
        elif sec.verdict != Verdict.PASS:
            out["rejected" if sec.verdict == Verdict.REJECT else "review"] += 1
            await self.svc.logger.log("INFO", "FILTER", f"token_{sec.verdict.value.lower()}", f"{label}: {sec.verdict.value} — {'; '.join(sec.reasons[:3])}",
                                      {"mint": c.mint, "reasons": sec.reasons})
            return out
        out["passed"] += 1
        if snipe:
            await self.svc.logger.log("INFO", "FILTER", "snipe_pass", f"{label}: {tag}: real token, exit looks possible (standard verdict {sec.verdict.value})",
                                      {"mint": c.mint, "profile": profile})
        else:
            await self.svc.logger.log("INFO", "FILTER", "token_pass", f"{label}: PASS (no rejection rule fired on available data)", {"mint": c.mint})

        # ---- ANALYST ----
        async with self.svc.db.session() as s:
            hist = list((await s.execute(select(MarketSnapshot.holder_count).where(MarketSnapshot.token_id == token_id, MarketSnapshot.holder_count.is_not(None))
                                         .order_by(MarketSnapshot.created_at).limit(50))).scalars())
        ana = await self.svc.analyst.analyse(c, sec, cfg, hist)
        snipe_ta: dict[str, Any] | None = None
        if simple:  # no chart, no dip to wait for: only the rule about coins traded before
            sig_ok, sig_msg = await self._simple_reentry(token_id, cfg)
        elif snipe:
            new_pool = profile == SnipeProfile.NEW_POOL  # order flow only: no chart exists yet
            sig_ok, sig_msg = (True, "") if new_pool else flow_precheck(profile, c, cfg)
            if sig_ok:
                snipe_ta = None if new_pool else await self._technicals(c)
                sig_ok, sig_msg = dex_profile_signal(profile, c, cfg, snipe_ta)
            stage, rmsg, first = await self._reentry_check(token_id, c, ana.score, snipe_ta)
            if stage != ReentryStage.READY:
                sig_ok, sig_msg = False, f"re-entry {stage.value}: {rmsg}" + ("" if sig_ok else f" | {sig_msg}")
            elif not first:
                sig_msg = f"{sig_msg} | {rmsg}"
            if sig_ok:
                await self._lab_record(c, profile)
            if cfg.entry_confirm_enabled and c.market.price_usd and (sig_ok or c.mint in self.armed):
                go, tmsg = self._confirm_entry(c.mint, c.market.price_usd, profile, sig_ok)
                if sig_ok:
                    sig_ok, sig_msg = go, f"{tmsg} | {sig_msg}"
        async with self.svc.db.session() as s:
            ar = AnalysisResult(token_id=token_id, snapshot_id=snap_id, score=ana.score, tier=ana.tier.value, confidence=ana.confidence,
                                factors={f.name: f.model_dump() for f in ana.factors}, explanation=ana.explanation, warnings=ana.warnings,
                                ai_review=ana.ai_review)
            s.add(ar)
            await s.flush()
            opp = await s.get(Opportunity, opp_id)
            opp.analysis_id, opp.score, opp.tier = ar.id, ana.score, ana.tier.value
            await lifecycle.transition(s, opp, State.ANALYZED, "ANALYST", {"score": ana.score, "confidence": ana.confidence})
            if snipe:
                to = State.OPPORTUNITY if sig_ok else State.SCORE_REJECTED
                await lifecycle.transition(s, opp, to, "ANALYST", {"strategy": "SNIPE", "profile": profile, "signal": sig_msg, "tier": ana.tier.value})
            else:
                to = {Tier.REJECT: State.SCORE_REJECTED, Tier.WATCHLIST: State.WATCHLIST}.get(ana.tier, State.OPPORTUNITY)
                await lifecycle.transition(s, opp, to, "ANALYST", {"tier": ana.tier.value})
        await self.svc.logger.log("INFO", "ANALYST", "token_scored", f"{label}: {ana.explanation}", {"mint": c.mint, "score": ana.score, "tier": ana.tier.value})
        if snipe:
            await self.svc.logger.log("INFO", "ANALYST", "snipe_signal" if sig_ok else "snipe_no_signal", f"{label}: {tag}: {sig_msg}",
                                      {"mint": c.mint, "profile": profile})
            if not sig_ok:
                if is_pinned:
                    self._pin_note(c.mint, "waiting", sig_msg)
                return out
            self._entry_reason[c.mint] = f"{tag}: {sig_msg}"
            out["opportunities"] += 1
            entered = await self.evaluate_and_enter(opp_id, token_id, c, sec, ana, profile=profile, entry_issues=[])
            out["entries"] += 1 if entered else 0
            if entered:
                await self._lab_entered(c.mint)
            if is_pinned:
                self._pin_note(c.mint, "bought" if entered else "blocked",
                               sig_msg if entered else "setup found, but the risk check or execution said no (see the event log)")
            return out
        if ana.tier not in (Tier.OPPORTUNITY, Tier.HIGH_PRIORITY):
            return out
        ta = await self._technicals(c)
        if scalp_ref_price is not None:
            ok, reason = is_scalp_bounce_ready(c, scalp_ref_price, cfg, ta=ta)
            if not ok:
                await self.svc.logger.log("INFO", "RISK", "scalp_waiting", f"{label}: {reason}", {"mint": c.mint})
                return out
            await self.svc.logger.log("INFO", "RISK", "scalp_reentry", f"{label}: {reason}", {"mint": c.mint})
        elif ta and ta.get("signal") in ("DOWNTREND", "AT_RESISTANCE") and float(ta.get("bounce_score") or 50) < 42:
            await self.svc.logger.log("INFO", "ANALYST", "ta_filtered", f"{label}: skipped entry — {ta['signal']} ({ta.get('summary')})", {"mint": c.mint})
            return out
        out["opportunities"] += 1
        entered = await self.evaluate_and_enter(opp_id, token_id, c, sec, ana)
        out["entries"] += 1 if entered else 0
        return out

    async def _simple_reentry(self, token_id: int, cfg: TradingConfig) -> tuple[bool, str]:
        """A simple style buys a coin again after a winning trade (short cooldown), never within a day of a losing one."""
        broker = self.execution_broker(Source.DEX)
        mode = broker.mode if broker else cfg.mode.value
        since = await self.paper_since() if mode == "PAPER" else None
        async with self.svc.db.session() as s:
            q = select(Position).where(Position.token_id == token_id, Position.mode == mode, Position.status == "CLOSED",
                                       Position.exit_reason.not_in(IGNORED_EXITS))
            if since is not None:
                q = q.where(Position.created_at >= since)
            last = (await s.execute(q.order_by(Position.closed_at.desc()).limit(1))).scalars().first()
        if last is None or last.closed_at is None:
            return True, "first trade on this coin"
        won = (last.realized_pnl_usd or 0) > 0
        closed = last.closed_at if last.closed_at.tzinfo else last.closed_at.replace(tzinfo=UTC)
        mins = (datetime.now(UTC) - closed).total_seconds() / 60
        wait = cfg.scalp_reentry_cooldown_minutes if won else SIMPLE_LOSS_BLOCK_MINUTES
        if mins < wait:
            return False, f"last trade on this coin {'won' if won else 'lost'} {mins:.0f} min ago: not again for {wait:g} min"
        return True, "again after a win" if won else "a day after a loss"

    async def _sniped_before(self, token_id: int) -> bool:
        broker = self.execution_broker(Source.DEX)
        async with self.svc.db.session() as s:
            return (await s.execute(select(Position.id).where(
                Position.token_id == token_id, Position.strategy == Strategy.SNIPE.value, Position.status == "CLOSED",
                Position.mode == (broker.mode if broker else self.cfg.mode.value),
                Position.closed_at >= datetime.now(UTC) - timedelta(hours=self.cfg.snipe_token_window_hours)).limit(1))).first() is not None

    MAX_POOLS_WATCHED = 200
    MAX_POOLS_PER_SCAN = 10

    def _watch_pool(self, c: Candidate, profile: SnipeProfile | None, blockers: list[str], cfg: TradingConfig) -> None:
        """Discovery offers a pool once. Keep the ones that are only too young, or that pass the filters without a signal yet."""
        age = c.age_minutes
        if profile == SnipeProfile.NEW_POOL and age is not None and (age < cfg.new_pool_min_age_minutes or not blockers):
            self.pool_watch[c.mint] = datetime.now(UTC) - timedelta(minutes=age)
            while len(self.pool_watch) > self.MAX_POOLS_WATCHED:
                self.pool_watch.pop(next(iter(self.pool_watch)))
        else:
            self.pool_watch.pop(c.mint, None)

    def _pools_due(self, cfg: TradingConfig, now: datetime) -> list[str]:
        """Watched pools inside the age window, newest first."""
        def age(at: datetime) -> float:
            return (now - at).total_seconds() / 60

        self.pool_watch = {m: at for m, at in self.pool_watch.items() if age(at) <= cfg.new_pool_max_age_minutes}
        due = [m for m, at in self.pool_watch.items() if age(at) >= cfg.new_pool_min_age_minutes]
        return sorted(due, key=self.pool_watch.__getitem__, reverse=True)[:self.MAX_POOLS_PER_SCAN]

    def _confirm_entry(self, mint: str, price: float, profile: SnipeProfile | None, sig_ok: bool = True) -> tuple[bool, str]:
        now = datetime.now(UTC)
        a = self.armed.get(mint)
        if a is None:
            self.armed[mint] = entry_timing.ArmedEntry.start(price, now)
            return False, "signal found, waiting for a better entry"
        stage, msg = entry_timing.step(a, price, now, self.cfg, profile)
        if stage == "DROP" or (stage == "GO" and sig_ok):  # a good dip without its signal stays armed until the time is up
            self.armed.pop(mint, None)
        return stage == "GO", msg if stage != "DROP" else f"setup dropped: {msg}"

    async def _lab_record(self, c: Candidate, profile: SnipeProfile | None) -> None:
        with contextlib.suppress(Exception):  # observation only: never in the way of trading
            await self.lab.record(c.mint, c.symbol, str(profile), c.market.price_usd)

    async def _lab_entered(self, mint: str) -> None:
        with contextlib.suppress(Exception):
            await self.lab.mark_entered(mint)

    async def _last_look(self, c: Candidate, profile: SnipeProfile) -> str | None:
        """Fresh pair data right before the order (a scan can take a while). Returns a reason not to buy."""
        pair = (await self.svc.dex.pairs_for_mints([c.mint])).get(c.mint)
        fresh = parse_pair(pair) if pair else None
        if fresh is None or not fresh.price_usd or not c.market.price_usd:
            return "fresh price unavailable right before the order"
        move = (fresh.price_usd / c.market.price_usd - 1) * 100
        if abs(move) > self.MAX_MOVE_BEFORE_BUY_PCT:
            return f"price moved {move:+.1f}% since the decision"
        c.market = fresh
        if profile != SnipeProfile.NEW_POOL:
            ok, msg = flow_precheck(profile, c, self.cfg)
            if not ok:
                return f"signal gone right before the order: {msg}"
        return None

    async def _technicals(self, c: Candidate) -> dict[str, Any] | None:
        """1-minute candles (GeckoTerminal) → RSI / EMA / support-resistance verdict. None if unavailable."""
        if not (c.market.pair_address and c.market.price_usd):
            return None
        with contextlib.suppress(Exception):
            candles = await self.svc.gecko.ohlcv(c.market.pair_address, timeframe="minute", aggregate=1, limit=60)
            if len(candles) >= 5:
                return analyze_technicals(candles, c.market.price_usd, c.market.buys_m5, c.market.sells_m5)
        return None

    async def _reentry_check(self, token_id: int, c: Candidate, score: float | None,
                             ta: dict[str, Any] | None) -> tuple[ReentryStage, str, bool]:
        """Re-entry engine over this token's SNIPE history in the window (state lives in the positions table).
        Returns (stage, reason, is_first_trade)."""
        cfg = self.cfg
        now = datetime.now(UTC)
        broker = self.execution_broker(Source.DEX)
        mode = broker.mode if broker else cfg.mode.value
        async with self.svc.db.session() as s:
            rows = (await s.execute(
                select(Position, Opportunity.score).outerjoin(Opportunity, Opportunity.id == Position.opportunity_id)
                .where(Position.token_id == token_id, Position.strategy == Strategy.SNIPE.value, Position.mode == mode,
                       Position.created_at >= now - timedelta(hours=cfg.snipe_token_window_hours))
                .order_by(Position.created_at.desc()))).all()
        if any(p.status != "CLOSED" for p, _ in rows):
            return ReentryStage.BLOCKED, "already holding this token", False
        hist = [ClosedTrade(closed_at=_aware(p.closed_at), exit_reason=p.exit_reason or "", pnl_usd=p.realized_pnl_usd or 0.0,
                            exit_price=p.exit_price_usd, peak_price=p.high_water_price_usd, entry_liquidity_usd=p.entry_liquidity_usd,
                            entry_score=sc) for p, sc in rows if p.closed_at is not None]
        hist.sort(key=lambda t: t.closed_at, reverse=True)
        m = c.market
        view = ReentryView(price=m.price_usd, liquidity_usd=m.liquidity_usd, buys_m5=m.buys_m5, sells_m5=m.sells_m5,
                           change_m5=m.price_change_m5, score=score, ta=ta)
        stage, msg = reentry_decision(hist, view, cfg, now)
        return stage, msg, not any(t.exit_reason not in IGNORED_EXITS for t in hist)

    # ------------------------------------------------------------------ PUMP_FUN_EARLY_LAUNCH
    async def launch_cycle(self) -> dict[str, int]:
        """Snapshot new Pump.fun launches, then evaluate the ones whose observation window is over."""
        cfg = self.cfg
        out = {"passed": 0, "rejected": 0, "opportunities": 0, "entries": 0, "evaluated": 0}
        chain = self.svc.pumpfun
        if chain is None:
            return out
        now = datetime.now(UTC)
        queue = self.svc.scout.queue
        self.launches.max_tracked = cfg.launch_max_tracked
        if queue is not None:
            # launches from the persistent queue: after a restart (seen before it), and every cycle for launches found on-chain
            first = not self._launches_restored
            self._launches_restored = True
            with contextlib.suppress(Exception):
                n = self.launches.restore(await queue.launches(now, cfg.early_max_age_minutes, cfg.launch_max_tracked), now)
                if n and first:
                    await self.svc.logger.log("INFO", self.name, "launches_restored", f"{n} launches restored from the discovery queue")
        self.launches.ingest(self.svc.pumpportal.recent_events(limit=250), now, cfg.early_max_age_minutes)
        self.launches.sync_pinned({e["mint"]: e.get("symbol") for e in self.pinned_entries()}, now)  # coins you picked, whatever their age
        for t in self.launches.need_snapshot(cfg.early_max_new_per_scan):
            t.attempts += 1
            try:
                curve = await chain.curve(t.mint)
            except Exception as e:
                t.notes.append(f"curve read failed: {type(e).__name__}")
                curve = None
            if curve is None or curve.price_sol is None or curve.complete:
                if t.attempts >= 3 or (curve is not None and curve.complete):
                    t.done = True  # no readable curve (or already migrated): not an early-launch candidate
                continue
            t.snapshot_price_sol, t.snapshot_at = curve.price_sol, now
            self.launch_stats["snapshots"] += 1
        for t in self.launches.ready(now, cfg, cfg.early_max_new_per_scan):
            if self._stopping.is_set():
                break
            try:
                res = await self.process_launch(t)
            except Exception as e:
                await self.svc.logger.log("ERROR", self.name, "pipeline_error", f"launch {t.symbol or t.mint[:8]}: {type(e).__name__}: {e}")
                continue
            out["evaluated"] += 1
            for k in ("passed", "rejected", "opportunities", "entries"):
                out[k] += res.get(k, 0)
        self.launch_stats["tracked"] = len(self.launches.launches)
        self.launch_stats["evaluated"] += out["evaluated"]
        if queue is not None:
            with contextlib.suppress(Exception):
                await queue.save_launch_state(self.launches.state())
        return out

    async def _observe_launch(self, t: TrackedLaunch, sol_usd: float, size_usd: float,
                              roll_snapshot: bool = False) -> tuple[LaunchObservation | None, str | None]:
        """Curve first (1 RPC read); trades and holders (dozens of reads) only if the curve checks pass.
        Momentum always covers about one observation window: a scan evaluation (roll_snapshot) moves the snapshot to the
        current price, so a launch re-checked minutes or hours later is not judged on its whole climb since first sighting."""
        chain = self.svc.pumpfun
        cfg = self.cfg
        now = datetime.now(UTC)
        try:
            curve = await chain.curve(t.mint)
        except Exception as e:
            return None, f"curve read failed: {type(e).__name__}: {e}"[:160]
        if curve is None:
            return None, "bonding-curve account not found"
        creator = curve.creator or t.creator_hint
        base_px, base_at = t.snapshot_price_sol, t.snapshot_at
        if (base_at is not None and (now - base_at).total_seconds() < cfg.early_observation_seconds
                and t.prev_snapshot_at is not None and t.prev_snapshot_price_sol):
            base_px, base_at = t.prev_snapshot_price_sol, t.prev_snapshot_at  # re-check right after an evaluation (approval)
        momentum = (curve.price_sol / base_px - 1) * 100 if (base_px and curve.price_sol) else None
        observed = (now - base_at).total_seconds() if base_at else 0.0
        if roll_snapshot and curve.price_sol and not curve.complete:
            t.prev_snapshot_price_sol, t.prev_snapshot_at = t.snapshot_price_sol, t.snapshot_at
            t.snapshot_price_sol, t.snapshot_at = curve.price_sol, now
        quick = LaunchObservation(mint=t.mint, curve=curve, flow=None, holders=None, creator=creator,
                                  age_minutes=(now - t.seen_at).total_seconds() / 60, momentum_pct=momentum, observed_seconds=observed,
                                  sol_price_usd=sol_usd, activity_checked=False)
        if curve_issues(quick, cfg, size_usd, t.pinned)[0]:
            return quick, None
        errors: list[str] = []
        flow = holders = None
        try:
            flow = await chain.flow(curve, creator, cfg.early_tx_sample)
        except Exception as e:
            errors.append(f"trade history unavailable ({type(e).__name__})")
        try:
            holders = await chain.holders(t.mint, curve, creator)
        except Exception as e:
            errors.append(f"holder data unavailable ({type(e).__name__})")
        if flow is not None and flow.reaches_launch and flow.first_block_time:
            age = (now - datetime.fromtimestamp(flow.first_block_time, UTC)).total_seconds() / 60
        else:
            age = (now - t.seen_at).total_seconds() / 60
        return LaunchObservation(mint=t.mint, curve=curve, flow=flow, holders=holders, creator=creator, age_minutes=age,
                                 momentum_pct=momentum, observed_seconds=observed, sol_price_usd=sol_usd, errors=errors), None

    @staticmethod
    def _launch_candidate(t: TrackedLaunch, obs: LaunchObservation) -> Candidate:
        now = datetime.now(UTC)
        created = t.seen_at
        if obs.flow is not None and obs.flow.reaches_launch and obs.flow.first_block_time:
            created = datetime.fromtimestamp(obs.flow.first_block_time, UTC)
        price = obs.price_usd
        md = MarketData(source="pumpfun_curve", fetched_at=now, price_usd=price,
                        liquidity_usd=obs.curve.real_sol * obs.sol_price_usd,
                        market_cap_usd=price * obs.curve.token_total_supply / 10**6 if price else None,
                        pair_created_at=created, pair_address=obs.curve.address, dex_id="pumpfun", quote_symbol="SOL")
        return Candidate(mint=t.mint, symbol=t.symbol, name=t.name, discovery_source="pumpportal_create", market=md, signals=["early_launch"])

    async def _launch_issues(self, t: TrackedLaunch, size_usd: float,
                             roll_snapshot: bool = False) -> tuple[list[str], str, Candidate | None, SecurityReport | None]:
        """All PUMP_FUN_EARLY_LAUNCH rules: on-chain observation + mint/freeze authority + price cross-check."""
        cfg = self.cfg
        sol = await self.get_sol_price()
        obs, err = await self._observe_launch(t, sol, size_usd, roll_snapshot)
        if obs is None:
            return [err or "observation failed"], "", None, None
        issues, summary = evaluate_launch(obs, cfg, size_usd, t.pinned)
        c = self._launch_candidate(t, obs)
        sec = await self.svc.filter.check(c, cfg.filters)
        f = sec.verified_facts or {}
        if "freeze_authority" not in f or f.get("freeze_authority"):
            issues.append("freeze authority active or unverified")
        if "mint_authority" not in f or f.get("mint_authority"):
            issues.append("mint authority active or unverified")
        if (f.get("transfer_fee_pct") or 0) > 0:
            issues.append(f"transfer fee {f['transfer_fee_pct']}%")
        if f.get("restrictive_extensions"):
            issues.append(f"restrictive Token-2022 extensions: {', '.join(f['restrictive_extensions'])}")
        mkt = (await self._fetch_prices([t.mint])).get(t.mint)
        if mkt and c.market.price_usd and abs(c.market.price_usd / mkt - 1) > 0.5:
            issues.append(f"curve price ${c.market.price_usd:.3g} disagrees with market price ${mkt:.3g} (data inconsistent)")
        return issues, summary, c, sec

    async def process_launch(self, t: TrackedLaunch) -> dict[str, int]:
        cfg = self.cfg
        out = {"passed": 0, "rejected": 0, "opportunities": 0, "entries": 0}
        now = datetime.now(UTC)
        label = t.symbol or t.mint[:8]
        t.last_eval_at = now
        t.evaluations += 1
        async with self.svc.db.session() as s:
            tok = (await s.execute(select(Token).where(Token.mint == t.mint))).scalars().first()
            if tok is not None:
                traded = (await s.execute(select(func.count(Position.id)).where(Position.token_id == tok.id))).scalar_one()
                pending = (await s.execute(select(func.count(TradeProposal.id)).where(TradeProposal.token_id == tok.id,
                                                                                      TradeProposal.status == "PENDING"))).scalar_one()
                if traded or pending:
                    t.done = True  # one early-launch trade per token; later trades go through the DEX profiles + re-entry engine
                    return out
        broker = self.execution_broker(Source.PUMPFUN)
        pf, _ = await self._portfolio(broker.mode if broker else cfg.mode.value)
        sp = strategy_params(cfg, Strategy.SNIPE, SnipeProfile.PUMP_FUN_EARLY_LAUNCH)
        size = max(1.0, position_cap_usd(pf, sp, source_config(cfg, Source.PUMPFUN)) or 0.0)
        issues, summary, c, sec = await self._launch_issues(t, size, roll_snapshot=True)
        if c is None or sec is None:
            out["rejected"] += 1
            if t.evaluations >= 3 and not t.pinned:
                t.done = True
            if t.pinned:
                self._pin_note(t.mint, "waiting", "on the bonding curve: " + "; ".join(issues[:3]))
            await self.svc.logger.log("INFO", "FILTER", "snipe_reject", f"{label}: PUMP_FUN_EARLY_LAUNCH skip — {'; '.join(issues[:3])}",
                                      {"mint": t.mint, "profile": SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value, "reasons": issues})
            return out
        token_id, snap_id, opp_id = await self._persist_candidate(c)
        async with self.svc.db.session() as s:
            chk = SecurityCheck(token_id=token_id, verdict=sec.verdict.value, reasons=sec.reasons, risk_indicators=sec.risk_indicators,
                                verified_facts=sec.verified_facts, unavailable=sec.unavailable, sources=sec.sources)
            s.add(chk)
            await s.flush()
            tok = await s.get(Token, token_id)
            if tok is not None and sec.verified_facts.get("decimals") is not None:
                tok.decimals = int(sec.verified_facts["decimals"])
            opp = await s.get(Opportunity, opp_id)
            opp.security_check_id = chk.id
            await lifecycle.transition(s, opp, State.FILTER_REJECTED if issues else State.FILTER_PASSED, "FILTER",
                                       {"strategy": "SNIPE", "profile": SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value, "launch_issues": issues[:12],
                                        "summary": summary})
        if issues:
            out["rejected"] += 1
            if is_terminal(issues):
                t.done = True
            if t.pinned:
                self._pin_note(t.mint, "rejected" if is_terminal(issues) else "waiting", "on the bonding curve: " + "; ".join(issues[:3]))
            await self.svc.logger.log("INFO", "FILTER", "snipe_reject", f"{label}: PUMP_FUN_EARLY_LAUNCH skip — {'; '.join(issues[:4])}",
                                      {"mint": t.mint, "profile": SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value, "reasons": issues})
            return out
        out["passed"] += 1
        self.launch_stats["qualified"] += 1
        ana = await self.svc.analyst.analyse(c, sec, cfg, [])
        async with self.svc.db.session() as s:
            ar = AnalysisResult(token_id=token_id, snapshot_id=snap_id, score=ana.score, tier=ana.tier.value, confidence=ana.confidence,
                                factors={f.name: f.model_dump() for f in ana.factors}, explanation=ana.explanation, warnings=ana.warnings,
                                ai_review=ana.ai_review)
            s.add(ar)
            await s.flush()
            opp = await s.get(Opportunity, opp_id)
            opp.analysis_id, opp.score, opp.tier = ar.id, ana.score, ana.tier.value
            await lifecycle.transition(s, opp, State.ANALYZED, "ANALYST", {"score": ana.score})
            await lifecycle.transition(s, opp, State.OPPORTUNITY, "ANALYST", {"profile": SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value, "signal": summary})
        await self.svc.logger.log("INFO", "ANALYST", "snipe_signal", f"{label}: PUMP_FUN_EARLY_LAUNCH: {summary}",
                                  {"mint": t.mint, "profile": SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value})
        self._entry_reason[t.mint] = f"PUMP_FUN_EARLY_LAUNCH: {summary}"
        await self._lab_record(c, SnipeProfile.PUMP_FUN_EARLY_LAUNCH)
        out["opportunities"] += 1
        entered = await self.evaluate_and_enter(opp_id, token_id, c, sec, ana, profile=SnipeProfile.PUMP_FUN_EARLY_LAUNCH, entry_issues=[])
        if entered:
            t.done = True
            out["entries"] += 1
            await self._lab_entered(t.mint)
        if t.pinned:
            self._pin_note(t.mint, "bought" if entered else "blocked",
                           f"on the bonding curve: {summary}" if entered else "setup found, but the risk check or execution said no (see the event log)")
        return out

    # ------------------------------------------------------------------ risk + execution
    async def paper_since(self) -> datetime | None:
        """Creation time of the active paper account: paper history before it belongs to an older account."""
        async with self.svc.db.session() as s:
            acc = (await s.execute(select(PaperAccount).where(PaperAccount.active.is_(True)).order_by(PaperAccount.id.desc()))).scalars().first()
            return _aware(acc.created_at) if acc is not None else None

    async def _portfolio(self, mode: str):  # noqa: ANN202
        cash = await self.cash_usd(mode)
        since = await self.paper_since() if mode == "PAPER" else None
        if self.sol_price is None:
            with contextlib.suppress(Exception):  # still unknown: limits written in SOL refuse the entry
                await self.get_sol_price()
        async with self.svc.db.session() as s:
            return await portfolio_state(
                s, mode, cash, strategy_params(self.cfg)["cooldown_minutes"],
                scalp_enabled=self.cfg.scalp_enabled,
                scalp_cooldown_minutes=self.cfg.scalp_reentry_cooldown_minutes,
                scalp_max_reentries=self.cfg.scalp_max_reentries,
                since=since, streak_since=self.streak_since(), sol_price_usd=self.sol_price,
            )

    async def signal_candidate(self, mint: str) -> tuple[Candidate, bool]:
        """Fresh market data of a coin someone else picked, and whether it is still on the Pump.fun curve."""
        pair = (await self.svc.dex.pairs_for_mints([mint])).get(mint)
        base = (pair or {}).get("baseToken") or {}
        curve = await self.svc.pumpfun.curve(mint) if self.svc.pumpfun is not None else None
        if curve is not None and curve.price_sol is not None and not curve.complete:
            sol = await self.get_sol_price()
            price = curve.price_sol * sol
            md = MarketData(source="pumpfun_curve", fetched_at=datetime.now(UTC), price_usd=price, liquidity_usd=curve.real_sol * sol,
                            market_cap_usd=price * curve.token_total_supply / 10**6, pair_address=curve.address, dex_id="pumpfun", quote_symbol="SOL")
        elif pair is not None:
            md = parse_pair(pair, datetime.now(UTC))
        else:
            raise ValueError("no market found for this coin")
        if not md.price_usd:
            raise ValueError("price unknown")
        return Candidate(mint=mint, symbol=base.get("symbol"), name=base.get("name"), discovery_source="signal", market=md, signals=[]), md.source == "pumpfun_curve"

    async def buy_signal(self, mint: str, source: Source, why: str, ref: dict[str, str] | None = None) -> str:
        """Buy a coin someone else picked, if it passes the safety checks and the limits. Returns what happened, in words."""
        if self.svc.risk.halted:
            return f"skipped: buying is stopped ({self.svc.risk.halt_reason})"
        broker = self.execution_broker(source)
        mode = broker.mode if broker else self.cfg.mode.value
        since = await self.paper_since() if mode == "PAPER" else None
        async with self.svc.db.session() as s:
            tok = (await s.execute(select(Token).where(Token.mint == mint))).scalars().first()
            owner = await claimed_by(s, tok.id, mode, since) if tok else None
            asked = tok is not None and (await s.execute(select(TradeProposal.id).where(TradeProposal.token_id == tok.id,
                                                                                        TradeProposal.status == "PENDING").limit(1))).first()
        if owner:  # its own source included: channels repeat a coin they already called
            return f"skipped: already bought by {LABELS[owner]}"
        if asked:
            return "skipped: a buy of this coin is already waiting"
        try:
            c, on_curve = await self.signal_candidate(mint)
        except ValueError as e:
            return f"skipped: {e}"
        cfg = self.cfg
        c.signals = [source.value]
        sec = await self.svc.filter.check(c, cfg.filters)
        ana = await self.svc.analyst.analyse(c, sec, cfg, [])
        token_id, snap_id, opp_id = await self._persist_candidate(c)
        async with self.svc.db.session() as s:
            chk = SecurityCheck(token_id=token_id, verdict=sec.verdict.value, reasons=sec.reasons, risk_indicators=sec.risk_indicators,
                                verified_facts=sec.verified_facts, unavailable=sec.unavailable, sources=sec.sources)
            ar = AnalysisResult(token_id=token_id, snapshot_id=snap_id, score=ana.score, tier=ana.tier.value, confidence=ana.confidence,
                                factors={f.name: f.model_dump() for f in ana.factors}, explanation=ana.explanation, warnings=ana.warnings,
                                ai_review=ana.ai_review)
            s.add_all([chk, ar])
            await s.flush()
            tok = await s.get(Token, token_id)
            if sec.verified_facts.get("decimals") is not None:
                tok.decimals = int(sec.verified_facts["decimals"])
            opp = await s.get(Opportunity, opp_id)
            opp.security_check_id, opp.analysis_id, opp.score, opp.tier = chk.id, ar.id, ana.score, ana.tier.value
            await lifecycle.transition(s, opp, State.FILTER_PASSED, "FILTER", {"source": source.value, "standard_verdict": sec.verdict.value})
            await lifecycle.transition(s, opp, State.ANALYZED, "ANALYST", {"score": ana.score})
            await lifecycle.transition(s, opp, State.OPPORTUNITY, "SCOUT", {"source": source.value, "signal": why[:300]})
        self._entry_reason[mint] = why
        # a coin on the curve needs the launch profile: its liquidity is read from the curve while the trade is open
        profile = SnipeProfile.PUMP_FUN_EARLY_LAUNCH if on_curve and cfg.strategy == Strategy.SNIPE else None
        if await self.evaluate_and_enter(opp_id, token_id, c, sec, ana, profile=profile, entry_issues=[], source=source, ref=ref):
            return "bought"
        async with self.svc.db.session() as s:
            state = (await s.get(Opportunity, opp_id)).state
            last = (await s.execute(select(LifecycleEvent.detail).where(LifecycleEvent.opportunity_id == opp_id)
                                    .order_by(LifecycleEvent.id.desc()).limit(1))).scalar() or {}
        if state == State.AWAITING_APPROVAL.value:
            return "waiting for your approval"
        self._entry_reason.pop(mint, None)
        found = last.get("reasons") or [last.get("reason") or last.get("error") or "not bought (see the event log)"]
        return f"skipped: {'; '.join(str(x) for x in found[:3])}"

    async def evaluate_and_enter(self, opp_id: int, token_id: int, c: Candidate, sec: SecurityReport, ana: AnalysisReport,
                                 profile: SnipeProfile | None = None, entry_issues: list[str] | None = None,
                                 source: Source | None = None, ref: dict[str, str] | None = None) -> bool:
        """`ref`: what the trade was copied from, kept on the position."""
        async with self._entry_lock:
            return await self._evaluate_and_enter(opp_id, token_id, c, sec, ana, profile, entry_issues, source, ref)

    async def _evaluate_and_enter(self, opp_id: int, token_id: int, c: Candidate, sec: SecurityReport, ana: AnalysisReport,
                                  profile: SnipeProfile | None, entry_issues: list[str] | None, source: Source | None,
                                  ref: dict[str, str] | None) -> bool:
        source = source or source_of(profile)
        cfg = source_config(self.cfg, source)
        broker = self.execution_broker(source)
        mode = broker.mode if broker else cfg.mode.value
        if mode == "PAPER" and self.demo_time_up():
            await self.svc.logger.log("INFO", self.name, "demo_no_entry", f"{c.symbol or c.mint[:8]}: demo time is up, no new entries")
            return False
        label = c.symbol or c.mint[:8]
        mood = self.mood.reading
        if cfg.mood_gate_enabled and mood.mood == Mood.COLD and not simple_style(cfg):
            why = f"market mood COLD ({mood.reason}): keeping cash"
            async with self.svc.db.session() as s:
                opp = await s.get(Opportunity, opp_id)
                await lifecycle.transition(s, opp, State.RISK_REJECTED, "RISK", {"reasons": [why]})
            await self.svc.logger.log("INFO", "RISK", "trade_rejected", f"{label}: {why}", {"mint": c.mint, "mood": mood.to_dict()})
            return False
        why_not = [] if simple_style(cfg) else source_issues(cfg, source, c.market)  # a simple style has its own coin limits
        since = await self.paper_since() if mode == "PAPER" else None
        async with self.svc.db.session() as s:
            taken = await claim_issue(s, token_id, mode, source, since, picked=c.mint in self.pinned_mints())
        if taken:
            why_not.append(taken)
        if why_not:
            return await self._refuse_entry(opp_id, c, "; ".join(why_not), {"source": source.value})
        pf, _ = await self._portfolio(mode)
        cfg = cap_buy(cfg, source, position_cap_usd(pf, strategy_params(cfg, profile=profile), cfg), pf.sol_price_usd)
        dec = self.svc.risk.approve_entry(c, sec, ana, pf, cfg, profile=profile, entry_issues=entry_issues, signal_only=source in SIGNAL_SOURCES)
        label = c.symbol or c.mint[:8]
        async with self.svc.db.session() as s:
            opp = await s.get(Opportunity, opp_id)
            if dec.status.value != "APPROVED":
                await lifecycle.transition(s, opp, State.RISK_REJECTED, "RISK", {"reasons": dec.reasons})
            else:
                await lifecycle.transition(s, opp, State.RISK_APPROVED, "RISK", {"size_usd": dec.size_usd})
        if dec.status.value != "APPROVED":
            await self.svc.logger.log("INFO", "RISK", "trade_rejected", f"{label}: risk rejected — {'; '.join(dec.reasons[:3])}", {"mint": c.mint, "checks": dec.checks})
            return False
        await self.svc.logger.log("INFO", "RISK", "trade_approved", f"{label}: risk approved, size ${dec.size_usd:.2f}", {"mint": c.mint, "checks": dec.checks})
        dex_snipe = profile is not None and profile != SnipeProfile.PUMP_FUN_EARLY_LAUNCH
        if dex_snipe and cfg.entry_confirm_enabled:
            try:
                why = await self._last_look(c, profile)
            except Exception as e:  # noqa: BLE001 - no fresh data: do not buy on old data
                why = f"fresh price unavailable ({type(e).__name__})"
            if why:
                return await self._refuse_entry(opp_id, c, why, {"profile": profile})
        if dex_snipe and (cfg.snipe_require_exit_route or cfg.max_quote_deviation_pct):
            try:
                rt = await self.exit_route_check(c.mint, dec.size_usd)
            except Exception as e:  # noqa: BLE001 - cannot verify the exit: do not enter
                rt = {"status": "check_failed", "executable_sell": None, "error": f"{type(e).__name__}: {e}"[:120]}
            if self.svc.scout.queue is not None:
                with contextlib.suppress(Exception):
                    await self.svc.scout.queue.save_validation({c.mint: {"exit_route": rt}})
            gap = self._quote_gap_pct(rt, dec.size_usd, c, sec)
            if cfg.max_quote_deviation_pct and gap is not None and abs(gap) > cfg.max_quote_deviation_pct:
                return await self._refuse_entry(opp_id, c, f"real price is {gap:+.1f}% vs the displayed one (limit ±{cfg.max_quote_deviation_pct:g}%): "
                                                "stale or fast-moving price", {"profile": profile, "exit_route": rt})
            if cfg.snipe_require_exit_route and rt.get("status") != "ok":
                why = {"no_sell_route": "no executable sell route (Jupiter cannot quote selling this size)",
                       "no_buy_route": "no executable buy route", "check_failed": "exit route could not be verified"}.get(rt["status"], rt["status"])
                return await self._refuse_entry(opp_id, c, why, {"profile": profile, "exit_route": rt})

        if not cfg.autonomous or broker is None:
            why = "autonomous execution disabled" if not cfg.autonomous else "no authorized broker for LIVE mode"
            async with self.svc.db.session() as s:
                opp = await s.get(Opportunity, opp_id)
                await lifecycle.transition(s, opp, State.NOT_EXECUTED, "SUPERVISOR", {"reason": why})
            await self.svc.logger.log("INFO", self.name, "not_executed", f"{label}: approved but not executed ({why})")
            return False

        async with self.svc.db.session() as s:
            prop = TradeProposal(opportunity_id=opp_id, token_id=token_id, side="BUY", mode=broker.mode, size_usd=dec.size_usd, reason="ENTRY",
                                 status="PENDING", risk_decision={**dec.model_dump(mode="json"), "source": source.value, "ref": ref})
            s.add(prop)
            if cfg.mode == TradingMode.APPROVAL:
                prop.expires_at = datetime.now(UTC) + timedelta(seconds=cfg.proposal_ttl_seconds)
                opp = await s.get(Opportunity, opp_id)
                await lifecycle.transition(s, opp, State.AWAITING_APPROVAL, "SUPERVISOR", {"expires_in_s": cfg.proposal_ttl_seconds})
            await s.flush()
            prop_id = prop.id
        if cfg.mode == TradingMode.APPROVAL:
            await self.svc.logger.log("INFO", self.name, "proposal_created", f"{label}: trade proposal #{prop_id} awaiting your approval (${dec.size_usd:.2f})", {"proposal_id": prop_id})
            self.notify(f"📝 <b>صفقة مستنية موافقتك: {html.escape(label)}</b> [{profile or cfg.strategy} · {broker.mode}]\n"
                        f"الحجم ${dec.size_usd:,.2f} · الطلب ينتهي بعد {cfg.proposal_ttl_seconds // 60} دقيقة",
                        [[("✅ موافق", f"prop:{prop_id}:yes"), ("❌ ارفض", f"prop:{prop_id}:no")]])
            return False
        return await self._execute_entry(prop_id, c, by="SUPERVISOR")

    async def _refuse_entry(self, opp_id: int, c: Candidate, why: str, data: dict[str, Any]) -> bool:
        async with self.svc.db.session() as s:
            opp = await s.get(Opportunity, opp_id)
            await lifecycle.transition(s, opp, State.RISK_REJECTED, "RISK", {"reasons": [why], **data})
        await self.svc.logger.log("INFO", "RISK", "trade_rejected", f"{c.symbol or c.mint[:8]}: {why}", {"mint": c.mint, **data})
        return False

    def _quote_gap_pct(self, rt: dict[str, Any], size_usd: float, c: Candidate, sec: SecurityReport) -> float | None:
        """Executable buy price vs the displayed price. Far below it usually means the coin is already dumping."""
        out, dec = rt.get("buy_out_raw"), (sec.verified_facts or {}).get("decimals")
        if not out or dec is None or not c.market.price_usd:
            return None
        return (size_usd / (out / 10 ** int(dec)) / c.market.price_usd - 1) * 100

    async def _safety_pass(self, prop_id: int, c: Candidate, by: str, source: Source) -> bool:
        """The always-on safety checks (engine/safety.py), with data read now. A failure closes the proposal and is logged."""
        async with self.svc.db.session() as s:
            size = (await s.get(TradeProposal, prop_id)).size_usd or 0.0
        try:
            res = await self.svc.safety.check(c, size, source_config(self.cfg, source), await self.get_sol_price())
        except Exception as e:  # noqa: BLE001 - no SOL price: nothing can be sized or checked
            res = SafetyResult([f"SOL price unavailable ({type(e).__name__})"])
        if res.ok:
            return True
        async with self.svc.db.session() as s:
            prop = await s.get(TradeProposal, prop_id)
            if prop.status != "PENDING":
                return False  # expired or already decided while the checks were running
            prop.status, prop.decided_at, prop.decided_by = "RISK_REJECTED", datetime.now(UTC), "SAFETY"
            opp = await s.get(Opportunity, prop.opportunity_id) if prop.opportunity_id else None
            if opp is not None:
                await lifecycle.transition(s, opp, State.RISK_REJECTED, "SAFETY", {"reasons": res.issues, **res.facts})
        self.safety_skips[c.mint] = res.issues
        while len(self.safety_skips) > 200:
            self.safety_skips.pop(next(iter(self.safety_skips)))
        self._entry_reason.pop(c.mint, None)
        await self.svc.logger.log("INFO", "RISK", "safety_skip", f"{c.symbol or c.mint[:8]}: skipped by the safety checks: {'; '.join(res.issues)}",
                                  {"mint": c.mint, "reasons": res.issues, "by": by, **res.facts})
        return False

    def _buy_abort(self, mode: str, source: Source) -> str | None:
        """Asked before every buy attempt, so a stop or a mode change also stops the retries."""
        if self.svc.risk.halted:
            return f"halted: {self.svc.risk.halt_reason}"
        rules = rules_for(self.cfg, source)
        if rules is not None and not rules.enabled:
            return f"source switched off: {LABELS[source]}"
        now = self.execution_broker(source)
        return None if now is not None and now.mode == mode else "trading mode changed"

    async def _execute_entry(self, prop_id: int, c: Candidate, by: str) -> bool:
        """One buy per coin at a time: a second one (another source, a manual buy) is refused while the first is running."""
        busy = c.mint in self._buying
        if not busy:
            self._buying.add(c.mint)
        try:
            return await self._enter(prop_id, c, by, busy)
        finally:
            if not busy:
                self._buying.discard(c.mint)

    async def _enter(self, prop_id: int, c: Candidate, by: str, busy: bool) -> bool:
        async with self.svc.db.session() as s:
            decision = (await s.get(TradeProposal, prop_id)).risk_decision or {}
        source = Source.MANUAL if decision.get("manual") else Source(decision.get("source") or source_of(decision.get("profile")))
        if not busy:
            self.safety_skips.pop(c.mint, None)
            if not self.svc.risk.halted and not await self._safety_pass(prop_id, c, by, source):
                return False
        # read after the safety checks: they take seconds, and the mode may have been changed meanwhile
        cfg = self.cfg
        broker = self.execution_broker(source)
        rules = rules_for(cfg, source)
        since = await self.paper_since()
        blocked, claimed = None, False
        async with self.svc.db.session() as s:
            prop = await s.get(TradeProposal, prop_id)
            if prop.status != "PENDING":
                return False  # expired, or decided by a second tap, while the checks were running
            opp = await s.get(Opportunity, prop.opportunity_id) if prop.opportunity_id else None
            tok = await s.get(Token, prop.token_id)
            # final gate: re-check halt + mode immediately before execution
            if self.svc.risk.halted:
                blocked = f"halted: {self.svc.risk.halt_reason}"
            elif broker is None or broker.mode != prop.mode:
                blocked = "trading mode/broker changed since proposal"
            elif tok.decimals is None:
                blocked = "token decimals unknown"
            elif rules is not None and not rules.enabled:
                blocked = f"source switched off: {LABELS[source]}"
            elif busy:
                blocked = "another buy of this coin is running"
            elif await is_held(s, tok.id, prop.mode):
                blocked = "already holding this token"
            else:
                since = since if prop.mode == "PAPER" else None
                blocked = await claim_issue(s, tok.id, prop.mode, source, since, picked=c.mint in self.pinned_mints())
            if blocked:
                prop.status, prop.decided_at = "RISK_REJECTED", datetime.now(UTC)
                if opp is not None and opp.state == State.AWAITING_APPROVAL.value:
                    await lifecycle.transition(s, opp, State.RISK_REJECTED, "SUPERVISOR", {"reason": blocked})
                elif opp is not None and opp.state == State.RISK_APPROVED.value:
                    await lifecycle.transition(s, opp, State.NOT_EXECUTED, "SUPERVISOR", {"reason": blocked})
            else:
                claimed = await claim(s, tok.id, prop.mode, source, since)  # committed with the approval, before the order
                prop.status = "APPROVED"
                prop.decided_at, prop.decided_by = datetime.now(UTC), by
                if opp is not None:
                    await lifecycle.transition(s, opp, State.EXECUTING, by, {"proposal_id": prop_id})
                size, token_id, decimals, mint = prop.size_usd, tok.id, tok.decimals, tok.mint
                strategy = (prop.risk_decision or {}).get("strategy") or Strategy.STANDARD.value
                profile = (prop.risk_decision or {}).get("profile")
                opp_id = opp.id if opp else None
        if blocked:
            # logged after the commit: the logger writes on its own connection
            await self.svc.logger.log("WARNING", self.name, "entry_blocked", f"{c.symbol}: entry blocked — {blocked}")
            return False
        try:
            sol = await self.get_sol_price()
        except Exception as e:
            fill, order_id = Fill(ok=False, side="BUY", error=f"SOL price unavailable: {e}"), None
        else:
            order_id, fill = await self.svc.executor.execute(broker, key=f"entry-proposal-{prop_id}", side="BUY", token_id=token_id, mint=mint,
                                                             decimals=decimals, cfg=cfg, sol_price=sol, mid_price=c.market.price_usd,
                                                             size_usd=size, proposal_id=prop_id,
                                                             abort=lambda: self._buy_abort(broker.mode, source))
        async with self.svc.db.session() as s:
            prop = await s.get(TradeProposal, prop_id)
            opp = await s.get(Opportunity, opp_id) if opp_id else None
            if not fill.ok:
                prop.status = "FAILED"
                if claimed and fill.tx_status != "SUBMITTED" and not fill.extra.get("needs_reconcile"):
                    await release(s, token_id, broker.mode)  # a buy with an unknown outcome keeps its claim
                if opp is not None:
                    await lifecycle.transition(s, opp, State.EXECUTION_FAILED, "EXECUTOR", {"error": fill.error, "order_id": order_id})
            else:
                price = c.market.price_usd or fill.fill_price_usd
                rules = exit_rules(cfg, strategy, profile)
                pos = Position(token_id=token_id, opportunity_id=opp_id, mode=broker.mode, status="OPEN", qty_raw=str(fill.filled_out_raw),
                               decimals=decimals, entry_price_usd=fill.fill_price_usd, cost_usd=fill.notional_usd, entry_fees_usd=fill.fee_usd,
                               last_price_usd=price, last_price_at=datetime.now(UTC), high_water_price_usd=fill.fill_price_usd,
                               stop_loss_price_usd=fill.fill_price_usd * (1 - rules["stop_loss_pct"] / 100) if rules.get("stop_loss_enabled", True) else 0.0,
                               take_profit_price_usd=fill.fill_price_usd * (1 + rules["target"] / 100) if rules["target"] else None,
                               exit_params=rules, tp_done=0,
                               strategy=strategy, profile=profile, source=source.value, source_ref=decision.get("ref"), entry_liquidity_usd=c.market.liquidity_usd)
                s.add(pos)
                await s.flush()
                if order_id:
                    o = await s.get(Order, order_id)
                    o.position_id = pos.id
                prop.status, prop.position_id = "EXECUTED", pos.id
                if broker.mode == "PAPER":
                    acc = await paper_account(s, cfg.paper_starting_balance_usd)
                    acc.cash_usd -= fill.notional_usd + fill.fee_usd
                if opp is not None:
                    await lifecycle.transition(s, opp, State.POSITION_OPEN, "EXECUTOR", {"position_id": pos.id, "order_id": order_id})
        if fill.ok:
            await self.svc.logger.log("INFO", "EXECUTOR", "position_opened",
                                      f"{c.symbol}: BUY ${fill.notional_usd:.2f} @ ${fill.fill_price_usd:.8g} ({broker.mode}{f', SNIPE {profile}' if strategy == 'SNIPE' else ''}), fee ${fill.fee_usd:.4f}, impact {fill.price_impact_pct or 0:.2f}%",
                                      {"order_id": order_id, "mode": broker.mode})
            self.exec_fail_streak = 0
            why = self._entry_reason.pop(c.mint, None)
            spx = strategy_params(cfg, strategy, profile)
            sl_txt = f"وقف الخسارة -{spx['stop_loss_pct']:g}%" if spx.get("stop_loss_enabled", True) else "وقف الخسارة: متوقف"
            self.notify(f"🟢 <b>شراء {html.escape(c.symbol or c.mint[:6])}</b> [{profile or strategy} · {broker.mode}]\n"
                        f"الحجم ${fill.notional_usd:,.2f} بسعر ${fill.fill_price_usd:.8g}\n"
                        f"هدف الربح +{spx['take_profit_pct']:g}% · {sl_txt}"
                        + (f"\nالسبب: {html.escape(why[:200])}" if why else ""))
        else:
            await self.svc.logger.log("WARNING", "EXECUTOR", "execution_failed", f"{c.symbol}: BUY failed — {fill.error}", {"order_id": order_id})
            # count only LIVE failures toward the halt breaker (paper price-impact declines are normal)
            if not fill.extra.get("duplicate") and broker.mode == "LIVE":
                self.exec_fail_streak += 1
            if self.exec_fail_streak >= self.MAX_EXEC_FAIL_STREAK:
                await self.kill_switch(f"{self.exec_fail_streak} consecutive execution failures ({broker.mode})", actor="SUPERVISOR", emergency=False)
        return fill.ok

    # ------------------------------------------------------------------ monitoring & exits
    async def _fetch_prices(self, mints: list[str]) -> dict[str, float]:
        prices: dict[str, float] = {}
        try:
            for m, v in (await asyncio.wait_for(self.svc.jupiter.prices(mints), self.EXIT_DATA_TIMEOUT_S)).items():
                prices[m] = float(v["usdPrice"])
        except Exception as e:
            await self.svc.logger.log("WARNING", self.name, "price_source_error", f"Jupiter price failed: {type(e).__name__}: {e}")
        missing = [m for m in mints if m not in prices]
        if missing:
            try:
                for m, pair in (await asyncio.wait_for(self.svc.dex.pairs_for_mints(missing), self.EXIT_DATA_TIMEOUT_S)).items():
                    p = parse_pair(pair).price_usd
                    if p:
                        prices[m] = p
            except Exception as e:
                await self.svc.logger.log("WARNING", self.name, "price_source_error", f"DexScreener price failed: {type(e).__name__}: {e}")
        return prices

    async def monitor_cycle(self) -> dict[str, Any]:
        async with self._monitor_lock:
            cfg = self.cfg
            now = datetime.now(UTC)
            async with self.svc.db.session() as s:
                opens = list((await s.execute(select(Position).where(Position.status == "OPEN"))).scalars())
            exits: list[tuple[int, str, float | None]] = []
            partials: list[tuple[int, float | None, float, int]] = []
            if opens:
                prices, (exec_px, liq) = await asyncio.gather(
                    self._fetch_prices(sorted({p.token.mint for p in opens})),
                    self._snipe_exit_data([p for p in opens if p.strategy == Strategy.SNIPE.value]))
                # Logged after the session closes: the logger writes on its own connection, and SQLite allows one writer, so
                # logging in here waited out the 30 s lock timeout, lost the entry and froze every stop meanwhile.
                stale: list[tuple[str, int]] = []
                activated: list[tuple[str, int]] = []
                async with self.svc.db.session() as s:
                    for p0 in opens:
                        p = await s.get(Position, p0.id)
                        mid = prices.get(p0.token.mint)
                        snipe_pos = p0.strategy == Strategy.SNIPE.value
                        # SNIPE stops run on the EXECUTABLE price (sell quote for our size, fees and slippage included)
                        price = exec_px.get(p0.id, mid) if snipe_pos else mid
                        if price is None:
                            since = self.price_fail_since.setdefault(p.id, now)
                            if (now - since).total_seconds() > cfg.stale_data_seconds:
                                stale.append((f"No price for {p0.token.symbol} for {(now - since).total_seconds():.0f}s — stops cannot be evaluated", p.id))
                            continue
                        self.price_fail_since.pop(p.id, None)
                        p.last_price_usd, p.last_price_at = mid or price, now
                        if p.exit_params is None:  # opened before exit rules were stored: fixed from here on
                            p.exit_params = exit_rules(cfg, p.strategy, p.profile)
                        upd = self.svc.risk.evaluate_position(PositionView(
                            id=p.id, entry_price=p.entry_price_usd, high_water=p.high_water_price_usd, stop_loss_price=p.stop_loss_price_usd,
                            take_profit_price=p.take_profit_price_usd, trailing_active=p.trailing_active,
                            trailing_stop_price=p.trailing_stop_price_usd, opened_at=_aware(p.created_at),
                            strategy=p.strategy or Strategy.STANDARD.value, profile=p.profile, entry_liquidity_usd=p.entry_liquidity_usd,
                            tp_done=p.tp_done or 0, exits=p.exit_params),
                            price, cfg, now, liquidity_usd=liq.get(p.id), volatility_pct=self._volatility(p.id, price) if snipe_pos else None)
                        if upd.trailing_active and not p.trailing_active:
                            activated.append((f"{p0.token.symbol}: trailing stop activated at ${price:.8g}", p.id))
                        p.high_water_price_usd, p.trailing_active, p.trailing_stop_price_usd = upd.high_water, upd.trailing_active, upd.trailing_stop_price
                        p.stop_loss_price_usd = upd.stop_loss_price
                        if upd.exit_reason:
                            exits.append((p.id, upd.exit_reason, mid or price))
                        elif upd.sell_share:
                            partials.append((p.id, mid or price, upd.sell_share, upd.tp_done))
            for pid, reason, price in exits:  # exits first: nothing may delay a stop
                await self.close_position(pid, reason, price)
            for pid, price, share, level in partials:
                await self.take_partial_profit(pid, price, share, level)
            if opens:
                for msg, pid in stale:
                    await self.svc.logger.risk_event("STALE_PRICE", "CRITICAL", msg, pid)
                for msg, pid in activated:
                    await self.svc.logger.log("INFO", "RISK", "trailing_activated", msg, {"position_id": pid})
            # circuit breakers on the active mode
            mode = (self.execution_broker() or self.svc.paper_broker).mode
            try:
                pf, extra = await self._portfolio(mode)
                reason = self.svc.risk.check_circuit_breakers(pf, cfg)
                if reason and not self.svc.risk.halted:
                    await self.kill_switch(reason, actor="RISK", emergency=False)
            except Exception as e:
                await self.svc.logger.log("WARNING", self.name, "portfolio_error", f"portfolio evaluation failed: {e}")
            self.monitor_count += 1
            self.last_monitor_at = now
            self.svc.risk.heartbeat()
            return {"open": len(opens), "exits": len(exits)}

    async def _snipe_exit_data(self, positions: list[Position]) -> tuple[dict[int, float], dict[int, float]]:
        """Executable price (sell quote for the whole position) and current pool liquidity per SNIPE position.
        A position missing here falls back to the mid price and skips the liquidity-collapse check (nothing invented)."""
        cfg = self.cfg
        exec_px: dict[int, float] = {}
        liq: dict[int, float] = {}
        if not positions:
            return exec_px, liq
        t = self.EXIT_DATA_TIMEOUT_S
        try:
            sol = await asyncio.wait_for(self.get_sol_price(), t)
        except Exception:
            return exec_px, liq
        # Everything below runs concurrently under one timeout each, so a slow API costs at most EXIT_DATA_TIMEOUT_S
        # per monitor cycle however many positions are open: nothing may delay a stop.
        curve_positions = [p for p in positions
                           if p.profile == SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value and self.svc.pumpfun is not None]
        curves: dict[int, Any] = {}

        async def executable(p: Position) -> None:
            qty = int(p.qty_raw)
            tokens = qty / 10**p.decimals
            try:
                q = await asyncio.wait_for(self.svc.jupiter.quote(p.token.mint, SOL_MINT, qty, cfg.max_slippage_bps), t)
                out = int(q["outAmount"])
            except Exception:
                return
            if p.mode == "PAPER":
                out = int(out * (1 - cfg.paper_extra_slippage_bps / 10_000))
            usd = (out - swap_cost_lamports(cfg, "SELL")) / LAMPORTS_PER_SOL * sol
            if tokens > 0 and usd > 0:
                exec_px[p.id] = usd / tokens

        async def curve(p: Position) -> None:
            try:
                curves[p.id] = await asyncio.wait_for(self.svc.pumpfun.curve(p.token.mint), t)
            except Exception:
                pass

        async def dex_pairs() -> dict[str, Any]:
            # every mint is asked for up front (one batched call), so a curve that turns out complete or unreadable
            # still gets pool liquidity without a second, sequential round trip
            try:
                return await asyncio.wait_for(self.svc.dex.pairs_for_mints(sorted({p.token.mint for p in positions})), t)
            except Exception:
                return {}

        *_, pairs = await asyncio.gather(*(executable(p) for p in positions), *(curve(p) for p in curve_positions), dex_pairs())
        for p in positions:
            c = curves.get(p.id)
            if c is not None and not c.complete:
                liq[p.id] = c.real_sol * sol
            elif p.token.mint in pairs:
                lv = parse_pair(pairs[p.token.mint]).liquidity_usd
                if lv is not None:
                    liq[p.id] = lv
        return exec_px, liq

    def _volatility(self, position_id: int, price: float) -> float | None:
        """Mean absolute move (%) between recent monitor checks; None until there are enough samples."""
        d = self._exec_prices.setdefault(position_id, deque(maxlen=12))
        d.append(price)
        if len(d) < 4:
            return None
        xs = list(d)
        return statistics.fmean(abs(b / a - 1) * 100 for a, b in zip(xs, xs[1:], strict=False) if a > 0)

    async def take_partial_profit(self, position_id: int, price: float | None, share: float, level: int) -> bool:
        """Sell `share` of what is left: take-profit levels up to number `level`."""
        async with self.svc.db.session() as s:
            p = await s.get(Position, position_id)
            if p is None or (p.tp_done or 0) >= level:
                return False
            if position_value(p) * min(share, 1 - share) < self.MIN_PARTIAL_USD:
                rules = p.exit_params or {}
                if rules.get("target") or level < len(rules.get("tp_levels") or []):
                    return False  # too small to split: a later level or the other exits handle it
                share = 1.0  # the last level and no other target: take the whole profit here
        if share >= 1:
            return await self.close_position(position_id, "TAKE_PROFIT", price)
        return await self.close_position(position_id, PARTIAL_REASON, price, share=share, level=level)

    async def copy_sell(self, position_id: int, share: float) -> bool:
        """The copied wallet sold: sell the same part. No take-profit level is used up and the stop stays where it is."""
        async with self.svc.db.session() as s:
            p = await s.get(Position, position_id)
            price, done = p.last_price_usd, p.tp_done or 0
        if share >= 1:
            return await self.close_position(position_id, COPIED_SELL, price)
        return await self.close_position(position_id, PARTIAL_REASON, price, share=share, level=done)

    async def close_position(self, position_id: int, reason: str, price: float | None = None, share: float = 1.0,
                             level: int = 0) -> bool:
        """Sell the position (share < 1: a partial profit, the rest stays open)."""
        cfg = self.cfg
        async with self.svc.db.session() as s:
            p = await s.get(Position, position_id)
            if p is None or p.status != "OPEN":
                return False
            broker = self.broker_for(p.mode)
            if broker is None:
                await self.svc.logger.risk_event("EXIT_BLOCKED", "CRITICAL", f"Cannot exit {p.token.symbol}: {p.mode} broker unavailable", p.id)
                return False
            p.status = "CLOSING"
            mint, decimals, qty, token_id, symbol = p.token.mint, p.decimals, int(p.qty_raw), p.token_id, p.token.symbol
            if share < 1:
                qty = int(qty * share)
            n_attempts = (await s.execute(select(Order.id).where(Order.position_id == p.id, Order.side == "SELL"))).all()
            s.add(TradeProposal(token_id=token_id, position_id=p.id, side="SELL", mode=p.mode, reason=reason, status="EXECUTED", decided_by="RISK",
                                decided_at=datetime.now(UTC), risk_decision={"tp_done": level} if share < 1 else {}))
        try:
            sol = await self.get_sol_price()
            order_id, fill = await self.svc.executor.execute(broker, key=f"exit-{position_id}-{len(n_attempts) + 1}", side="SELL", token_id=token_id,
                                                             mint=mint, decimals=decimals, cfg=cfg, sol_price=sol, mid_price=price, qty_raw=qty,
                                                             position_id=position_id)
        except Exception as e:
            order_id, fill = None, Fill(ok=False, side="SELL", error=f"{type(e).__name__}: {e}")
        if not fill.ok:
            unknown = fill.tx_status == "SUBMITTED" or bool(fill.extra.get("needs_reconcile"))
            async with self.svc.db.session() as s:
                p = await s.get(Position, position_id)
                if unknown:
                    # the sell may have landed: never send a second sell. Stays CLOSING until resolve_pending_exits() reads
                    # the signature (landed -> closed from the chain fill; failed/expired -> OPEN and the exit is retried).
                    await self.svc.logger.risk_event("EXIT_PENDING", "CRITICAL", f"{symbol}: {reason} exit sent but not confirmed "
                                                     f"({fill.error}); waiting for the signature, no second sell", p.id,
                                                     {"signature": fill.signature, "order_id": order_id})
                    return False
                p.status = "OPEN"  # provably not executed: retry next monitor cycle
                await self.svc.logger.risk_event("EXIT_FAILED", "WARNING", f"{symbol}: {reason} exit failed — {fill.error}; will retry", p.id)
            return False
        if share < 1:
            return await self._finish_partial(position_id, fill, order_id, level)
        return await self._finish_close(position_id, reason, fill, order_id)

    async def _finish_partial(self, position_id: int, fill: Fill, order_id: int | None, level: int) -> bool:
        """Book a partial sell: the position stays open with less quantity and a stop at break-even or better."""
        async with self.svc.db.session() as s:
            p = await s.get(Position, position_id)
            if p is None or p.status == "CLOSED":
                return False
            gross = fill.notional_usd or 0.0
            p.qty_raw = str(max(0, int(p.qty_raw) - int(fill.in_amount_raw)))
            took_profit = level > (p.tp_done or 0)  # else: a copied sell, which can be at a loss
            p.status, p.partial_at, p.tp_done = "OPEN", datetime.now(UTC), level
            p.partial_proceeds_usd = (p.partial_proceeds_usd or 0.0) + gross
            p.partial_fees_usd = (p.partial_fees_usd or 0.0) + fill.fee_usd
            if took_profit:
                p.stop_loss_price_usd = max(p.stop_loss_price_usd, p.entry_price_usd)
            if p.mode == "PAPER":
                acc = await paper_account(s, self.cfg.paper_starting_balance_usd)
                acc.cash_usd += gross - fill.fee_usd
            symbol, mint, mode = p.token.symbol, p.token.mint, p.mode
        self.notify(f"💰 <b>بيع جزء من {html.escape(symbol or mint[:6])}</b> [{mode}] بـ ${gross:,.2f}\nالباقي لسه مفتوح" + ("، ووقف الخسارة اتنقل لسعر الدخول." if took_profit else "."))
        await self.svc.logger.log("INFO", "EXECUTOR", "position_partial", f"{symbol}: " + (f"partial profit ${gross:.2f}, stop moved to break-even" if took_profit else f"sold a part for ${gross:.2f}, as the copied wallet did"),
                                  {"position_id": position_id, "order_id": order_id})
        return True

    async def _finish_close(self, position_id: int, reason: str, fill: Fill, order_id: int | None) -> bool:
        cfg = self.cfg
        async with self.svc.db.session() as s:
            p = await s.get(Position, position_id)
            if p is None or p.status == "CLOSED":
                return False
            mint, symbol = p.token.mint, p.token.symbol
            gross = fill.notional_usd or 0.0
            p.status, p.closed_at, p.exit_reason = "CLOSED", datetime.now(UTC), reason
            p.exit_price_usd = fill.fill_price_usd
            p.proceeds_usd, p.exit_fees_usd = gross + (p.partial_proceeds_usd or 0.0), fill.fee_usd + (p.partial_fees_usd or 0.0)
            p.realized_pnl_usd = p.proceeds_usd - p.exit_fees_usd - p.cost_usd - p.entry_fees_usd
            if p.mode == "PAPER":
                acc = await paper_account(s, cfg.paper_starting_balance_usd)
                acc.cash_usd += gross - fill.fee_usd
            if p.opportunity_id:
                opp = await s.get(Opportunity, p.opportunity_id)
                if opp is not None and opp.state == State.POSITION_OPEN.value:
                    await lifecycle.transition(s, opp, State.POSITION_CLOSED, "EXECUTOR", {"reason": reason, "pnl_usd": p.realized_pnl_usd})
            pnl = p.realized_pnl_usd
            cost, opened_at, pmode, pstrat = p.cost_usd, _aware(p.created_at), p.mode, p.profile or p.strategy
        self._exec_prices.pop(position_id, None)
        held = (datetime.now(UTC) - opened_at).total_seconds() / 60 if opened_at else 0
        reason_ar = exit_reason_ar(reason)
        self.notify(f"{'✅' if pnl > 0 else '🔴'} <b>بيع {html.escape(symbol or mint[:6])}</b> [{pstrat} · {pmode}]\n"
                    f"النتيجة {'+' if pnl >= 0 else '-'}${abs(pnl):,.2f} ({pnl / cost * 100 if cost else 0:+.1f}%) · {reason_ar} · بعد {held:.0f} دقيقة")
        kind = {"STOP_LOSS": "STOP_LOSS_HIT", "TAKE_PROFIT": "TAKE_PROFIT_HIT", "TRAILING_STOP": "TRAILING_STOP_HIT"}.get(reason)
        if kind:
            await self.svc.logger.risk_event(kind, "INFO", f"{symbol}: {reason} exit, P&L ${pnl:+.2f}", position_id, {"pnl_usd": pnl})
        await self.svc.logger.log("INFO", "EXECUTOR", "position_closed", f"{symbol}: SELL ({reason}) P&L ${pnl:+.2f}", {"position_id": position_id, "order_id": order_id})
        return True

    async def resolve_pending_exits(self) -> dict[str, int]:
        """LIVE exits whose sell was sent but not confirmed (position CLOSING, SELL order SUBMITTED): read the signature.
        Landed -> close from the on-chain fill. Failed / blockhash expired -> order FAILED, position OPEN (exit retried).
        Still unknown -> wait. A second sell is never sent while the first one's outcome is unknown."""
        out = {"closed": 0, "reopened": 0, "waiting": 0}
        async with self.svc.db.session() as s:
            rows = (await s.execute(select(Position.id, Order.id, Token.mint, Position.decimals)
                                    .join(Order, Order.position_id == Position.id).join(Token, Token.id == Position.token_id)
                                    .where(Position.status == "CLOSING", Order.side == "SELL", Order.status == "SUBMITTED"))).all()
        if not rows:
            return out
        broker = self.live_broker
        for pos_id, order_id, mint, decimals in rows:
            async with self.svc.db.session() as s:
                tx = (await s.execute(select(Transaction).where(Transaction.order_id == order_id).order_by(Transaction.id.desc()))).scalars().first()
                prop = (await s.execute(select(TradeProposal).where(TradeProposal.position_id == pos_id, TradeProposal.side == "SELL")
                                        .order_by(TradeProposal.id.desc()))).scalars().first()
            reason = (prop.reason if prop else None) or "EXIT"
            if tx is None or broker is None:
                out["waiting"] += 1  # no signature to check, or the live wallet is not loaded: manual review via reconcile log
                continue
            st = None
            with contextlib.suppress(Exception):
                st = await self.svc.rpc.signature_status(tx.signature)
            landed = bool(st) and not st.get("err") and st.get("confirmationStatus") in ("confirmed", "finalized")
            failed = bool(st) and bool(st.get("err"))
            expired = False
            if not st and tx.last_valid_block_height:
                with contextlib.suppress(Exception):
                    expired = await self.svc.rpc.get_block_height() > tx.last_valid_block_height
            if landed:
                try:
                    tok_delta, sol_delta, fee = await broker._fill_from_chain(tx.signature, mint)
                except Exception as e:  # noqa: BLE001
                    await self.svc.logger.risk_event("EXIT_PENDING", "CRITICAL", f"sell {tx.signature[:12]}… landed but the fill could not be read: {e}", pos_id)
                    out["waiting"] += 1
                    continue
                sol = await self.get_sol_price()
                gross = (sol_delta + fee) / LAMPORTS_PER_SOL * sol
                tokens = -tok_delta / 10 ** (decimals or 0)
                fill = Fill(ok=True, side="SELL", in_amount_raw=-tok_delta, filled_out_raw=sol_delta + fee, notional_usd=gross,
                            fill_price_usd=gross / tokens if tokens else None, fee_lamports=fee, fee_usd=fee / LAMPORTS_PER_SOL * sol,
                            signature=tx.signature, tx_status="CONFIRMED")
                async with self.svc.db.session() as s:
                    o = await s.get(Order, order_id)
                    o.status, o.error, o.fill_price_usd, o.notional_usd = "FILLED", None, fill.fill_price_usd, gross
                    t = await s.get(Transaction, tx.id)
                    t.status, t.confirmed_at = "CONFIRMED", datetime.now(UTC)
                if reason == PARTIAL_REASON:
                    await self._finish_partial(pos_id, fill, order_id, int((prop.risk_decision or {}).get("tp_done", 1)))
                else:
                    await self._finish_close(pos_id, reason, fill, order_id)
                out["closed"] += 1
            elif failed or expired:
                async with self.svc.db.session() as s:
                    o = await s.get(Order, order_id)
                    o.status, o.error = "FAILED", f"{'on-chain error' if failed else 'blockhash expired'} (resolved)"
                    t = await s.get(Transaction, tx.id)
                    t.status = "FAILED" if failed else "EXPIRED"
                    p = await s.get(Position, pos_id)
                    p.status = "OPEN"
                await self.svc.logger.risk_event("EXIT_FAILED", "WARNING", f"sell {tx.signature[:12]}… did not land; exit will be retried", pos_id)
                out["reopened"] += 1
            else:
                out["waiting"] += 1
        return out

    # ------------------------------------------------------------------ housekeeping
    async def housekeeping(self) -> None:
        now = datetime.now(UTC)
        with contextlib.suppress(Exception):
            await self.resolve_pending_exits()
        try:
            await self.finish_demo_if_due()
        except Exception as e:
            await self.svc.logger.log("WARNING", self.name, "demo_error", f"demo finish check failed: {type(e).__name__}: {e}")
        try:  # keeps SOL/USD fresh for the dashboard and exercises Jupiter health
            await self.get_sol_price()
        except Exception as e:
            await self.svc.logger.log("WARNING", self.name, "price_source_error", f"SOL price refresh failed: {e}")
        if self.svc.scout.queue is not None:
            with contextlib.suppress(Exception):
                await self.svc.scout.queue.expire(now, self.cfg.discovery_queue_max_age_minutes)
        with contextlib.suppress(Exception):
            await self.discovery_watch(now)
        # expire stale proposals
        async with self.svc.db.session() as s:
            props = list((await s.execute(select(TradeProposal).where(TradeProposal.status == "PENDING", TradeProposal.expires_at.is_not(None)))).scalars())
            for pr in props:
                if _aware(pr.expires_at) < now:
                    pr.status, pr.decided_at, pr.decided_by = "EXPIRED", now, "SUPERVISOR"
                    if pr.opportunity_id:
                        opp = await s.get(Opportunity, pr.opportunity_id)
                        if opp and opp.state == State.AWAITING_APPROVAL.value:
                            await lifecycle.transition(s, opp, State.EXPIRED, "SUPERVISOR", {"proposal_id": pr.id})
            # persist integration health
            for h in self.svc.health.items.values():
                row = (await s.execute(select(ApiIntegration).where(ApiIntegration.name == h.name))).scalars().first()
                if row is None:
                    row = ApiIntegration(name=h.name, status=h.status)
                    s.add(row)
                row.status, row.requires_credentials, row.configured = h.status, h.requires_credentials, h.configured
                row.last_ok_at, row.last_error_at, row.last_error = h.last_ok_at, h.last_error_at, h.last_error
                row.last_latency_ms, row.success_count, row.error_count = h.last_latency_ms, h.success_count, h.error_count
        # portfolio snapshot + metrics
        for mode in {"PAPER", (self.execution_broker() or self.svc.paper_broker).mode}:
            try:
                await self.snapshot_portfolio(mode)
            except Exception as e:
                await self.svc.logger.log("WARNING", self.name, "snapshot_error", f"{mode} snapshot failed: {e}")
        # agent liveness
        for a in self.agents:
            hb = a.stats.last_heartbeat
            if a is self.svc.scout and hb and (now - hb).total_seconds() > 3 * self.cfg.scan_interval_seconds + 120:
                await self.svc.logger.log("WARNING", self.name, "agent_stale", f"{a.name} heartbeat stale ({(now - hb).total_seconds():.0f}s)")
        self.heartbeat()

    async def snapshot_portfolio(self, mode: str) -> dict[str, Any]:
        cash = await self.cash_usd(mode)
        since = await self.paper_since() if mode == "PAPER" else None
        async with self.svc.db.session() as s:
            pf, extra = await portfolio_state(
                s, mode, cash, strategy_params(self.cfg)["cooldown_minutes"],
                scalp_enabled=self.cfg.scalp_enabled,
                scalp_cooldown_minutes=self.cfg.scalp_reentry_cooldown_minutes,
                scalp_max_reentries=self.cfg.scalp_max_reentries,
                since=since, streak_since=self.streak_since(), sol_price_usd=self.sol_price,
            )
            closed = list((await s.execute(select(Position).where(Position.mode == mode, Position.status == "CLOSED",
                                                                  *([Position.closed_at >= since] if since is not None else []))
                                           .order_by(Position.closed_at))).scalars())
            m = metrics_from_closed(closed)
            s.add(PortfolioSnapshot(mode=mode, cash_usd=cash, positions_value_usd=pf.exposure_usd, equity_usd=pf.equity_usd,
                                    realized_pnl_usd=m["realized_pnl_usd"], unrealized_pnl_usd=extra["unrealized_pnl_usd"], open_positions=pf.open_positions))
            row = (await s.execute(select(PerformanceMetric).where(PerformanceMetric.mode == mode, PerformanceMetric.period == "all"))).scalars().first()
            if row is None:
                s.add(PerformanceMetric(mode=mode, period="all", metrics=m))
            else:
                row.metrics = m
        return {"equity": pf.equity_usd}

    # ------------------------------------------------------------------ control actions
    async def kill_switch(self, reason: str, actor: str = "USER", emergency: bool = True) -> dict[str, Any]:
        self.svc.risk.halt(reason)
        await self.svc.config.set_runtime(halted=True, halt_reason=reason)
        await self.svc.logger.risk_event("KILL_SWITCH" if emergency else "TRADING_HALTED", "CRITICAL", f"{actor}: {reason}")
        self.notify(f"🛑 <b>التداول اتوقف</b> ({html.escape(actor)}): {html.escape(reason)}\nللرجوع: /resume")
        closed = 0
        if emergency and self.cfg.emergency_action == EmergencyAction.CLOSE_ALL:
            async with self.svc.db.session() as s:
                ids = list((await s.execute(select(Position.id).where(Position.status == "OPEN"))).scalars())
            for pid in ids:
                if await self.close_position(pid, "EMERGENCY"):
                    closed += 1
        return {"halted": True, "reason": reason, "closed_positions": closed}

    async def load_preset(self, name: str, actor: str = "USER") -> TradingConfig:
        """Load one of the user's presets (engine/presets.py). Open trades keep the exits they were opened with."""
        cfg = await load_preset(self.svc.config, self.svc.presets, name, actor)
        await self.svc.logger.log("WARNING", self.name, "preset_loaded", f"Preset {name} loaded by {actor} (PAPER)", {"preset": name})
        return cfg

    async def stop_buying(self, actor: str = "USER") -> dict[str, Any]:
        """Stop every new buy at once, whatever the source. Open positions stay open and keep their exits."""
        return await self.kill_switch("buying stopped", actor=actor, emergency=False)

    def streak_since(self) -> datetime | None:
        v = self.svc.config.runtime.get("streak_reset_at")
        try:
            return datetime.fromisoformat(v) if v else None
        except ValueError:
            return None

    async def resume(self, actor: str = "USER") -> None:
        self.svc.risk.resume()
        await self.svc.config.set_runtime(halted=False, halt_reason=None, streak_reset_at=datetime.now(UTC).isoformat())
        await self.svc.logger.log("WARNING", self.name, "trading_resumed", f"Trading resumed by {actor}")

    async def set_mode(self, mode: TradingMode, actor: str = "USER") -> TradingConfig:
        if mode == TradingMode.LIVE:
            raise ValueError("use authorize_live() to enable LIVE mode")
        cfg = await self.svc.config.update_trading({"mode": mode.value}, actor)
        if self.svc.config.runtime.get("live_authorized") and mode == TradingMode.PAPER:
            await self.svc.config.set_runtime(live_authorized=False)
        await self.svc.logger.log("WARNING", self.name, "mode_changed", f"Trading mode set to {mode.value} by {actor}")
        return cfg

    async def _init_live_broker(self) -> None:
        signer = WalletSigner.from_file(self.svc.settings.wallet_keypair_path)
        self.live_broker = LiveBroker(self.svc.jupiter, self.svc.rpc, signer, self.svc.jito)
        self.svc.health.get("trading_wallet").ok(0)

    async def _live_preflight(self) -> dict[str, Any]:
        assert self.live_broker is not None
        lamports = await self.live_broker.sol_balance()
        await self.get_sol_price()
        await self.svc.rpc.get_block_height()
        min_l = int((self.cfg.min_sol_reserve + 0.01) * LAMPORTS_PER_SOL)
        if lamports < min_l:
            raise RuntimeError(f"wallet balance {lamports / LAMPORTS_PER_SOL:.4f} SOL below required {min_l / LAMPORTS_PER_SOL:.4f} SOL")
        return {"wallet": self.live_broker.wallet, "sol_balance": lamports / LAMPORTS_PER_SOL, "sol_price": self.sol_price}

    async def authorize_live(self, confirmation: str, actor: str = "USER") -> dict[str, Any]:
        if not self.svc.settings.live_trading_enabled:
            raise PermissionError("LIVE_TRADING_ENABLED is false in the server environment")
        if confirmation.strip() != LIVE_CONFIRMATION_PHRASE:
            raise PermissionError("confirmation phrase mismatch")
        try:
            await self._init_live_broker()
            pre = await self._live_preflight()
        except (WalletError, RuntimeError) as e:
            self.live_broker = None
            await self.svc.logger.risk_event("LIVE_PREFLIGHT_FAILED", "WARNING", str(e))
            raise PermissionError(f"preflight failed: {e}") from None
        except Exception as e:
            self.live_broker = None
            raise PermissionError(f"preflight failed: {type(e).__name__}") from None
        await self.svc.config.update_trading({"mode": TradingMode.LIVE.value}, actor, allow_live=True)
        await self.svc.config.set_runtime(live_authorized=True)
        real = [LABELS[s] for s in Source if (r := rules_for(self.cfg, s)) and r.enabled and not r.paper]
        await self.svc.logger.risk_event("LIVE_AUTHORIZED", "CRITICAL", f"LIVE trading authorized by {actor} for wallet {pre['wallet']}. "
                                         f"Sources that may use real money: {', '.join(real) or 'none (all are set to paper only)'}", data=pre)
        return pre

    async def revoke_live(self, actor: str = "USER") -> None:
        await self.svc.config.set_runtime(live_authorized=False)
        if self.cfg.mode == TradingMode.LIVE:
            await self.svc.config.update_trading({"mode": TradingMode.PAPER.value}, actor)
        await self.svc.logger.risk_event("LIVE_REVOKED", "WARNING", f"LIVE trading revoked by {actor}; new entries use PAPER. Live positions remain monitored.")

    async def decide_proposal(self, prop_id: int, approve: bool, actor: str = "USER") -> dict[str, Any]:
        async with self.svc.db.session() as s:
            prop = await s.get(TradeProposal, prop_id)
            if prop is None:
                raise LookupError("proposal not found")
            if prop.status != "PENDING":
                raise ValueError(f"proposal is {prop.status}")
            if prop.expires_at and _aware(prop.expires_at) < datetime.now(UTC):
                raise ValueError("proposal expired")
            tok = await s.get(Token, prop.token_id)
            opp = await s.get(Opportunity, prop.opportunity_id) if prop.opportunity_id else None
            if not approve:
                prop.status, prop.decided_at, prop.decided_by = "REJECTED", datetime.now(UTC), actor
                if opp is not None:
                    await lifecycle.transition(s, opp, State.USER_REJECTED, actor, {"proposal_id": prop_id})
                return {"status": "REJECTED"}
            mint = tok.mint
            prop_profile = (prop.risk_decision or {}).get("profile")
            source = Source((prop.risk_decision or {}).get("source") or source_of(prop_profile))
            prop_token_id = prop.token_id
            chk = await s.get(SecurityCheck, opp.security_check_id) if opp and opp.security_check_id else None
            ana = await s.get(AnalysisResult, opp.analysis_id) if opp and opp.analysis_id else None
        # fresh market data + full risk re-check before executing an approved proposal
        if chk is None or ana is None:
            raise ValueError("analysis unavailable; cannot execute")
        snipe = self.cfg.strategy == Strategy.SNIPE
        cfg = source_config(self.cfg, source)
        broker = self.execution_broker(source)
        pf, _ = await self._portfolio(broker.mode if broker else "PAPER")
        issues: list[str] | None = None
        c: Candidate | None = None
        if source in SIGNAL_SOURCES:
            c, _ = await self.signal_candidate(mint)
            issues = []
        elif snipe and prop_profile == SnipeProfile.PUMP_FUN_EARLY_LAUNCH.value:
            t = self.launches.launches.get(mint)
            if t is None:
                raise ValueError("launch is no longer tracked; cannot re-check it")
            sp = strategy_params(self.cfg, Strategy.SNIPE, SnipeProfile.PUMP_FUN_EARLY_LAUNCH)
            size = max(1.0, position_cap_usd(pf, sp, cfg) or 0.0)  # same size the scan used
            issues, _summary, c, _sec = await self._launch_issues(t, size)
            if c is None:
                raise ValueError(f"fresh on-chain data unavailable: {'; '.join(issues[:2])}")
        else:
            pairs = await self.svc.dex.pairs_for_mints([mint])
            if mint not in pairs:
                raise ValueError("fresh market data unavailable; cannot execute")
            pair = pairs[mint]
            base = pair.get("baseToken") or {}
            c = Candidate(mint=mint, symbol=base.get("symbol"), name=base.get("name"), discovery_source="approval", market=parse_pair(pair))
        vf = chk.verified_facts or {}
        sec = SecurityReport(mint=mint, verdict=Verdict(chk.verdict), reasons=chk.reasons, verified_facts=vf,
                             top10_holder_pct=vf.get("top10_holder_pct_ex_pools"), holder_count=vf.get("holder_count"))
        ar = AnalysisReport(mint=mint, score=ana.score, tier=Tier(ana.tier), confidence=ana.confidence,
                            factors=[FactorScore(**f) for f in (ana.factors or {}).values()], explanation=ana.explanation)
        profile = SnipeProfile(prop_profile) if snipe and prop_profile else None
        if snipe and issues is None and profile is not None:
            ta = await self._technicals(c)
            again = profile == SnipeProfile.DEX_SCALPING and await self._sniped_before(prop_token_id)
            issues = dex_profile_filters(profile, c, sec, self.cfg, pinned=mint in self.pinned_mints() or again)  # as the scan did
            ok, msg = dex_profile_signal(profile, c, self.cfg, ta)
            if not ok:
                issues.append(msg)
            stage, rmsg, _first = await self._reentry_check(prop_token_id, c, ana.score, ta)
            if stage != ReentryStage.READY:
                issues.append(f"re-entry {stage.value}: {rmsg}")
        cfg = cap_buy(cfg, source, position_cap_usd(pf, strategy_params(cfg, profile=profile), cfg), pf.sol_price_usd)
        dec = self.svc.risk.approve_entry(c, sec, ar, pf, cfg, profile=profile, entry_issues=issues, signal_only=source in SIGNAL_SOURCES)
        own = source_issues(cfg, source, c.market)
        if own:
            dec = dec.model_copy(update={"status": RiskDecisionStatus.REJECTED, "reasons": [*dec.reasons, *own]})
        if dec.status.value != "APPROVED":
            async with self.svc.db.session() as s:
                prop = await s.get(TradeProposal, prop_id)
                prop.status, prop.decided_at, prop.decided_by = "RISK_REJECTED", datetime.now(UTC), "RISK"
                opp = await s.get(Opportunity, prop.opportunity_id) if prop.opportunity_id else None
                if opp is not None:
                    await lifecycle.transition(s, opp, State.RISK_REJECTED, "RISK", {"reasons": dec.reasons, "stage": "approval_recheck"})
            return {"status": "RISK_REJECTED", "reasons": dec.reasons}
        async with self.svc.db.session() as s:
            prop = await s.get(TradeProposal, prop_id)
            prop.size_usd = min(prop.size_usd or dec.size_usd, dec.size_usd)
        ok = await self._execute_entry(prop_id, c, by=actor)
        if not ok and mint in self.safety_skips:
            return {"status": "RISK_REJECTED", "reasons": self.safety_skips[mint]}
        return {"status": "EXECUTED" if ok else "FAILED"}

    # ------------------------------------------------------------------ status
    # ------------------------------------------------------------------ demo sessions
    # A demo is a timed PAPER run on a fresh virtual balance: it starts a new paper account, trades
    # with the normal pipeline and risk rules, stops opening positions when time is up, then closes
    # what is still open at market (paper) and keeps the report.
    @property
    def demo(self) -> dict[str, Any] | None:
        return self.svc.config.runtime.get("demo")

    def demo_time_up(self, now: datetime | None = None) -> bool:
        d = self.demo
        if not d or d.get("phase") not in ("RUNNING", "ENDING"):
            return False
        return (now or datetime.now(UTC)) >= datetime.fromisoformat(d["ends_at"])

    async def start_demo(self, balance_usd: float, hours: float, actor: str = "USER") -> dict[str, Any]:
        if not (DEMO_MIN_BALANCE_USD <= balance_usd <= DEMO_MAX_BALANCE_USD):
            raise ValueError(f"balance must be between ${DEMO_MIN_BALANCE_USD:,.0f} and ${DEMO_MAX_BALANCE_USD:,.0f}")
        if not (0 < hours <= DEMO_MAX_HOURS):
            raise ValueError(f"hours must be > 0 and ≤ {DEMO_MAX_HOURS:.0f}")
        if self.cfg.mode == TradingMode.LIVE or self.svc.config.runtime.get("live_authorized"):
            raise ValueError("revoke LIVE trading before starting a demo")
        # close whatever the previous paper account still holds, so the new account starts flat
        async with self.svc.db.session() as s:
            open_ids = list((await s.execute(select(Position.id).where(Position.mode == "PAPER", Position.status.in_(("OPEN", "CLOSING"))))).scalars())
        for pid in open_ids:
            if not await self.close_position(pid, "DEMO_RESET"):
                raise ValueError(f"could not close open paper position #{pid}; try again in a moment")
        now = datetime.now(UTC)
        async with self.svc.db.session() as s:
            for acc in (await s.execute(select(PaperAccount).where(PaperAccount.active.is_(True)))).scalars():
                acc.active = False
            s.add(PaperAccount(starting_balance_usd=balance_usd, cash_usd=balance_usd, active=True, created_at=now))
        if self.cfg.mode != TradingMode.PAPER:
            await self.set_mode(TradingMode.PAPER, actor)
        await self.svc.config.update_trading({"paper_starting_balance_usd": balance_usd}, actor)
        if self.svc.risk.halted:
            await self.resume(actor)  # a halt from the previous paper account does not apply to a new one
        self.scan_paused = False
        demo = {"phase": "RUNNING", "starting_balance_usd": balance_usd, "hours": hours,
                "started_at": now.isoformat(), "ends_at": (now + timedelta(hours=hours)).isoformat(),
                "ended_at": None, "end_reason": None, "final_equity_usd": None}
        await self.svc.config.set_runtime(demo=demo)
        await self.svc.logger.log("WARNING", self.name, "demo_started",
                                  f"Demo started by {actor}: ${balance_usd:,.2f} virtual balance for {hours:g}h (PAPER)", demo)
        with contextlib.suppress(Exception):
            await self.snapshot_portfolio("PAPER")
        return demo

    async def stop_demo(self, actor: str = "USER") -> dict[str, Any]:
        d = self.demo
        if not d or d.get("phase") not in ("RUNNING", "ENDING"):
            raise ValueError("no demo is running")
        await self.svc.config.set_runtime(demo={**d, "ends_at": datetime.now(UTC).isoformat(), "end_reason": f"stopped early by {actor}"})
        await self.finish_demo_if_due()
        return self.demo or {}

    async def finish_demo_if_due(self) -> None:
        d = self.demo
        if not d or d.get("phase") not in ("RUNNING", "ENDING") or not self.demo_time_up():
            return
        if d.get("phase") == "RUNNING":
            d = {**d, "phase": "ENDING"}
            await self.svc.config.set_runtime(demo=d)
            await self.svc.logger.log("WARNING", self.name, "demo_ending", "Demo time is up: no new entries, closing open paper positions")
        async with self.svc.db.session() as s:
            open_ids = list((await s.execute(select(Position.id).where(Position.mode == "PAPER", Position.status == "OPEN"))).scalars())
        for pid in open_ids:
            await self.close_position(pid, "DEMO_END")  # a failed exit stays OPEN and is retried next housekeeping
        async with self.svc.db.session() as s:
            left = (await s.execute(select(Position.id).where(Position.mode == "PAPER", Position.status.in_(("OPEN", "CLOSING"))))).first()
        if left is not None:
            return
        snap = await self.snapshot_portfolio("PAPER")
        d = {**d, "phase": "FINISHED", "ended_at": datetime.now(UTC).isoformat(),
             "end_reason": d.get("end_reason") or "time is up", "final_equity_usd": round(snap["equity"], 4)}
        await self.svc.config.set_runtime(demo=d)
        pnl = snap["equity"] - d["starting_balance_usd"]
        await self.svc.logger.log("WARNING", self.name, "demo_finished",
                                  f"Demo finished: ${d['starting_balance_usd']:,.2f} → ${snap['equity']:,.2f} ({pnl:+,.2f})", d)
        self.notify(f"🏁 <b>الديمو خلص</b>: ${d['starting_balance_usd']:,.2f} ← ${snap['equity']:,.2f} "
                    f"({'+' if pnl >= 0 else '-'}${abs(pnl):,.2f}, {pnl / d['starting_balance_usd'] * 100:+.2f}%)\nالتفاصيل: /demo")

    async def demo_report(self) -> dict[str, Any]:
        d = self.demo
        if not d:
            return {"demo": None}
        start = datetime.fromisoformat(d["started_at"])
        end = datetime.fromisoformat(d["ended_at"]) if d.get("ended_at") else None
        cash = await self.cash_usd("PAPER")
        async with self.svc.db.session() as s:
            pf, extra = await portfolio_state(s, "PAPER", cash, strategy_params(self.cfg)["cooldown_minutes"], since=start)
            positions = list((await s.execute(select(Position).where(Position.mode == "PAPER", Position.created_at >= start)
                                              .order_by(Position.created_at))).scalars())
            closed = sorted((p for p in positions if p.status == "CLOSED"), key=lambda p: _aware(p.closed_at) or start)
            curve = list((await s.execute(select(PortfolioSnapshot.created_at, PortfolioSnapshot.equity_usd)
                                          .where(PortfolioSnapshot.mode == "PAPER", PortfolioSnapshot.created_at >= start,
                                                 *([PortfolioSnapshot.created_at <= end] if end else []))
                                          .order_by(PortfolioSnapshot.created_at))).all())
            window = [SecurityCheck.created_at >= start, *([SecurityCheck.created_at <= end] if end else [])]
            verdicts = dict((await s.execute(select(SecurityCheck.verdict, func.count(SecurityCheck.id)).where(*window)
                                             .group_by(SecurityCheck.verdict))).all())
            a_window = [AnalysisResult.created_at >= start, *([AnalysisResult.created_at <= end] if end else [])]
            tiers = dict((await s.execute(select(AnalysisResult.tier, func.count(AnalysisResult.id)).where(*a_window)
                                          .group_by(AnalysisResult.tier))).all())
            best_score = (await s.execute(select(func.max(AnalysisResult.score)).where(*a_window))).scalar()
        equity = d["final_equity_usd"] if d.get("phase") == "FINISHED" and d.get("final_equity_usd") is not None else pf.equity_usd
        pnl = equity - d["starting_balance_usd"]
        m = metrics_from_closed(closed)
        trades = [{
            "id": p.id, "symbol": p.token.symbol, "mint": p.token.mint, "status": p.status,
            "opened_at": _aware(p.created_at).isoformat() if p.created_at else None,
            "closed_at": _aware(p.closed_at).isoformat() if p.closed_at else None,
            "cost_usd": round(p.cost_usd, 4), "entry_price_usd": p.entry_price_usd, "exit_price_usd": p.exit_price_usd,
            "pnl_usd": round(p.realized_pnl_usd, 4) if p.realized_pnl_usd is not None else round(open_pnl(p), 4),
            "pnl_pct": round(((p.realized_pnl_usd if p.realized_pnl_usd is not None else open_pnl(p)) / p.cost_usd) * 100, 2) if p.cost_usd else None,
            "exit_reason": p.exit_reason,
        } for p in reversed(positions)]
        return {
            "demo": d,
            "now": datetime.now(UTC).isoformat(),
            "equity_usd": round(equity, 4), "cash_usd": round(cash, 4), "exposure_usd": round(pf.exposure_usd, 4),
            "pnl_usd": round(pnl, 4), "pnl_pct": round(pnl / d["starting_balance_usd"] * 100, 3),
            "unrealized_pnl_usd": round(extra["unrealized_pnl_usd"], 4), "open_positions": pf.open_positions,
            "metrics": m, "trades": trades,
            "equity_curve": [{"t": _aware(t).isoformat(), "equity": e} for t, e in curve],
            "funnel": {"checked": sum(verdicts.values()), "filter": verdicts, "scored": sum(tiers.values()), "tiers": tiers,
                       "best_score": round(best_score, 2) if best_score is not None else None, "min_score": self.cfg.min_score,
                       "entries": len(positions)},
            "halted": self.svc.risk.halted, "halt_reason": self.svc.risk.halt_reason,
            "position_sizing": {"max_position_pct": self.cfg.max_position_pct, "max_position_usd": self.cfg.max_position_usd,
                                "max_open_positions": self.cfg.max_open_positions,
                                "max_portfolio_exposure_pct": self.cfg.max_portfolio_exposure_pct},
        }

    # ------------------------------------------------------------------ coins the user picked to scalp
    def pinned_entries(self) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        out = []
        for e in self.svc.config.runtime.get("pinned_scalp") or []:
            try:
                if datetime.fromisoformat(e["until"]) > now:
                    out.append(e)
            except (KeyError, ValueError):
                continue
        return out

    def pinned_mints(self) -> set[str]:
        return {e["mint"] for e in self.pinned_entries()}

    def _pin_note(self, mint: str, state: str, text: str) -> None:
        self.pinned_notes[mint] = {"state": state, "text": text[:300], "at": datetime.now(UTC).isoformat()}

    async def pin_scalp(self, mint: str, hours: float, symbol: str | None = None) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        keep = [e for e in self.pinned_entries() if e["mint"] != mint]
        if len(keep) >= 10:
            raise ValueError("at most 10 coins can be picked at once; remove one first")
        keep.append({"mint": mint, "symbol": symbol, "added_at": now.isoformat(), "until": (now + timedelta(hours=hours)).isoformat()})
        await self.svc.config.set_runtime(pinned_scalp=keep)
        self._pin_note(mint, "watching", "added; checked on every scan")
        await self.svc.logger.log("INFO", self.name, "scalp_pinned", f"{symbol or mint[:8]}: you picked this coin to scalp for {hours:g}h", {"mint": mint})
        return self.pinned_status()

    async def unpin_scalp(self, mint: str) -> list[dict[str, Any]]:
        await self.svc.config.set_runtime(pinned_scalp=[e for e in self.pinned_entries() if e["mint"] != mint])
        self.pinned_notes.pop(mint, None)
        return self.pinned_status()

    def pinned_status(self) -> list[dict[str, Any]]:
        return [{**e, "note": self.pinned_notes.get(e["mint"])} for e in self.pinned_entries()]

    def status(self) -> dict[str, Any]:
        rt = self.svc.config.runtime
        return {
            "running": bool(self._tasks) and not self._stopping.is_set(),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "mode": self.cfg.mode.value,
            "execution_mode": (self.execution_broker().mode if self.execution_broker() else None),
            "autonomous": self.cfg.autonomous,
            "scan_paused": self.scan_paused,
            "halted": self.svc.risk.halted,
            "halt_reason": self.svc.risk.halt_reason,
            "live_trading_enabled_env": self.svc.settings.live_trading_enabled,
            "live_authorized": bool(rt.get("live_authorized")),
            "live_wallet": self.live_broker.wallet if self.live_broker else None,
            "scan_count": self.scan_count,
            "monitor_count": self.monitor_count,
            "last_scan_at": self.last_scan_at.isoformat() if self.last_scan_at else None,
            "last_monitor_at": self.last_monitor_at.isoformat() if self.last_monitor_at else None,
            "sol_price_usd": self.sol_price,
            "logger_write_failures": self.svc.logger.write_failures,
            "strategy": str(self.cfg.strategy),
            "snipe_profiles": [p.value for p in self.cfg.snipe_profiles],
            "launches": dict(self.launch_stats),
            "market_mood": {**self.mood.reading.to_dict(), "gate": self.cfg.mood_gate_enabled},
            "waiting_entries": [{"mint": k, "signal_price_usd": a.ref, "last_price_usd": a.last, "high_usd": a.peak, "low_usd": a.low,
                                 "since": a.armed_at.isoformat()} for k, a in self.armed.items()],
            "pinned_scalp": self.pinned_status(),
            "demo": rt.get("demo"),
            "discovery": dict(self.svc.scout.queue.stats) if self.svc.scout.queue is not None else None,
            "discovery_health": self.svc.discovery_health.snapshot() if self.svc.discovery_health is not None else None,
            "market_validation": dict(self.svc.scout.validation_stats),
            "paper_model": {  # how paper fills are simulated (shown on the dashboard so results are read with that in mind)
                "quote_source": "Jupiter executable quote for the exact size (not the displayed price)",
                "extra_slippage_bps": self.cfg.paper_extra_slippage_bps,
                "network_fee_lamports": self.cfg.network_fee_lamports,
                "execution_delay_ms": self.cfg.paper_execution_delay_ms,
                "swap_failure_pct": self.cfg.paper_swap_failure_pct,
                "max_price_impact_pct": self.cfg.max_price_impact_pct,
                "partial_fills": "not modelled: a Jupiter route fills fully or fails",
            },
        }

    def agent_cards(self) -> list[dict[str, Any]]:
        self.stats.extra.update({"scan_count": self.scan_count, "monitor_count": self.monitor_count})
        return [a.stats.to_dict() for a in self.agents]


__all__ = ["LIVE_CONFIRMATION_PHRASE", "Supervisor", "position_value"]
