# Configuration

There are two layers:

1. **Environment** (`.env`): secrets and infrastructure. Changing these requires a restart.
2. **Trading config** (stored in the database): every setting below. Edit it from the dashboard's
   **Settings** tab or through `PATCH /api/v1/config`. Values are validated against bounds, and
   invalid input is rejected. Changes apply from the next cycle.

All defaults are *initial configurable values*. None of them has been validated as profitable or optimal.

## Trading modes

| Mode | Behaviour |
|---|---|
| **PAPER** (default) | Real market data, real Jupiter quotes, simulated fills with fees and slippage, virtual balance. Never signs or broadcasts anything. |
| **APPROVAL** | The pipeline runs as normal, but each risk-approved entry becomes a *proposal* that you approve or reject in the dashboard. On approval, every risk check is re-run with fresh market data. Proposals expire after `proposal_ttl_seconds`. Execution uses PAPER unless live trading is authorized. |
| **LIVE** | Real swaps through Jupiter from your dedicated wallet. Locked behind 4 gates (below). |

Autonomous execution (`autonomous`) can be switched off in any mode: the pipeline still analyses
and risk-checks, but never opens positions.

## Trading settings

| Setting | Default | Meaning |
|---|---|---|
| `min_score` / `watchlist_score` / `high_priority_score` | 80 / 70 / 90 | Analyst tier thresholds. Trades require ≥ `min_score`. |
| `min_confidence` | 0.6 | Share of scoring weight that must have real data. |
| `weights.*` | see Settings | Factor weights (renormalised over the factors that have data). |
| `max_position_pct` | 2 | Max % of equity per position. |
| `max_position_usd` | 250 | Absolute per-position cap. |
| `max_portfolio_exposure_pct` | 10 | Max % of equity across all open positions. |
| `max_open_positions` | 3 | Simultaneous positions. |
| `stop_loss_pct` | 6 | Exit if price ≤ entry × (1 − 6%). |
| `take_profit_pct` | 25 | Exit if price ≥ entry × (1 + 25%). |
| `trailing_activation_pct` / `trailing_distance_pct` | 12 / 6 | After +12%, trail the high-water mark by 6%. The trailing stop only moves up. |
| `max_hold_minutes` | 240 | Time-based exit. |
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
| `scan_interval_seconds` / `monitor_interval_seconds` | 45 / 10 | Loop cadence. |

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
Positions are 2% of equity, with stop -6%, trailing from +12%, take-profit +25% and a 4-hour max hold.

**SNIPE ("snatch & run")** skips the slow score and LP-lock rules but only trades a *real* token:

| Check | Default | Why |
|---|---|---|
| Can exit | no freeze authority, sell tax, restrictive Token-2022, rug flag or honeypot flow; liquidity ≥ $10k | never buy what you can't sell |
| Real trading | ≥ 150 txns/h, sellers ≥ 25% of txns, ≥ $15k volume/h, avg trade ≤ $2,500, volume ≤ 15× liquidity | real two-sided market, not wash trading |
| Real holders | ≥ 150 holders, top-10 ≤ 50%, largest ≤ 20%, mint authority revoked, pair ≥ 5 min old | not a fresh insider token |
| Entry setup | ≥ 15 buys in 5m and buys ≥ 1.3× sells; chart (1-min candles): not downtrend / at resistance, score ≥ 60, RSI ≤ 72, ≥ 6% room to resistance; either MOMENTUM (5m +1%…+30%, EMA9 > EMA21) or BOUNCE (green candle off support) | trade a setup, not noise |
| Exit | take-profit +10%, trailing from +5% (3% distance), stop -6%, max hold 10 min | take the gain and leave |
| Re-entry | same token again after 5 min (win) or 30 min (loss), max 4 trades per token per 6 h, only on a new setup | repeat what works without revenge trading |
| Size | 5% of equity (max $50), ≤ 5 open, ≤ 30% exposure; halt after 6 losses in a row or -15% in a day | small bets |

Paper results for SNIPE are an upper bound: prices are checked every 10 s, and in a real fast dump a
stop can fill far below its level; MEV and priority fees are not simulated.

## Demo runs

The **Demo** tab (or `/demo_start 300 6` in Telegram) starts a fresh paper account with the given balance
for the given hours, trades with the current strategy, stops opening trades when time is up and
closes what is still open. Results stay visible in the tab and in `/demo`.

## Telegram bot

1. In Telegram, open **@BotFather** → `/newbot` → choose a name → copy the token.
2. In `backend/.env` set `TELEGRAM_BOT_TOKEN=<token>`, start the backend.
3. Send `/start` to your bot. It answers with your chat id.
4. Set `TELEGRAM_ALLOWED_CHAT_IDS=<that id>` and restart the backend.

Only allowed chats can see data or use the controls. The bot sends an alert for every entry, exit,
halt and demo result, and offers: status, open positions, recent trades, demo start/stop/result,
strategy switch, pause/resume scanning, recent decisions, close a position, kill switch (with
confirmation) and resume. It cannot enable LIVE trading.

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
