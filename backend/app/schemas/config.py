"""Runtime trading configuration (persisted in DB, editable from the dashboard).

All defaults are *initial, configurable* values — not validated or optimal settings.
"""
from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TradingMode(StrEnum):
    PAPER = "PAPER"
    APPROVAL = "APPROVAL"
    LIVE = "LIVE"


class Strategy(StrEnum):
    STANDARD = "STANDARD"  # full security filter + score threshold, slower swings
    SNIPE = "SNIPE"  # "snatch & run": any token with live buy momentum, tiny quick profit, fast exit


class SnipeProfile(StrEnum):
    """SNIPE discovery/trading profiles. Each one has its OWN filters (see the early_/pumpswap_/scalp_dex_ fields)."""
    PUMP_FUN_EARLY_LAUNCH = "PUMP_FUN_EARLY_LAUNCH"  # bonding-curve tokens, data read on-chain (not from DexScreener)
    PUMPSWAP_DEX = "PUMPSWAP_DEX"  # freshly graduated tokens trading in a PumpSwap pool
    DEX_SCALPING = "DEX_SCALPING"  # established DEX pairs: healthy pullback + bounce scalps
    NEW_POOL = "NEW_POOL"  # a pool that just got liquidity (Raydium / PumpSwap / Meteora): quick fixed-target trade


class EmergencyAction(StrEnum):
    CLOSE_ALL = "CLOSE_ALL"
    HOLD = "HOLD"  # halt new entries, keep monitoring stops on existing positions


class ScoringWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")
    momentum: float = Field(15, ge=0, le=100)
    volume_growth: float = Field(12, ge=0, le=100)
    liquidity: float = Field(14, ge=0, le=100)
    market_cap: float = Field(8, ge=0, le=100)
    buy_pressure: float = Field(14, ge=0, le=100)
    trade_activity: float = Field(10, ge=0, le=100)
    holder_distribution: float = Field(12, ge=0, le=100)
    holder_growth: float = Field(5, ge=0, le=100)
    volatility: float = Field(5, ge=0, le=100)
    token_age: float = Field(5, ge=0, le=100)
    smart_wallets: float = Field(0, ge=0, le=100)  # no reliable free data source → 0 by default


class FilterRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reject_mint_authority: bool = True
    reject_freeze_authority: bool = True
    min_liquidity_usd: float = Field(15_000, ge=0)
    max_top10_holder_pct: float = Field(35, ge=0, le=100)
    max_single_holder_pct: float = Field(12, ge=0, le=100)
    min_lp_locked_pct: float = Field(80, ge=0, le=100)  # below → REVIEW
    reject_transfer_fee: bool = True
    reject_danger_risks: bool = True
    min_token_age_minutes: float = Field(10, ge=0)  # younger → REVIEW
    max_token_age_hours: float = Field(24 * 14, ge=0)  # older → REJECT (not a "new opportunity")
    review_on_insider_network: bool = True
    min_h1_sells_if_buys: int = Field(5, ge=0)  # buys but ~no sells in 1h → honeypot-like REJECT


class SettingsMode(StrEnum):
    BASIC = "BASIC"  # the basic_* fields decide; everything else comes from a template (effective_config)
    ADVANCED = "ADVANCED"  # every setting is used as saved


class BasicMode(StrEnum):
    SNIPE = "SNIPE"  # new launches and new pools
    TRADE = "TRADE"  # the STANDARD strategy: full filter and score
    SCALP = "SCALP"  # pullbacks on established pairs and graduated coins


class SimpleStyle(StrEnum):
    """The two simple ways to trade (Telegram home menu). Each buys any coin that is not a scam, has real buyers AND
    sellers, and is inside its holder / market-cap limits: no chart signal, no profiles, no market mood."""
    OFF = "OFF"  # the detailed settings decide (advanced)
    CAPTAIN = "CAPTAIN"  # الكابتن معتمد: big target, trailing stop
    SNATCH = "SNATCH"  # انتش واجري: small fixed profit, again after a win


class PriorityLevel(StrEnum):
    """Jupiter's names: how much others paid recently for the same accounts."""
    MEDIUM = "medium"
    HIGH = "high"
    VERY_HIGH = "veryHigh"


class Source(StrEnum):
    """What brought a coin to the bot (engine/sources.py)."""
    PUMPFUN = "pumpfun"  # new launches still on the Pump.fun bonding curve
    DEX = "dex"  # pools and pairs found by the scanner, graduated coins included
    TELEGRAM = "telegram"  # a coin address posted in a Telegram channel
    CALLS = "calls"  # called in call groups, optionally by several of them
    COPY = "copy_wallets"  # a wallet the user follows bought it
    MANUAL = "manual"  # bought by hand from Telegram: no settings of its own


class SourceRules(BaseModel):
    """One coin source. Its filters come on top of the strategy's own and of the safety checks: they can only be stricter."""
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    paper: bool = True  # this source never uses real money, whatever the trading mode is
    buy_sol: float = Field(0, ge=0, le=100)  # 0 = the general buy amount
    min_liquidity_usd: float = Field(0, ge=0)  # 0 = no extra limit, here and below
    min_market_cap_usd: float = Field(0, ge=0)
    max_market_cap_usd: float = Field(0, ge=0)
    max_top10_pct: float = Field(0, ge=0, le=100)

    @model_validator(mode="after")
    def _caps(self) -> SourceRules:
        if self.max_market_cap_usd and self.min_market_cap_usd > self.max_market_cap_usd:
            raise ValueError("the source's min market cap is above its max market cap")
        return self


def channel_ref(text: str) -> str:
    """One way to write a Telegram channel: @name, its id (-100...), or +hash for a private invite link."""
    t = text.strip()
    link = re.fullmatch(r"(?:https?://)?(?:www\.)?(?:t|telegram)\.me/(?:s/)?(.+)", t, re.I)
    if link:
        path = link[1].split("?")[0].strip("/")
        parts = path.split("/")
        if parts[0].lower() == "joinchat" and len(parts) > 1:
            path = "+" + parts[1]
        elif parts[0].lower() == "c" and len(parts) > 1:
            path = parts[1]  # t.me/c/<id>/<message>
        else:
            path = parts[0]
        t = path
    if re.fullmatch(r"-?\d{5,20}", t):
        return t if t.startswith("-") else f"-100{t}"
    if re.fullmatch(r"\+(?=.*[A-Za-z_-])[\w-]{10,64}", t, re.A):
        return t
    name = t.removeprefix("@")
    if re.fullmatch(r"[A-Za-z]\w{3,31}", name, re.A):
        return f"@{name.lower()}"
    raise ValueError(f"{text.strip()[:60]!r} is not a Telegram channel: use its @name, its link or its id")


class ChannelRules(SourceRules):
    """Buys a coin when its address is posted in one of the channels."""
    channels: list[str] = Field(default_factory=list, max_length=50)
    admins_only: bool = True  # in a group anyone can post an address: only its admins count

    @field_validator("channels")
    @classmethod
    def _channels(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(channel_ref(c) for c in v))


class CallRules(ChannelRules):
    min_channels: int = Field(1, ge=1, le=20)  # buy only when this many groups call the coin...
    window_minutes: float = Field(10, gt=0, le=1440)  # ...within this time


def wallet_address(text: str) -> str:
    from solders.pubkey import Pubkey

    t = text.strip().removeprefix("https://solscan.io/account/").split("?")[0].strip("/")
    try:
        Pubkey.from_string(t)
    except ValueError:
        raise ValueError(f"{text.strip()[:60]!r} is not a Solana wallet address") from None
    return t


class CopyRules(SourceRules):
    """Copies the buys of the wallets, with the user's own amount."""
    wallets: list[str] = Field(default_factory=list, max_length=20)
    max_buy_sol: float = Field(0, ge=0, le=100)  # never more than this per trade, whatever the amount settings say (0 = no extra cap)
    delay_seconds: float = Field(0, ge=0, le=600)  # wait this long after their buy
    min_trade_sol: float = Field(0.05, ge=0, le=1000)  # ignore their buys below this
    copy_sells: bool = True  # sell the same part when they sell

    @field_validator("wallets")
    @classmethod
    def _wallets(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(wallet_address(w) for w in v))


class SourcesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pumpfun: SourceRules = Field(default_factory=SourceRules)
    dex: SourceRules = Field(default_factory=SourceRules)
    telegram: ChannelRules = Field(default_factory=ChannelRules)
    calls: CallRules = Field(default_factory=CallRules)
    copy_wallets: CopyRules = Field(default_factory=CopyRules)

    @model_validator(mode="after")
    def _one_list(self) -> SourcesConfig:
        both = set(self.telegram.channels) & set(self.calls.channels)
        if both:
            raise ValueError(f"{', '.join(sorted(both))}: a channel can be in one list only, Telegram channels or call groups")
        return self


MAX_TP_LEVELS = 6


def parse_tp_levels(text: str) -> list[list[float]]:
    """"50:25, 100:50" -> [[50, 25], [100, 50]]: at +50% sell 25% of the position, at +100% sell 50% of it."""
    out: list[list[float]] = []
    for part in (x for x in text.replace("%", "").split(",") if x.strip()):
        try:
            gain, share = (float(x) for x in part.split(":"))
        except ValueError:
            raise ValueError(f"take-profit level {part.strip()!r}: write it as gain:share, e.g. 50:25") from None
        if not (0 < gain <= 10_000 and 0 < share <= 100):  # also refuses nan
            raise ValueError(f"take-profit level {part.strip()!r}: the gain must be above 0 and the share between 0 and 100")
        if out and gain <= out[-1][0]:
            raise ValueError("take-profit levels must go up")
        out.append([gain, share])
    if len(out) > MAX_TP_LEVELS:
        raise ValueError(f"at most {MAX_TP_LEVELS} take-profit levels")
    if sum(share for _, share in out) > 100:
        raise ValueError("take-profit levels sell more than 100% of the position")
    return out


class TradingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: TradingMode = TradingMode.PAPER
    autonomous: bool = True  # False = pipeline analyses but never opens positions

    # --- coin sources: used in Basic and Advanced mode alike ---
    sources: SourcesConfig = Field(default_factory=SourcesConfig)

    # --- Basic mode: the only trading settings used while settings_mode is BASIC (see effective_config) ---
    settings_mode: SettingsMode = SettingsMode.ADVANCED
    basic_mode: BasicMode = BasicMode.SNIPE
    basic_buy_sol: float = Field(0.05, gt=0, le=10)
    basic_take_profit_pct: float = Field(25.0, ge=1, le=500)
    basic_stop_loss_pct: float = Field(12.0, ge=1, le=50)
    stop_loss_enabled: bool = True
    basic_max_open_positions: int = Field(2, ge=1, le=20)

    # --- the simple ways to trade (see SimpleStyle and simple_rules) ---
    simple_style: SimpleStyle = SimpleStyle.OFF
    simple_daily_loss_usd: float = Field(100.0, ge=0)  # today's loss (closed + open) that stops buying; 0 = off
    # Rug guards shared by both simple styles (the coins rugged in Dec 2026 had a creator with past rugs, a pool minutes old,
    # thin liquidity, or insider wallet groups holding a big part of the supply)
    simple_min_liquidity_usd: float = Field(10_000.0, ge=0)  # 0 = off
    simple_min_pair_age_minutes: float = Field(15.0, ge=0)  # 0 = off
    simple_max_insider_pct: float = Field(30.0, ge=0, le=100)  # insider wallet groups' share of the supply; 100 = off
    simple_reject_danger_risks: bool = True  # RugCheck "danger" findings (e.g. a creator who rugged before)
    captain_min_holders: int = Field(250, ge=0)
    captain_min_market_cap_usd: float = Field(10_000, ge=0)
    captain_max_market_cap_usd: float = Field(0.0, ge=0)  # 0 = no limit
    captain_buy_usd: float = Field(50.0, gt=0)
    captain_stop_loss_enabled: bool = True
    captain_stop_loss_pct: float = Field(30.0, gt=0, le=90)
    captain_take_profit_pct: float = Field(200.0, gt=0, le=1000)
    captain_trailing_activation_pct: float = Field(100.0, gt=0, le=1000)
    captain_trailing_distance_pct: float = Field(25.0, gt=0, le=90)
    captain_max_hold_minutes: float = Field(720.0, gt=0)
    captain_max_open_positions: int = Field(5, ge=1, le=50)
    captain_min_buys_h1: int = Field(100, ge=0)  # enough buyers: buys in the last hour (0 = off)
    captain_min_buy_ratio: float = Field(1.2, ge=0, le=20)  # more buying than selling: 1h buys / sells (0 = off)
    captain_require_socials: bool = False  # only coins with a website or social media
    captain_min_liquidity_usd: float = Field(10_000.0, ge=0)  # 0 = off (Snatch & run uses simple_min_liquidity_usd)
    captain_min_age_minutes: float = Field(15.0, ge=0)  # 0 = off (Snatch & run uses simple_min_pair_age_minutes)
    captain_max_age_hours: float = Field(0.0, ge=0)  # 0 = no limit
    snatch_min_holders: int = Field(50, ge=0)
    snatch_min_market_cap_usd: float = Field(0.0, ge=0)  # 0 = no limit
    snatch_max_market_cap_usd: float = Field(0.0, ge=0)  # 0 = no limit
    snatch_buy_usd: float = Field(20.0, gt=0)
    snatch_buy_dip_pct: float = Field(5.0, ge=0, le=50)  # buy while it is still going down: 5-minute change at most -x% (0 = off)
    snatch_take_profit_pct: float = Field(30.0, gt=0, le=1000)
    snatch_stop_loss_enabled: bool = False
    snatch_stop_loss_pct: float = Field(15.0, gt=0, le=90)
    snatch_max_hold_minutes: float = Field(60.0, gt=0)
    snatch_max_open_positions: int = Field(10, ge=1, le=50)

    # --- amounts in SOL, for both strategies (0 = off: the % / $ settings below decide) ---
    buy_amount_sol: float = Field(0.0, ge=0, le=100)  # replaces position % and max position $
    max_total_exposure_sol: float = Field(0.0, ge=0)
    daily_loss_limit_sol: float = Field(0.0, ge=0)  # today's trading loss, closed and open: reaching it stops all buying
    tp_levels: str = ""  # "50:25, 100:50" replaces the single take-profit; what is left rides the trailing stop
    # --- what a real transaction pays to get in quickly (brokers.fees_for) ---
    priority_level: PriorityLevel = PriorityLevel.HIGH
    max_priority_fee_sol: float = Field(0.0002, ge=0, le=0.02)  # never more than this per transaction
    jito_tip_sol: float = Field(0.0, ge=0, le=0.02)  # buys only, instead of the priority fee (0 = off)
    buy_retries: int = Field(1, ge=0, le=5)  # only after an attempt that provably did not go through

    @field_validator("jito_tip_sol")
    @classmethod
    def _jito_tip(cls, v: float) -> float:
        if 0 < v < 0.000001:
            raise ValueError("Jito accepts tips from 0.000001 SOL (0 = off)")
        return v

    @field_validator("tp_levels")
    @classmethod
    def _tp_levels(cls, v: str) -> str:
        return ", ".join(f"{g:g}:{s:g}" for g, s in parse_tp_levels(v))

    # analyst thresholds
    min_score: float = Field(80, ge=0, le=100)
    watchlist_score: float = Field(65, ge=0, le=100)
    high_priority_score: float = Field(90, ge=0, le=100)
    min_confidence: float = Field(0.70, ge=0, le=1)
    weights: ScoringWeights = ScoringWeights()
    filters: FilterRules = FilterRules()

    # --- safety gate (engine/safety.py): checked before EVERY buy, in every mode and for every source ---
    # Only the thresholds can be edited. The bounds are deliberate: no value switches a check off. Mint and freeze authority,
    # restrictive Token-2022 extensions and the simulated sell have no threshold at all: failing one always skips the coin.
    safety_max_top10_pct: float = Field(40.0, ge=5, le=70)
    safety_max_dev_pct: float = Field(10.0, ge=0, le=30)
    safety_min_liquidity_usd: float = Field(5_000, ge=1_000)  # DEX pools
    safety_min_curve_sol: float = Field(2.0, ge=0.5, le=85)  # bonding curve: the SOL that sells are paid from
    safety_min_market_cap_usd: float = Field(6_000, ge=1_000)
    safety_min_lp_locked_pct: float = Field(90.0, ge=50, le=100)  # of the pool being traded; a bonding curve has no LP
    safety_max_tax_pct: float = Field(0.0, ge=0, le=10)  # Token-2022 transfer fee, charged on buys and on sells
    safety_max_round_trip_loss_pct: float = Field(10.0, ge=1, le=25)  # quoted: buy our size and sell it straight back

    # risk
    max_position_pct: float = Field(1.0, gt=0, le=100)
    max_position_usd: float = Field(10, gt=0)
    max_portfolio_exposure_pct: float = Field(10.0, gt=0, le=100)
    max_open_positions: int = Field(3, ge=0, le=50)
    stop_loss_pct: float = Field(10.0, gt=0, le=90)
    take_profit_pct: float = Field(20.0, gt=0, le=1000)
    trailing_activation_pct: float = Field(8.0, gt=0, le=1000)
    trailing_distance_pct: float = Field(4.0, gt=0, le=90)
    max_daily_drawdown_pct: float = Field(5.0, gt=0, le=100)
    max_consecutive_losses: int = Field(4, ge=1)
    max_daily_trades: int = Field(20, ge=0)
    max_slippage_bps: int = Field(300, ge=1, le=5000)
    max_price_impact_pct: float = Field(3.0, gt=0, le=50)
    max_pool_share_pct: float = Field(1.0, gt=0, le=100)  # position ≤ x% of pool liquidity
    max_hold_minutes: float = Field(30, gt=0)
    token_cooldown_minutes: float = Field(120, ge=0)
    scalp_enabled: bool = True
    scalp_pullback_pct: float = Field(5.0, ge=1.0, le=80.0)
    scalp_min_buys_m5: int = Field(10, ge=1)
    scalp_min_buy_ratio: float = Field(1.3, ge=1.0, le=10.0)
    scalp_max_reentries: int = Field(2, ge=1, le=20)
    scalp_reentry_cooldown_minutes: float = Field(5.0, ge=0.0, le=60.0)
    # --- SNIPE strategy ("snatch & run") ---
    # Skips the slow STANDARD score/LP-lock rules, but only trades a REAL token: one it can exit
    # (no freeze authority, sell tax, restrictive Token-2022, rug flag or honeypot flow) with real
    # two-sided trading (enough transactions, real sellers, volume not wash-traded, real holders).
    # Entry needs live buy pressure AND a technical setup (RSI, EMA trend, support/resistance room).
    # Takes a small quick profit, then may re-enter the same token on a new setup.
    strategy: Strategy = Strategy.STANDARD
    snipe_position_pct: float = Field(1.0, gt=0, le=100)
    snipe_max_position_usd: float = Field(10, gt=0)
    snipe_max_open_positions: int = Field(2, ge=0, le=50)
    snipe_max_exposure_pct: float = Field(5.0, gt=0, le=100)
    snipe_take_profit_pct: float = Field(15.0, gt=0, le=1000)
    snipe_stop_loss_pct: float = Field(10.0, gt=0, le=90)
    snipe_trailing_activation_pct: float = Field(8.0, gt=0, le=1000)
    snipe_trailing_distance_pct: float = Field(4.0, gt=0, le=90)
    snipe_max_hold_minutes: float = Field(20, gt=0)
    snipe_min_liquidity_usd: float = Field(10_000, ge=0)
    # "is it a real token with real trading?"
    snipe_min_age_minutes: float = Field(3, ge=0)
    snipe_min_txns_h1: int = Field(50, ge=0)
    snipe_min_volume_h1_usd: float = Field(5_000, ge=0)
    snipe_min_sell_share_pct: float = Field(20, ge=0, le=50)  # sells as % of 1h txns: real two-way trading
    snipe_max_turnover_h1: float = Field(10, gt=0)  # 1h volume / liquidity above this = wash-trading suspicion
    snipe_max_avg_trade_usd: float = Field(2_500, gt=0)  # a few huge "trades" faking volume
    snipe_min_holders: int = Field(50, ge=0)
    snipe_require_holder_data: bool = True
    snipe_max_top10_holder_pct: float = Field(40, ge=0, le=100)
    snipe_max_single_holder_pct: float = Field(15, ge=0, le=100)
    snipe_reject_mint_authority: bool = True
    # entry: order flow + technical setup
    snipe_min_buys_m5: int = Field(10, ge=1)
    snipe_min_buy_ratio: float = Field(1.3, ge=1.0, le=20.0)
    snipe_min_m5_change_pct: float = Field(2.0, ge=-50, le=500)
    snipe_max_m5_change_pct: float = Field(15.0, ge=0, le=1000)  # don't buy the top of a vertical candle
    snipe_require_ta: bool = True
    snipe_min_ta_score: float = Field(65, ge=0, le=100)
    snipe_max_rsi: float = Field(75, ge=1, le=100)
    snipe_min_room_to_resistance_pct: float = Field(8.0, ge=0, le=500)
    # re-entry discipline
    snipe_recheck_minutes: float = Field(2.0, ge=0.5, le=120)
    snipe_loss_cooldown_minutes: float = Field(30.0, ge=0, le=1440)  # after a losing trade (win cooldown: scalp_reentry_cooldown_minutes)
    snipe_token_window_hours: float = Field(6.0, gt=0, le=72)  # re-entry window (max re-entries: scalp_max_reentries)
    snipe_max_consecutive_losses: int = Field(3, ge=1)
    snipe_max_daily_drawdown_pct: float = Field(5.0, gt=0, le=100)

    # --- SNIPE profiles: three independent discovery + filter sets ---
    # all four profiles run together; each has its own filters and exits (strategy_params) under the shared SNIPE limits
    snipe_profiles: list[SnipeProfile] = Field(default_factory=lambda: list(SnipeProfile))
    # Optional per-profile budgets INSIDE the shared SNIPE limits (snipe_max_open_positions / snipe_max_exposure_pct stay global).
    # Empty = only the global limits. Keys are profile names.
    snipe_profile_max_open: dict[str, int] = Field(default_factory=dict)
    snipe_profile_max_exposure_pct: dict[str, float] = Field(default_factory=dict)

    @field_validator("snipe_profile_max_open", "snipe_profile_max_exposure_pct")
    @classmethod
    def _profile_budgets(cls, v: dict) -> dict:
        names = {p.value for p in SnipeProfile}
        for k, x in v.items():
            if k not in names:
                raise ValueError(f"unknown profile {k!r}")
            if not 0 <= x <= 100:
                raise ValueError(f"{k}: budget must be between 0 and 100")
        return v
    # PUMP_FUN_EARLY_LAUNCH: on-chain bonding-curve data (Solana RPC) + PumpPortal launch events.
    # Never buys at launch: the token is watched for early_observation_seconds first.
    early_observation_seconds: int = Field(60, ge=10, le=3600)
    early_max_age_minutes: float = Field(15, gt=0, le=240)
    early_min_age_minutes: float = Field(0.0, ge=0, le=240)  # 0 = off; launches younger than this are not even evaluated yet
    early_min_market_cap_usd: float = Field(0.0, ge=0)  # 0 = off; curve price x total supply, in USD (a bonding-curve token's market cap)
    early_max_market_cap_usd: float = Field(0.0, ge=0)  # 0 = off; same market cap; above it the early move is over
    early_max_new_per_scan: int = Field(3, ge=1, le=50)  # launches sampled per scan (RPC budget)
    early_tx_sample: int = Field(30, ge=5, le=200)  # recent curve transactions parsed per evaluation
    early_min_progress_pct: float = Field(3.0, ge=0, le=100)  # bonding-curve progress window
    early_max_progress_pct: float = Field(60.0, ge=0, le=100)  # near graduation the pool migrates under you
    early_min_real_sol: float = Field(2.0, ge=0)  # real SOL in the curve = what sells are paid from
    early_max_roundtrip_cost_pct: float = Field(6.0, gt=0, le=50)  # buy+sell of our size on the curve, fees incl.
    early_curve_fee_bps: int = Field(125, ge=0, le=1000)  # ASSUMPTION: 1% protocol fee (documented) + creator fee (not documented)
    early_min_txns: int = Field(20, ge=0)
    early_min_buys: int = Field(15, ge=0)
    early_min_sells: int = Field(3, ge=0)  # nobody selling = no proof that selling works
    early_min_buy_ratio: float = Field(1.3, ge=0.5, le=20)
    early_min_unique_buyers: int = Field(12, ge=0)
    early_max_creator_hold_pct: float = Field(10.0, ge=0, le=100)
    early_max_top10_pct: float = Field(35.0, ge=0, le=100)  # excluding the bonding curve's own token account
    early_max_single_holder_pct: float = Field(10.0, ge=0, le=100)
    early_reject_creator_sold: bool = True
    early_max_bundle_buys: int = Field(3, ge=0)  # other wallets buying in the creation slot = bundled launch
    early_max_top_buyer_volume_pct: float = Field(30.0, gt=0, le=100)
    early_max_round_trip_wallet_pct: float = Field(40.0, gt=0, le=100)  # wallets that bought AND sold (wash / flipping)
    early_min_momentum_pct: float = Field(3.0, ge=-50, le=1000)  # curve price change over the observation window
    early_max_momentum_pct: float = Field(80.0, ge=0, le=5000)
    # PUMPSWAP_DEX: graduated tokens (dexId "pumpswap" or a PumpPortal migration); uses the snipe_* DEX filters + entry
    pumpswap_dex_ids: list[str] = Field(default_factory=lambda: ["pumpswap"])
    pumpswap_max_pair_age_hours: float = Field(24.0, gt=0, le=720)
    # DEX_SCALPING: established pairs; healthy pullback, then a confirmed bounce with volume and reward/risk
    scalp_dex_min_pair_age_minutes: float = Field(60.0, ge=0)
    scalp_dex_min_liquidity_usd: float = Field(25_000, ge=0)
    scalp_dex_max_pullback_pct: float = Field(25.0, gt=0, le=90)  # deeper than this = breakdown, not a pullback
    scalp_dex_min_volume_ratio: float = Field(1.2, ge=0, le=50)  # 5m volume vs the hour's average 5-minute pace
    scalp_dex_min_reward_risk: float = Field(0.8, ge=0, le=20)  # room to resistance / stop distance (0.8 = 8% room vs 10% stop)
    # NEW_POOL: a pool that just got liquidity. Most of these are rugs, so the LP must be burnt/locked, mint and freeze
    # authority off, and someone must already have sold successfully. No chart exists yet: entry is order flow only.
    new_pool_dex_ids: list[str] = Field(default_factory=lambda: ["raydium", "pumpswap", "meteora"])
    new_pool_min_age_minutes: float = Field(1.0, ge=0, le=60)  # let a few trades (and sells) happen first
    new_pool_max_age_minutes: float = Field(15.0, gt=0, le=240)
    new_pool_min_liquidity_usd: float = Field(5_000, ge=0)
    new_pool_min_lp_locked_pct: float = Field(90.0, ge=0, le=100)
    new_pool_max_top10_pct: float = Field(40.0, ge=0, le=100)
    new_pool_min_buys_m5: int = Field(8, ge=0)
    new_pool_min_sells_m5: int = Field(2, ge=0)  # proof that selling works (honeypots have none)
    new_pool_min_buy_ratio: float = Field(1.2, ge=0.5, le=20)
    new_pool_max_m5_change_pct: float = Field(40.0, ge=0, le=5000)  # already pumped this much in 5m = too late
    new_pool_take_profit_pct: float = Field(25.0, gt=0, le=1000)
    new_pool_stop_loss_pct: float = Field(12.0, gt=0, le=90)
    new_pool_max_hold_minutes: float = Field(10.0, gt=0, le=240)
    new_pool_liquidity_drop_exit_pct: float = Field(25.0, gt=0, le=100)  # liquidity pulled = rug in progress: get out
    # exits (all SNIPE profiles)
    trailing_exec_buffer_pct: float = Field(0.5, ge=0, le=10)  # trail fires this much earlier (exit delay / slippage)
    trailing_volatility_mult: float = Field(2.0, ge=0, le=10)  # trail distance ≥ mult × recent per-check move (0 = off)
    liquidity_drop_exit_pct: float = Field(40.0, gt=0, le=100)  # pool liquidity down this much vs entry → exit now
    # --- sharper entries and exits for SNIPE trades (off by default; SCALP_V2 below switches them on for paper tests) ---
    max_quote_deviation_pct: float = Field(0.0, ge=0, le=50)  # executable buy price may differ this much from the displayed one (0 = off)
    entry_confirm_enabled: bool = False  # a signal arms the coin; it is bought on a dip + turn up (engine/entry_timing.py)
    entry_pullback_pct: float = Field(1.5, gt=0, le=20)
    entry_confirm_seconds: int = Field(120, ge=20, le=900)
    risk_per_trade_pct: float = Field(0.0, ge=0, le=5)  # size so that a stop-loss costs about this % of equity (0 = off)
    partial_tp_trigger_pct: float = Field(0.0, ge=0, le=300)  # sell part of the position at this gain (0 = off)
    partial_tp_sell_pct: float = Field(50.0, ge=10, le=90)
    breakeven_trigger_pct: float = Field(0.0, ge=0, le=300)  # after this gain the stop moves up to the entry price (0 = off)
    stall_exit_minutes: float = Field(0.0, ge=0, le=240)  # leave when the trade has gone nowhere for this long (0 = off) ...
    stall_min_gain_pct: float = Field(3.0, ge=0, le=100)  # ... meaning it never gained this much
    # re-entry engine (another trade on a token we already traded)
    reentry_max_pullback_pct: float = Field(30.0, gt=0, le=95)  # deeper dip = the token deteriorated
    reentry_min_liquidity_ratio: float = Field(0.7, gt=0, le=2)  # liquidity now vs at the previous entry
    reentry_stop_loss_extra_ta: float = Field(10.0, ge=0, le=50)  # after a stop-loss the chart score must be this much better
    reentry_max_score_drop: float = Field(10.0, ge=0, le=100)  # analyst score may not fall more than this vs previous entry

    # ---- market mood (breadth of the coins the Scout sees; engine/mood.py) ----
    mood_gate_enabled: bool = True  # COLD market → no new entries (open positions keep their exits)
    mood_min_sample: int = Field(30, ge=5, le=1000)  # coins with a 1h change over the last 3 scans
    mood_cold_breadth_pct: float = Field(30.0, ge=0, le=100)  # COLD when fewer than this % are up over 1h ...
    mood_cold_median_h1_pct: float = Field(-5.0, ge=-100, le=100)  # ... and the typical coin is down at least this much
    mood_hot_breadth_pct: float = Field(55.0, ge=0, le=100)  # HOT (display only, never sizes up)
    mood_hot_median_h1_pct: float = Field(5.0, ge=-100, le=1000)

    emergency_action: EmergencyAction = EmergencyAction.CLOSE_ALL
    min_sol_reserve: float = Field(0.05, ge=0)  # live: keep for fees

    # paper simulation
    paper_starting_balance_usd: float = Field(10_000, gt=0)
    paper_extra_slippage_bps: int = Field(50, ge=0, le=2000)
    network_fee_lamports: int = Field(105_000, ge=0)  # base + priority estimate per swap
    # Paper realism (engine/brokers.PaperBroker). The fill is the Jupiter quote (an executable route, not the displayed price),
    # minus paper_extra_slippage_bps, minus network_fee_lamports. With a delay > 0 the swap is quoted again after the delay and
    # the WORSE of the two quotes is used (price moves while a real transaction lands). A failure rate > 0 makes that share
    # of paper swaps fail like a dropped transaction (the executor then retries like it would live).
    paper_execution_delay_ms: int = Field(0, ge=0, le=10_000)
    paper_swap_failure_pct: float = Field(0.0, ge=0, le=50)

    # scheduling
    pump_graduated_only: bool = True  # only feed graduated Pump.fun migrations (movers) into trading pipeline
    scan_interval_seconds: int = Field(10, ge=10, le=3600)
    monitor_interval_seconds: int = Field(10, ge=3, le=600)
    max_candidates_per_scan: int = Field(15, ge=1, le=100)
    # --- discovery engine (engine/discovery.py): capacity is configurable, the queue persists across restarts ---
    discovery_new_pool_pages: int = Field(1, ge=1, le=10)  # GeckoTerminal new_pools pages per scan (public API ~10 calls/min)
    discovery_queue_max_age_minutes: float = Field(60.0, ge=5, le=1440)  # queued tokens older than this expire
    discovery_backlog_per_scan: int = Field(10, ge=0, le=50)  # queued graduated tokens / new pools re-offered per scan
    snipe_require_exit_route: bool = True  # DEX profiles: a Jupiter sell quote for the bought size must exist before entry
    launch_max_tracked: int = Field(500, ge=10, le=5000)  # launches observed at once (persisted, so a restart keeps them)
    reprocess_after_minutes: float = Field(30, ge=1)
    stale_data_seconds: int = Field(90, ge=10)
    proposal_ttl_seconds: int = Field(300, ge=30)

    @model_validator(mode="after")
    def _thresholds(self) -> TradingConfig:
        if not (self.watchlist_score <= self.min_score <= self.high_priority_score):
            raise ValueError("require watchlist_score <= min_score <= high_priority_score")
        if self.trailing_distance_pct >= self.trailing_activation_pct + 100:
            raise ValueError("trailing distance too large")
        if self.snipe_min_m5_change_pct > self.snipe_max_m5_change_pct:
            raise ValueError("require snipe_min_m5_change_pct <= snipe_max_m5_change_pct")
        if self.early_min_progress_pct > self.early_max_progress_pct:
            raise ValueError("require early_min_progress_pct <= early_max_progress_pct")
        if self.early_min_momentum_pct > self.early_max_momentum_pct:
            raise ValueError("require early_min_momentum_pct <= early_max_momentum_pct")
        for p in ("captain", "snatch"):
            lo, hi = getattr(self, f"{p}_min_market_cap_usd"), getattr(self, f"{p}_max_market_cap_usd")
            if hi and lo > hi:
                raise ValueError(f"{p}: the min market cap is above the max market cap")
        return self


class ConfigPatch(BaseModel):
    """Partial update; nested dicts are merged."""
    model_config = ConfigDict(extra="forbid")
    values: dict


# kept from the saved settings in Basic mode: how the bot runs, not how it trades
OPERATIONAL_KEYS = frozenset({
    "mode", "autonomous", "emergency_action", "min_sol_reserve", "paper_starting_balance_usd", "paper_extra_slippage_bps",
    "network_fee_lamports", "paper_execution_delay_ms", "paper_swap_failure_pct", "scan_interval_seconds", "monitor_interval_seconds",
    "max_candidates_per_scan", "discovery_new_pool_pages", "discovery_queue_max_age_minutes", "discovery_backlog_per_scan",
    "launch_max_tracked", "stale_data_seconds", "proposal_ttl_seconds", "sources",
})
BASIC_KEYS = frozenset({"settings_mode", "basic_mode", "basic_buy_sol", "basic_take_profit_pct", "basic_stop_loss_pct",
                        "stop_loss_enabled", "basic_max_open_positions"})


def effective_config(cfg: TradingConfig) -> TradingConfig:
    """The settings the bot trades with. ADVANCED: as saved. BASIC: the defaults (safety checks included) plus the few
    basic_* fields; the saved Advanced values are left alone and come back when the user switches back."""
    if cfg.settings_mode != SettingsMode.BASIC:
        return cfg
    tp, sl, n = cfg.basic_take_profit_pct, cfg.basic_stop_loss_pct, cfg.basic_max_open_positions
    d = TradingConfig()
    values = {k: getattr(cfg, k) for k in OPERATIONAL_KEYS | BASIC_KEYS}
    # the trail only starts just below the target, so the user's own take-profit is what normally closes a trade
    trail = max(d.trailing_activation_pct, tp * 0.8)
    values |= {
        "buy_amount_sol": cfg.basic_buy_sol,
        "take_profit_pct": tp, "stop_loss_pct": sl, "trailing_activation_pct": trail,
        "snipe_take_profit_pct": tp, "snipe_stop_loss_pct": sl, "snipe_trailing_activation_pct": trail,
        "new_pool_take_profit_pct": tp, "new_pool_stop_loss_pct": sl,
        # the number of positions times the amount is the limit
        "max_open_positions": n, "max_portfolio_exposure_pct": 100.0, "snipe_max_open_positions": n, "snipe_max_exposure_pct": 100.0,
        "scalp_dex_min_reward_risk": min(d.scalp_dex_min_reward_risk, tp / sl),  # must not refuse the user's own TP / SL
    }
    if cfg.basic_mode == BasicMode.TRADE:
        values["strategy"] = Strategy.STANDARD
    else:
        values["strategy"] = Strategy.SNIPE
        values["snipe_profiles"] = ([SnipeProfile.PUMP_FUN_EARLY_LAUNCH, SnipeProfile.NEW_POOL] if cfg.basic_mode == BasicMode.SNIPE
                                    else [SnipeProfile.DEX_SCALPING, SnipeProfile.PUMPSWAP_DEX])
    return TradingConfig(**values)


EXIT_KEYS = ("stop_loss_pct", "stop_loss_enabled", "take_profit_pct", "trailing_activation_pct", "trailing_distance_pct", "max_hold_minutes",
             "trailing_exec_buffer_pct", "liquidity_drop_exit_pct", "breakeven_trigger_pct", "stall_exit_minutes", "stall_min_gain_pct")


def exit_rules(cfg: TradingConfig, strategy: Strategy | str | None = None, profile: SnipeProfile | str | None = None) -> dict:
    """The exit side of strategy_params, as stored on a position when it opens: later changes of settings, mode or preset
    never move the exits of an open trade. `target` is the gain that sells everything (None: the levels do the selling)."""
    sp = strategy_params(cfg, strategy, profile)
    simple = Strategy(strategy or cfg.strategy) == Strategy.SNIPE and simple_style(cfg) is not None
    levels = [] if simple else parse_tp_levels(cfg.tp_levels)  # a simple style has one target
    single =[[sp["partial_tp_trigger_pct"], sp["partial_tp_sell_pct"]]] if sp["partial_tp_trigger_pct"] else []
    return {**{k: sp[k] for k in EXIT_KEYS}, "trailing_volatility_mult": cfg.trailing_volatility_mult,
            "tp_levels": levels or single, "target": None if levels else sp["take_profit_pct"]}


def simple_style(cfg: TradingConfig) -> SimpleStyle | None:
    """The simple way of trading in use, or None when the detailed settings decide. Simple styles run as SNIPE."""
    return cfg.simple_style if cfg.simple_style != SimpleStyle.OFF and cfg.strategy == Strategy.SNIPE else None


def simple_rules(cfg: TradingConfig, style: SimpleStyle | None = None) -> dict[str, Any]:
    """Coin limits, size and exits of a simple style (default: the one in use)."""
    st = style or cfg.simple_style
    p = "captain" if st == SimpleStyle.CAPTAIN else "snatch"
    tp = getattr(cfg, f"{p}_take_profit_pct")
    out: dict[str, Any] = {k: getattr(cfg, f"{p}_{k}") for k in (
        "min_holders", "min_market_cap_usd", "max_market_cap_usd", "buy_usd", "stop_loss_enabled", "stop_loss_pct",
        "take_profit_pct", "max_hold_minutes", "max_open_positions")}
    out |= {"min_liquidity_usd": cfg.simple_min_liquidity_usd, "min_pair_age_minutes": cfg.simple_min_pair_age_minutes,
            "max_pair_age_hours": 0.0, "max_insider_pct": cfg.simple_max_insider_pct, "reject_danger_risks": cfg.simple_reject_danger_risks}
    if st == SimpleStyle.CAPTAIN:  # الكابتن معتمد has its own liquidity and coin age
        out |= {"min_liquidity_usd": cfg.captain_min_liquidity_usd, "min_pair_age_minutes": cfg.captain_min_age_minutes,
                "max_pair_age_hours": cfg.captain_max_age_hours}
    if st == SimpleStyle.CAPTAIN:  # a coin where everything looks good: buyers, more buying than selling, socials
        out |= {"trailing_activation_pct": cfg.captain_trailing_activation_pct, "trailing_distance_pct": cfg.captain_trailing_distance_pct,
                "min_buys_h1": cfg.captain_min_buys_h1, "min_buy_ratio": cfg.captain_min_buy_ratio,
                "require_socials": cfg.captain_require_socials, "dip_pct": 0.0}
    else:  # hunting: bought on the way down, sold at a fixed target (the trail starts there, so it only protects a spike above it)
        out |= {"trailing_activation_pct": tp, "trailing_distance_pct": 5.0,
                "min_buys_h1": 0, "min_buy_ratio": 0.0, "require_socials": False, "dip_pct": cfg.snatch_buy_dip_pct}
    return out


def strategy_params(cfg: TradingConfig, strategy: Strategy | str | None = None,
                    profile: SnipeProfile | str | None = None) -> dict[str, float]:
    """Exit / sizing / breaker parameters (positions keep the strategy and profile they were opened with).

    SNIPE portfolio limits (open positions, exposure, breakers) are shared by its profiles. DEX_SCALPING trades use the
    general position-management exits (TP/SL/trailing/hold); the two launch profiles use the snipe_* exits.
    A simple style replaces all of it with its own few numbers; the daily loss limit in $ is its only breaker."""
    st = Strategy(strategy or cfg.strategy)
    if st == Strategy.SNIPE and simple_style(cfg):
        r = simple_rules(cfg)
        return {
            "position_pct": 100.0, "max_position_usd": r["buy_usd"], "max_open_positions": r["max_open_positions"], "max_exposure_pct": 100.0,
            "stop_loss_pct": r["stop_loss_pct"], "stop_loss_enabled": r["stop_loss_enabled"], "take_profit_pct": r["take_profit_pct"],
            "trailing_activation_pct": r["trailing_activation_pct"], "trailing_distance_pct": r["trailing_distance_pct"],
            "max_hold_minutes": r["max_hold_minutes"], "min_liquidity_usd": 0.0, "cooldown_minutes": 0.0,
            "reprocess_minutes": cfg.snipe_recheck_minutes, "max_consecutive_losses": 1e9, "max_daily_drawdown_pct": 1e9,
            "trailing_exec_buffer_pct": cfg.trailing_exec_buffer_pct, "liquidity_drop_exit_pct": cfg.liquidity_drop_exit_pct,
            "risk_per_trade_pct": 0.0, "partial_tp_trigger_pct": 0.0, "partial_tp_sell_pct": 0.0, "breakeven_trigger_pct": 0.0,
            "stall_exit_minutes": 0.0, "stall_min_gain_pct": 0.0,
        }
    if st != Strategy.SNIPE:
        return {
            "position_pct": cfg.max_position_pct, "max_position_usd": cfg.max_position_usd,
            "max_open_positions": cfg.max_open_positions, "max_exposure_pct": cfg.max_portfolio_exposure_pct,
            "stop_loss_pct": cfg.stop_loss_pct, "stop_loss_enabled": cfg.stop_loss_enabled, "take_profit_pct": cfg.take_profit_pct,
            "trailing_activation_pct": cfg.trailing_activation_pct, "trailing_distance_pct": cfg.trailing_distance_pct,
            "max_hold_minutes": cfg.max_hold_minutes, "min_liquidity_usd": cfg.filters.min_liquidity_usd,
            "cooldown_minutes": cfg.token_cooldown_minutes, "reprocess_minutes": cfg.reprocess_after_minutes,
            "max_consecutive_losses": cfg.max_consecutive_losses, "max_daily_drawdown_pct": cfg.max_daily_drawdown_pct,
            "trailing_exec_buffer_pct": 0.0, "liquidity_drop_exit_pct": 0.0, "risk_per_trade_pct": 0.0,
            "partial_tp_trigger_pct": 0.0, "partial_tp_sell_pct": 0.0, "breakeven_trigger_pct": 0.0,
            "stall_exit_minutes": 0.0, "stall_min_gain_pct": 0.0,
        }
    sp = {
        "position_pct": cfg.snipe_position_pct, "max_position_usd": cfg.snipe_max_position_usd,
        "max_open_positions": cfg.snipe_max_open_positions, "max_exposure_pct": cfg.snipe_max_exposure_pct,
        "stop_loss_pct": cfg.snipe_stop_loss_pct, "stop_loss_enabled": cfg.stop_loss_enabled, "take_profit_pct": cfg.snipe_take_profit_pct,
        "trailing_activation_pct": cfg.snipe_trailing_activation_pct, "trailing_distance_pct": cfg.snipe_trailing_distance_pct,
        "max_hold_minutes": cfg.snipe_max_hold_minutes, "min_liquidity_usd": cfg.snipe_min_liquidity_usd,
        "cooldown_minutes": 0.0,  # SNIPE re-entry is governed by the re-entry engine (engine/reentry.py)
        "reprocess_minutes": cfg.snipe_recheck_minutes,
        "max_consecutive_losses": cfg.snipe_max_consecutive_losses, "max_daily_drawdown_pct": cfg.snipe_max_daily_drawdown_pct,
        "trailing_exec_buffer_pct": cfg.trailing_exec_buffer_pct, "liquidity_drop_exit_pct": cfg.liquidity_drop_exit_pct,
        "risk_per_trade_pct": cfg.risk_per_trade_pct,
        "partial_tp_trigger_pct": cfg.partial_tp_trigger_pct, "partial_tp_sell_pct": cfg.partial_tp_sell_pct,
        "breakeven_trigger_pct": cfg.breakeven_trigger_pct,
        "stall_exit_minutes": cfg.stall_exit_minutes, "stall_min_gain_pct": cfg.stall_min_gain_pct,
    }
    if profile == SnipeProfile.PUMP_FUN_EARLY_LAUNCH:
        sp["min_liquidity_usd"] = 0.0  # bonding curve: liquidity is checked as real SOL reserves + round-trip cost
    elif profile == SnipeProfile.NEW_POOL:
        sp.update({
            "take_profit_pct": cfg.new_pool_take_profit_pct, "stop_loss_pct": cfg.new_pool_stop_loss_pct,
            "max_hold_minutes": cfg.new_pool_max_hold_minutes, "min_liquidity_usd": cfg.new_pool_min_liquidity_usd,
            "liquidity_drop_exit_pct": cfg.new_pool_liquidity_drop_exit_pct,
            # the fixed target is the plan: the trail only starts just below it (protects a spike above the target)
            "trailing_activation_pct": max(cfg.snipe_trailing_activation_pct, cfg.new_pool_take_profit_pct * 0.8),
        })
    elif profile == SnipeProfile.DEX_SCALPING:
        sp.update({
            "position_pct": cfg.max_position_pct, "max_position_usd": cfg.max_position_usd,
            "stop_loss_pct": cfg.stop_loss_pct, "stop_loss_enabled": cfg.stop_loss_enabled, "take_profit_pct": cfg.take_profit_pct,
            "trailing_activation_pct": cfg.trailing_activation_pct, "trailing_distance_pct": cfg.trailing_distance_pct,
            "max_hold_minutes": cfg.max_hold_minutes, "min_liquidity_usd": cfg.scalp_dex_min_liquidity_usd,
        })
    return sp


# Initial PAPER-testing values agreed with the user (2026-12-18). Applied once to an existing installation's saved settings
# (ConfigStore.load); later edits from the dashboard are kept. These are starting points for paper tests, not proven values.
PAPER_TEST_PRESET_ID = "paper-test-2026-12-18"
PAPER_TEST_PRESET: dict = {
    "mode": "PAPER",
    "min_score": 80, "watchlist_score": 65, "high_priority_score": 90, "min_confidence": 0.70,
    "max_position_pct": 1.0, "max_position_usd": 10, "stop_loss_pct": 10.0, "take_profit_pct": 20.0,
    "trailing_activation_pct": 8.0, "trailing_distance_pct": 4.0, "max_hold_minutes": 30,
    "scalp_pullback_pct": 5.0, "scalp_min_buys_m5": 10, "scalp_min_buy_ratio": 1.3, "scalp_max_reentries": 2,
    "scalp_reentry_cooldown_minutes": 5.0,
    "snipe_position_pct": 1.0, "snipe_max_position_usd": 10, "snipe_max_open_positions": 2, "snipe_max_exposure_pct": 5.0,
    "snipe_take_profit_pct": 15.0, "snipe_stop_loss_pct": 10.0, "snipe_trailing_activation_pct": 8.0,
    "snipe_trailing_distance_pct": 4.0, "snipe_max_hold_minutes": 20, "snipe_max_consecutive_losses": 3,
    "snipe_max_daily_drawdown_pct": 5.0,
    "snipe_min_liquidity_usd": 10_000, "snipe_min_age_minutes": 3, "snipe_min_txns_h1": 50, "snipe_min_volume_h1_usd": 5_000,
    "snipe_min_sell_share_pct": 20, "snipe_max_turnover_h1": 10, "snipe_max_avg_trade_usd": 2_500, "snipe_min_holders": 50,
    "snipe_max_top10_holder_pct": 40, "snipe_max_single_holder_pct": 15,
    "snipe_min_buys_m5": 10, "snipe_min_buy_ratio": 1.3, "snipe_min_m5_change_pct": 2.0, "snipe_max_m5_change_pct": 15.0,
    "snipe_min_ta_score": 65, "snipe_max_rsi": 75, "snipe_min_room_to_resistance_pct": 8.0,
}


# Second one-time step (same day): entry filters loosened a little and the two new Pump.fun launch filters switched on. Risk limits
# (position size, stop-loss, exposure, daily drawdown, loss streak) are deliberately NOT touched. Applied once, later edits are kept.
PAPER_TEST_PRESET_2_ID = "paper-test-2026-12-18b"
PAPER_TEST_PRESET_2: dict = {
    "mode": "PAPER",  # APPROVAL would wait for a tap on every entry, so a paper test would mostly expire unattended
    "snipe_min_holders": 100, "snipe_min_txns_h1": 40, "snipe_min_volume_h1_usd": 3_000,
    "snipe_min_buys_m5": 8, "snipe_min_buy_ratio": 1.2, "snipe_min_m5_change_pct": 1.0,
    "snipe_min_ta_score": 60, "snipe_min_room_to_resistance_pct": 6.0,
    # Pump.fun early launch: watched >= 5 min, market cap >= $15k. On a bonding curve that is roughly 50-65% of the curve
    # (depends on the SOL price), hence the higher progress ceiling.
    "early_min_age_minutes": 5.0, "early_min_market_cap_usd": 15_000, "early_min_progress_pct": 0.0, "early_max_progress_pct": 85.0,
    "early_min_buys": 12, "early_min_sells": 2, "early_min_buy_ratio": 1.2, "early_min_unique_buyers": 10,
    "early_min_momentum_pct": 1.0, "early_max_top10_pct": 40.0, "early_max_single_holder_pct": 12.0,
}


# Third one-time step: the saved strategy was STANDARD, which never looks at bonding-curve launches at all, so the Pump.fun
# profile was idle. Switches to SNIPE on the Pump.fun early-launch profile and sets realistic, still-protected values:
# market cap >= $6k, watched >= 2 min, real buyers and holder spread, quick profit then out. PAPER only, never enables LIVE.
PAPER_TEST_PRESET_3_ID = "paper-test-2026-12-18c"
PAPER_TEST_PRESET_3: dict = {
    "mode": "PAPER", "autonomous": True, "strategy": "SNIPE", "snipe_profiles": ["PUMP_FUN_EARLY_LAUNCH"],
    "early_min_age_minutes": 2.0, "early_min_market_cap_usd": 6_000, "early_min_progress_pct": 0.0, "early_max_progress_pct": 85.0,
    "early_min_buys": 10, "early_min_sells": 2, "early_min_buy_ratio": 1.2, "early_min_unique_buyers": 10,
    "early_min_momentum_pct": 1.0, "early_max_top10_pct": 40.0, "early_max_single_holder_pct": 12.0,
    "snipe_position_pct": 5.0, "snipe_max_position_usd": 25, "snipe_max_open_positions": 3, "snipe_max_exposure_pct": 20.0,
    "snipe_take_profit_pct": 20.0, "snipe_stop_loss_pct": 12.0, "snipe_trailing_activation_pct": 12.0, "snipe_trailing_distance_pct": 5.0,
    "snipe_max_hold_minutes": 15,
}


# Fourth one-time step: the user asked for the NEW_POOL profile (buy coins whose pool just got liquidity, take ~25%, get out).
# Switched on next to the Pump.fun launch profile, PAPER only. Turn it off from Telegram (/newpool off) or the dashboard.
PAPER_TEST_PRESET_4_ID = "paper-test-2026-12-18d"
PAPER_TEST_PRESET_4: dict = {"mode": "PAPER", "snipe_profiles": ["PUMP_FUN_EARLY_LAUNCH", "NEW_POOL"]}


# Every SNIPE profile, in the order the scan evaluates them.
ALL_SNIPE_PROFILES = [p.value for p in SnipeProfile]

# Presets are applied ONLY on request (POST /api/v1/config/presets/{id}/apply) and never automatically to a saved
# configuration (ConfigStore.load). A new installation starts from PHASE2_REFERENCE. Values are experimental paper-testing
# parameters, not proven settings. No preset can enable LIVE: "mode" is forced to PAPER when a preset is applied.
PHASE2_REFERENCE_ID = "phase2-reference"
PHASE2_REFERENCE: dict = {
    **PAPER_TEST_PRESET, "snipe_profiles": ALL_SNIPE_PROFILES,
    # separate budgets per profile inside the global SNIPE limits (2 open positions, 5% exposure): no profile can take both slots
    "snipe_profile_max_open": {p: 1 for p in ALL_SNIPE_PROFILES},
    "snipe_profile_max_exposure_pct": {p: 3.0 for p in ALL_SNIPE_PROFILES},
}
# Rules agreed with the user on 2026-12-20 as a PAPER experiment after 28 losing paper trades. Not proven values: the signal
# lab (engine/signal_lab.py) compares them with the old rules. Migration 2 applies them once to a saved PAPER setup.
SCALP_V2_ID = "scalp-v2"
SCALP_V2: dict = {
    "max_quote_deviation_pct": 5.0, "entry_confirm_enabled": True, "entry_pullback_pct": 1.5, "entry_confirm_seconds": 120,
    "risk_per_trade_pct": 0.6, "partial_tp_trigger_pct": 10.0, "partial_tp_sell_pct": 50.0, "breakeven_trigger_pct": 8.0,
    "stall_exit_minutes": 6.0, "stall_min_gain_pct": 3.0,
}
# existing settings, key -> (old default, new value): the migration only changes one that is still at the old default
SCALP_V2_IF_DEFAULT: dict = {"monitor_interval_seconds": (10, 4), "paper_execution_delay_ms": (0, 800), "paper_swap_failure_pct": (0.0, 5.0)}
PRESETS: dict[str, dict] = {
    PHASE2_REFERENCE_ID: {"title": "Reference paper settings (all four SNIPE profiles)", "values": PHASE2_REFERENCE},
    PAPER_TEST_PRESET_2_ID: {"title": "Looser entry filters, risk limits unchanged", "values": PAPER_TEST_PRESET_2},
    PAPER_TEST_PRESET_3_ID: {"title": "Pump.fun early launch only, larger positions", "values": PAPER_TEST_PRESET_3},
    SCALP_V2_ID: {"title": "Scalp v2: confirmed entries, partial profit, break-even stop",
                  "values": {**SCALP_V2, **{k: new for k, (_old, new) in SCALP_V2_IF_DEFAULT.items()}}},
}
LEGACY_PRESET_MARKERS = {"preset_applied": PAPER_TEST_PRESET_ID, "preset2_applied": PAPER_TEST_PRESET_2_ID,
                         "preset3_applied": PAPER_TEST_PRESET_3_ID, "preset4_applied": PAPER_TEST_PRESET_4_ID}
# Profile lists that an automatic preset wrote (older versions). Migration 1 restores all four profiles only when the
# saved list is still exactly one of these AND nobody edited the settings after the preset wrote them.
PRESET_WRITTEN_PROFILE_LISTS = [["PUMP_FUN_EARLY_LAUNCH"], ["PUMP_FUN_EARLY_LAUNCH", "NEW_POOL"]]
CONFIG_VERSION = 2
