export interface TakeProfitTier {
  profit_pct: number;
  sell_ratio: number;
  label: string;
}

export interface DisciplineTemplate {
  template_id: string;
  name: string;
  badge: string;
  description: string;
  buy_logic_template: string;
  expected_holding_period: string;
  max_position_pct: number;
  hard_stop_loss_pct: number;
  ma_defense_period: number;
  trailing_min_profit_pct: number;
  trailing_drawdown_pct: number;
  take_profit_tiers: TakeProfitTier[];
}

export interface IntradayGuardrails {
  poll_interval_seconds: number;
  trading_sessions: [string, string][];
  ma_breakdown_confirm_time: string;
  max_entry_day_pct_chg: number;
  forbid_averaging_down: boolean;
}

export interface DisciplineAlert {
  alert_date: string;
  market: string;
  symbol: string;
  name: string;
  rule_code: string;
  severity: 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW';
  priority: number;
  title: string;
  message: string;
  dedup_skipped?: boolean;
}

export interface PositionSnapshot {
  eval_date: string;
  latest_price: number;
  day_pct_chg: number;
  pnl_pct: number;
  pnl_amount: number;
  safety_cushion_pct: number | null;
  ma_defense_value: number | null;
  highest_price: number;
  drawdown_from_high_pct: number;
  alerts: DisciplineAlert[];
}

export interface PositionItem {
  id?: number;
  symbol: string;
  name: string;
  market: string;
  pool_type: 'HOLDING' | 'WATCHLIST';
  cost_price: number;
  shares: number;
  highest_price_since_buy: number;
  buy_date: string;
  buy_logic: string;
  expected_holding_period: string;
  max_position_pct: number;
  hard_stop_loss_pct: number | null;
  hard_stop_loss_price: number | null;
  effective_stop_price: number | null;
  ma_defense_period: number | null;
  take_profit_tiers: TakeProfitTier[];
  trailing_drawdown_pct: number | null;
  trailing_min_profit_pct: number;
  notes: string;
  snapshot?: PositionSnapshot;
  snapshot_error?: string;
}

export interface StrategyParamSpec {
  name: string;
  label: string;
  type: 'int' | 'float' | 'bool' | 'select';
  default: number | boolean | string;
  min?: number | null;
  max?: number | null;
  step?: number | null;
  options?: string[] | null;
  help?: string;
}

export interface StrategyInfo {
  strategy_id: string;
  name: string;
  description: string;
  params_schema: StrategyParamSpec[];
}

export interface RadarReportData {
  scan_date?: string;
  symbol?: string;
  name?: string;
  risk_level: 'LOW' | 'MEDIUM' | 'HIGH';
  risk_light: string;
  risk_flags: string[];
  catalyst_summary: string;
  discipline_suggestion: string;
  cache_hit: boolean;
  model_name: string;
  warnings?: string[];
}

export interface ScreenedCandidateItem {
  symbol: string;
  name: string;
  date: string;
  close: number;
  pct_chg: number;
  amount: number;
  turnover: number;
  signal: number;
  score: number;
  signal_reason: string;
  radar?: RadarReportData;
}

export interface KlineBar {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  amount: number;
  pct_chg: number;
  turnover: number;
  ma5?: number | null;
  ma10?: number | null;
  ma20?: number | null;
  ma60?: number | null;
  signal?: number;
  signal_reason?: string;
}

export interface BacktestMetrics {
  initial_cash: number;
  final_equity: number;
  total_return_pct: number;
  annualized_return_pct: number;
  benchmark_return_pct: number;
  excess_return_pct: number;
  max_drawdown_pct: number;
  sharpe_ratio: number;
  win_rate_pct: number;
  profit_loss_ratio: number;
  total_round_trips: number;
  total_orders_filled: number;
  total_commission: number;
  total_stamp_duty: number;
  total_fees: number;
}

export interface TradeRecord {
  date: string;
  action: 'BUY' | 'SELL';
  price: number;
  shares: number;
  gross_amount: number;
  commission: number;
  stamp_duty: number;
  total_fee: number;
  realized_pnl: number;
  return_pct: number;
  reason: string;
}

export interface BacktestResponse {
  symbol: string;
  strategy_id: string;
  strategy_name: string;
  metrics: BacktestMetrics;
  equity_curve: {
    date: string;
    equity: number;
    nav: number;
    drawdown_pct: number;
    benchmark_nav: number;
  }[];
  trades: TradeRecord[];
  signals_bars: KlineBar[];
}

export interface SystemStatusResponse {
  auth_enabled: boolean;
  cache: {
    db_path: string;
    cached_symbols: number;
    total_bars: number;
    latest_bar_date: string;
    universe_count: number;
    universe_updated_at: string;
    ai_radar_reports: number;
  };
  push_channels: string[];
  llm: {
    configured: boolean;
    base_url: string;
    model_name: string;
  };
  intraday_watcher: {
    running: boolean;
    poll_interval_seconds: number;
    in_trading_session: boolean;
    ma_confirm_unlocked: boolean;
    last_checked_at: string | null;
  };
}
