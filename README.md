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
| Live trading adapter | **Implemented and unit-tested with simulated RPC responses; never run against mainnet with real funds.** Requires your wallet, preflight, and explicit authorization. |
| Claude AI advisor | **Implemented, optional, disabled by default.** Needs Anthropic credentials and has not been run against the live API in this build. |
| Docker / PostgreSQL | **Written but not executed here** (Docker wasn't available on the build machine). PostgreSQL DDL was validated via Alembic offline generation. |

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

## Documentation

- [INSTALLATION.md](INSTALLATION.md): setup on Windows, Linux, or macOS, and with Docker
- [CONFIGURATION.md](CONFIGURATION.md): every setting, the trading modes, and safely enabling live trading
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
