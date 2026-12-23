"""Where a coin came from, and the rule that no coin is bought twice from different sources.

The first source to buy a coin claims it (table token_claims), in the same transaction that approves the order and before
the order is sent. From then on only that source may buy it again (exception: a launch sniped on the Pump.fun curve and
sold may be scalped later in its DEX pool). PAPER and LIVE are claimed separately, so a source being
tested on paper never blocks a real one. A manual buy claims a free coin too, but is never blocked by a claim: it is the
user's own decision (a coin that is still held is refused before that).
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Position, TokenClaim
from app.schemas.agents import MarketData
from app.schemas.config import SnipeProfile, Source, SourceRules, TradingConfig

LABELS = {Source.PUMPFUN: "Pump.fun launches", Source.DEX: "DEX coins", Source.TELEGRAM: "Telegram channels", Source.CALLS: "Call groups",
          Source.COPY: "Copy trading", Source.MANUAL: "a manual buy"}

SIGNAL_SOURCES = (Source.TELEGRAM, Source.CALLS, Source.COPY)  # someone else picked the coin: no entry signal of ours, one buy per coin


def source_of(profile: SnipeProfile | str | None) -> Source:
    """The source of a scanned coin."""
    return Source.PUMPFUN if profile == SnipeProfile.PUMP_FUN_EARLY_LAUNCH else Source.DEX


def rules_for(cfg: TradingConfig, source: Source) -> SourceRules | None:
    """None for a manual buy: it follows the trading mode and has no settings of its own."""
    return getattr(cfg.sources, source.value, None)


def source_config(cfg: TradingConfig, source: Source) -> TradingConfig:
    """The settings one source trades with: its own buy amount, and a holder limit that can only be stricter."""
    r = rules_for(cfg, source)
    update: dict[str, float] = {}
    if r and r.buy_sol:
        update["buy_amount_sol"] = r.buy_sol
    if r and r.max_top10_pct:
        update["safety_max_top10_pct"] = min(cfg.safety_max_top10_pct, r.max_top10_pct)
    return cfg.model_copy(update=update) if update else cfg


def cap_buy(cfg: TradingConfig, source: Source, size_usd: float | None, sol_usd: float | None) -> TradingConfig:
    """Apply the source's max per trade, when it has one, to the size the settings give."""
    limit = getattr(rules_for(cfg, source), "max_buy_sol", 0)
    if limit and (not sol_usd or (size_usd or 0) > limit * sol_usd):
        return cfg.model_copy(update={"buy_amount_sol": limit})  # without a SOL price the entry is refused later on
    return cfg


def source_issues(cfg: TradingConfig, source: Source, m: MarketData) -> list[str]:
    """The source's own filters, on top of the strategy's filters and the safety checks. A value that is unknown fails."""
    r = rules_for(cfg, source)
    if r is None:
        return []
    out = []
    for value, limit, floor, name in ((m.liquidity_usd, r.min_liquidity_usd, True, "liquidity"),
                                      (m.market_cap_usd, r.min_market_cap_usd, True, "market cap"),
                                      (m.market_cap_usd, r.max_market_cap_usd, False, "market cap")):
        if not limit:
            continue
        if value is None:
            out.append(f"{name} unknown ({LABELS[source]} filter)")
        elif value < limit if floor else value > limit:
            out.append(f"{name} ${value:,.0f} {'below' if floor else 'above'} the {LABELS[source]} limit ${limit:,.0f}")
    return out


async def claim_issue(s: AsyncSession, token_id: int, mode: str, source: Source, since: datetime | None, picked: bool = False) -> str | None:
    """Why this source may not buy the coin, or None. `since`: claims older than the current paper account do not count.
    `picked`: the user pinned this coin for the bot, so his own manual buy does not block it."""
    c = await s.get(TokenClaim, (token_id, mode))
    if c is None or source in (Source.MANUAL, c.source) or _old(c, since) or (picked and c.source == Source.MANUAL):
        return None
    if source == Source.DEX and c.source == Source.PUMPFUN and await _launch_trade_over(s, token_id, mode):
        return None  # sniped on the bonding curve and sold: the scanner may scalp it in its DEX pool
    return f"already bought by {LABELS.get(Source(c.source), c.source)}: no other source may buy it again"


async def claimed_by(s: AsyncSession, token_id: int, mode: str, since: datetime | None) -> Source | None:
    c = await s.get(TokenClaim, (token_id, mode))
    return None if c is None or _old(c, since) else Source(c.source)


async def claim(s: AsyncSession, token_id: int, mode: str, source: Source, since: datetime | None) -> bool:
    """Take the coin (call claim_issue first, in the same transaction). True when this call created the claim."""
    c = await s.get(TokenClaim, (token_id, mode))
    if c is not None and not _old(c, since):
        return False
    if c is None:
        s.add(TokenClaim(token_id=token_id, mode=mode, source=source.value))
    else:
        c.source, c.created_at = source.value, datetime.now(UTC)
    await s.flush()
    return True


async def release(s: AsyncSession, token_id: int, mode: str) -> None:
    """Give the coin back after a buy that certainly did not go through."""
    c = await s.get(TokenClaim, (token_id, mode))
    if c is not None:
        await s.delete(c)


async def is_held(s: AsyncSession, token_id: int, mode: str) -> bool:
    return (await s.execute(select(Position.id).where(Position.token_id == token_id, Position.mode == mode, Position.status != "CLOSED").limit(1))).first() is not None


async def _launch_trade_over(s: AsyncSession, token_id: int, mode: str) -> bool:
    return (await s.execute(select(Position.id).where(Position.token_id == token_id, Position.mode == mode, Position.status == "CLOSED",
                                                      Position.source == Source.PUMPFUN.value).limit(1))).first() is not None


def _old(c: TokenClaim, since: datetime | None) -> bool:
    if since is None:
        return False
    at = c.created_at if c.created_at.tzinfo else c.created_at.replace(tzinfo=UTC)
    return at < since
