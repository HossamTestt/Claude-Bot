# Phase 2 changelog

Branch `feature/snipe-profiles`. Baseline: commit `d89b627`, tagged locally as `phase2-baseline`. The database was backed up with SQLite's online backup API to `backend/grokbot.db.bak-phase2-baseline`; integrity_check passed. That file is gitignored.

The bot stayed in PAPER mode throughout. LIVE trading was not enabled and no real transaction was sent.

## Configuration and profiles (Phase 3)
- `app/engine/config_store.py`:
  - Automatic presets no longer apply at start-up. Before, each one-time preset overwrote the saved settings. Preset 3, then preset 4, had cut the profile list down to Pump.fun (+ NEW_POOL), which switched off PUMPSWAP_DEX and DEX_SCALPING.
  - Saved settings are now changed only through numbered `CONFIG_MIGRATIONS`. Each one is recorded in `runtime.config_migrations` and in the audit log (`config_migration` event).
  - Migration 1 restores all four profiles, and only when two conditions hold: the list is still exactly what a preset wrote, and nobody edited the settings afterwards.
  - Invalid saved settings no longer reset silently. The saved row is kept, and the problem is logged.
- `app/schemas/config.py`:
  - All four profiles are enabled by default.
  - New `ALL_SNIPE_PROFILES`, `PHASE2_REFERENCE` (the section 12 reference values) and the `PRESETS` catalog.
  - Per-profile budgets inside the global SNIPE limits: `snipe_profile_max_open` and `snipe_profile_max_exposure_pct`. They are validated.
  - Discovery capacity settings and paper realism settings were added.
- A new install starts from `PHASE2_REFERENCE`. An existing install keeps its values. This was checked on a copy of the live database: 0 values changed, 8 new keys were added.
- API:
  - `GET /api/v1/config/presets` lists the presets.
  - `POST /api/v1/config/presets/{id}/apply` applies one, always in PAPER, and the change is audited.
- `app/agents/risk.py` and `app/engine/portfolio.py` now enforce per-profile slots and exposure, on top of the global limits.

## Discovery (Phase 4)
- New table `discovery_queue` (migration `e5a1c7d9f402`) and the engine `app/engine/discovery.py`. The queue:
  - is persistent and deduplicated by mint;
  - records every source that reported a token;
  - stores the pool, DEX, discovery and pair-creation times, curve/graduation state, liquidity, volume, price and transactions;
  - expires old entries.
- `GeckoTerminalClient.new_pool_events()` adds pagination (`discovery_new_pool_pages`) and full parsing of the live response shape. A missing value stays `None`.
- The new-pool feed now runs when either NEW_POOL or PUMPSWAP_DEX is enabled.
- The Scout writes every source into the queue: DexScreener, PumpPortal create/migrate, and GeckoTerminal pools.
- The Supervisor:
  - restores tracked launches from the queue after a restart;
  - saves each launch's observation state after every cycle;
  - re-offers graduated tokens and new pools that were queued but never evaluated (`discovery_backlog_per_scan`);
  - expires stale entries in housekeeping.
- `launch_max_tracked` is configurable (it was hard-coded at 500).

## Exits and execution security (Phases 7–8)
- `close_position`: a sell whose outcome is unknown (sent, not confirmed) no longer reopens the position. Before, the next monitor cycle could send a second sell.
- New `resolve_pending_exits()`, run in housekeeping, decides from the signature:
  - confirmed: the position is closed from the on-chain fill;
  - error or expired blockhash: the order is marked FAILED and the position reopens.
- `reconcile()` (restart recovery) keeps a position CLOSING while it has a SUBMITTED sell.
- `app/engine/brokers.py`:
  - `validate_swap_message`: the fee payer must be the wallet, there must be exactly one signer, and top-level programs must be on an allowlist.
  - `validate_quote`: mints, input amount and slippage must match the request, and the minimum output must be at least the slippage bound.
  - Both run before any LIVE signature.

## Dashboard and Telegram security (Phase 9)
- `frontend/src/proxy.ts` now fails closed. With no credentials it answers only when `DASHBOARD_AUTH_DISABLED=local-only` is set and the request is addressed to localhost. The password must be at least 12 characters. `DASHBOARD_REQUIRE_HTTPS=true` is optional.
- `start-bot.ps1` binds the dashboard to 127.0.0.1. Before this change it listened on 0.0.0.0 without a password. It refuses `DASHBOARD_HOST=0.0.0.0` unless credentials are set.
- `docker-compose.yml`: `DASHBOARD_USER` and `DASHBOARD_PASSWORD` are required (there is no empty default any more).
- Telegram:
  - Senders are checked as well as chats. In a group, only `TELEGRAM_ALLOWED_USER_IDS` may act.
  - This affects callbacks (buttons) and commands, including the emergency stop.

## Paper realism (Phase 10)
- `PaperBroker`:
  - `paper_execution_delay_ms`: the swap is re-quoted after the delay and the worse quote is kept.
  - `paper_swap_failure_pct`: simulates dropped transactions.
  - A sell with no route or zero output fails and is retried. There is no idealised fill.
- `orders.mid_price_usd` records the theoretical price next to the executable `fill_price_usd`.
- The dashboard's performance panel shows the simulation assumptions (from `status.paper_model`).

## Tests
- Added `tests/test_discovery.py` and `frontend/src/proxy.test.ts`.
- New cases in: test_reentry_engine (config), test_new_pool (all four profiles), test_risk (budgets), test_integrations_and_execution (allowlist, quote, pending exit, paper realism), test_telegram (group authorization).
- Updated:
  - Telegram test updates now carry a `from` field, as real Telegram updates always do.
  - One test was renamed because NEW_POOL is now on by default.
