# Test results (Phase 2, 2026-12-19)

Every number here comes from commands run in this session. Nothing was estimated.

| Suite | Command | Result |
|---|---|---|
| Backend, before Phase 2 (baseline) | `cd backend; .venv\Scripts\python -m pytest -q` | 224 passed |
| Backend, after Phase 2 | same | **245 passed**, 0 failed |
| Frontend unit tests | `cd frontend; npx vitest run` | **22 passed** (5 new in `proxy.test.ts`) |
| Frontend types and lint | `npx tsc --noEmit -p .` and `npx eslint src` | clean |
| Migration `e5a1c7d9f402` on a copy of the live DB | `alembic upgrade head`, `downgrade -1`, `upgrade head` | OK; integrity_check ok; positions kept |
| Config load on a copy of the live DB | `ConfigStore.load()` | 0 user values changed, 8 new keys with defaults, no migration needed |
| Next.js production build | `npm run build` | **Not run.** The dashboard is currently running from `.next`. |

## Coverage of the required areas
| Required area | Test(s) |
|---|---|
| All four profiles together | `test_new_pool::test_all_four_profiles_enabled_together_each_owns_its_tokens`, `test_snipe::test_profiles_are_routed_by_venue_and_age` |
| Config protection and migration | `test_reentry_engine::test_saved_settings_are_never_overwritten_by_a_preset`, `…new_install…`, `…migration_restores…`, `…leaves_a_user_edited…`, `…presets_apply_only_on_request…` |
| Per-profile budgets | `test_risk::test_each_profile_has_its_own_budget_inside_the_global_snipe_limit` |
| Pump.fun launch discovery | `test_early_launch` (18 tests), `test_discovery::test_scan_writes_every_source_to_the_queue` |
| PumpSwap / DEX / new-pool discovery | `test_snipe`, `test_new_pool`, `test_discovery::test_geckoterminal_new_pools_parsing_and_pagination` |
| Queue persistence, dedup, restart recovery | `test_discovery` (6 tests, including a launch observed before a restart and bought after it) |
| Security rejection | `test_early_launch::test_launch_filters_reject` (8 cases), `test_new_pool::test_rug_signs_are_refused`, `test_snipe::test_pumpswap_refuses_fake_or_unexitable_tokens`, `test_filter` |
| Scoring | `test_analyst` |
| Re-entry, trailing stop, stop loss, take profit | `test_reentry_engine`, `test_snipe` |
| Paper execution, failed swap | `test_integrations_and_execution` (paper delay/requote, no-route exit, simulated failures, theoretical vs executable price) |
| Duplicate execution | `test_integrations_and_execution` (idempotency key), `test_snipe::test_duplicate_signals_open_one_position`, `test_early_launch::test_duplicate_launch_events_trade_once` |
| Restart recovery | `test_snipe::test_trailing_stop_uses_executable_price_and_survives_restart`, `test_discovery`, pending-exit test |
| Telegram authorization | `test_telegram` (strangers, group members without permission) |
| Dashboard authentication | `frontend/src/proxy.test.ts` |
| LIVE execution safety | `test_integrations_and_execution` (fee payer, signers, program allowlist, quote validation, simulation, SOL-loss bound), `test_security` |

## Market scenarios
| Scenario | Test |
|---|---|
| A. New launch with strong buying | `test_early_launch::test_launch_is_watched_first_then_entered_and_exits_at_target` |
| B. Suspicious holder concentration | `test_launch_filters_reject[_whale / _creator_bag / _bundled]` |
| C. Insufficient liquidity | `test_snipe::test_scalping_needs_more_liquidity_and_age_than_pumpswap`, `test_pumpswap_refuses_fake_or_unexitable_tokens` |
| D. Rapid price run-up | `test_snipe::test_scalping_does_not_chase_a_straight_uptrend`, new-pool "already pumped" rule |
| E. Sudden liquidity withdrawal | `test_snipe::test_liquidity_removal_exits_and_blocks_reentry`, `test_new_pool::test_liquidity_pulled_after_entry_exits_immediately` |
| F. Graduates from Pump.fun | `test_snipe::test_standard_skips_but_pumpswap_profile_enters_graduated_token`, `test_discovery::test_graduation_is_detected…` |
| G. Healthy pullback | `test_snipe::test_scalping_enters_healthy_pullback_bounce` |
| H. New bullish wave | `test_snipe::test_take_profit_then_reentry_only_after_pullback_and_bounce` |
| I. Crash during a pending exit | `test_integrations_and_execution::test_unknown_exit_outcome_never_triggers_a_second_sell…` |

All tests use mocked HTTP, RPC and WebSocket. None of them touch real services.

## How to run the updated system
```powershell
cd "C:\Claude Bot\frontend"
npm run build
```
Then close the two "GROK BOT" windows and run:
```powershell
powershell -ExecutionPolicy Bypass -File "C:\Claude Bot\start-bot.ps1"
```
start-bot.ps1 applies migration `e5a1c7d9f402` and opens the dashboard at http://localhost:3000, on this computer only.

To run the tests:
```powershell
cd "C:\Claude Bot\backend"; .venv\Scripts\python -m pytest -q
```
```powershell
cd "C:\Claude Bot\frontend"; npx vitest run
```
