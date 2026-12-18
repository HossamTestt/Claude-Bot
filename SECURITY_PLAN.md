# Security Plan

| Threat | Control | Where |
|---|---|---|
| Private key leakage | Key loaded only by `LiveBroker` from `WALLET_KEYPAIR_PATH` at authorization time; wrapped in `WalletSigner` whose `repr` is redacted; never serialized, never sent to API/frontend/LLM | `app/engine/wallet.py` |
| Secrets in logs | Logging filter redacts base58 secrets (≥80 chars), JSON byte arrays of length 64, `api_key=`, bearer tokens | `app/logging_setup.py` |
| Secrets in VCS | `.gitignore` covers `.env*`, `*.json` keypairs under `secrets/`, DB files; `.env.example` only has placeholders | repo root |
| Unauthorized control | Every `/api/v1` route requires `Authorization: Bearer <API_KEY>` (constant-time compare). Backend refuses to start without a ≥32-char key | `app/security.py` |
| Browser exposure of API key | Next.js server-side proxy injects the key; optional Basic Auth for the dashboard | `frontend/src/app/api/proxy`, `middleware.ts` |
| Brute force / abuse | In-memory token bucket per client IP; stricter bucket on sensitive actions | `app/security.py` |
| Accidental live trading | 4 gates: `LIVE_TRADING_ENABLED=true` env, keypair configured, preflight checks pass, explicit API authorization with typed confirmation phrase. Restart always boots in PAPER unless live was persisted **and** env still allows it… and even then it re-runs preflight | `app/agents/supervisor.py` |
| Funds sent to arbitrary destination | Only Jupiter swaps between SOL and the target mint are signed. Before signing: decoded tx fee payer must be our wallet; `simulateTransaction` must succeed; wallet SOL decrease must be ≤ input + fee budget | `app/engine/brokers.py` |
| Duplicate / replay execution | Unique `orders.idempotency_key` (proposal-derived), unique `transactions.signature`, blockhash expiry (`lastValidBlockHeight`) respected; on restart, `EXECUTING` orders are reconciled, never resubmitted blindly | `app/engine/brokers.py`, `supervisor.py` |
| LLM prompt injection via token metadata | LLM only receives numeric/structured market facts, output is schema-validated, can only veto | `app/integrations/claude_advisor.py` |
| Error detail leakage | Global exception handler returns generic message + correlation id | `app/main.py` |
| Input validation | Pydantic models with bounds for every settings field | `app/schemas/config.py` |
| Withdrawal to an attacker's address | Destination is fixed by `WITHDRAW_ADDRESS` in the server env; no API/Telegram parameter can change it; destination equal to the bot wallet is refused | `app/engine/funds.py` |
| Accidental / unauthorised withdrawal | Typed confirmation phrase (API) or single-use 6-digit code with 120 s expiry and 3 attempts (Telegram); `WITHDRAW_VIA_TELEGRAM=false` restricts to the dashboard/API | `app/engine/funds.py`, `app/integrations/telegram.py` |
| Withdrawal strands open positions | While LIVE positions are open, `min_sol_reserve` + 0.01 SOL stays in the wallet | `app/engine/funds.py` |
| Wrong transfer amount | Transfer simulated before signing; simulated balance change must equal amount + fee | `app/engine/funds.py` |
| Lost / double-sent withdrawal | Ledger row written before broadcast; single withdrawal lock; restart reconciles SUBMITTED rows | `app/engine/funds.py`, `fund_transfers` |
| Transfers misread as trading P&L | Net deposits/withdrawals are excluded from the daily-drawdown baseline in LIVE mode | `app/engine/portfolio.py` |
