# Configuration

There are two layers:

1. **Environment** (`.env`): secrets and infrastructure. Changing these requires a restart.
2. **Trading config** (stored in the database): every setting below. Edit it from the dashboard's
   **Settings** tab or through `PATCH /api/v1/config`. Values are validated against bounds, and
   invalid input is rejected. Changes apply from the next cycle.

[SETTINGS.md](SETTINGS.md) lists every setting with its default and limits; this file explains the important ones.

All defaults are *initial configurable values*. None of them has been validated as profitable or optimal.

## Trading modes

| Mode | Behaviour |
|---|---|
| **PAPER** (default) | Real market data, real Jupiter quotes, simulated fills with fees and slippage, virtual balance. Never signs or broadcasts anything. |
| **APPROVAL** | The pipeline runs as normal, but each risk-approved entry becomes a *proposal* that you approve or reject in the dashboard. On approval, every risk check is re-run with fresh market data. Proposals expire after `proposal_ttl_seconds`. Execution uses PAPER unless live trading is authorized. |
| **LIVE** | Real swaps through Jupiter from your dedicated wallet. Locked behind 4 gates (below). |

Autonomous execution (`autonomous`) can be switched off in any mode: the pipeline still analyses
and risk-checks, but never opens positions.

## Safety checks (always on)

Every buy passes these first, whatever found the coin and in every mode, including a manual Telegram buy. They cannot be
switched off; only the limits below move, within bounds. If something cannot be read, the coin is skipped. Each skip is
logged as `safety_skip` with its reason.

| Setting | Default | Meaning |
|---|---|---|
| `safety_max_top10_pct` | 40 | Max % held by the 10 largest wallets (pools and lockers excluded) |
| `safety_max_dev_pct` | 10 | Max % held by the wallet that created the coin |
| `safety_min_liquidity_usd` | 5000 | Min pool liquidity |
| `safety_min_curve_sol` | 2 | Coins on the Pump.fun curve: min real SOL in the curve (they have no LP yet) |
| `safety_min_market_cap_usd` | 6000 | Min market cap |
| `safety_min_lp_locked_pct` | 90 | Min % of the traded pool's LP that is burned or locked |
| `safety_max_tax_pct` | 0 | Max token tax; a tax that can still be raised is always refused |
| `safety_max_round_trip_loss_pct` | 10 | Max quoted cost of buying and selling straight back |

No setting exists for these: mint and freeze authority must be revoked, restrictive Token-2022 extensions are refused, and
a **sell is simulated** on-chain (unsigned, nothing is sent) with an existing holder's wallet. The simulation shows that
holders can sell now; it cannot promise that they still can later.

Blacklist (shared by everything): dashboard Settings > **Blacklist**, Telegram `/block token <address>`, `/block dev <address>`, `/unblock`, `/blocked`, or
`GET`/`POST /api/v1/blacklist`.

Stop buying: Telegram `/stopbuy` or **Stop buying** on the dashboard stops all new buys at once and keeps managing open
trades. `/kill` also runs `emergency_action`. `/resume` undoes both.

## Basic and Advanced

`settings_mode` picks which settings the bot trades with. Your Advanced values are kept while Basic is on. Change it in the
dashboard's Settings page or Telegram `/settings`.

**Basic** has five settings. Everything else, safety limits included, uses the built-in defaults.

| Setting | Default | Meaning |
|---|---|---|
| `basic_mode` | SNIPE | `SNIPE` new launches and new pools, `TRADE` the Standard strategy, `SCALP` pullbacks on older pairs and graduated coins |
| `basic_buy_sol` | 0.05 | SOL per buy. Less is bought when the pool is small (`max_pool_share_pct`) or the cash runs out |
| `basic_take_profit_pct` | 25 | Sell everything at this gain |
| `basic_stop_loss_pct` | 12 | Sell everything at this loss |
| `basic_max_open_positions` | 2 | Trades open at once |

A trade can also close on its trailing stop (it starts at 80% of the take-profit, and at +8% at the earliest), a collapse of
the pool's liquidity, or the maximum hold time.

**Advanced** uses every setting below, plus these for both strategies:

| Setting | Default | Meaning |
|---|---|---|
| `buy_amount_sol` | 0 | Fixed SOL per buy, replacing the % and $ sizes (0 = use those) |
| `max_total_exposure_sol` | 0 | Max SOL in open trades together (0 = off) |
| `daily_loss_limit_sol` | 0 | Today's trading loss, closed and open, that stops all buying until `/resume` (0 = off) |
| `tp_levels` | empty | Several take-profits, as `gain:share` of the original position. `50:25, 100:50` sells 25% at +50% and 50% at +100%; the rest rides the trailing stop. Replaces the single take-profit. After the first sale the stop moves to the entry price |
| `buy_retries` | 1 | Extra buy attempts, only when the last one provably did not go through |
| `priority_level` | high | Priority fee compared with what others pay now: `medium`, `high` or `veryHigh` |
| `max_priority_fee_sol` | 0.0002 | Never pay more than this per transaction. The fee is paid even when the swap fails |
| `jito_tip_sol` | 0 | Send buys through Jito with this tip, instead of a priority fee (0 = off) |

**Priority fee or Jito tip?** A higher priority fee gets a transaction in sooner when the network is busy. A Jito tip sends your
buys privately, so sandwich bots cannot see them coming, and is only paid when the buy goes through; but a buy with a low tip
may not go through at all. Sells always use the priority fee, because through Jito alone a stop-loss could wait too long. Keep
these costs small next to your buy amount: 0.001 SOL is 2% of a 0.05 SOL buy, paid again on the way out. Paper trades count
the tip and an estimate of a raised priority fee.

Exits are fixed when a trade opens: changing settings, mode or preset never moves the stop or target of an open trade.

## Coin sources

Each source has its own section in Settings, in Basic and Advanced mode: `sources.pumpfun` (new launches on the Pump.fun
curve), `sources.dex` (pools and coins found by the scanner, graduated ones included), `sources.telegram` (Telegram
channels), `sources.calls` (call groups) and `sources.copy_wallets` (copy trading).

| Setting | Default | Meaning |
|---|---|---|
| `enabled` | on | Buy from this source |
| `paper` | on | This source only trades on paper, even while LIVE is authorized. Switch it off to let it use real money |
| `buy_sol` | 0 | Its own buy amount (0 = the general one) |
| `min_liquidity_usd`, `min_market_cap_usd`, `max_market_cap_usd` | 0 | Extra limits (0 = none) |
| `max_top10_pct` | 0 | Stricter top-10 holders limit (0 = `safety_max_top10_pct`) |

Extra limits come on top of the strategy filters and the safety checks, so they can only be stricter.

**One source per coin.** The first source to buy a coin owns it, and no other source buys it again, even after it is sold.
So a coin sniped on the Pump.fun curve is not traded again after it graduates. Paper and real trades are counted
separately, and a new paper account (a new demo) starts clean. A manual Telegram buy is your own decision: it is not
blocked by this rule, but sources leave a coin alone that you bought first, unless you pin it with `/scalp`.

### Telegram channels and call groups

When a listed channel posts a coin address, the bot buys the coin if it passes the safety checks, the source's own limits
and the money limits. The strategy's entry signals are not used, so a bad call can still lose money: test on paper first.

| Setting | Default | Meaning |
|---|---|---|
| `channels` | empty | The channels, by `@name`, link, invite link or id. A channel is in one list only |
| `admins_only` | on | In a group anyone can post an address. On: only messages by its admins count |
| `min_channels` (call groups) | 1 | Buy only when this many different groups call the same coin... |
| `window_minutes` (call groups) | 10 | ...within this time |

- Only new messages count. Older than 90 seconds, edited, or sent while the bot was off: ignored.
- A message with several coins is skipped. Links to a pool instead of the coin are skipped too.
- Each coin is bought once per source, however often it is posted again.
- A preset includes the channel lists, so loading one replaces them.

**Setup.** Use a separate Telegram account, not your main one.

1. With that account, open https://my.telegram.org > API development tools, and put both values in `backend/.env` as
   `TELEGRAM_API_ID` and `TELEGRAM_API_HASH`. Restart the bot.
2. In the `backend` folder run `.venv\Scripts\python scripts\telegram_login.py`. It saves the login in
   `secrets/telegram-reader.session`. That file gives full access to the account: never share it.
3. Join the channels with that account. The bot never joins or posts.
4. Add them in Settings > **Source: Telegram channels** or **Source: Call groups**, or with `/channel add calls @name`.
   `/channels` shows whether each one can be read, and the latest calls with the reason for every skip.

### Copy trading

Add wallet addresses in Settings > **Source: Copy trading** or with `/wallet add <address>`. When one of them buys a coin, the
bot buys it too, if it passes the safety checks, the source's own limits and the money limits.

| Setting | Default | Meaning |
|---|---|---|
| `wallets` | empty | Up to 20 wallets |
| `buy_sol` | 0 | Your amount per copied buy (0 = the general one). Their amount does not matter |
| `max_buy_sol` | 0 | Never more than this per trade, whatever the other amount settings give (0 = no extra cap) |
| `delay_seconds` | 0 | Wait this long after their buy. If they sell in the meantime, nothing is bought |
| `min_trade_sol` | 0.05 | Ignore their buys below this |
| `copy_sells` | on | When they sell part of the coin, sell the same part. Your stop-loss and take-profit work either way |

- Not copied: airdrops, transfers, liquidity, trades older than 60 seconds, buys paid with another coin, and limit or DCA
  orders that someone else executes for the wallet.
- Each coin is bought once, from the first wallet that buys it, and only that wallet's sells are copied. If it buys more of
  the coin later, that is not copied.
- Sells are still copied while the position is open when you stop buying, switch the source off or remove the wallet.
- You always buy after them, often at a worse price, and some wallets buy only to sell to their followers. Test on paper.
- This uses your RPC's WebSocket (`SOLANA_WS_URL`). The free public one drops often; a very busy wallet can also use up
  your provider's limits.

## Presets

Save the current settings under a name and load them later: dashboard Settings > **My presets**, or Telegram `/presets` and
`/preset save|load|rename|delete <name>`. `start-bot.ps1` asks which one to run with; Enter keeps the current settings.

They live in `backend/presets.json` (`PRESETS_FILE` changes the path), which you can edit by hand:

```json
{"presets": {"my-scalp": {"values": {"settings_mode": "BASIC", "basic_mode": "SCALP", "basic_buy_sol": 0.1}}}}
```

A setting you leave out uses its default. A preset with an unknown setting or a value out of range is refused with the
reason, and nothing changes. Loading always switches to PAPER; LIVE still needs its authorization phrase. The trading mode,
paper balance and blacklist are not part of a preset.

## Trading settings

| Setting | Default | Meaning |
|---|---|---|
| `min_score` / `watchlist_score` / `high_priority_score` | 80 / 65 / 90 | Analyst tier thresholds. Trades require ≥ `min_score`. |
| `min_confidence` | 0.7 | Share of scoring weight that must have real data. |
| `weights.*` | see Settings | Factor weights (renormalised over the factors that have data). |
| `max_position_pct` | 1 | Max % of equity per position. |
| `max_position_usd` | 10 | Absolute per-position cap. |
| `max_portfolio_exposure_pct` | 10 | Max % of equity across all open positions. |
| `max_open_positions` | 3 | Simultaneous positions. |
| `stop_loss_pct` | 10 | Exit if price ≤ entry × (1 − 10%). |
| `take_profit_pct` | 20 | Exit if price ≥ entry × (1 + 20%). |
| `trailing_activation_pct` / `trailing_distance_pct` | 8 / 4 | After +8%, trail the high-water mark by 4%. The trailing stop only moves up. |
| `max_hold_minutes` | 30 | Time-based exit. |
| `max_daily_drawdown_pct` | 5 | Halts new entries when today's equity drop reaches this. |
| `max_consecutive_losses` | 4 | Halts new entries after this many losing trades in a row. |
| `max_daily_trades` | 20 | Entry count limit per UTC day. |
| `max_slippage_bps` | 300 | Slippage tolerance passed to Jupiter. |
| `max_price_impact_pct` | 3 | Refuse fills worse than mid by more than this. |
| `max_pool_share_pct` | 1 | Position ≤ this % of pool liquidity. |
| `token_cooldown_minutes` | 120 | No re-entry into a token soon after exiting it. |
| `emergency_action` | CLOSE_ALL | What the kill switch does with open positions (`CLOSE_ALL` or `HOLD`). |
| `min_sol_reserve` | 0.05 | LIVE: SOL kept back for fees. |
| `filters.min_liquidity_usd` | 15000 | Hard reject below this liquidity. |
| `filters.max_top10_holder_pct` / `max_single_holder_pct` | 35 / 12 | Concentration limits, measured with pools and lockers excluded. |
| `filters.min_lp_locked_pct` | 80 | Below → REVIEW. |
| `filters.min_token_age_minutes` / `max_token_age_hours` | 10 / 336 | Too young → REVIEW. Too old → REJECT. |
| `paper_starting_balance_usd` | 10000 | Virtual balance (applies when a paper account is first created). |
| `paper_extra_slippage_bps` | 50 | Conservative haircut on top of the real quote. |
| `network_fee_lamports` | 105000 | Fee estimate per paper swap. |
| `scan_interval_seconds` / `monitor_interval_seconds` | 10 / 10 | Loop cadence. |

## Integrations

| Integration | Credentials | Notes |
|---|---|---|
| DexScreener | none | Public API. |
| RugCheck | none | Public report endpoint. |
| Jupiter | optional `JUPITER_API_KEY` | `lite-api.jup.ag` is free. For the paid tier, set `JUPITER_BASE_URL=https://api.jup.ag` and the key. |
| Solana RPC | recommended | `SOLANA_RPC_URLS` takes a comma-separated list and fails over automatically. The public endpoint rate-limits heavily (HTTP 429). |
| Claude advisor | `ant auth login` or `ANTHROPIC_API_KEY` | Set `AI_ADVISOR_ENABLED=true`. Uses `claude-opus-5-5` at low effort, only for tokens that already scored as opportunities. It can only veto. API usage is billed by Anthropic. |

## Strategies: STANDARD and SNIPE

Pick the strategy in **Settings → Strategy** or from Telegram (`/snipe`, `/standard`). Open positions keep
the exit rules of the strategy they were opened with.

**STANDARD**: the full security filter must PASS and the Analyst score must reach `min_score` (80).
Positions are 1% of equity (max $10), with stop -10%, trailing from +8% (4% distance), take-profit +20% and a
30-minute max hold.

**SNIPE** runs three independent profiles, each with its own filters. Toggle them in **Settings → Profiles**
(`snipe_profiles`). Every position records the profile it was opened with.

| Profile | Trades | Data | Entry needs |
|---|---|---|---|
| `PUMP_FUN_EARLY_LAUNCH` | tokens still on the Pump.fun bonding curve, ≤ 15 min old | PumpPortal `subscribeNewToken` (free) + Solana RPC: curve account, curve transactions, largest holders | watched for `early_observation_seconds` (60 s) first; curve 3–60% sold, ≥ 2 SOL real, buy+sell round trip ≤ 6%; ≥ 20 trades, ≥ 15 buys, ≥ 3 sells, buys ≥ 1.3× sells, ≥ 12 unique buyers; creator ≤ 10% and has not sold; top-10 ≤ 35%, largest ≤ 10%; ≤ 3 bundled buys in the creation slot; one buyer ≤ 30% of buy volume; ≤ 40% buy-and-sell wallets; curve price +3%…+80% over the window; no freeze/mint authority |
| `PUMPSWAP_DEX` | graduated tokens / new pools (DexScreener dex `pumpswap`, or a PumpPortal migration), pool ≤ 24 h old | DexScreener + RugCheck + Jupiter | DEX filters below + entry setup (≥ 10 buys/5m, buys ≥ 1.3× sells, 5m +2%…+15%, chart score ≥ 65, RSI ≤ 75, ≥ 8% room to resistance) |
| `DEX_SCALPING` | established pairs (≥ 60 min old, ≥ $25k liquidity) | DexScreener + candles | a 5–25% pullback from the recent high that is bouncing (bullish bounce candle, chart score ≥ 65, RSI ≤ 75), 5m change > 0, renewed buy pressure, 5m volume ≥ 1.2× the hourly pace, reward/risk ≥ 0.8 (room to resistance capped at TP ÷ stop) |

DEX filters (PumpSwap and scalping): liquidity ≥ $10k, pair ≥ 3 min, ≥ 50 txns/h, ≥ $5k volume/h,
sellers ≥ 20%, volume ≤ 10× liquidity, average trade ≤ $2,500, ≥ 50 holders, top-10 ≤ 40%, largest ≤ 15%,
plus the exit checks (no freeze authority, sell tax, restrictive Token-2022 or honeypot flow). Missing data
(no holder list, no candles, no quote) is always a rejection, never a pass.

**Sizing, exits, breakers (SNIPE):** 1% of equity (max $10), ≤ 2 open, ≤ 5% exposure; take-profit +15%,
stop -10%, trailing from +8% (4% distance), max hold 20 min. `DEX_SCALPING` uses the position-management
exits instead (TP +20%, stop -10%, trailing 8%/4%, 30 min). Halt after 3 losses in a row or -5% in a day.

**Trailing stop:** follows the highest *executable* price (a Jupiter sell quote for the position size,
minus paper slippage and the network fee), not the mid price. The distance widens to 2× the recent
per-check move (`trailing_volatility_mult`), never more than double the configured distance, and the
stop never moves down. It fires 0.5% early (`trailing_exec_buffer_pct`) because the sell lands a few
seconds later. If the pool's liquidity falls 40% below the entry level (`liquidity_drop_exit_pct`) the
position exits at once (`LIQUIDITY_DROP`). Peak and stop are stored on the position and survive restarts.

**Re-entry** (`app/engine/reentry.py`) decides from how the last trade on the token ended:

| Last exit | Rule |
|---|---|
| take-profit / trailing in profit | wait 5 min, then need a 5–30% pullback from the exit peak, then a bounce (bullish candle, score ≥ 65, 5m change > 0, buys ≥ 10 and ≥ 1.3× sells) |
| stop-loss / any loss | wait 30 min, and the chart score must be 10 higher than normal |
| manual, emergency, liquidity drop | never re-entered automatically |
| any | blocked if liquidity < 70% of the last entry's, the score dropped > 10, or 2 re-entries were already made in 6 h |

Early-launch tokens are traded once on the curve; after graduation they can come back through the DEX
profiles.

**Settings update:** on the first start of this version, the values above are written once over the
saved settings (`PAPER_TEST_PRESET` in `app/schemas/config.py`). Mode stays PAPER. Later changes made
in the dashboard are kept.

**Assumptions and limits:** the Pump.fun fee used for the round-trip check is assumed to be 1.25%
(`early_curve_fee_bps`); the creator-fee part is not documented. Trade flow on a launch is reconstructed
from the last 30 curve transactions over RPC (PumpPortal's trade stream is metered and needs a funded key),
so a busy public RPC may throttle it; bundle and creator checks need the sample to reach the creation slot,
and the holder check sees only the 20 largest accounts. Paper results are an upper bound: prices are
checked every 10 s, and in a real fast dump a stop can fill far below its level; MEV, priority fees and
landing delays are only estimated (`network_fee_lamports`, `paper_execution_delay_ms`).

## Demo runs

The **Demo** tab (or `/demo_start 300 6` in Telegram) starts a fresh paper account with the given balance
for the given hours, trades with the current strategy, stops opening trades when time is up and
closes what is still open. Results stay visible in the tab and in `/demo`.

## Old scan data

Once an hour the bot deletes scan records older than 3 days (`KEEP_DAYS` in `app/engine/cleanup.py`) for coins that were never
bought or proposed. A running demo keeps its records until it ends. Trades, orders, transfers, signal results, errors and
everything about traded coins are kept. The database file stops growing, but it does not get smaller.

## Telegram bot

1. In Telegram, open **@BotFather** → `/newbot` → choose a name → copy the token.
2. In `backend/.env` set `TELEGRAM_BOT_TOKEN=<token>`, start the backend.
3. Send `/start` to your bot. It answers with your chat id.
4. Set `TELEGRAM_ALLOWED_CHAT_IDS=<that id>` and restart the backend.

Only allowed chats can see data or use the controls. The bot sends an alert for every entry, exit,
halt and demo result, and offers: status, open positions, recent trades, demo start/stop/result,
strategy switch, pause/resume scanning, recent decisions, close a position, kill switch (with
confirmation) and resume. It cannot enable LIVE trading.

## Sharper entries and exits (scalp v2)

Added after the first 28 paper trades lost money. These are **paper experiments, not proven values**. They are off in the
code; on the first start, a saved configuration in PAPER mode gets them switched on once (config migration 2, written to the
log). All of them are in the dashboard (Settings, "Sharper entries & exits") and in Telegram (`/settings`).

| Setting | Scalp v2 | What it does |
|---|---|---|
| `entry_confirm_enabled` | on | A signal does not buy. The bot waits for a dip that turns up, then checks everything again |
| `entry_pullback_pct`, `entry_confirm_seconds` | 1.5, 120 | Size of the dip, and how long to wait before dropping the setup |
| `max_quote_deviation_pct` | 5 | Refuse the buy when the real quote is this far from the displayed price, in either direction |
| `risk_per_trade_pct` | 0.6 | Size the trade so that a stop-loss costs about this share of the balance |
| `partial_tp_trigger_pct`, `partial_tp_sell_pct` | 10, 50 | Sell half at +10% and move the stop to the entry price |
| `breakeven_trigger_pct` | 8 | Move the stop to the entry price after this gain |
| `stall_exit_minutes`, `stall_min_gain_pct` | 6, 3 | Leave when the trade never gained 3% in 6 minutes |

The migration also sets position checks to every 4 s, a paper execution delay of 800 ms and 5% failed paper swaps, but only
where the old default (10 s, 0, 0) was still in place. To go back, set the values to 0 / off.

**Signal lab.** After every entry signal, bought or not and also while trading is halted, the bot follows the price for 35
minutes and replays the old rules and the current settings on it. Results: dashboard tab "Results", Telegram `/signals`, or
`signal_lab` in `GET /api/v1/performance/analysis`. There is no verdict below 30 results.

## Enabling live trading safely

Live trading needs **all four** of these:

1. **A dedicated wallet.** Create a *new* keypair just for the bot, and fund it only with what
   you can afford to lose. Never use your main wallet, and never paste a seed phrase anywhere.
   ```bash
   solana-keygen new --outfile secrets/trading-wallet.json
   chmod 600 secrets/trading-wallet.json        # Linux/mac
   ```
2. **Server environment:** `LIVE_TRADING_ENABLED=true` and `WALLET_KEYPAIR_PATH=<path>`. Use a
   private `SOLANA_RPC_URLS` too. Restart the backend.
3. **Preflight checks pass:** the keypair loads, RPC is reachable, the SOL price is available,
   and the balance is at least `min_sol_reserve + 0.01` SOL.
4. **Explicit authorization:** in Settings → *Live trading authorization*, type
   `I AUTHORIZE LIVE TRADING WITH REAL FUNDS`.

Recommendations before going live: run in PAPER for days or weeks, then use **APPROVAL** mode
with live execution first. Keep `max_position_usd` small, and watch the logs.

To stop: press **EMERGENCY STOP** (halts trading and closes positions by default), or click
**Revoke** (new entries go back to paper; live positions stay monitored).

After a restart, LIVE mode is re-verified automatically. If any gate fails, trading halts and you
must re-authorize.
