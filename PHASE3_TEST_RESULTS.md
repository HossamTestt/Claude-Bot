# Phase 3 test results

Every number comes from commands run in this session. Every automated test uses mocked HTTP, RPC and WebSocket. The live checks are labelled "live".

| Suite | Result |
|---|---|
| Backend, full (`pytest -q`) | **264 passed**, 0 failed |
| `tests/test_realtime_discovery.py` (new) | 14 passed |
| `tests/test_performance_analysis.py` (new) | 5 passed |
| Frontend `vitest run` | 24 passed |
| `tsc --noEmit`, `eslint src` | Clean |
| Next.js build (separate `NEXT_DIST_DIR`) | Succeeded |
| Alembic `f6b2d8e1a503` up / down / down / up on a copy of the live DB | OK |

## What the new tests cover
| Area | Test |
|---|---|
| Discriminators equal the ones read from mainnet transactions | `test_discriminators_match_the_ones_seen_on_mainnet` |
| Log lines attributed to the right program (CPI) | `test_log_lines_are_attributed_to_the_program_that_wrote_them` |
| Mint and pool from Pump create (outer and CPI), migrate, and PumpSwap pools (including SOL-based) | `test_resolve_pump_create_migrate_and_pumpswap_pool` |
| Meteora position NFT not taken for the token (live case) | `test_meteora_position_nft_is_not_mistaken_for_the_token` |
| Refusing instead of guessing: failed transaction, wrong discriminator, quote token at the mint position, ambiguous pair | `test_resolve_refuses_instead_of_guessing` |
| One pubkey per subscription, duplicates, failed transactions ignored, a refused subscription counted as rate limited, reconnect, API key never in errors | `test_subscriber_subscribes_one_program_each_dedups_and_reconnects` |
| Events stored before processing; restart recovery; resolved and rejected outcomes | `test_events_are_stored_before_processing_and_survive_a_restart` |
| Rate-limit back-off keeps the event; unavailable transaction → FAILED after retries | `test_rate_limits_back_off_and_unavailable_transactions_fail_after_retries` |
| An on-chain launch reaches the launch tracker | `test_a_launch_found_on_chain_reaches_the_launch_tracker` |
| Alerts: once per outage, after the threshold; restored notice; stale polled source | `test_health_alerts_once_per_outage_and_once_when_restored` |
| A disconnected source → risk event and Telegram notification; status shows down sources and the backlog | `test_a_disconnected_source_raises_a_risk_event_and_a_notification` |
| Cross-source validation; missing never becomes zero; pool age against the chain; curve-state mismatch; round trip | `test_validation_compares_sources_and_never_turns_missing_into_zero` |
| A DEX entry is refused without an executable sell route | `test_dex_entry_needs_an_executable_sell_route` |
| A DEX entry with a route records its round-trip cost | `test_dex_entry_with_a_sell_route_records_its_round_trip_cost` |
| No profitability verdict below 30 trades; CI rule; Wilson interval | `test_small_samples_never_get_a_profitability_verdict` |
| Gross, net, fees, slippage and theoretical kept separate | `test_group_stats_separate_gross_net_fees_slippage_and_theoretical` |
| Reasons grouped without numbers | `test_reasons_are_grouped_without_their_numbers` |
| Groupings by profile, age, liquidity, entry and exit; theoretical only with mid prices | `test_analysis_groups_by_profile_age_liquidity_entry_and_exit` |
| API: discovery health (no query string in the host) and performance analysis | `test_api_exposes_discovery_health_and_performance_analysis` |
| Dashboard: down-source alert, backlog, simulated vs theoretical, small-sample wording | `components.test.tsx` "Discovery and analysis panels" |

## Live checks (read-only, mainnet public endpoint, temporary DB)
- **Subscription format.** The request was accepted, and the confirmation and notification shapes were recorded. Two pubkeys in one filter were refused with "Only 1 address supported".
- **Instruction names.** Observed per program over 150 s (see REALTIME_DISCOVERY_REPORT.md).
- **Account positions.** Verified on real transactions for every enabled event.
- **Run 1, 180 s:** 26 events; 22 resolved, 3 rejected, 1 failed; 5 reconnects.
- **Run 2, 240 s, after the fixes:** 41 events; 40 resolved, 0 rejected, 1 failed; 4 reconnects.
- **Phase 2 tests:** all still pass. The Phase 2 test count was 245; it is now 264.
