# GROK BOT — Solana Autonomous AI Trading Terminal

A multi-agent system that discovers new Solana tokens, screens them for rug-pull risk, scores
them, applies deterministic risk limits, and trades them — in **paper mode by default**. It also
supports manual approval of each trade, or explicitly authorized live trading. A dark trading
dashboard shows everything the backend is doing.

> **Risk warning.** New Solana tokens are extremely risky. Most go to zero. Paper-trading
> results do not predict live results. Nothing here is financial advice. Live trading is
> disabled until you deliberately enable it (see [CONFIGURATION.md](CONFIGURATION.md#enabling-live-trading-safely)).

## What it does

```
DexScreener ─► SCOUT ─► FILTER ─► ANALYST ─► RISK ─► EXECUTOR ─► position monitor ─► exit
                (new     (RugCheck +  (0–100     (hard    (Jupiter    (stop-loss, trailing,
                tokens)  Solana RPC)  score)     limits)  quote/swap)  take-profit, max hold)
                         LOGGER records every step · SUPERVISOR schedules and enforces safety
```

| Agent | Job |
|---|---|
| 01 Scout | Pulls the newest Solana token profiles and boosts from DexScreener. Skips tokens it has seen recently. Flags volume spikes, buyer surges, and breakouts. |
| 02 Filter | Checks mint and freeze authority, liquidity, holder concentration (pool accounts excluded), LP lock, transfer fees, Token-2022 restrictions, honeypot-like order flow, and RugCheck risks. Returns PASS, REJECT, or REVIEW with reasons. **Missing data → REVIEW, never PASS.** |
| 03 Analyst | Explainable 0–100 score from 11 weighted factors. Factors without data are excluded and reported, and confidence drops accordingly. An optional Claude advisor can only *veto* a trade. |
| 04 Executor | Idempotent order execution. Paper mode fills from real Jupiter quotes; live mode signs Jupiter swaps after safety checks. |
| 05 Risk Manager | Deterministic. Controls position sizing, exposure caps, daily loss limit, losing streaks, the kill switch, and all exit rules. Nothing can override it. |
| 06 Logger | Writes every decision, transaction, and error to the database. |
| 07 Supervisor | Schedules the agents, runs the lifecycle state machine, monitors health, handles crash recovery, and enforces the trading mode. |

## Status of each part (honest summary)

| Area | Status |
|---|---|
| Paper trading end-to-end on real market data | **Implemented & verified** against the live APIs. Fills are simulated from real Jupiter quotes. |
| DexScreener, RugCheck, Jupiter, Solana RPC | **Integrated and live-verified** (no credentials needed). Public RPC is rate-limited, so a private RPC is recommended. |
| Approval mode | **Implemented & tested** (automated tests). |
| Live trading adapter | **Implemented and tested, swaps simulated on mainnet without sending; never run with real funds.** Requires your wallet, preflight, and explicit authorization. |
| Telegram channels and call groups | **Implemented & tested** with Telegram's own message types; not yet connected to a real account. |
| Copy trading | **Implemented & verified on paper** with real wallets on mainnet. |
| Claude AI advisor | **Implemented, optional, disabled by default.** Needs Anthropic credentials and has not been run against the live API in this build. |
| Docker / PostgreSQL | **Written but not executed here** (Docker wasn't available on the build machine). PostgreSQL DDL was validated via Alembic offline generation. |

## Settings

Change settings in the dashboard (**Settings**) or in Telegram (`/settings`). A fresh install trades on paper. This section covers
the important ones; [SETTINGS.md](SETTINGS.md) lists every setting with its default and limits, in English and Arabic, and
[CONFIGURATION.md](CONFIGURATION.md) has the details.

### Basic mode

Start here. Set `Settings mode` to Basic, and the bot buys any coin from a source you switched on that passes the safety checks.

| Setting | Default | What it does |
|---|---|---|
| What to trade | Snipe | **Snipe**: brand-new coins. **Trade**: established coins with a high score. **Scalp**: quick trades on small dips |
| Buy amount | 0.05 SOL | Spent on each buy |
| Take-profit | 25% | Sells everything at this gain |
| Stop-loss | 12% | Sells everything at this loss. A fast crash can sell lower |
| Max open positions | 2 | Trades open at the same time |

### Advanced mode

Your Advanced settings are kept while you use Basic. Besides everything above:

| Setting | Default | What it does |
|---|---|---|
| Buy amount in SOL | 0 (off) | Fixed amount per buy. Off: a % of the account with a $ limit |
| Take-profit levels | empty | `50:25, 100:50` sells 25% of the coins at +50% and 50% at +100%; the rest follows the trailing stop |
| Trailing stop | from +8%, 4% behind | Follows the price up and sells when it falls back by this much |
| Max hold | 20-30 min | Sells after this time, whatever the price |
| Max slippage | 300 bps (3%) | The worst price you accept, compared with the quote |
| Priority fee level and maximum | high, 0.0002 SOL | What you pay to get in faster, per transaction |
| Jito tip | 0 (off) | Hides your buys from sandwich bots. Used for buys, instead of the priority fee |
| Buy retries | 1 | Tries again, only when the last buy certainly did not go through |
| Min / max market cap, volume, holders | per strategy | Skip coins outside these limits |
| Token cooldown | 120 min | Wait before buying the same coin again (Snipe has its own re-entry rules) |
| Stop buying at daily loss | 0 (off), and 5% of the account | Reaching either one stops all buying until you resume |
| Max total in open trades | 0 (off) | The most SOL in open trades together |

### Safety checks

Always on, in both modes and for every source, manual buys included. A coin that fails one, or that cannot be checked, is skipped
and the reason is logged. Advanced mode can move the limits, but nothing switches a check off.

| Check | Default |
|---|---|
| A sell is simulated on-chain before buying (honeypot) | must work |
| Mint and freeze authority | must be revoked |
| Pool liquidity (LP) burned or locked | at least 90% |
| Largest 10 holders / dev wallet | at most 40% / 10% |
| Liquidity / market cap | at least $5,000 / $6,000 |
| Token tax | 0% |
| Cost of buying and selling straight back | at most 10% |
| Blacklist of coins and dev wallets | yours: dashboard **Blacklist**, Telegram `/block` |

These checks lower the risk. They cannot promise that a coin is safe, or that it can still be sold later.

### Coin sources

Each source can be on or off, and has its own **Paper only** switch (on by default), buy amount, and liquidity, market cap and holder
limits. A coin bought by one source is never bought by another.

| Source | Extra settings |
|---|---|
| Pump.fun launches, DEX coins | none; these use the entry signals of your strategy |
| Telegram channels | the channel list, and whether only admins count in groups (on) |
| Call groups | the same, plus: buy only when N groups call the coin within X minutes |
| Copy trading | the wallets, a max per trade, a delay, the smallest buy worth copying, and whether to copy their sells (on) |

Channels, call groups and copied wallets decide *what* to buy without any signal from the bot, so test each one on paper first.

### Presets

Save the current settings under a name (dashboard **My presets**, Telegram `/preset`), and load, rename or delete them. `start-bot.ps1` asks
which one to use. A preset is checked when it loads, and always starts on paper.

### Protection

| What | How |
|---|---|
| Paper trading | The default: real prices, virtual money, nothing is sent |
| Stop buying | Telegram `/stopbuy` or the dashboard button. Open trades keep their stop-loss and take-profit |
| Emergency stop | Telegram `/kill` or the dashboard button. Also closes open trades by default |
| Real money | Needs four steps on purpose: [Enabling live trading safely](CONFIGURATION.md#enabling-live-trading-safely) |
| Private key | Stays in its own file, which git ignores. `.env` holds only the path to it (`WALLET_KEYPAIR_PATH`). It is never logged |

## Quick start (paper mode, local)

See [INSTALLATION.md](INSTALLATION.md) for the full version. In short:

```bash
cd backend
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # Linux/mac: .venv/bin/pip
cp ../.env.example .env        # then set API_KEY (and keep LIVE_TRADING_ENABLED=false)
.venv/Scripts/alembic upgrade head
.venv/Scripts/python -m uvicorn app.main:app_factory --factory --port 8000

cd ../frontend
npm ci
# create .env.local with BACKEND_URL=http://127.0.0.1:8000 and BOT_API_KEY=<same as API_KEY>
npm run build && npm start      # open http://localhost:3000
```

## Start it from Telegram (Windows)

Run `install-launcher.ps1` once. From then on a small launcher starts with Windows and, while the bot is off, shows a start button in the
bot's Telegram chat (or send `/startbot`). It runs `start-bot.ps1` with the current settings and cannot change them. The computer must be
on, logged in, online and awake. Log: `backend/launcher.log`. Remove it with `install-launcher.ps1 -Remove`.

## Documentation

- [INSTALLATION.md](INSTALLATION.md): setup on Windows, Linux, or macOS, and with Docker
- [SETTINGS.md](SETTINGS.md): the list of every setting (generated)
- [CONFIGURATION.md](CONFIGURATION.md): how the settings work, the trading modes, and safely enabling live trading
- [API_DOCUMENTATION.md](API_DOCUMENTATION.md): REST endpoints
- [SECURITY.md](SECURITY.md): the threat model and its controls
- [DEPLOYMENT.md](DEPLOYMENT.md): VPS deployment
- [TROUBLESHOOTING.md](TROUBLESHOOTING.md): common problems
- [ARCHITECTURE.md](ARCHITECTURE.md), [PROJECT_AUDIT.md](PROJECT_AUDIT.md), [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md), [SECURITY_PLAN.md](SECURITY_PLAN.md)

## Tests

```bash
cd backend && .venv/Scripts/python -m pytest -q      # backend
cd frontend && npm test                             # frontend
```
