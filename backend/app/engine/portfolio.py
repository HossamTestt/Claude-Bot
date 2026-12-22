"""Portfolio accounting & performance metrics (computed from persisted records)."""
from __future__ import annotations

from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.risk import PortfolioState
from app.db.models import FundTransfer, Order, PaperAccount, Position, PortfolioSnapshot


def day_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return datetime.combine(now.date(), time.min, tzinfo=UTC)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


async def paper_account(s: AsyncSession, starting_balance: float) -> PaperAccount:
    acc = (await s.execute(select(PaperAccount).where(PaperAccount.active.is_(True)).order_by(PaperAccount.id.desc()))).scalars().first()
    if acc is None:
        acc = PaperAccount(starting_balance_usd=starting_balance, cash_usd=starting_balance, active=True)
        s.add(acc)
        await s.flush()
    return acc


def position_value(p: Position) -> float:
    price = p.last_price_usd if p.last_price_usd is not None else p.entry_price_usd
    return int(p.qty_raw) / 10**p.decimals * price


def open_pnl(p: Position) -> float:
    """Result so far of an open position: what is still held plus what a partial sell already brought in."""
    return position_value(p) + (p.partial_proceeds_usd or 0.0) - (p.partial_fees_usd or 0.0) - p.cost_usd


async def open_positions(s: AsyncSession, mode: str) -> list[Position]:
    return list((await s.execute(select(Position).where(Position.mode == mode, Position.status.in_(("OPEN", "CLOSING"))))).scalars())


def metrics_from_closed(closed: list[Position]) -> dict[str, Any]:
    pnl = [p.realized_pnl_usd or 0.0 for p in closed]
    wins = [x for x in pnl if x > 0]
    losses = [x for x in pnl if x <= 0]
    gross_win, gross_loss = sum(wins), -sum(losses)
    # equity curve over realized P&L, in close order, for max drawdown
    peak = cur = 0.0
    max_dd = 0.0
    for x in pnl:
        cur += x
        peak = max(peak, cur)
        max_dd = max(max_dd, peak - cur)
    best = max(closed, key=lambda p: p.realized_pnl_usd or 0, default=None)
    worst = min(closed, key=lambda p: p.realized_pnl_usd or 0, default=None)
    return {
        "total_trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / len(closed), 4) if closed else None,
        "realized_pnl_usd": round(sum(pnl), 4),
        "profit_factor": round(gross_win / gross_loss, 4) if gross_loss > 0 else (None if not wins else "inf"),
        "avg_win_usd": round(gross_win / len(wins), 4) if wins else None,
        "avg_loss_usd": round(-gross_loss / len(losses), 4) if losses else None,
        "best_trade": {"id": best.id, "symbol": best.token.symbol, "pnl_usd": best.realized_pnl_usd} if best else None,
        "worst_trade": {"id": worst.id, "symbol": worst.token.symbol, "pnl_usd": worst.realized_pnl_usd} if worst else None,
        "max_drawdown_realized_usd": round(max_dd, 4),
        "total_fees_usd": round(sum((p.entry_fees_usd or 0) + (p.exit_fees_usd or 0) for p in closed), 4),
    }


def consecutive_losses(closed_desc: list[Position]) -> int:
    n = 0
    for p in closed_desc:
        if (p.realized_pnl_usd or 0) <= 0:
            n += 1
        else:
            break
    return n


async def _net_transfers_usd(s: AsyncSession, mode: str, since: datetime, sol_price_usd: float | None) -> float:
    """USD value (at the current SOL price) of net deposits minus withdrawals since `since`. LIVE only."""
    if mode != "LIVE" or not sol_price_usd:
        return 0.0
    when = func.coalesce(FundTransfer.block_time, FundTransfer.created_at)
    dep = await s.scalar(select(func.coalesce(func.sum(FundTransfer.amount_lamports), 0)).where(
        FundTransfer.kind == "DEPOSIT", FundTransfer.status == "CONFIRMED", when >= since))
    wd = await s.scalar(select(func.coalesce(func.sum(FundTransfer.amount_lamports + FundTransfer.fee_lamports), 0)).where(
        FundTransfer.kind == "WITHDRAW", FundTransfer.status.in_(("CONFIRMED", "SUBMITTED")), when >= since))
    return (int(dep or 0) - int(wd or 0)) / 1_000_000_000 * sol_price_usd


async def portfolio_state(
    s: AsyncSession,
    mode: str,
    cash_usd: float,
    cooldown_minutes: float,
    now: datetime | None = None,
    *,
    scalp_enabled: bool = False,
    scalp_cooldown_minutes: float = 1.0,
    scalp_max_reentries: int = 3,
    since: datetime | None = None,
    streak_since: datetime | None = None,
    sol_price_usd: float | None = None,
) -> tuple[PortfolioState, dict[str, Any]]:
    """`since` scopes history (closed trades, snapshots, trade counts) to a session, e.g. a demo run
    on a fresh paper account, so results from an earlier account don't leak into its risk limits."""
    now = now or datetime.now(UTC)
    ds = day_start(now)
    if since is not None and since > ds:
        ds_hist = since
    else:
        ds_hist = ds
    opens = await open_positions(s, mode)
    exposure = sum(position_value(p) for p in opens)
    profile_open: dict[str, int] = {}
    profile_exposure: dict[str, float] = {}
    for p in opens:
        if p.profile:
            profile_open[p.profile] = profile_open.get(p.profile, 0) + 1
            profile_exposure[p.profile] = profile_exposure.get(p.profile, 0.0) + position_value(p)
    unrealized = sum(open_pnl(p) for p in opens)
    equity = cash_usd + exposure
    closed_today = list((await s.execute(select(Position).where(Position.mode == mode, Position.status == "CLOSED", Position.closed_at >= ds_hist))).scalars())
    realized_today = sum(p.realized_pnl_usd or 0 for p in closed_today)
    # day-start equity reconstructed from today's activity: equity now minus today's P&L
    unrealized_opened_today = sum(open_pnl(p) for p in opens if _aware(p.created_at) >= ds)
    snap = (await s.execute(select(PortfolioSnapshot).where(PortfolioSnapshot.mode == mode, PortfolioSnapshot.created_at < ds,
                                                           *([PortfolioSnapshot.created_at >= since] if since is not None else []))
                            .order_by(PortfolioSnapshot.created_at.desc()).limit(1))).scalars().first()
    # A deposit or withdrawal moves equity but is NOT a trading gain/loss. Without this, withdrawing half the wallet
    # would look like a 50% daily drawdown and trip the risk halt (and a deposit would hide real losses).
    # (The fallback below is already transfer-neutral because it is derived from current equity minus P&L.)
    net_transfers_usd = await _net_transfers_usd(s, mode, ds, sol_price_usd)
    day_start_equity = snap.equity_usd + net_transfers_usd if snap else equity - realized_today - unrealized_opened_today
    trades_today = (await s.execute(select(func.count(Order.id)).where(Order.mode == mode, Order.side == "BUY", Order.status == "FILLED", Order.created_at >= ds_hist))).scalar_one()
    recent_closed = list((await s.execute(select(Position).where(Position.mode == mode, Position.status == "CLOSED",
                                                                 *([Position.closed_at >= since] if since is not None else []))
                                          .order_by(Position.closed_at.desc()).limit(50))).scalars())
    cooldown_cut = now.timestamp() - cooldown_minutes * 60
    scalp_cut = now.timestamp() - scalp_cooldown_minutes * 60
    win_counts: dict[str, int] = {}
    for p in recent_closed:
        if (p.realized_pnl_usd or 0) > 0:
            win_counts[p.token.mint] = win_counts.get(p.token.mint, 0) + 1
    cooldown: set[str] = set()
    for p in recent_closed:
        if not p.closed_at:
            continue
        ts = _aware(p.closed_at).timestamp()
        mint = p.token.mint
        can_scalp = (
            scalp_enabled
            and (p.realized_pnl_usd or 0) > 0
            and p.exit_reason in ("TRAILING_STOP", "TAKE_PROFIT")
            and win_counts.get(mint, 0) <= scalp_max_reentries
        )
        cut = scalp_cut if can_scalp else cooldown_cut
        if ts >= cut:
            cooldown.add(mint)
    pf = PortfolioState(
        equity_usd=equity, cash_usd=cash_usd, exposure_usd=exposure, open_positions=len(opens),
        day_start_equity_usd=day_start_equity, trades_today=int(trades_today),
        # after you resume trading, the loss streak restarts (otherwise old losses would halt it again at once)
        consecutive_losses=consecutive_losses([p for p in recent_closed if streak_since is None or (p.closed_at and _aware(p.closed_at) >= streak_since)]), held_mints={p.token.mint for p in opens}, cooldown_mints=cooldown,
        profile_open=profile_open, profile_exposure_usd=profile_exposure,
        sol_price_usd=sol_price_usd, pnl_today_usd=realized_today + unrealized_opened_today,
    )
    extra = {"unrealized_pnl_usd": unrealized, "realized_today_usd": realized_today}
    return pf, extra
