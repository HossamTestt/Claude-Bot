"""REST API (all routes require the bearer API key)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import desc, func, or_, select

from app.agents.risk import position_cap_usd
from app.agents.supervisor import LIVE_CONFIRMATION_PHRASE, Supervisor
from app.engine.funds import FundsError, parse_amount_sol
from app.engine.technicals import Candle, analyze_technicals
from app.db.models import (
    AnalysisResult,
    ApiIntegration,
    LifecycleEvent,
    MarketSnapshot,
    Opportunity,
    Order,
    PerformanceMetric,
    PortfolioSnapshot,
    Position,
    RiskEvent,
    SecurityCheck,
    SystemLog,
    Token,
    TradeProposal,
    Transaction,
)
from app.engine.portfolio import open_pnl, metrics_from_closed, portfolio_state, position_value
from app.schemas import settings_catalog
from app.schemas.config import PRESETS, Source, TradingConfig, TradingMode, strategy_params
from app.security import control_rate_limit, rate_limit, require_api_key

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key), Depends(rate_limit)])
control = [Depends(control_rate_limit)]


def sup(req: Request) -> Supervisor:
    return req.app.state.supervisor


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat()


# ------------------------------------------------------------------ dashboard
@router.get("/dashboard")
async def dashboard(req: Request) -> dict[str, Any]:
    s_ = sup(req)
    svc = s_.svc
    cfg = s_.cfg
    mode = (s_.execution_broker() or svc.paper_broker).mode
    out: dict[str, Any] = {"generated_at": datetime.now(UTC).isoformat(), "status": s_.status(), "agents": s_.agent_cards()}
    paper_since = await s_.paper_since()
    try:
        cash = await s_.cash_usd(mode)
        cash_err = None
    except Exception as e:
        cash, cash_err = None, f"{type(e).__name__}"
    async with svc.db.session() as s:
        # ---- portfolio & risk ----
        if cash is not None:
            pf, extra = await portfolio_state(s, mode, cash, strategy_params(cfg)["cooldown_minutes"],
                                              since=paper_since if mode == "PAPER" else None, streak_since=s_.streak_since(),
                                              sol_price_usd=s_.sol_price)
            sp = strategy_params(cfg)  # limits of the active strategy (SNIPE has its own)
            exposure_limit = pf.equity_usd * sp["max_exposure_pct"] / 100
            out["portfolio"] = {
                "mode": mode, "cash_usd": cash, "equity_usd": pf.equity_usd, "exposure_usd": pf.exposure_usd,
                "unrealized_pnl_usd": extra["unrealized_pnl_usd"], "realized_today_usd": extra["realized_today_usd"],
                "day_start_equity_usd": pf.day_start_equity_usd, "daily_drawdown_pct": pf.daily_drawdown_pct,
                "open_positions": pf.open_positions, "trades_today": pf.trades_today, "consecutive_losses": pf.consecutive_losses,
            }
            out["risk"] = {
                "exposure_pct": pf.exposure_usd / pf.equity_usd * 100 if pf.equity_usd else 0,
                "max_exposure_pct": sp["max_exposure_pct"],
                "exposure_capacity_usd": max(0.0, exposure_limit - pf.exposure_usd),
                "daily_drawdown_pct": pf.daily_drawdown_pct, "max_daily_drawdown_pct": sp["max_daily_drawdown_pct"],
                "positions_capacity": max(0, sp["max_open_positions"] - pf.open_positions), "max_open_positions": sp["max_open_positions"],
                "trades_capacity": max(0, cfg.max_daily_trades - pf.trades_today),
                "consecutive_losses": pf.consecutive_losses, "max_consecutive_losses": sp["max_consecutive_losses"],
                "stop_loss_pct": sp["stop_loss_pct"], "stop_loss_enabled": sp["stop_loss_enabled"], "take_profit_pct": sp["take_profit_pct"],
                "trailing_activation_pct": sp["trailing_activation_pct"], "trailing_distance_pct": sp["trailing_distance_pct"],
                "max_position_pct": sp["position_pct"], "max_position_usd": position_cap_usd(pf, sp, cfg), "max_hold_minutes": sp["max_hold_minutes"],
                "halted": svc.risk.halted, "halt_reason": svc.risk.halt_reason,
            }
        else:
            out["portfolio"] = {"mode": mode, "unavailable": cash_err}
            out["risk"] = {"unavailable": cash_err, "halted": svc.risk.halted, "halt_reason": svc.risk.halt_reason}

        # ---- open positions ----
        opens = list((await s.execute(select(Position).where(Position.status != "CLOSED").order_by(desc(Position.created_at)))).scalars())
        out["positions"] = [_pos(p) for p in opens]

        # ---- market flow: latest opportunities w/ snapshot ----
        opps = list((await s.execute(select(Opportunity).order_by(desc(Opportunity.created_at)).limit(40))).scalars())
        snap_ids = {}
        flow = []
        for o in opps:
            snap = (await s.execute(select(MarketSnapshot).where(MarketSnapshot.token_id == o.token_id, MarketSnapshot.created_at <= o.created_at + timedelta(seconds=5))
                                    .order_by(desc(MarketSnapshot.created_at)).limit(1))).scalars().first()
            snap_ids[o.id] = snap.id if snap else None
            flow.append({
                "opportunity_id": o.id, "mint": o.token.mint, "symbol": o.token.symbol, "name": o.token.name, "state": o.state,
                "score": o.score, "tier": o.tier, "discovered_at": iso(o.created_at), "source": o.token.discovery_source,
                "age_minutes": ((o.created_at.replace(tzinfo=UTC) if o.created_at.tzinfo is None else o.created_at) - o.token.pair_created_at.replace(tzinfo=UTC)).total_seconds() / 60
                if o.token.pair_created_at else None,
                "price_usd": snap.price_usd if snap else None, "liquidity_usd": snap.liquidity_usd if snap else None,
                "market_cap_usd": snap.market_cap_usd if snap else None, "volume_h1": snap.volume_h1 if snap else None,
                "volume_h24": snap.volume_h24 if snap else None, "price_change_h1": snap.price_change_h1 if snap else None,
            })
        out["market_flow"] = flow
        out["pump_feed"] = svc.pumpportal.recent_events(limit=40)

        # ---- filter results ----
        checks = list((await s.execute(select(SecurityCheck, Token).join(Token, Token.id == SecurityCheck.token_id)
                                       .order_by(desc(SecurityCheck.created_at)).limit(30))).all())
        counts = dict((await s.execute(select(SecurityCheck.verdict, func.count()).group_by(SecurityCheck.verdict))).all())
        out["filter"] = {"counts": counts, "recent": [
            {"id": c.id, "symbol": t.symbol, "mint": t.mint, "verdict": c.verdict, "reasons": c.reasons, "risk_indicators": c.risk_indicators[:8],
             "facts": c.verified_facts, "unavailable": c.unavailable, "at": iso(c.created_at)} for c, t in checks]}

        # ---- analyst ----
        seen_mints: set[str] = set()
        anas = []
        for a, t in (await s.execute(select(AnalysisResult, Token).join(Token, Token.id == AnalysisResult.token_id)
                                     .order_by(desc(AnalysisResult.created_at)).limit(200))).all():
            if t.mint in seen_mints:  # one row per coin: its latest analysis
                continue
            seen_mints.add(t.mint)
            anas.append((a, t))
            if len(anas) >= 20:
                break
        out["analyst"] = [{"id": a.id, "symbol": t.symbol, "mint": t.mint, "score": a.score, "tier": a.tier, "confidence": a.confidence,
                           "factors": a.factors, "explanation": a.explanation, "warnings": a.warnings, "ai_review": a.ai_review,
                           "at": iso(a.created_at)} for a, t in anas]

        # ---- proposals ----
        props = list((await s.execute(select(TradeProposal, Token).join(Token, Token.id == TradeProposal.token_id)
                                      .where(TradeProposal.status == "PENDING").order_by(desc(TradeProposal.created_at)))).all())
        out["proposals"] = [{"id": p.id, "symbol": t.symbol, "mint": t.mint, "side": p.side, "size_usd": p.size_usd, "mode": p.mode,
                             "expires_at": iso(p.expires_at), "risk": p.risk_decision, "created_at": iso(p.created_at)} for p, t in props]

        # ---- logs / risk events ----
        logs = list((await s.execute(select(SystemLog).order_by(desc(SystemLog.id)).limit(120))).scalars())
        out["logs"] = [_log(l) for l in logs]
        rev = list((await s.execute(select(RiskEvent).order_by(desc(RiskEvent.id)).limit(30))).scalars())
        out["risk_events"] = [{"id": r.id, "kind": r.kind, "severity": r.severity, "message": r.message, "at": iso(r.created_at)} for r in rev]

        # ---- performance ----
        closed = list((await s.execute(select(Position).where(Position.mode == mode, Position.status == "CLOSED").order_by(Position.closed_at))).scalars())
        perf = metrics_from_closed(closed)
        perf["unrealized_pnl_usd"] = out["portfolio"].get("unrealized_pnl_usd")
        snap_q = select(PortfolioSnapshot).where(PortfolioSnapshot.mode == mode)
        if mode == "PAPER" and paper_since is not None:  # a demo or reset starts a new paper account: don't chart the old balance
            snap_q = snap_q.where(PortfolioSnapshot.created_at >= paper_since)
        snaps = list((await s.execute(snap_q.order_by(desc(PortfolioSnapshot.created_at)).limit(500))).scalars())
        snaps.reverse()
        curve = [{"t": iso(x.created_at), "equity": x.equity_usd} for x in snaps]
        peak, mdd = 0.0, 0.0
        for pt in curve:
            peak = max(peak, pt["equity"])
            if peak:
                mdd = max(mdd, (peak - pt["equity"]) / peak * 100)
        perf["max_drawdown_equity_pct"] = round(mdd, 4) if curve else None
        out["performance"] = perf
        out["review"] = trade_review(closed)
        out["equity_curve"] = curve

        # ---- integrations ----
        out["integrations"] = [_integ(h) for h in svc.health.items.values()]
    out["config"] = cfg.model_dump(mode="json")
    return out


def _pos(p: Position) -> dict[str, Any]:
    qty = int(p.qty_raw) / 10**p.decimals
    val = position_value(p)
    return {
        "id": p.id, "symbol": p.token.symbol, "mint": p.token.mint, "mode": p.mode, "status": p.status, "qty": qty,
        "entry_price_usd": p.entry_price_usd, "last_price_usd": p.last_price_usd, "last_price_at": iso(p.last_price_at),
        "cost_usd": p.cost_usd, "value_usd": val, "unrealized_pnl_usd": open_pnl(p) if p.status != "CLOSED" else None,
        "unrealized_pnl_pct": open_pnl(p) / p.cost_usd * 100 if p.cost_usd and p.status != "CLOSED" else None,
        "stop_loss_price_usd": p.stop_loss_price_usd, "take_profit_price_usd": p.take_profit_price_usd,
        "trailing_active": p.trailing_active, "trailing_stop_price_usd": p.trailing_stop_price_usd, "high_water_price_usd": p.high_water_price_usd,
        "opened_at": iso(p.created_at), "closed_at": iso(p.closed_at), "exit_price_usd": p.exit_price_usd, "exit_reason": p.exit_reason,
        "realized_pnl_usd": p.realized_pnl_usd, "fees_usd": (p.entry_fees_usd or 0) + (p.exit_fees_usd or 0),
        "strategy": p.strategy, "profile": p.profile, "source": p.source, "partial_at": iso(p.partial_at), "tp_done": p.tp_done or 0, "tp_levels": (p.exit_params or {}).get("tp_levels") or [], "partial_proceeds_usd": p.partial_proceeds_usd or 0.0,
    }


def trade_review(closed: list[Position]) -> dict[str, Any]:
    """Post-trade review: what each profile, source and exit type actually produced (bookkeeping closes excluded)."""
    def bucket() -> dict[str, Any]:
        return {"trades": 0, "wins": 0, "pnl_usd": 0.0, "pnl_pct_sum": 0.0, "hold_min_sum": 0.0}

    def add(b: dict[str, Any], p: Position) -> None:
        pnl = p.realized_pnl_usd or 0.0
        b["trades"] += 1
        b["wins"] += pnl > 0
        b["pnl_usd"] += pnl
        b["pnl_pct_sum"] += pnl / p.cost_usd * 100 if p.cost_usd else 0.0
        if p.closed_at and p.created_at:
            b["hold_min_sum"] += (p.closed_at - p.created_at).total_seconds() / 60

    def done(name: str, b: dict[str, Any]) -> dict[str, Any]:
        n = b["trades"]
        return {"name": name, "trades": n, "wins": b["wins"], "win_rate": b["wins"] / n if n else None, "pnl_usd": round(b["pnl_usd"], 4),
                "avg_pnl_pct": round(b["pnl_pct_sum"] / n, 2) if n else None, "avg_hold_minutes": round(b["hold_min_sum"] / n, 1) if n else None}

    by_profile: dict[str, dict[str, Any]] = {}
    by_exit: dict[str, dict[str, Any]] = {}
    by_source: dict[str, dict[str, Any]] = {}
    for p in closed:
        if p.exit_reason in ("DEMO_END", "DEMO_RESET"):
            continue
        add(by_profile.setdefault(p.profile or str(p.strategy or "STANDARD"), bucket()), p)
        add(by_source.setdefault(p.source or "unknown", bucket()), p)
        add(by_exit.setdefault(p.exit_reason or "UNKNOWN", bucket()), p)
    return {"by_profile": sorted((done(k, v) for k, v in by_profile.items()), key=lambda r: -r["trades"]),
            "by_source": sorted((done(k, v) for k, v in by_source.items()), key=lambda r: -r["trades"]),
            "by_exit": sorted((done(k, v) for k, v in by_exit.items()), key=lambda r: -r["trades"])}


def _log(l: SystemLog) -> dict[str, Any]:
    return {"id": l.id, "level": l.level, "agent": l.agent, "event": l.event, "message": l.message, "at": iso(l.created_at)}


def _integ(h) -> dict[str, Any]:  # noqa: ANN001
    return {"name": h.name, "status": h.status, "configured": h.configured, "requires_credentials": h.requires_credentials,
            "last_ok_at": iso(h.last_ok_at), "last_error_at": iso(h.last_error_at), "last_error": h.last_error,
            "latency_ms": h.last_latency_ms, "success_count": h.success_count, "error_count": h.error_count}


# ------------------------------------------------------------------ history / detail
@router.get("/trades")
async def trades(req: Request, search: str | None = Query(None, max_length=64), side: str | None = Query(None, pattern="^(BUY|SELL)$"),
                 mode: str | None = Query(None, pattern="^(PAPER|LIVE)$"), status: str | None = Query(None, pattern="^[A-Z]{3,12}$"),
                 limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)) -> dict[str, Any]:
    async with sup(req).svc.db.session() as s:
        q = select(Order, Token).join(Token, Token.id == Order.token_id)
        if search:
            like = f"%{search}%"
            q = q.where(or_(Token.symbol.ilike(like), Token.mint.ilike(like), Token.name.ilike(like)))
        if side:
            q = q.where(Order.side == side)
        if mode:
            q = q.where(Order.mode == mode)
        if status:
            q = q.where(Order.status == status)
        total = (await s.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
        rows = (await s.execute(q.order_by(desc(Order.created_at)).limit(limit).offset(offset))).all()
        sigs = {}
        if rows:
            txs = (await s.execute(select(Transaction).where(Transaction.order_id.in_([o.id for o, _ in rows])))).scalars()
            for t in txs:
                sigs.setdefault(t.order_id, []).append({"signature": t.signature, "status": t.status})
        pos_ids = [o.position_id for o, _ in rows if o.position_id]
        pnl = {}
        if pos_ids:
            for p in (await s.execute(select(Position).where(Position.id.in_(pos_ids)))).scalars():
                pnl[p.id] = {"realized_pnl_usd": p.realized_pnl_usd, "exit_reason": p.exit_reason, "status": p.status}
        return {"total": total, "items": [{
            "id": o.id, "at": iso(o.created_at), "symbol": t.symbol, "mint": t.mint, "side": o.side, "mode": o.mode, "status": o.status,
            "notional_usd": o.notional_usd, "fill_price_usd": o.fill_price_usd, "fee_usd": o.fee_usd, "slippage_cost_usd": o.slippage_cost_usd,
            "price_impact_pct": o.price_impact_pct, "attempts": o.attempts, "error": o.error, "position_id": o.position_id,
            "position": pnl.get(o.position_id), "transactions": sigs.get(o.id, []), "route": (o.quote or {}).get("route"),
        } for o, t in rows]}


@router.get("/positions")
async def positions(req: Request, status: str | None = Query(None, pattern="^(OPEN|CLOSING|CLOSED)$"), limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
    async with sup(req).svc.db.session() as s:
        q = select(Position).order_by(desc(Position.created_at)).limit(limit)
        if status:
            q = q.where(Position.status == status)
        return [_pos(p) for p in (await s.execute(q)).scalars()]


@router.get("/logs")
async def logs(req: Request, level: str | None = Query(None, pattern="^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$"),
               agent: str | None = Query(None, max_length=32), after_id: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=1000)) -> list[dict[str, Any]]:
    async with sup(req).svc.db.session() as s:
        q = select(SystemLog).where(SystemLog.id > after_id).order_by(desc(SystemLog.id)).limit(limit)
        if level:
            q = q.where(SystemLog.level == level)
        if agent:
            q = q.where(SystemLog.agent == agent.upper())
        return [_log(l) for l in (await s.execute(q)).scalars()]


@router.get("/opportunities/{opp_id}/timeline")
async def timeline(req: Request, opp_id: int) -> dict[str, Any]:
    async with sup(req).svc.db.session() as s:
        o = await s.get(Opportunity, opp_id)
        if o is None:
            raise HTTPException(404, "not found")
        ev = (await s.execute(select(LifecycleEvent).where(LifecycleEvent.opportunity_id == opp_id).order_by(LifecycleEvent.id))).scalars()
        chk = await s.get(SecurityCheck, o.security_check_id) if o.security_check_id else None
        ana = await s.get(AnalysisResult, o.analysis_id) if o.analysis_id else None
        return {"id": o.id, "symbol": o.token.symbol, "mint": o.token.mint, "state": o.state, "score": o.score,
                "events": [{"from": e.from_state, "to": e.to_state, "actor": e.actor, "detail": e.detail, "at": iso(e.created_at)} for e in ev],
                "security": {"verdict": chk.verdict, "reasons": chk.reasons, "facts": chk.verified_facts, "unavailable": chk.unavailable,
                             "indicators": chk.risk_indicators} if chk else None,
                "analysis": {"score": ana.score, "tier": ana.tier, "confidence": ana.confidence, "factors": ana.factors,
                             "explanation": ana.explanation, "warnings": ana.warnings, "ai_review": ana.ai_review} if ana else None}


@router.get("/tokens/{mint}/technicals")
async def token_technicals(req: Request, mint: str) -> dict[str, Any]:
    svc = sup(req).svc
    pair_address: str | None = None
    price_usd: float | None = None
    buys_m5: int | None = None
    sells_m5: int | None = None
    snap_candles: list[Candle] = []
    async with svc.db.session() as s:
        tok = (await s.execute(select(Token).where(Token.mint == mint))).scalars().first()
        if tok:
            pair_address = tok.pair_address
            snaps = list((await s.execute(
                select(MarketSnapshot).where(MarketSnapshot.token_id == tok.id).order_by(desc(MarketSnapshot.created_at)).limit(48)
            )).scalars())
            snaps.reverse()
            for sn in snaps:
                if sn.price_usd and sn.price_usd > 0:
                    ts = int((sn.created_at.timestamp()) if sn.created_at else 0)
                    snap_candles.append(Candle(t=ts, o=sn.price_usd, h=sn.price_usd, l=sn.price_usd, c=sn.price_usd, v=sn.volume_m5 or 0.0))
            if snaps:
                last = snaps[-1]
                price_usd, buys_m5, sells_m5 = last.price_usd, last.buys_m5, last.sells_m5

    candles: list[Candle] = []
    if pair_address:
        try:
            candles = await svc.gecko.ohlcv(pair_address, timeframe="minute", aggregate=1, limit=60)
            if len(candles) < 5:
                candles = await svc.gecko.ohlcv(pair_address, timeframe="minute", aggregate=5, limit=60)
        except Exception:
            candles = []
    if len(candles) < 5 and len(snap_candles) >= 5:
        candles = snap_candles
    if not price_usd and candles:
        price_usd = candles[-1].c
    return analyze_technicals(candles, price_usd or 0.0, buys_m5=buys_m5, sells_m5=sells_m5)


@router.get("/performance")
async def performance(req: Request) -> list[dict[str, Any]]:
    async with sup(req).svc.db.session() as s:
        return [{"mode": m.mode, "period": m.period, "metrics": m.metrics, "updated": iso(m.created_at)}
                for m in (await s.execute(select(PerformanceMetric))).scalars()]


@router.get("/performance/analysis")
async def performance_analysis(req: Request, mode: str = "PAPER", days: int = 7) -> dict[str, Any]:
    """Executable vs theoretical paper results by profile, token age, liquidity, entry type and exit reason, plus rejection stats."""
    from app.engine.performance import analysis

    if mode not in ("PAPER", "LIVE"):
        raise HTTPException(400, "mode must be PAPER or LIVE")
    since = datetime.now(UTC) - timedelta(days=max(1, min(days, 90)))
    async with sup(req).svc.db.session() as s:
        out = await analysis(s, mode=mode, since=since)
    return {**out, "signal_lab": await sup(req).lab.report(since)}


@router.get("/discovery/health")
async def discovery_health(req: Request) -> dict[str, Any]:
    svc = sup(req).svc
    out: dict[str, Any] = svc.discovery_health.snapshot() if svc.discovery_health is not None else {"sources": []}
    if svc.chain_events is not None:
        out["chain_events"] = {"stats": dict(svc.chain_events.stats),
                               "last_hour": await svc.chain_events.summary(datetime.now(UTC) - timedelta(hours=1))}
        out["chain_ws"] = {"enabled": svc.chain_logs is not None, "url_host": svc.settings.ws_url.split("://", 1)[-1].split("/", 1)[0].split("?", 1)[0]}
    out["market_validation"] = dict(svc.scout.validation_stats)
    out["coverage_note"] = ("On-chain: Pump.fun create/migrate, PumpSwap create_pool, Meteora DAMM v2 pool init, Meteora DBC migration, "
                            "Raydium LaunchLab init. Raydium AMM/CPMM/CLMM and Meteora DLMM via GeckoTerminal polling only. "
                            "Not every Solana token is discovered.")
    return out


@router.get("/integrations")
async def integrations(req: Request) -> list[dict[str, Any]]:
    svc = sup(req).svc
    live = {h.name: _integ(h) for h in svc.health.items.values()}
    async with svc.db.session() as s:
        for row in (await s.execute(select(ApiIntegration))).scalars():
            live.setdefault(row.name, {"name": row.name, "status": row.status, "configured": row.configured})
    return list(live.values())


# ------------------------------------------------------------------ configuration
@router.get("/config")
async def get_config(req: Request) -> dict[str, Any]:
    return {"trading": sup(req).saved_cfg.model_dump(mode="json"), "live_confirmation_phrase": LIVE_CONFIRMATION_PHRASE,
            "live_trading_enabled_env": sup(req).svc.settings.live_trading_enabled}


@router.get("/config/schema")
async def config_schema() -> dict[str, Any]:
    """Every user-facing setting (sections, labels, types, limits): the dashboard and Telegram are both built from it."""
    return {"sections": settings_catalog.schema()}


class ConfigUpdate(BaseModel):
    values: dict[str, Any] = Field(..., description="partial TradingConfig; nested objects are merged")


@router.get("/config/presets")
async def list_presets(req: Request) -> dict[str, Any]:
    """Presets are never applied automatically; the last one applied on request is reported."""
    return {"presets": [{"id": k, "title": v["title"], "values": v["values"]} for k, v in PRESETS.items()],
            "last_applied": sup(req).svc.config.runtime.get("last_preset")}


@router.post("/config/presets/{preset_id}/apply", dependencies=control)
async def apply_preset(req: Request, preset_id: str) -> dict[str, Any]:
    s_ = sup(req)
    if preset_id not in PRESETS:
        raise HTTPException(404, detail=f"unknown preset {preset_id!r}")
    cfg = await s_.svc.config.apply_preset(preset_id, "api_user")
    await s_.svc.logger.log("WARNING", "SUPERVISOR", "config_preset_applied", f"Preset {preset_id} applied on request (PAPER)",
                            {"preset": preset_id, "keys": sorted(PRESETS[preset_id]["values"].keys())})
    return {"trading": cfg.model_dump(mode="json")}


@router.get("/sources")
async def sources_status(req: Request) -> dict[str, Any]:
    """Channels, call groups and copied wallets: whether each can be read, and the latest calls and copied trades."""
    return _sources(sup(req))


def _sources(s_: Supervisor) -> dict[str, Any]:
    calls, copy = s_.calls.status(), s_.copy.status()
    return {"reader": calls["reader"], "wallets": copy["reader"], "channels": calls["channels"] + copy["channels"],
            "recent": sorted(calls["recent"] + copy["recent"], key=lambda r: r["at"], reverse=True)}


class ChannelBody(BaseModel):
    source: Literal["telegram", "calls", "copy_wallets"]
    channel: str = Field(..., max_length=200)
    listed: bool = True


@router.post("/sources/channels", dependencies=control)
async def set_channel(req: Request, body: ChannelBody) -> dict[str, Any]:
    s_ = sup(req)
    try:
        if body.source == Source.COPY:
            await s_.copy.set_wallet(body.channel, body.listed, "api_user")
        else:
            await s_.calls.set_channel(Source(body.source), body.channel, body.listed, "api_user")
    except ValidationError as e:
        raise HTTPException(400, detail=e.errors()[0]["msg"]) from None
    except ValueError as e:
        raise HTTPException(400, detail=str(e)) from None
    return _sources(s_)


class PresetBody(BaseModel):
    name: str = Field(..., max_length=60)
    to: str = Field("", max_length=60)  # rename
    overwrite: bool = False  # save


@router.get("/presets")
async def user_presets(req: Request) -> dict[str, Any]:
    svc = sup(req).svc
    try:
        return {"presets": svc.presets.list(), "last_loaded": svc.config.runtime.get("last_user_preset"), "error": None}
    except ValueError as e:  # the file itself is broken: say why instead of showing an empty list
        return {"presets": [], "last_loaded": None, "error": str(e)}


@router.post("/presets/{action}", dependencies=control)
async def change_presets(req: Request, action: Literal["save", "load", "rename", "delete"], body: PresetBody) -> dict[str, Any]:
    s_ = sup(req)
    try:
        if action == "load":
            await s_.load_preset(body.name, "api_user")
        elif action == "save":
            s_.svc.presets.save(body.name, s_.saved_cfg, body.overwrite)
        elif action == "rename":
            s_.svc.presets.rename(body.name, body.to)
        else:
            s_.svc.presets.delete(body.name)
    except ValueError as e:
        raise HTTPException(400, detail=str(e)) from None
    return await user_presets(req)


@router.patch("/config", dependencies=control)
async def patch_config(req: Request, body: ConfigUpdate) -> dict[str, Any]:
    s_ = sup(req)
    try:
        cfg = await s_.svc.config.update_trading(body.values, "api_user")
    except ValidationError as e:
        raise HTTPException(422, detail=[{"loc": er["loc"], "msg": er["msg"]} for er in e.errors()]) from None
    except ValueError as e:
        raise HTTPException(400, detail=str(e)) from None
    await s_.svc.logger.log("WARNING", "SUPERVISOR", "config_updated", f"Configuration updated: {sorted(body.values.keys())}", {"keys": sorted(body.values.keys())})
    return {"trading": cfg.model_dump(mode="json")}


# ------------------------------------------------------------------ control
class KillBody(BaseModel):
    reason: str = Field("manual emergency stop", max_length=200)


@router.post("/control/kill-switch", dependencies=control)
async def kill(req: Request, body: KillBody) -> dict[str, Any]:
    return await sup(req).kill_switch(body.reason, actor="USER", emergency=True)


@router.post("/control/stop-buying", dependencies=control)
async def stop_buying(req: Request) -> dict[str, Any]:
    """Stops every new buy; open positions stay open and keep their exits."""
    return await sup(req).stop_buying(actor="USER")


class BlacklistBody(BaseModel):
    address: str = Field(..., min_length=32, max_length=44)
    kind: Literal["tokens", "devs"]
    listed: bool = True
    note: str = Field("", max_length=200)


@router.get("/blacklist")
async def get_blacklist(req: Request) -> dict[str, Any]:
    return sup(req).svc.config.blacklist


@router.post("/blacklist", dependencies=control)
async def set_blacklist(req: Request, body: BlacklistBody) -> dict[str, Any]:
    s_ = sup(req)
    try:
        await s_.svc.config.set_blacklisted(body.address, body.kind, body.listed, body.note, by="api_user")
    except ValueError as e:
        raise HTTPException(400, detail=str(e)) from None
    await s_.svc.logger.log("WARNING", "SUPERVISOR", "blacklist_changed", f"{body.address} {'added to' if body.listed else 'removed from'} blacklist {body.kind}",
                            {"address": body.address, "kind": body.kind, "listed": body.listed})
    return s_.svc.config.blacklist


@router.post("/control/resume", dependencies=control)
async def resume(req: Request) -> dict[str, Any]:
    await sup(req).resume()
    return {"halted": False}


class ModeBody(BaseModel):
    mode: TradingMode


@router.post("/control/mode", dependencies=control)
async def set_mode(req: Request, body: ModeBody) -> dict[str, Any]:
    try:
        cfg: TradingConfig = await sup(req).set_mode(body.mode)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"mode": cfg.mode.value}


class LiveBody(BaseModel):
    confirmation: str = Field(..., max_length=200)


@router.post("/control/live/authorize", dependencies=control)
async def live_authorize(req: Request, body: LiveBody) -> dict[str, Any]:
    try:
        return await sup(req).authorize_live(body.confirmation)
    except PermissionError as e:
        raise HTTPException(403, str(e)) from None


@router.post("/control/live/revoke", dependencies=control)
async def live_revoke(req: Request) -> dict[str, Any]:
    await sup(req).revoke_live()
    return {"live_authorized": False}


@router.post("/control/scan-now", dependencies=control)
async def scan_now(req: Request) -> dict[str, Any]:
    s_ = sup(req)
    if s_._pipeline_lock.locked():
        raise HTTPException(409, "scan already in progress")
    return await s_.scan_cycle()


class ScalpPick(BaseModel):
    mint: str = Field(min_length=32, max_length=44, pattern=r"^[1-9A-HJ-NP-Za-km-z]+$")
    hours: float = Field(24.0, gt=0, le=168)
    symbol: str | None = Field(None, max_length=32)


@router.get("/scalp-targets")
async def scalp_targets(req: Request) -> list[dict[str, Any]]:
    return sup(req).pinned_status()


@router.post("/scalp-targets", dependencies=control)
async def scalp_pick(req: Request, body: ScalpPick) -> list[dict[str, Any]]:
    """You pick a coin; the bot scalps it with the DEX_SCALPING rules (every check and risk limit still applies)."""
    from solders.pubkey import Pubkey
    try:
        Pubkey.from_string(body.mint)
    except ValueError as e:
        raise HTTPException(422, "not a valid Solana coin address") from e
    s_ = sup(req)
    if str(s_.cfg.strategy) != "SNIPE":
        raise HTTPException(409, "switch the strategy to Snipe first: picked coins are scalped by the Snipe engine")
    try:
        return await s_.pin_scalp(body.mint, body.hours, body.symbol)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/scalp-targets/{mint}/remove", dependencies=control)
async def scalp_unpick(req: Request, mint: str) -> list[dict[str, Any]]:
    return await sup(req).unpin_scalp(mint)


@router.post("/control/scan-pause", dependencies=control)
async def scan_pause(req: Request) -> dict[str, Any]:
    await sup(req).pause_scan()
    return {"scan_paused": True}


@router.post("/control/scan-start", dependencies=control)
async def scan_start(req: Request) -> dict[str, Any]:
    await sup(req).resume_scan()
    return {"scan_paused": False}


# ------------------------------------------------------------------ demo (timed paper run)
class DemoBody(BaseModel):
    starting_balance_usd: float = Field(..., ge=10, le=1_000_000)
    hours: float = Field(..., gt=0, le=48)


@router.get("/demo")
async def demo_get(req: Request) -> dict[str, Any]:
    return await sup(req).demo_report()


@router.post("/demo/start", dependencies=control)
async def demo_start(req: Request, body: DemoBody) -> dict[str, Any]:
    try:
        await sup(req).start_demo(body.starting_balance_usd, body.hours)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return await sup(req).demo_report()


@router.post("/demo/stop", dependencies=control)
async def demo_stop(req: Request) -> dict[str, Any]:
    try:
        await sup(req).stop_demo()
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return await sup(req).demo_report()


@router.post("/proposals/{prop_id}/{decision}", dependencies=control)
async def decide(req: Request, prop_id: int, decision: str) -> dict[str, Any]:
    if decision not in ("approve", "reject"):
        raise HTTPException(404, "unknown decision")
    try:
        return await sup(req).decide_proposal(prop_id, decision == "approve")
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@router.post("/positions/{pos_id}/close", dependencies=control)
async def close_pos(req: Request, pos_id: int) -> dict[str, Any]:
    s_ = sup(req)
    async with s_.svc.db.session() as s:
        p = await s.get(Position, pos_id)
        if p is None:
            raise HTTPException(404, "position not found")
        if p.status != "OPEN":
            raise HTTPException(409, f"position is {p.status}")
        price = p.last_price_usd
    ok = await s_.close_position(pos_id, "MANUAL", price)
    if not ok:
        raise HTTPException(502, "exit failed; see logs (will NOT auto-retry for manual closes unless a rule triggers)")
    return {"closed": True}


# ------------------------------------------------------------------ funds (deposit / withdraw, native SOL)
class WithdrawBody(BaseModel):
    amount_sol: str = Field(..., min_length=1, max_length=24, description='decimal SOL amount (e.g. "0.5") or "all"')
    confirmation: str = Field(..., max_length=200)


def _funds(req: Request):  # noqa: ANN202
    f = req.app.state.services.funds
    if f is None:
        raise HTTPException(503, "funds module unavailable")
    return f


@router.get("/funds")
async def funds_overview(req: Request) -> dict[str, Any]:
    """Deposit address + live SOL balance + withdrawable amount + recent deposits/withdrawals."""
    return await _funds(req).overview()


@router.post("/funds/withdraw", dependencies=control)
async def funds_withdraw(req: Request, body: WithdrawBody) -> dict[str, Any]:
    """Withdraw SOL to the server-configured WITHDRAW_ADDRESS (the destination can never be chosen here)."""
    try:
        amount = parse_amount_sol(body.amount_sol)
        return await _funds(req).withdraw_with_phrase(amount, body.confirmation, actor="USER")
    except PermissionError as e:
        raise HTTPException(403, str(e)) from None
    except FundsError as e:
        raise HTTPException(400, str(e)) from None
