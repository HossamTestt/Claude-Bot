# Architecture

## Overview

```
                ┌──────────────────────── backend (one Python process) ───────────────────────┐
 DexScreener ─┐ │  SUPERVISOR (asyncio scheduler, state machine, health, kill switch)          │
 RugCheck ────┤ │     │                                                                        │
 Jupiter ─────┼─┼─► SCOUT ─► FILTER ─► ANALYST ─► RISK MANAGER ─► EXECUTOR ─► positions       │
 Solana RPC ──┘ │     │         │          │  (opt. Claude    │  (deterministic, │ paper / live │
                │     │         │          │   advisory veto) │   final say)     │ broker       │
                │     └─────────┴──────────┴──────────┬───────┴──────────────────┘              │
                │                                 LOGGER ──► PostgreSQL/SQLite (audit trail)    │
                │  FastAPI  /api/v1/*  (API-key auth, rate limited)                             │
                └───────────────────────────────▲──────────────────────────────────────────────┘
                                                │ server-side proxy injects API key
                          Next.js dashboard (browser never sees API key or wallet)
```

## Components

| Layer | Location | Notes |
|---|---|---|
| Config | `backend/app/config.py` | Env (secrets, infra) via pydantic-settings. Tunable trading params live in the DB (`config_entries`) and are validated by `TradingConfig`. |
| Integrations | `backend/app/integrations/` | `HttpClient` (retry, exponential backoff, 429 handling, per-host rate limiting), DexScreener, RugCheck, Jupiter (quote/swap/price), Solana RPC (failover), Claude advisor. Each has a health record. |
| Agents | `backend/app/agents/` | 7 modules with typed Pydantic input/output (`app/schemas/agents.py`). Each derives from `BaseAgent` (heartbeat, counters, error capture). |
| Engine | `backend/app/engine/` | `lifecycle.py` (state machine + transition audit), `brokers.py` (Paper/Live), `portfolio.py` (equity, P&L, metrics). |
| DB | `backend/app/db/` | SQLAlchemy 2.x async models; Alembic migrations in `backend/alembic/`. |
| API | `backend/app/api/` | REST endpoints for dashboard, settings, approvals, kill switch, mode changes. |
| Frontend | `frontend/` | Next.js App Router + TypeScript + Tailwind. Polls `/api/v1/dashboard`. |

## Trading lifecycle state machine (`opportunities.state`)

```
DISCOVERED → FILTER_REJECTED | FILTER_REVIEW | FILTER_PASSED
FILTER_PASSED → ANALYZED → SCORE_REJECTED | WATCHLIST | OPPORTUNITY
OPPORTUNITY → RISK_REJECTED | RISK_APPROVED
RISK_APPROVED → AWAITING_APPROVAL (approval mode) | EXECUTING
AWAITING_APPROVAL → EXECUTING | USER_REJECTED | EXPIRED
EXECUTING → POSITION_OPEN | EXECUTION_FAILED
POSITION_OPEN → POSITION_CLOSED
```
Every transition is validated against an allow-list and written to `lifecycle_events`
(from, to, actor, detail, timestamp). Illegal transitions raise and are logged.

## Gatekeeping (no agent can bypass)

An order is created **only** by `Supervisor._execute_proposal`, which requires:
1. Filter verdict PASS (REVIEW is never auto-traded),
2. Analyst score ≥ `min_score` and confidence ≥ `min_confidence`,
3. Risk Manager `approve_entry` → APPROVED (hard limits, kill switch, daily loss, exposure…),
4. Trading mode permits execution (paper; live only if authorized; approval mode requires a user approval),
5. Broker pre-checks: balance, fresh quote, price impact ≤ max slippage, idempotency key unused.

The optional Claude advisor can only **veto** (lower) an opportunity; it can never raise a score
or override risk limits.

## Why no Redis/Celery

The bot is a single-writer system: one process owns positions and order placement. A distributed
task queue would introduce exactly the failure modes the directive warns about (duplicate execution
across workers, split-brain on positions). The Supervisor runs asyncio loops in-process; duplicate
protection is enforced by DB unique constraints (`orders.idempotency_key`,
`transactions.signature`), so a crash/restart cannot double-trade. Redis can be added later for
multi-instance fan-out of *read-only* scanning without changing agent interfaces.

## Data model

See `backend/app/db/models.py`. Entities: tokens, market_snapshots, agent_runs, security_checks,
analysis_results, opportunities, lifecycle_events, trade_proposals, orders, transactions,
positions, portfolio_snapshots, paper_accounts, risk_events, system_logs, api_integrations,
config_entries, performance_metrics.

Money: USD values and prices are stored as double precision (adequate for analytics and paper
accounting); on-chain token amounts are stored as exact integer raw units (`BigInteger`/string)
so live accounting never loses precision.

## Pricing & paper fills

Paper buys/sells request a **real Jupiter quote** for the exact size; the quoted `outAmount`
(which includes real route price impact) becomes the simulated fill, and configurable extra
slippage + network fee are deducted. If no quote is available, the trade is **not** simulated
(no fabricated fills).
