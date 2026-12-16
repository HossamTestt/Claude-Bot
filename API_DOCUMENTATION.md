# API Documentation

Base URL: `http://<backend>:8000`. Interactive OpenAPI docs are at `/docs` when `ENVIRONMENT` is not `production`.

**Authentication:** every `/api/v1/*` route requires `Authorization: Bearer <API_KEY>`.
**Rate limits:** 240 requests/min per IP overall, and 20/min per IP for control actions (`429` when exceeded).
**Errors:** `{"detail": ...}`. Unexpected errors return `500 {"detail":"internal error","correlation_id":"..."}`, with no internals exposed.

## Read endpoints

| Method & path | Description |
|---|---|
| `GET /health` (no auth) | `{status, database, supervisor_running, version}` |
| `GET /api/v1/dashboard` | Full snapshot: `status`, `agents[7]`, `portfolio`, `risk`, `positions`, `market_flow`, `filter{counts,recent}`, `analyst`, `proposals`, `logs`, `risk_events`, `performance`, `equity_curve`, `integrations`, `config` |
| `GET /api/v1/trades?search=&side=BUY\|SELL&mode=PAPER\|LIVE&status=&limit=&offset=` | Orders with fills, fees, impact, transactions, route, and linked position P&L |
| `GET /api/v1/positions?status=OPEN\|CLOSING\|CLOSED` | Positions |
| `GET /api/v1/logs?level=&agent=&after_id=&limit=` | System event stream |
| `GET /api/v1/opportunities/{id}/timeline` | Every lifecycle transition, plus the security check and analysis |
| `GET /api/v1/performance` | Stored performance metrics |
| `GET /api/v1/integrations` | Integration health |
| `GET /api/v1/config` | Trading config, and whether live trading is enabled in the environment |

## Control endpoints

| Method & path | Body | Description |
|---|---|---|
| `PATCH /api/v1/config` | `{"values": {...partial TradingConfig...}}` | Validated update; nested objects are merged. `mode: LIVE` is refused here. |
| `POST /api/v1/control/kill-switch` | `{"reason": "..."}` | Halt plus the emergency action. Returns `{halted, reason, closed_positions}`. |
| `POST /api/v1/control/resume` | – | Clears the halt. |
| `POST /api/v1/control/mode` | `{"mode": "PAPER"\|"APPROVAL"}` | Switch mode. LIVE → 400. |
| `POST /api/v1/control/live/authorize` | `{"confirmation": "I AUTHORIZE LIVE TRADING WITH REAL FUNDS"}` | 403 unless all gates pass. Returns the wallet and balance. |
| `POST /api/v1/control/live/revoke` | – | New entries go back to paper. |
| `POST /api/v1/control/scan-now` | – | Runs one pipeline cycle immediately (409 if a scan is already running). |
| `POST /api/v1/proposals/{id}/approve` · `/reject` | – | Approval mode. Approving re-runs risk checks with fresh data. Returns `{status}`. |
| `POST /api/v1/positions/{id}/close` | – | Manual market exit. |

Example:
```bash
curl -H "Authorization: Bearer $API_KEY" http://127.0.0.1:8000/api/v1/positions?status=OPEN
curl -X PATCH -H "Authorization: Bearer $API_KEY" -H "Content-Type: application/json" \
     -d '{"values":{"stop_loss_pct":8,"filters":{"min_liquidity_usd":25000}}}' http://127.0.0.1:8000/api/v1/config
```

## Lifecycle states

`DISCOVERED → FILTER_PASSED | FILTER_REJECTED | FILTER_REVIEW → ANALYZED → OPPORTUNITY | WATCHLIST | SCORE_REJECTED
→ RISK_APPROVED | RISK_REJECTED → EXECUTING | AWAITING_APPROVAL | NOT_EXECUTED → POSITION_OPEN | EXECUTION_FAILED → POSITION_CLOSED`
(also `USER_REJECTED`, `EXPIRED`). Illegal transitions are rejected and logged.
