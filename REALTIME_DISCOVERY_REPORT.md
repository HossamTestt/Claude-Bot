# Real-time discovery report (Phase 3)

## Architecture
Solana `logsSubscribe` runs one subscription per program on one WebSocket.

1. **Receive.** Each notification's logs are attributed to the program that wrote them, by following the `Program <id> invoke [n]` and `Program <id> success|failed` frames.
2. **Store first.** Instruction names that mean "new token / new pool / graduation" are written to the `chain_events` table before anything else (status RECEIVED). The table is deduplicated on (signature, adapter, instruction).
3. **Resolve.** A worker, running every 2 s and rate limited by `CHAIN_RESOLVER_RPS`, fetches the transaction with `getTransaction(jsonParsed, maxSupportedTransactionVersion 1)`. It finds the instruction by its Anchor discriminator, outer or CPI, and reads the mint and pool. The event then becomes one of:
   - RESOLVED: the token goes into the discovery queue;
   - REJECTED: unusable, and the reason is stored;
   - FAILED: the transaction was still unavailable after 6 attempts.
4. **Consume.** The discovery queue feeds the existing pipelines:
   - curve launches go to PUMP_FUN_EARLY_LAUNCH, and the tracker reloads queue launches every cycle;
   - pools and graduations go to the DEX backlog.

   Every security filter, profile filter and risk check still runs on fresh data.

Code: `backend/app/integrations/solana_logs.py`, `backend/app/engine/chain_discovery.py`, `backend/app/engine/discovery_health.py`.

## What was verified, and how
| Item | How it was verified | Result |
|---|---|---|
| Pump.fun program ID `6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P` | Top-level `address` of the official IDL `pump-fun/pump-public-docs/idl/pump.json` | Confirmed |
| PumpSwap program ID `pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA` | Official IDL `idl/pump_amm.json` | Confirmed |
| Raydium and Meteora program IDs | Official Raydium and Meteora docs (Phase 2) | Confirmed |
| `logsSubscribe` request and response format | The Solana docs returned HTTP 429 on every attempt, so the format was checked against the live mainnet endpoint | Request `{"mentions":[<1 pubkey>]}` with commitment confirmed; reply `{"result": <sub id>}`; notifications are `logsNotification` with `context.slot`, `value.signature/err/logs` |
| Several programs in one filter | Live test | **Refused:** "Only 1 address supported". One subscription per program is used. |
| Instruction names | Live logs, attributed per program, over 150 s | See the coverage table |
| Account positions | Real transactions fetched with getTransaction, matched by Anchor discriminator. Pump and PumpSwap also match the IDL account order. | See the coverage table |
| Discriminator rule `sha256("global:<snake_name>")[:8]` | Matched in real transactions for CreateV2, MigrateV2, CreatePool, the three DAMM v2 initializers, MigrationDammV2, InitializeV2 and InitializeWithToken2022 | Confirmed. `Token2022` maps to `token_2022`. |
| Transaction version | getTransaction with `maxSupportedTransactionVersion: 0` failed on version-1 transactions (live) | `get_transaction` now asks for version 1. This also affects the existing LIVE fill reader. |

## Coverage
| Program | Events | Mint / pool source | Status |
|---|---|---|---|
| Pump.fun | `CreateV2` (new coin on the curve) | Account 0 = mint, 2 = bonding curve (seen live, outer and CPI) | Implemented, verified live |
| Pump.fun | `MigrateV2` (graduation) | Account 2 = mint, 10 = pool (IDL + live) | Implemented, verified live |
| Pump.fun | `Create`, `Migrate` (older instructions) | IDL account order | Implemented, **not seen live** in the sample windows |
| PumpSwap | `CreatePool` | Account 3 = base mint, 4 = quote mint, 0 = pool. Pools created as SOL/token were seen live: the token is then the quote mint. | Implemented, verified live |
| Meteora DAMM v2 | `InitializePool`, `InitializeCustomizablePool`, `InitializePoolWithDynamicConfig` | Generic rule: the single non-quote mint that is both an instruction account and a token balance, excluding position NFTs (decimals 0) | Implemented, verified live |
| Meteora DBC | `MigrationDammV2` (graduation) | Same generic rule | Implemented, verified live |
| Raydium LaunchLab | `InitializeV2`, `InitializeWithToken2022` | Account 6 (seen in 3 transactions; IDL not read) | Recorded in the queue only. No profile trades LaunchLab curves. |
| Raydium AMM v4, CPMM, CLMM; Meteora DLMM, DAMM v1 | — | — | **Not implemented on-chain.** No pool creation happened during the observation windows, so their instruction names could not be verified. These DEXes are still covered by GeckoTerminal new-pool polling. |

**Not every Solana token is discovered.** Gaps:
- the programs listed above as not implemented;
- token/token pools, where the generic rule finds two non-quote mints and refuses to guess;
- events missed while the WebSocket is disconnected. There is no on-chain backfill, because back-filling through `getSignaturesForAddress` across these programs would take thousands of calls a minute. PumpPortal, GeckoTerminal and DexScreener polling partly cover these gaps.

## Live results (public endpoint `api.mainnet-beta.solana.com`, read-only, separate temporary DB)
| Run | Length | WS messages | Events stored | Resolved | Rejected | Failed | Reconnects | Block → stored latency (p50 / p90) |
|---|---|---|---|---|---|---|---|---|
| 1 | 180 s | 41,307 | 26 | 22 (all Pump.fun CreateV2) | 3 | 1 | 5 | 2.8 s / 8.6 s |
| 2 (after the fixes below) | 240 s | 50,337 | 41 | 40 (34 CreateV2, 2 PumpSwap pools, 2 DAMM v2 pools, 2 DBC migrations) | 0 | 1 | 4 | 10.8 s / 23.1 s |

**Fixes made because of run 1.** Each problem was found in a real transaction and is now covered by a unit test:
- A PumpSwap pool created as SOL/token was refused because the base was WSOL. The token is now read from the quote position.
- Meteora DAMM v2 and DBC events were refused as ambiguous because the LP position NFT (decimals 0, amount 1) looked like a second token. NFTs are now excluded.
- The three refused transactions were re-resolved afterwards, and all three gave the right mint.

**Notes on the numbers:**
- **Failures.** In each run, 1 transaction was not yet available from getTransaction. Attempts were raised from 4 to 6 afterwards.
- **Latency.** Latency varies a lot on the public endpoint. It is measured from block time to the moment the event is stored.
- **Reconnects.** The public endpoint dropped the connection 4–7 times in 3–4 minutes, in every test. Reconnection worked each time, with exponential backoff and jitter, but events during a drop are missed. **A dedicated RPC provider's WebSocket URL (`SOLANA_WS_URL`) is required for reliable real-time discovery.** That is external infrastructure, and it needs credentials.

## Reliability features
- **Persistence and recovery.** Events are stored before processing. Rows left RECEIVED by a crash are processed after a restart (tested).
- **Duplicates.** Duplicates are dropped in memory (LRU of 50,000) and in the database (unique key). Both counts are reported per source.
- **Rate limits.**
  - Resolution runs at a fixed rate (`CHAIN_RESOLVER_RPS`, default 2/s).
  - A rate-limited `getTransaction` pauses resolution for 10 s and leaves the row RECEIVED.
  - A rate-limited WebSocket subscription or connection is counted and backs off 4×.
- **Secrets.** The WebSocket URL is never shown. Errors replace it with `<ws-url>`, and the API shows only the host.

## Monitoring (`GET /api/v1/discovery/health`, dashboard "Discovery sources" panel)
**Sources tracked:**
- `chain:pump`, `chain:pumpswap`, `chain:meteora_damm2`, `chain:meteora_dbc`, `chain:raydium_launchlab` (WebSocket);
- `pumpportal` (WebSocket);
- `geckoterminal_new_pools`, `dexscreener_lists`, `dexscreener_pairs` (polled).

**For each source:**
- connected state;
- last event;
- events per minute (rolling) and total;
- processed, rejected and duplicate counts;
- API errors, rate-limit errors and reconnects;
- the last error.

**Backlog:** unprocessed chain events and pending queue entries.

**Alerts.** A WebSocket source down for more than `DISCOVERY_ALERT_AFTER_SECONDS` (default 120 s), or a polled source with no success for 10 minutes, raises one alert per outage and one "restored" notice when it recovers. Each alert produces a risk event `DISCOVERY_SOURCE_DOWN`, a WARNING log entry and a Telegram message.

Every test uses mocks except the two live runs described above. The live runs did not trade, wrote to a temporary database, and never touched `grokbot.db`.
