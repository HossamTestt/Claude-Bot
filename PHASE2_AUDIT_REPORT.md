# Phase 2 audit report

Status labels used throughout:
- **Implemented**: the code exists.
- **Tested**: automated tests exercise it.
- **Partially verified**: tested with mocks or constants, not against the real service or official documentation.
- **Requires API credentials**.
- **Requires external infrastructure**.
- **Not implemented**.

No result in this report says anything about profitability. Paper results from a few hours of testing are not statistically meaningful.

## 1. Earlier findings, checked against the code
| Finding | Verified in code | Outcome |
|---|---|---|
| Presets disable profiles | Yes. `config_store.load()` applied presets 1–4 over the saved settings. Preset 3 set `snipe_profiles=[PUMP_FUN_EARLY_LAUNCH]`, preset 4 set `[PUMP_FUN_EARLY_LAUNCH, NEW_POOL]`. | Fixed and tested. The live install already had all four profiles, set from Telegram, so the migration changed nothing there (checked on a copy). |
| Presets overwrite user settings | Yes. Every new preset ID applied again at start-up. | Fixed and tested. |
| Launch discovery lived only in memory (PumpPortal deque of 250 + `LaunchTracker`) | Yes | Fixed: persistent queue, restored after a restart. Tested. |
| Scan capacity hard-coded | Partly. `early_max_new_per_scan` and `early_tx_sample` were already configurable; the tracker cap (500) was not. | `launch_max_tracked`, `discovery_new_pool_pages` and `discovery_backlog_per_scan` added. |
| LIVE exit could sell twice after a confirmation timeout | Yes. `close_position` set OPEN on any failure, including SUBMITTED, and `reconcile()` reopened every CLOSING position. | Fixed and tested (scenario I). |
| LIVE signing validated only the fee payer and simulated SOL loss | Yes | Program allowlist, signer count and quote validation added. Tested with constructed transactions. |
| Dashboard reachable without auth | Yes. `npm start` bound to 0.0.0.0, and proxy.ts allowed everything when no credentials were set (netstat showed 0.0.0.0:3000). | Fixed and tested (unit tests). Takes effect at the next start-bot.ps1 run. |
| Telegram group members could act | Yes. Only the chat ID was checked. | Fixed and tested. |
| Duplicated code in the repo | `new-pool-update/`, `telegram-buy-settings/` and their `.zip` files are committed copies of source files. `grokbot-review.zip` is untracked. | Not deleted: they are someone's files, so ask first. They are not imported by the app. |

## 2. Where each area stands
| Area | Status |
|---|---|
| Four profiles together, with independent exits and budgets | Implemented, tested |
| Config migrations and explicit presets | Implemented, tested (including on a copy of the real DB) |
| Persistent discovery queue, dedup, restart recovery | Implemented, tested |
| GeckoTerminal new pools (Raydium, Meteora, PumpSwap…), pagination | Implemented, tested against the live response shape (mocked HTTP) |
| PumpPortal launch and migration stream | Implemented earlier. Events now persisted. Partially verified: the WebSocket is mocked in tests. |
| Solana program-log monitoring (`logsSubscribe`) per DEX program | Not implemented. It needs a reliable WebSocket RPC (external infrastructure). The Solana RPC docs returned HTTP 429 and could not be verified. |
| DexScreener "new pairs" | Not available. The official API reference has no endpoint for new pairs; GeckoTerminal fills that role. |
| Pump.fun early-launch checks (curve, reserves, unique buyers, creator, holders, bundles, exit cost) | Implemented earlier. Re-checked in this audit. Tested. |
| Re-entry by exit reason, persisted | Implemented earlier (derived from closed positions in the DB). Re-checked. Tested. |
| Trailing stop on the executable price, survives restart | Implemented earlier. Tested. |
| Unknown-outcome exit handling | Implemented, tested |
| LIVE transaction validation | Implemented, tested with mocks. Partially verified: the Jupiter v6, ComputeBudget, Token, Token-2022, ATA and System program IDs are well-known constants, not re-read from official docs in this session. |
| LIVE trading itself | Deliberately disabled. It also requires a funded wallet and `LIVE_TRADING_ENABLED=true`. |
| Dashboard auth and HTTPS | Implemented, tested. HTTPS needs a TLS reverse proxy (external infrastructure). |
| Telegram authorization | Implemented, tested. Requires a bot token (API credentials). |
| Paper realism (executable quotes, fees, extra slippage, delay, failures, no route) | Implemented, tested |
| Partial fills | Not modelled. Jupiter routes fill fully or fail. |

## 3. Open blockers and risks
1. The running bot still uses the old code until you restart it (start-bot.ps1 applies migration `e5a1c7d9f402`). After the restart the dashboard listens on this computer only. To reach it from another device, set `DASHBOARD_USER` and `DASHBOARD_PASSWORD` first.
2. The dashboard needs `npm run build` before restarting. I did not run it, because it would rebuild under the dashboard that is running now.
3. GeckoTerminal's public rate limit is about 10 calls per minute. That figure comes from its plan page and is not a stated free-tier number. A scan every 10 s with `discovery_new_pool_pages=1`, plus OHLCV calls, can hit it, and errors are then recorded on the Scout card. Keep pages at 1 unless you have a paid key.
4. Program-log monitoring needs a paid or dedicated RPC with WebSocket support.
