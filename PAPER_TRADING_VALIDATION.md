# Paper trading validation

## How a paper fill is computed (`PaperBroker`)
1. **Quote.** A real Jupiter quote for the exact size: the executable route, not the displayed price.
2. **Delay (optional).** With `paper_execution_delay_ms` > 0, the swap is re-quoted after the delay and the worse output is kept.
3. **Extra slippage.** The output is reduced by `paper_extra_slippage_bps` (default 50).
4. **Fees.** `network_fee_lamports` (default 105,000, base fee plus a priority estimate) is charged per swap.
5. **Price impact.** A buy whose effective price is more than `max_price_impact_pct` worse than the displayed price is refused.
6. **Failed exits.** A sell with no route or zero output fails and is retried on the next cycle. It is never filled at the displayed price.
7. **Simulated failures (optional).** `paper_swap_failure_pct` makes that share of swaps fail; the executor retries as it would live.
8. **Partial fills.** Not modelled: a Jupiter route fills fully or fails.

## Recording
Each order stores:
- `mid_price_usd`: the theoretical price at decision time;
- `fill_price_usd`: the executable simulated fill;
- `slippage_cost_usd`, `price_impact_pct` and `fee_usd`.

The dashboard's Performance panel lists these assumptions (`status.paper_model`).

## What paper results can and cannot tell you
- They exercise the full pipeline with real market data and real quotes.
- They cannot capture:
  - landing failures under congestion (only approximated by the failure setting);
  - MEV / sandwich losses;
  - the market impact of your own trades on thin pools.
- A few hours of paper trading is not statistically meaningful evidence of profitability.
