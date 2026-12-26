export type Mode = "PAPER" | "APPROVAL" | "LIVE";

export interface AgentCard {
  name: string;
  code: string;
  role: string;
  status: string;
  last_activity: string | null;
  last_heartbeat: string | null;
  last_error: string | null;
  tasks_completed: number;
  errors: number;
  items_processed: number;
  success_rate: number | null;
  avg_ms: number | null;
  [k: string]: unknown;
}

export interface Status {
  running: boolean;
  started_at: string | null;
  mode: Mode;
  execution_mode: string | null;
  autonomous: boolean;
  scan_paused?: boolean;
  strategy?: "STANDARD" | "SNIPE";
  halted: boolean;
  halt_reason: string | null;
  live_trading_enabled_env: boolean;
  live_authorized: boolean;
  live_wallet: string | null;
  scan_count: number;
  monitor_count: number;
  last_scan_at: string | null;
  last_monitor_at: string | null;
  sol_price_usd: number | null;
  demo?: DemoState | null;
  snipe_profiles?: string[];
  market_mood?: MarketMood;
  pinned_scalp?: PinnedCoin[];
  waiting_entries?: WaitingEntry[];
  paper_model?: PaperModel;
  discovery_health?: DiscoveryHealth;
}

/** A coin with a buy signal that the bot will only buy after a small dip. */
export interface WaitingEntry {
  mint: string;
  signal_price_usd: number;
  last_price_usd: number;
  high_usd: number;
  low_usd: number;
  since: string;
}

export interface PinnedCoin {
  mint: string;
  symbol: string | null;
  added_at: string;
  until: string;
  note: { state: "watching" | "waiting" | "rejected" | "bought" | "blocked"; text: string; at: string } | null;
}

export interface MarketMood {
  mood: "HOT" | "NORMAL" | "COLD" | "UNKNOWN";
  breadth_pct: number | null;
  median_h1_pct: number | null;
  sample: number;
  at: string;
  reason: string;
  changes: number[];
  gate: boolean;
}

export interface ReviewRow {
  name: string;
  trades: number;
  wins: number;
  win_rate: number | null;
  pnl_usd: number;
  avg_pnl_pct: number | null;
  avg_hold_minutes: number | null;
}

export interface Portfolio {
  mode: string;
  unavailable?: string;
  cash_usd?: number;
  equity_usd?: number;
  exposure_usd?: number;
  unrealized_pnl_usd?: number;
  realized_today_usd?: number;
  day_start_equity_usd?: number;
  daily_drawdown_pct?: number;
  open_positions?: number;
  trades_today?: number;
  consecutive_losses?: number;
}

export interface Risk {
  unavailable?: string;
  exposure_pct?: number;
  max_exposure_pct?: number;
  exposure_capacity_usd?: number;
  daily_drawdown_pct?: number;
  max_daily_drawdown_pct?: number;
  positions_capacity?: number;
  max_open_positions?: number;
  trades_capacity?: number;
  consecutive_losses?: number;
  max_consecutive_losses?: number;
  stop_loss_pct?: number;
  stop_loss_enabled?: boolean;
  take_profit_pct?: number;
  trailing_activation_pct?: number;
  trailing_distance_pct?: number;
  max_position_pct?: number;
  max_position_usd?: number;
  max_hold_minutes?: number;
  halted: boolean;
  halt_reason: string | null;
}

export interface PositionRow {
  id: number;
  symbol: string | null;
  mint: string;
  mode: string;
  status: string;
  qty: number;
  entry_price_usd: number;
  last_price_usd: number | null;
  last_price_at: string | null;
  cost_usd: number;
  value_usd: number;
  unrealized_pnl_usd: number | null;
  unrealized_pnl_pct: number | null;
  stop_loss_price_usd: number;
  take_profit_price_usd: number | null;
  trailing_active: boolean;
  trailing_stop_price_usd: number | null;
  opened_at: string | null;
  exit_reason: string | null;
  realized_pnl_usd: number | null;
  high_water_price_usd?: number | null;
  strategy?: string | null;
  profile?: string | null;
  partial_at?: string | null;
  source?: string | null;
  tp_done?: number;
  tp_levels?: [number, number][]; // [gain %, share of the position to sell %]
  partial_proceeds_usd?: number;
}

export interface FlowRow {
  opportunity_id: number;
  mint: string;
  symbol: string | null;
  state: string;
  score: number | null;
  tier: string | null;
  discovered_at: string | null;
  source: string | null;
  age_minutes: number | null;
  price_usd: number | null;
  liquidity_usd: number | null;
  market_cap_usd: number | null;
  volume_h1: number | null;
  volume_h24: number | null;
  price_change_h1: number | null;
}

export interface FilterRow {
  id: number;
  symbol: string | null;
  mint: string;
  verdict: "PASS" | "REJECT" | "REVIEW";
  reasons: string[];
  risk_indicators: string[];
  facts: Record<string, unknown>;
  unavailable: string[];
  at: string | null;
}

export interface Factor {
  name: string;
  score: number | null;
  weight: number;
  value: unknown;
  note: string;
}

export interface AnalystRow {
  id: number;
  symbol: string | null;
  mint: string;
  score: number;
  tier: string;
  confidence: number;
  factors: Record<string, Factor>;
  explanation: string;
  warnings: string[];
  ai_review: { status: string; veto?: boolean; concerns?: string[]; summary?: string; error?: string } | null;
  at: string | null;
}

export interface LogRow {
  id: number;
  level: string;
  agent: string;
  event: string;
  message: string;
  at: string | null;
}

export interface Proposal {
  id: number;
  symbol: string | null;
  mint: string;
  side: string;
  size_usd: number | null;
  mode: string;
  expires_at: string | null;
  created_at: string | null;
}

export interface Performance {
  total_trades: number;
  wins: number;
  losses: number;
  win_rate: number | null;
  realized_pnl_usd: number;
  unrealized_pnl_usd?: number | null;
  profit_factor: number | string | null;
  best_trade: { id: number; symbol: string; pnl_usd: number } | null;
  worst_trade: { id: number; symbol: string; pnl_usd: number } | null;
  max_drawdown_realized_usd: number;
  max_drawdown_equity_pct: number | null;
  total_fees_usd: number;
}

export interface Integration {
  name: string;
  status: string;
  configured: boolean;
  requires_credentials: boolean;
  last_ok_at: string | null;
  last_error: string | null;
  latency_ms: number | null;
  success_count: number;
  error_count: number;
}

export interface PumpFeedRow {
  mint: string;
  symbol: string | null;
  name: string | null;
  tx_type: "create" | "migrate";
  source: string;
  pool: string;
  market_cap_sol: number | null;
  sol_amount: number | null;
  initial_buy: number | null;
  v_sol_in_bonding_curve: number | null;
  trader: string | null;
  signature: string | null;
  received_at: string;
}

export interface Dashboard {
  generated_at: string;
  status: Status;
  agents: AgentCard[];
  portfolio: Portfolio;
  risk: Risk;
  positions: PositionRow[];
  market_flow: FlowRow[];
  pump_feed?: PumpFeedRow[];
  filter: { counts: Record<string, number>; recent: FilterRow[] };
  analyst: AnalystRow[];
  proposals: Proposal[];
  logs: LogRow[];
  risk_events: { id: number; kind: string; severity: string; message: string; at: string | null }[];
  performance: Performance;
  equity_curve: { t: string | null; equity: number }[];
  review?: { by_profile: ReviewRow[]; by_source?: ReviewRow[]; by_exit: ReviewRow[] };
  integrations: Integration[];
  config: Record<string, unknown>;
}

export interface TradeRow {
  id: number;
  at: string | null;
  symbol: string | null;
  mint: string;
  side: string;
  mode: string;
  status: string;
  notional_usd: number | null;
  fill_price_usd: number | null;
  fee_usd: number;
  slippage_cost_usd: number;
  price_impact_pct: number | null;
  attempts: number;
  error: string | null;
  position: { realized_pnl_usd: number | null; exit_reason: string | null; status: string } | null;
  transactions: { signature: string; status: string }[];
  route: string[] | null;
}

export interface DemoState {
  phase: "RUNNING" | "ENDING" | "FINISHED";
  starting_balance_usd: number;
  hours: number;
  started_at: string;
  ends_at: string;
  ended_at: string | null;
  end_reason: string | null;
  final_equity_usd: number | null;
}

export interface DemoTrade {
  id: number;
  symbol: string | null;
  mint: string;
  status: string;
  opened_at: string | null;
  closed_at: string | null;
  cost_usd: number;
  entry_price_usd: number;
  exit_price_usd: number | null;
  pnl_usd: number | null;
  pnl_pct: number | null;
  exit_reason: string | null;
}

export interface DemoReport {
  demo: DemoState | null;
  now?: string;
  equity_usd?: number;
  cash_usd?: number;
  exposure_usd?: number;
  pnl_usd?: number;
  pnl_pct?: number;
  unrealized_pnl_usd?: number;
  open_positions?: number;
  metrics?: {
    total_trades: number;
    wins: number;
    losses: number;
    win_rate: number | null;
    realized_pnl_usd: number;
    avg_win_usd: number | null;
    avg_loss_usd: number | null;
    max_drawdown_realized_usd: number;
    total_fees_usd: number;
    best_trade: { symbol: string | null; pnl_usd: number | null } | null;
    worst_trade: { symbol: string | null; pnl_usd: number | null } | null;
  };
  trades?: DemoTrade[];
  equity_curve?: { t: string | null; equity: number }[];
  funnel?: {
    checked: number;
    filter: Record<string, number>;
    scored: number;
    tiers: Record<string, number>;
    best_score: number | null;
    min_score: number;
    entries: number;
  };
  halted?: boolean;
  halt_reason?: string | null;
  position_sizing?: { max_position_pct: number; max_position_usd: number; max_open_positions: number; max_portfolio_exposure_pct: number };
}

export interface FundTransferRow {
  id: number;
  kind: "DEPOSIT" | "WITHDRAWAL" | string;
  status: string;
  amount_sol: number;
  fee_sol: number;
  counterparty: string | null;
  signature: string | null;
  error: string | null;
  at: string | null;
}

/** GET /api/v1/funds: the bot wallet (real money). */
export interface FundsOverview {
  network: string;
  asset: string;
  wallet_configured: boolean;
  address: string | null;
  withdraw_address: string | null;
  withdraw_enabled: boolean;
  balance_sol: number | null;
  withdrawable_sol: number | null;
  reserve_sol: number | null;
  open_live_positions: number | null;
  error: string | null;
  recent: FundTransferRow[];
}

export interface PaperModel {
  quote_source: string;
  extra_slippage_bps: number;
  network_fee_lamports: number;
  execution_delay_ms: number;
  swap_failure_pct: number;
  max_price_impact_pct: number;
  partial_fills: string;
}

export interface DiscoverySource {
  name: string;
  kind: "websocket" | "poll";
  description: string;
  enabled: boolean;
  connected: boolean;
  last_event_at: string | null;
  events_per_minute: number;
  events_total: number;
  processed: number;
  rejected: number;
  duplicates: number;
  api_errors: number;
  rate_limit_errors: number;
  reconnects: number;
  last_error: string | null;
  alerting: boolean;
}

export interface DiscoveryHealth {
  sources: DiscoverySource[];
  backlog: Record<string, number>;
  active: number;
  down: string[];
}

export interface PerfGroup {
  trades: number;
  wins: number;
  win_rate: number | null;
  net_pnl_usd: number;
  gross_pnl_usd: number;
  fees_usd: number;
  slippage_usd: number;
  profit_factor: number | null;
  avg_hold_minutes: number | null;
  max_drawdown_usd: number;
  theoretical: { trades_with_mid_prices: number; pnl_usd: number | null; executable_pnl_same_trades_usd: number | null };
  assessment: { verdict: string; detail?: string };
}

export interface LabSide { n: number; win_rate: number | null; mean_pct: number | null; ci95_pct: [number, number] | null; verdict: string }
export interface LabGroup { signals: number; entered: number; baseline: LabSide; current: LabSide }

/** Every buy signal replayed with the old rules and with the current settings (backend/app/engine/signal_lab.py). */
export interface SignalLabReport {
  min_sample: number;
  cost_pct: number;
  track_minutes: number;
  active: number;
  incomplete: number;
  overall: LabGroup;
  by_profile: Record<string, LabGroup>;
}

export interface PerfAnalysis {
  signal_lab?: SignalLabReport;
  overall: PerfGroup;
  by_profile: Record<string, PerfGroup>;
  by_entry: Record<string, PerfGroup>;
  by_exit_reason: Record<string, PerfGroup>;
  rejections: { profiles: Record<string, { rejected: number; passed_filters: number; rejection_rate: number | null; top_reasons: [string, number][] }> };
}
