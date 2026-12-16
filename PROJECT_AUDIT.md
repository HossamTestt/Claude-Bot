# Project Audit

_Audit date: 2026-12-17_

## Workspace state

- `c:\Claude Bot` was **empty** at the start (no files, no git repository, no prior memory notes).
  There was nothing to preserve; the project architecture was established from scratch.
- No screenshot file was present in the workspace. The dashboard follows the textual visual
  direction in the build directive (dark navy, neon blue/cyan, purple AI, green/red states).

## Toolchain found on the machine

| Tool | Status | Consequence |
|---|---|---|
| Python | 3.13.17 | Backend runtime (venv at `backend/.venv`) |
| Node / npm | 26.13.0 / 11.20.0 | Frontend runtime |
| git | 2.56.0 | Available (project is not yet a repository) |
| Docker / Compose | **missing** | Dockerfiles + compose are written but **could not be executed here** |
| PostgreSQL (`psql`) | **missing** | Local runs use SQLite (same SQLAlchemy models, same Alembic migrations); Postgres DDL is verified via Alembic offline SQL generation |
| Redis | **missing** | Not required — see ARCHITECTURE.md §"Why no Redis/Celery" |

## External APIs — verified live on 2026-12-17 (no credentials used)

| API | Endpoint(s) verified | Result |
|---|---|---|
| DexScreener | `GET /token-profiles/latest/v1`, `GET /token-boosts/latest/v1`, `GET /tokens/v1/solana/{mints}`, `GET /latest/dex/search` | 200, schema recorded (`txns`, `volume`, `priceChange`, `liquidity`, `marketCap`, `pairCreatedAt`) |
| RugCheck | `GET /v1/tokens/{mint}/report`, `/report/summary` | 200, includes `mintAuthority`, `freezeAuthority`, `topHolders`, `markets[].lp.lpLockedPct`, `risks`, `rugged`, `transferFee`, `insiderNetworks`, `totalHolders` |
| Jupiter Swap | `GET lite-api.jup.ag/swap/v1/quote`, `POST lite-api.jup.ag/swap/v1/swap` | 200; swap returns base64 unsigned v0 transaction + `lastValidBlockHeight`, `prioritizationFeeLamports`, `simulationError` (built for a public address only; nothing signed) |
| Jupiter Price | `GET lite-api.jup.ag/price/v3?ids=` | 200; returns `usdPrice`, `decimals`, `liquidity` |
| Solana RPC (public mainnet) | `getAccountInfo` (jsonParsed), `getTokenLargestAccounts` | `getAccountInfo` 200 (mint/freeze authority, Token-2022 extensions); `getTokenLargestAccounts` **429 rate-limited** on the public endpoint → a private RPC URL is recommended |

Findings that shaped the design:

1. RugCheck's `topHolders` includes AMM pool vaults (e.g. owner == pair address). Holder
   concentration must **exclude pool/LP accounts**, otherwise every new token looks concentrated.
2. DexScreener does **not** expose unique buyers, holder counts or smart-wallet data. The
   Analyst therefore marks those factors *unavailable* (with warnings) instead of inventing them;
   transaction counts are used as an explicitly-labelled proxy for activity.
3. Public Solana RPC rate-limits heavy methods. RPC client has retry/backoff and multi-URL failover.
4. Jupiter `lite-api` works without an API key; `api.jup.ag` also answered. Base URL and an
   optional `x-api-key` are configurable.

## Claude Code tooling available

Skills (relevant): claude-api, frontend-design, fastapi-patterns, python-testing, security-review.
MCP: Playwright / Chrome DevTools servers **failed to connect** in this session → browser E2E is
done through scripted HTTP checks plus frontend component tests rather than a driven browser.

## Credentials that require the owner's input

| Item | Needed for | Without it |
|---|---|---|
| `SOLANA_RPC_URLS` (private RPC, e.g. Helius/Triton/QuickNode) | Reliable on-chain checks, live trading | Public RPC used; may be rate-limited |
| `WALLET_KEYPAIR_PATH` (dedicated trading wallet) | LIVE mode | LIVE mode cannot be authorized |
| `JUPITER_API_KEY` (optional) | Higher Jupiter rate limits | Free lite-api is used |
| `ANTHROPIC_API_KEY` or `ant auth login` (optional) | AI advisory review in the Analyst | Advisory review disabled; deterministic scoring still works |
| `API_KEY` (you generate) | Backend auth for dashboard/API | Backend refuses to start |
