# Discovery engine

## Sources (one adapter each)
| Source | Adapter | What it gives | Verified |
|---|---|---|---|
| PumpPortal WebSocket (`subscribeNewToken`, `subscribeMigration`) | `integrations/pumpportal.py` | Pump.fun launches (mint, creator, initial buy) and migrations | Existing integration; mocked in tests |
| Pump.fun bonding curve (Solana RPC) | `integrations/pumpfun.py` | Curve reserves (real and virtual), completion, recent transactions, largest holders | Existing; decode tested |
| GeckoTerminal `GET /api/v2/networks/solana/new_pools?page=N` | `integrations/geckoterminal.new_pool_events` | Newest pools on any Solana DEX: pool address, DEX id (e.g. `pumpswap`, `meteora-damm-v2`, `raydium`, `pump-fun`), creation time, price, reserve, 1h volume and txns | Response shape taken from a live call on 2026-12-18; endpoint parameters beyond `page` were not documented |
| DexScreener boosts/profiles, then `tokens/v1` | `integrations/dexscreener.py` | Trending/new token lists, then pair market data for every candidate | The official API reference lists no "new pairs" endpoint |
| Your picks, the watch list, re-entry targets | Supervisor | Extra mints | Existing |

Raydium and Meteora pools are found through GeckoTerminal's new-pools feed, which reports the DEX of each pool. Program IDs taken from the official docs, for reference:
- **Raydium:**
  - AMM v4: `675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8`
  - CPMM: `CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C`
  - CLMM: `CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK`
  - LaunchLab: `LanMV9sAd7wArD4vJFi2qDdfnVhFxYSUg6eADduJ3uj`
- **Meteora:**
  - DLMM: `LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo`
  - DAMM v2: `cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG`
  - DAMM v1: `Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB`
  - DBC: `dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN`

**Phase 3 update:** direct program-log subscription (`logsSubscribe`) is now implemented for Pump.fun, PumpSwap, Meteora DAMM v2 / DBC and Raydium LaunchLab, with events stored before processing. See REALTIME_DISCOVERY_REPORT.md for what was verified live and what is still not covered (Raydium AMM v4 / CPMM / CLMM, Meteora DLMM / DAMM v1).

## Persistent queue (`discovery_queue` table, `engine/discovery.py`)
- **Tracking and dedup.** One row per mint, deduplicated. The row records:
  - `sources`: every source that reported the mint;
  - `pool_address`, `dex_id`, `discovered_at`, `last_seen_at`, `pair_created_at`;
  - `bonding_status` (CURVE / COMPLETE), `graduated`, `creator`;
  - `price_usd`, `liquidity_usd`, `volume_h1_usd`, `txns_h1`. Missing values stay NULL and are never treated as zero.
- **Status.**
  - It moves PENDING → TRACKING (a launch under observation) → EVALUATED / DONE, or EXPIRED after `discovery_queue_max_age_minutes`.
  - A migration event revives a finished launch as PENDING, so the DEX profiles can take it.
- **Restart recovery.**
  - Launches are restored into the tracker with their snapshot and evaluation time.
  - Unevaluated graduated tokens and new pools are re-offered: up to `discovery_backlog_per_scan` per scan, 3 attempts while DEX data is missing.
- **Capacity settings:**
  - `early_max_new_per_scan`: curve snapshots per scan;
  - `early_tx_sample`: transactions parsed per evaluation;
  - `launch_max_tracked`;
  - `discovery_new_pool_pages`;
  - `max_candidates_per_scan`.

The PumpPortal WebSocket buffer (250 events) is drained into the queue on every scan, so a crash loses at most one scan interval of events.
