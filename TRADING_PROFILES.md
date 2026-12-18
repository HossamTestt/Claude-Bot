# Trading profiles (SNIPE strategy)

All four profiles run together by default. Each candidate is routed to exactly one profile (`risk.classify_dex_profile`; bonding-curve tokens go through `engine/launch.py`), and each profile has its own filters, entry signal and exits (`schemas/config.strategy_params`).

| Profile | Owns | Filters | Entry signal | Exits |
|---|---|---|---|---|
| PUMP_FUN_EARLY_LAUNCH | Tokens still on the Pump.fun bonding curve, from PumpPortal events | `early_*`: age, market cap, curve progress, real SOL, round-trip cost, unique buyers, sellers, creator sold or holds, bundles, top-10 / single holder, freeze/mint authority | Curve momentum after `early_observation_seconds` | `snipe_*` TP/SL/trailing/hold; liquidity measured as curve reserves |
| NEW_POOL | A pool on `new_pool_dex_ids` (raydium, pumpswap, meteora) that got liquidity ≤ `new_pool_max_age_minutes` ago | `new_pool_*`: liquidity, minimum age, LP locked/burnt, top-10 holders, plus the exit blockers | `new_pool_min_buys_m5`, minimum sells, buy ratio, not already pumped | `new_pool_*` TP/SL/hold; trailing starts near the target; exits on a liquidity drop |
| PUMPSWAP_DEX | Graduated tokens (PumpSwap DEX id, or a PumpPortal migration) younger than `pumpswap_max_pair_age_hours` | `snipe_*` exit blockers and realness: liquidity, txns/h, volume, seller share, turnover, holders, concentration | Flow and momentum, plus a chart setup | `snipe_*` |
| DEX_SCALPING | Established pairs ≥ `scalp_dex_min_pair_age_minutes` old, or coins you picked | Liquidity ≥ max(`snipe_min_liquidity_usd`, `scalp_dex_min_liquidity_usd`), plus realness | Pullback from the high, bounce, buy pressure, volume confirmation, room to resistance, reward/risk ≥ `scalp_dex_min_reward_risk` | General position management (`take_profit_pct`, `stop_loss_pct`, trailing, `max_hold_minutes`) |

Early-launch filters are never applied to established pairs, and established-pair filters are never applied to launches.

## Risk budgets
- **Global, all profiles together:** `snipe_max_open_positions`, `snipe_max_exposure_pct`, `snipe_max_consecutive_losses`, `snipe_max_daily_drawdown_pct`.
- **Per profile, optional:**
  - `snipe_profile_max_open`, e.g. `{"DEX_SCALPING": 1}`;
  - `snipe_profile_max_exposure_pct`, e.g. `{"NEW_POOL": 3}`.
  - With no entry, only the global limits apply. The reference preset sets 1 slot and 3% for each profile.

## Reference paper settings (`phase2-reference`)
These are the values from section 12 of the brief. They are experimental paper-testing parameters, not proven settings.
- A new install starts from them.
- An existing install changes only if you apply them yourself:
  - `POST /api/v1/config/presets/phase2-reference/apply`, or
  - the dashboard's API.

Every preset forces PAPER mode.
