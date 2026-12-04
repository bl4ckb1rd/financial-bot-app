export type OrderSide = 'buy' | 'sell';
export type OrderStatus = 'open' | 'closed' | 'canceled';
export type OrderType = 'limit' | 'market';
export type SentimentClassification = 'BULLISH' | 'BEARISH' | 'NEUTRAL';
export type RiskLevel = 'LOW' | 'MEDIUM' | 'HIGH';
export type AllocationMode = 'manual' | 'autonomous' | 'hybrid';
export type AllocationType = 'usd' | 'percentage';

export interface Balance {
  currency: string;
  free: string;
  used: string;
  total: string;
}

export interface Ticker {
  symbol: string;
  bid: string;
  ask: string;
  last: string;
  timestamp: number;
}

export interface MarketTickerSummary {
  symbol: string;
  bid: string;
  ask: string;
  last: string;
  price_change_24h_pct: string;
  volume_24h_usd: string;
  volatility_24h_pct: string;
}

export interface Order {
  id: string;
  symbol: string;
  side: OrderSide;
  order_type: OrderType;
  price: string;
  amount: string;
  status: OrderStatus;
  filled: string;
  remaining: string;
  cost: string;
  fee: string;
}

export interface AssetAllocation {
  symbol: string;
  allocated_usd: string;
  manual_amount: string | null;
  manual_percentage: string | null;
  is_manual: boolean;
  is_active: boolean;
}

export interface CoinEvaluation {
  symbol: string;
  score: string;
  sentiment: SentimentClassification;
  volatility_24h_pct: string;
  volume_24h_usd: string;
  price_change_24h_pct: string;
  last_price: string;
  recommended_allocation_pct: string;
  reasoning: string;
}

export interface CoinRankingResult {
  timestamp: string;
  mode: AllocationMode;
  rankings: CoinEvaluation[];
  active_allocations: AssetAllocation[];
}

export interface BotState {
  is_running: bool_or_boolean;
  dry_run: boolean;
  symbol: string;
  total_equity_usd: string;
  realized_pnl: string;
  starting_capital_usd?: string;
  net_profit_usd?: string;
  roi_pct?: string;
  unrealized_pnl?: string;
  open_orders_count: number;
  last_heartbeat: string;
  active_symbols: string[];
  allocations: AssetAllocation[];
}

export interface TradeRecord {
  timestamp: string;
  symbol: string;
  buy_price: string;
  sell_price: string;
  amount: string;
  pnl: string;
  fee: string;
}

type bool_or_boolean = boolean;

export interface AuditLogEntry {
  timestamp: string;
  action: string;
  inputs: Record<string, unknown>;
  metrics: Record<string, unknown>;
  execution_status: string;
  order_id?: string | null;
}

export interface GridLadderData {
  symbol: string;
  current_price: string;
  lower_bound: string;
  upper_bound: string;
  buy_orders: string[];
  sell_orders: string[];
  next_buy_distance_pct: string | null;
  next_sell_distance_pct: string | null;
}

export interface PortfolioAnalytics {
  total_equity_usd: string;
  realized_pnl: string;
  unallocated_usdt: string;
  allocation_labels: string[];
  allocation_values: string[];
  allocation_percentages: string[];
  allocation_colors: string[];
  equity_timestamps: string[];
  equity_values: string[];
  cumulative_pnl_values: string[];
  grid_ladders: GridLadderData[];
}

export interface SentimentResult {
  sentiment: SentimentClassification;
  risk_level: RiskLevel;
  score: string;
  reasoning: string;
}

export interface DynamicConfig {
  max_capital_usd: string | null;
  use_real_balance: boolean;
  auto_discover_balance_assets: boolean;
  custom_symbols: string[];
  max_active_coins: number;
  min_coin_allocation_usd: string;
  grid_num_levels: number;
  dynamic_grid_spread_pct: string;
  allocation_mode: AllocationMode;
  poll_interval_seconds: number;
}

export interface TokenUsageRecord {
  id: number | null;
  timestamp: string;
  caller: string;
  model: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: string;
  prompt_preview: string | null;
  response_preview: string | null;
}

export interface TimeframeMetrics {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: string;
  request_count: number;
}

export interface TokenUsageSummary {
  today: TimeframeMetrics;
  this_week: TimeframeMetrics;
  this_month: TimeframeMetrics;
  all_time: TimeframeMetrics;
}

export interface TokenUsageGroup {
  group_key: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: string;
  request_count: number;
}

export type GroupByDimension = 'day' | 'caller' | 'model';
