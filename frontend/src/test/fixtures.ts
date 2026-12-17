import type { Dashboard } from "@/lib/types";

const agent = (name: string, code: string) => ({
  name, code, role: `${name} role`, status: "IDLE", last_activity: null, last_heartbeat: null, last_error: null,
  tasks_completed: 3, errors: 0, items_processed: 3, success_rate: 1, avg_ms: 10,
});

export function dashboard(over: Partial<Dashboard> = {}): Dashboard {
  return {
    generated_at: new Date().toISOString(),
    status: {
      running: true, started_at: null, mode: "PAPER", execution_mode: "PAPER", autonomous: true, halted: false, halt_reason: null,
      live_trading_enabled_env: false, live_authorized: false, live_wallet: null, scan_count: 2, monitor_count: 5,
      last_scan_at: null, last_monitor_at: null, sol_price_usd: 150,
    },
    agents: [agent("SCOUT", "01"), agent("FILTER", "02"), agent("ANALYST", "03"), agent("EXECUTOR", "04"), agent("RISK", "05"), agent("LOGGER", "06"), agent("SUPERVISOR", "07")],
    portfolio: { mode: "PAPER", cash_usd: 9800, equity_usd: 10010, exposure_usd: 210, unrealized_pnl_usd: 10 },
    risk: { halted: false, halt_reason: null, exposure_pct: 2.1, max_exposure_pct: 10, daily_drawdown_pct: 0, max_daily_drawdown_pct: 5,
      exposure_capacity_usd: 790, positions_capacity: 2, max_open_positions: 3, consecutive_losses: 0, max_consecutive_losses: 4,
      stop_loss_pct: 6, take_profit_pct: 25, trailing_activation_pct: 12, trailing_distance_pct: 6, max_position_pct: 2 },
    positions: [],
    market_flow: [],
    pump_feed: [],
    filter: { counts: {}, recent: [] },
    analyst: [],
    proposals: [],
    logs: [],
    risk_events: [],
    performance: { total_trades: 0, wins: 0, losses: 0, win_rate: null, realized_pnl_usd: 0, profit_factor: null, best_trade: null,
      worst_trade: null, max_drawdown_realized_usd: 0, max_drawdown_equity_pct: null, total_fees_usd: 0 },
    equity_curve: [],
    integrations: [],
    config: { scan_interval_seconds: 10 },
    ...over,
  };
}
