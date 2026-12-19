# Production readiness report (Phase 3)

The bot ran in PAPER mode throughout.
- `LIVE_TRADING_ENABLED` was not changed.
- No private key was requested or read.
- No swap was executed.
- The live database `grokbot.db` was only opened read-only. Copies were used for the migration and analysis checks.

## Checks run (2026-12-19)
| Check | Command | Result |
|---|---|---|
| Backend tests | `cd backend; .venv\Scripts\python -m pytest -q` | **264 passed**, 0 failed (245 before Phase 3, 19 new) |
| Backend compile check | `.venv\Scripts\python -m compileall -q app tests` | Clean. **No Python linter or type checker** (ruff, flake8, mypy) is configured in the project, so none was run. |
| Frontend tests | `cd frontend; npx vitest run` | **24 passed** (2 new panel tests; proxy path test extended) |
| Frontend type check | `npx tsc --noEmit -p .` | Clean |
| Frontend lint | `npx eslint src` | Clean |
| Next.js production build | `$env:NEXT_DIST_DIR='.next-verify'; npm run build` | **Succeeded**, in a separate folder. The running dashboard kept serving from `.next` and was not touched. `next.config.ts` now reads `NEXT_DIST_DIR`, and `.next-*/` is gitignored. |
| Migration `f6b2d8e1a503` on a copy of the live DB | `alembic upgrade head`, `downgrade -1` (twice), `upgrade head` | OK both ways. integrity_check ok; positions kept. |
| Config load on a copy of the live DB | `ConfigStore.load()` | 0 saved values changed; mode PAPER; new keys take their defaults |
| Real-time discovery against mainnet (read-only, temporary DB) | `live_run.py`, 180 s and 240 s (scratch script, not part of the repo) | See REALTIME_DISCOVERY_REPORT.md |

## Starting the Phase 3 code
The running bot still uses the Phase 2 code. The new code and the migration take effect only after a restart.

**I did not stop the running bot.** Restarting needs your go-ahead.

```powershell
cd "C:\Claude Bot\frontend"; npm run build
```
Then close the two "GROK BOT" windows and run:
```powershell
powershell -ExecutionPolicy Bypass -File "C:\Claude Bot\start-bot.ps1"
```
start-bot.ps1 applies migration `f6b2d8e1a503`, starts the on-chain listener (`CHAIN_DISCOVERY_ENABLED=true` by default) and shows the "Discovery sources" and "Strategy analysis" panels.

## Remaining risks and requirements
1. **Public RPC.** The public endpoint drops the WebSocket every minute or so. Real-time discovery needs a dedicated provider's WebSocket URL in `SOLANA_WS_URL`. That is external infrastructure and needs credentials.

   With the public endpoint, expect "chain:*" sources flapping on the dashboard. A Telegram alert is sent only when a source has been down for more than 120 s.
2. **Load.** The listener parses about 200 WebSocket messages a second (Pump.fun and PumpSwap are very busy programs). Each one is a JSON parse plus a string scan.

   If the machine struggles, set `CHAIN_DISCOVERY_ENABLED=false` in `.env`. The other sources keep running.
3. **New entry check.** DEX profile entries now need a Jupiter sell quote for the bought size (`snipe_require_exit_route`, on by default).
   - Tokens with no sell route are no longer bought. This adds a safety check and removes none.
   - Each DEX entry now makes 2 extra Jupiter calls.
4. **Transaction version.** `get_transaction` now asks for `maxSupportedTransactionVersion: 1`. This was needed for version-1 transactions seen on mainnet, and it is also used by the LIVE fill reader. LIVE is disabled and this path was not exercised live.
5. **Repository housekeeping.** The duplicate snapshot directories, the zip files and the untracked `grokbot-review.zip` noted in Phase 2 are still present. They were not deleted without your approval.
