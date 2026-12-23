# Re-entry engine (`app/engine/reentry.py`)

## State
The state is derived from closed positions in the database, so it survives restarts. For each trade it reads:
- exit reason;
- realised P&L;
- exit price;
- peak (high-water) price;
- liquidity and score at entry.

Tokens traded in the last `snipe_token_window_hours` stay on the scan's watch list.

## Rules by the last exit reason
| Last exit | Behaviour |
|---|---|
| TAKE_PROFIT, or a winning TRAILING_STOP / MAX_HOLD | `scalp_reentry_cooldown_minutes`, then a pullback of at least `scalp_pullback_pct` from the last peak (never re-buy above it). More than `reentry_max_pullback_pct` counts as a breakdown. |
| STOP_LOSS or any losing exit | `snipe_loss_cooldown_minutes`, and the chart must beat a normal entry by `reentry_stop_loss_extra_ta` |
| MANUAL, EMERGENCY, EMERGENCY_CLOSE, LIQUIDITY_DROP | No automatic re-entry inside the window |
| DEMO_END, DEMO_RESET | Ignored (bookkeeping) |

## Snipe first, scalp after
With `scalp_enabled` on, a coin that was sniped and sold in the last `snipe_token_window_hours` is routed to DEX_SCALPING (it needs a chart, a pullback and a bounce), even when that profile is off for first buys. This includes coins sniped on the Pump.fun curve, once they trade in a DEX pool. All safety checks still apply.

## Before a re-entry is allowed
1. Cooldown has passed. Re-entries stay at or below `scalp_max_reentries`.
2. Liquidity is at least `reentry_min_liquidity_ratio` × the liquidity at the last entry.
3. The score has not dropped more than `reentry_max_score_drop`.
4. The bounce is confirmed: a BULLISH_BOUNCE or UPTREND signal with a score of at least `snipe_min_ta_score` (more after a loss), and the 5m price is turning up.
5. The move is not overheated: 5m change ≤ `snipe_max_m5_change_pct`.
6. Buying pressure is back: buys ≥ `scalp_min_buys_m5` and buy/sell ratio ≥ `scalp_min_buy_ratio`.

The order inside `process_candidate` matters. A re-entry first runs the security filter on fresh data, then the profile filters, scoring and the re-entry decision. Risk then re-sizes it, and checks cooldown, global and per-profile budgets and exposure. A token is never re-bought on stale validation.

## Tests
- Unit, in `tests/test_reentry_engine.py`: every stage and exit type.
- Integration, in `tests/test_snipe.py`:
  - take profit → pullback → bounce → re-entry;
  - stop loss → longer wait;
  - manual exit → blocked;
  - liquidity removal → blocked.
