# Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Backend exits with `API_KEY must be set...` | Set a random `API_KEY` of at least 32 characters in `.env`. |
| `database unreachable at startup` | Check `DATABASE_URL`. With Docker, wait for the `db` health check. With SQLite, check that the directory is writable. |
| `no such table` errors | Run `alembic upgrade head` from `backend/`. |
| Dashboard shows **DISCONNECTED** / `backend unreachable` | The backend isn't running, or `BACKEND_URL` is wrong in `frontend/.env.local`. |
| Dashboard shows `dashboard server is missing BOT_API_KEY` | Set `BOT_API_KEY` in the frontend environment and restart `npm start`. |
| Every request 401 | `BOT_API_KEY` ≠ `API_KEY`. |
| Many tokens in **REVIEW** with “Liquidity unavailable” | Normal. Bonding-curve (pump.fun) pairs report no liquidity to DexScreener, and the bot won't trade without it. |
| `solana_rpc` DEGRADED/DOWN, `429` errors | The public RPC is rate-limiting you. Add a private RPC to `SOLANA_RPC_URLS` (comma-separated for failover). |
| No trades ever happen in paper mode | Working as designed when nothing scores ≥ `min_score` *and* passes every filter. Check the Analyst panel for scores and the Logger for reasons. To experiment, lower `min_score` in Settings (it's still paper). |
| `Trading halted: Daily drawdown ...` | The circuit breaker fired. Review, then press **RESUME TRADING**. It resets naturally the next UTC day, but stays halted until you resume. |
| Position stuck in **CLOSING** after a crash | Restart the backend. Reconciliation sets it back to OPEN and the monitor retries the exit. |
| Order shows **SUBMITTED** (live) | The outcome was unknown at timeout. Check the signature on Solscan. The bot never resends it. A restart reconciles it, and you may need to review it manually (see the CRITICAL risk event). |
| `STALE_PRICE` critical events | There's been no price for an open position from Jupiter or DexScreener. Its stops can't be evaluated. Check the integration status, and consider closing the position manually. |
| Live authorize → `preflight failed` | The keypair path or format is wrong (it must be a 64-number JSON array), the balance is too low, or RPC is down. |
| AI advisor `authentication failed` | Run `ant auth login` on the host (or set `ANTHROPIC_API_KEY`), or set `AI_ADVISOR_ENABLED=false`. |
| `npm install` fails with ERESOLVE | Use `npm ci` with the committed lockfile, on Node 20.9+. |
| Docker frontend build fails on `public` dir | Make sure `frontend/public/` exists (it can be empty). |
