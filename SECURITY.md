# Security

The full control matrix is in [SECURITY_PLAN.md](SECURITY_PLAN.md). Key points for operators:

## Secrets
- Secrets live only in environment variables or files outside git (`.gitignore` covers `.env*`, `secrets/`, keypair files, and databases).
- The wallet key is read only by the live broker's `WalletSigner`. It is never logged, returned by the API, sent to the browser, or shown to the AI advisor. Its `repr` is redacted and it can't be pickled.
- Log output and DB log rows pass through a redaction filter that catches keypair byte arrays, long base58 strings, bearer tokens, `api_key=` values, and Anthropic keys.
- The dashboard never receives `API_KEY`. The Next.js server injects it in `/api/proxy/*`, which forwards only an allow-list of paths. This was verified: the key is absent from the built JS bundles and the page HTML.

## Access control
- `/api/v1/*` requires a bearer key of at least 32 characters, compared in constant time. The backend refuses to start without one.
- Optional dashboard Basic Auth (`DASHBOARD_USER`/`DASHBOARD_PASSWORD`). **Enable it, and use TLS, on any internet-facing host.**
- Per-IP rate limits, plus stricter limits on control actions.
- Docker binds ports to 127.0.0.1 only.

## Trading safety
- Live trading has 4 gates: the env flag, a dedicated keypair, passing preflight, and a typed authorization phrase. It never turns on automatically.
- Before signing, the live broker checks that the transaction's fee payer is our wallet, that only SOL↔token swaps are involved, that our own RPC simulation succeeds, and that the simulated SOL decrease stays within the swap amount plus a fee budget. Otherwise it refuses to sign, so funds can't be sent to arbitrary destinations through this path.
- Idempotency: a unique `orders.idempotency_key` is written *before* execution, and `transactions.signature` is unique. Transactions with an unknown outcome are reconciled, never blindly resent.
- The Risk Manager is deterministic and has final authority. The AI advisor can only veto. Three consecutive live execution failures halt trading.

## Limitations (be aware)
- The rate limiter is in-memory and per-process. Behind a reverse proxy, run uvicorn with `--proxy-headers` and trusted proxy settings so client IPs are correct.
- Single admin key: there are no per-user roles.
- Security screening relies on third-party data (RugCheck, DexScreener) and on-chain checks. **It cannot detect every scam.** A PASS is not a safety guarantee.

## Reporting
If you find a vulnerability, rotate `API_KEY`, revoke live trading, move funds out of the trading wallet, and then investigate.
