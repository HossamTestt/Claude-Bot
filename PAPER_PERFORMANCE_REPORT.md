# Paper performance report (Phase 3)

**Source:** a read-only copy of `grokbot.db`, taken 2026-12-19. It covers 16 closed PAPER trades between 2026-12-18 01:50 and 2026-12-19 01:38 UTC, plus rejection logs from 2026-12-16 23:09 onwards.

**Command:** `GET /api/v1/performance/analysis?days=7`. The dashboard's "Strategy analysis" panel shows the same data.

**These results do not show profitability, or the lack of it.** No group reaches the 30-trade minimum, so every group's verdict is `insufficient_sample`. No parameter was changed because of these numbers.

## How the numbers are computed (`backend/app/engine/performance.py`)
- **Executable (simulated) P&L:** the net result of the paper fills, after fees and slippage (`realized_pnl_usd`).
- **Gross P&L:** net P&L plus fees.
- **Slippage:** the sum of `slippage_cost_usd` on the trade's orders.
- **Theoretical P&L:** the same quantity bought and sold at the displayed mid price, with no costs.
  - It exists only for trades whose two orders both recorded `mid_price_usd`. Recording started in Phase 2, so 5 of the 16 trades have it.
  - It is compared with the executable P&L of the same trades.
- **Re-entry:** a trade on a token that had already been traded before.
- **Token age:** the time from pair creation to entry.
- **Liquidity range:** liquidity at entry.
- **Statistics:** a Wilson 95% interval for win rate, and a 95% interval for mean net P&L per trade.
  - Below 30 trades, no verdict is given.
  - At 30 or more, "positive" is reported only when the whole interval is above zero.
- **Missing values** are excluded, never treated as zero. A trade without realized P&L is skipped. Missing liquidity or age goes into an `unknown` group.

## Overall (16 trades)
| Measure | Value |
|---|---|
| Trades / wins / losses | 16 / 3 / 13 |
| Win rate | 18.8% |
| Gross P&L | −$25.39 |
| Net P&L | −$25.58 |
| Fees | $0.19 |
| Slippage | $21.29 |
| Average holding time | 4.4 min |
| Maximum drawdown (realized) | $28.88 |
| Profit factor | 0.24 |
| Theoretical P&L (5 trades with mid prices) | −$5.79, against −$15.40 executable for the same 5 trades |

## By profile
| Profile | Trades | Won | Net | Slippage | Theoretical vs executable (same trades) |
|---|---|---|---|---|---|
| NEW_POOL | 6 | 2 | −$14.14 | $17.17 | −$1.49 vs −$10.27 (3 trades) |
| PUMPSWAP_DEX | 4 | 0 | −$7.65 | $1.68 | −$4.30 vs −$5.13 (2 trades) |
| SNIPE (before profiles were recorded) | 6 | 1 | −$3.79 | $2.44 | n/a |
| DEX_SCALPING | 0 | — | — | — | — |
| PUMP_FUN_EARLY_LAUNCH | 0 | — | — | — | — |

## By token age, liquidity, entry type and exit reason
- **Token age:**
  - <10 min: 3 trades, −$15.75, with **$14.94 slippage**;
  - 10–60 min: 3 trades, +$1.62;
  - 1–6 h: 7 trades, −$6.06;
  - 6–24 h: 2 trades, −$4.62;
  - >24 h: 1 trade, −$0.76.
- **Liquidity:**
  - <$10k: 4 trades, −$5.58;
  - $10k–25k: 5 trades, −$13.49, with $15.77 slippage;
  - $25k–100k: 1 trade, −$2.72;
  - unknown (older trades): 6 trades, −$3.79.
- **Entry type:**
  - first entry: 13 trades, 3 won, −$22.67;
  - **re-entry: 3 trades, 0 won, −$2.91.**
- **Exit reason:**
  - stop loss: 11 trades, 0 won, −$31.04, average hold 3.1 min;
  - take profit: 2 trades, +$7.74;
  - max hold: 3 trades, −$2.27;
  - trailing stop: **0 trades**.

## Strategy analysis (observations, not conclusions)
- **Which profiles produce opportunities:**
  - After the filters: PUMPSWAP_DEX 249 passed, DEX_SCALPING 180, NEW_POOL 97.
  - PUMP_FUN_EARLY_LAUNCH: 0 passed out of 2,177 evaluations.
  - Trades came only from NEW_POOL and PUMPSWAP_DEX, plus older pre-profile SNIPE trades.
- **Rejection rates** (rejected ÷ rejected + passed):
  - PUMP_FUN_EARLY_LAUNCH 100%;
  - PUMPSWAP_DEX 89%;
  - DEX_SCALPING 83%;
  - NEW_POOL 77%.

  Another 4,742 rejections had no profile. Most of them (3,193) were "still on the Pump.fun bonding curve", which the launch profile handles instead.
- **The filters that reject most** (numbers removed so reasons group together):

  | Reason | Rejections |
  |---|---|
  | Liquidity below the minimum | 3,450 |
  | 1h volume below the minimum | 2,457 |
  | Real SOL in the bonding curve below the minimum (Pump.fun) | 2,012 |
  | Too few transactions in 1h | 1,598 |
  | Curve price not up enough during observation | 1,374 |
  | **Holder data unavailable** | **1,292** |
  | Market cap below the minimum | 1,220 |
  | Top-10 holders above the limit | 1,154 |

  "Holder data unavailable" is a data-source gap (RugCheck), not a judgment about the token.
- **Entry conditions with poor outcomes:**
  - 11 of 16 trades ended at the stop loss after about 3 minutes.
  - The largest single cost is slippage on young, thin pools: $14.94 on three trades under 10 minutes old, and $17.17 across NEW_POOL.
  - On the 5 trades with mid prices, the theoretical loss (−$5.79) is less than half the executable loss (−$15.40).
  - The displayed price overstates what can actually be obtained on these pools. That fits the new round-trip sell-route check. It does not, by itself, justify changing any threshold.
- **Do trailing stops exit too early?** This can't be answered yet: no trade exited by trailing stop. After the 2 take-profit exits, one token rose another 23.6% within 60 minutes, and the other fell 14.1%.
- **Does re-entry help?** 3 re-entries, 0 wins, −$2.91. That is far too few to tell.

## What would make this meaningful
- At least 30 closed trades per profile.
- Recording mid prices on every trade, which happens automatically from Phase 2 onwards.
- Several days of different market conditions.

Until then, the report should be read as a description of what happened, not as evidence for or against any setting.
