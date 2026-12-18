# Execution security report

LIVE trading stays disabled. It needs all of the following:
- `LIVE_TRADING_ENABLED=true` on the server;
- a wallet keypair file;
- the typed confirmation phrase on the dashboard's live-authorization endpoint.

Telegram cannot enable LIVE, and presets force PAPER. No real transaction was sent during Phase 2.

## Before the bot signs a swap (`app/engine/brokers.py`)
| Check | Where | Status |
|---|---|---|
| The quote is exactly the requested swap: input/output mint, input amount | `validate_quote` | Implemented, tested |
| Slippage ≤ `max_slippage_bps`; the minimum output (`otherAmountThreshold`) is positive and at least the slippage bound | `validate_quote` | Implemented, tested |
| Price impact against the displayed price ≤ `max_price_impact_pct` (buy) | `LiveBroker.buy` | Existing, tested |
| Fee payer = the trading wallet; exactly 1 required signer | `validate_swap_message` | Implemented, tested |
| Every top-level instruction calls only Jupiter v6, ComputeBudget, System, SPL Token, Token-2022 or Associated Token Account | `validate_swap_message` | Implemented, tested. The program IDs are well-known constants, not re-read from official docs in this session. |
| Only SOL ↔ token swaps | `_prepare` | Existing |
| Jupiter's simulation and our own RPC simulation succeed; the simulated SOL loss stays within its bound | `_prepare` | Existing, tested |
| Transactions come only from our own Jupiter build call. Nothing from outside is ever signed. | design | Existing |

## Duplicate execution and unknown outcomes
- **Order records.** An order row with a unique idempotency key is committed before any broker call (`ExecutorAgent`). An outcome that might have landed (SUBMITTED) is never retried blindly.
- **Exits** (new in Phase 2):
  - When a sell's outcome is unknown, the position stays CLOSING.
  - `resolve_pending_exits()` reads the signature:
    - confirmed: closed from the on-chain fill;
    - error or expired blockhash: the order is marked FAILED and the position reopens, so the exit is retried.
  - Restart recovery (`reconcile`) keeps such a position CLOSING.
- **Signature tracking.** Every attempt's signature, status and lastValidBlockHeight is stored in `transactions`.
- **LIVE sells** sell at most the on-chain token balance, so a second sell after a fill that did land finds nothing to sell.

## Secrets
- The wallet keypair is read from a file path given in `.env`. It is never sent to the frontend, logs, Telegram or the LLM advisor.
- The Telegram token is scrubbed from error messages.
- `.env`, `secrets/` and `*.db.bak*` are gitignored.
- Use a dedicated trading wallet (`backend/scripts/create_wallet.py`), never a personal one.

## Dashboard and Telegram
- **Dashboard** (`frontend/src/proxy.ts`): fails closed.
  - It needs a username and a password of 12+ characters, or local-only mode on 127.0.0.1.
  - `DASHBOARD_REQUIRE_HTTPS=true` behind a TLS proxy for public use.
  - The backend API key stays server-side (`BOT_API_KEY`) and is never exposed to the browser.
- **Backend:** every `/api/v1` route requires the API key. Control actions (emergency stop, settings, presets, live) have a stricter rate limit.
- **Telegram:** the chat must be allowed. In a group, the sender must be in `TELEGRAM_ALLOWED_USER_IDS`. This covers the emergency stop and every button. Withdrawals go only to the fixed `WITHDRAW_ADDRESS`, with a one-time code.
