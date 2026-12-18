"""AGENT 01 — SCOUT: discover new Solana token opportunities."""
from __future__ import annotations

from datetime import UTC, datetime

from app.agents.base import BaseAgent
from app.integrations.dexscreener import DexScreenerClient, parse_pair
from app.integrations.geckoterminal import GeckoTerminalClient
from app.integrations.pumpportal import PumpPortalClient
from app.schemas.agents import Candidate, MarketData
from app.schemas.config import SnipeProfile, Strategy, TradingConfig

IGNORED_MINTS = {
    "So11111111111111111111111111111111111111112",  # wSOL
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}


def detect_signals(m: MarketData) -> list[str]:
    sig: list[str] = []
    if m.volume_m5 is not None and m.volume_h1:
        # m5 volume running at > 2x the hour's average 5-minute pace
        if m.volume_m5 > 2 * (m.volume_h1 / 12):
            sig.append("volume_spike")
    if m.buys_m5 is not None and m.sells_m5 is not None and m.buys_m5 >= 10 and m.buys_m5 > 1.5 * max(m.sells_m5, 1):
        sig.append("buyer_surge")
    if m.price_change_h1 is not None and m.price_change_h1 > 20:
        sig.append("price_breakout")
    if m.pair_created_at and (m.fetched_at - m.pair_created_at).total_seconds() < 3600:
        sig.append("new_pair")
    return sig


class ScoutAgent(BaseAgent):
    name = "SCOUT"
    code = "01"
    role = "Token discovery & market monitoring"

    def __init__(self, dex: DexScreenerClient, logger=None, pumpportal: PumpPortalClient | None = None,  # noqa: ANN001
                 gecko: GeckoTerminalClient | None = None) -> None:
        super().__init__(logger)
        self.dex = dex
        self.pumpportal = pumpportal
        self.gecko = gecko

    async def scan(self, cfg: TradingConfig, skip_mints: set[str], extra_mints: list[str] | None = None) -> list[Candidate]:
        """Discover candidates. `skip_mints` = recently processed / held / cooling-down tokens (dedup)."""
        async with self.task("scan") as ctx:
            discovered = await self.dex.latest_solana_mints()
            sources = dict(discovered)
            if self.pumpportal is not None:
                for m, src in self.pumpportal.recent_mints(graduated_only=cfg.pump_graduated_only):
                    sources.setdefault(m, src)
            if self.gecko is not None and cfg.strategy == Strategy.SNIPE and SnipeProfile.NEW_POOL in cfg.snipe_profiles:
                try:  # pools that just got liquidity; DexScreener then supplies the market data
                    for m, _dex, _at in await self.gecko.new_pools():
                        sources[m] = "new_pool"
                except Exception as e:  # noqa: BLE001 - discovery source down: the other sources still run
                    self.stats.extra["new_pools_error"] = f"{type(e).__name__}: {e}"[:200]
            for m in extra_mints or []:
                sources.setdefault(m, "watchlist")
            mints = [m for m in sources if m not in skip_mints and m not in IGNORED_MINTS]
            self.stats.extra["last_discovered"] = len(sources)
            self.stats.extra["last_skipped_dedup"] = len(sources) - len(mints)
            if not mints:
                return []
            pairs = await self.dex.pairs_for_mints(mints)
            now = datetime.now(UTC)
            cands: list[Candidate] = []
            for mint, pair in pairs.items():
                md = parse_pair(pair, now)
                if md.price_usd is None:
                    continue
                base = pair.get("baseToken") or {}
                cands.append(Candidate(mint=mint, symbol=base.get("symbol"), name=base.get("name"),
                                       discovery_source=sources.get(mint, "dexscreener"), market=md,
                                       signals=detect_signals(md)))
            # rank: graduated movers & hot tokens first, then signals, then 1h volume
            cands.sort(
                key=lambda c: (
                    2 if c.discovery_source == "new_pool" else 1 if c.discovery_source in ("pumpportal_migrate", "dexscreener_hot") else 0,
                    len(c.signals),
                    c.market.volume_h1 or 0,
                ),
                reverse=True,
            )
            out = cands[: cfg.max_candidates_per_scan]
            ctx["items_out"] = len(out)
            self.stats.extra["last_candidates"] = len(out)
            return out
