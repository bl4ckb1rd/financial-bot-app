import axios from 'axios';
import type {
  BotState,
  MarketTickerSummary,
  Order,
  AssetAllocation,
  CoinRankingResult,
  PortfolioAnalytics,
  SentimentResult,
  DynamicConfig,
  Balance,
  TradeRecord,
  TokenUsageRecord,
  TokenUsageSummary,
  TokenUsageGroup,
  GroupByDimension,
} from '../types';

const api = axios.create({
  baseURL: '/api/v1',
  headers: {
    'Content-Type': 'application/json',
  },
  timeout: 60000,
});

export const apiClient = {
  // Bot control & status
  async getBotStatus(): Promise<BotState> {
    const res = await api.get<BotState>('/bot/status');
    return res.data;
  },

  async startBot(): Promise<BotState> {
    const res = await api.post<BotState>('/bot/start');
    return res.data;
  },

  async stopBot(): Promise<BotState> {
    const res = await api.post<BotState>('/bot/stop');
    return res.data;
  },

  // Market Tickers
  async getTickers(symbols?: string[]): Promise<MarketTickerSummary[]> {
    const params = symbols ? { symbols } : {};
    const res = await api.get<MarketTickerSummary[]>('/tickers', { params });
    return res.data;
  },

  // Orders
  async getOrders(symbol?: string): Promise<Order[]> {
    const params = symbol ? { symbol } : {};
    const res = await api.get<Order[]>('/orders', { params });
    return res.data;
  },

  async cancelOrder(orderId: string, symbol: string): Promise<Order> {
    const res = await api.delete<Order>(`/orders/${orderId}`, {
      params: { symbol },
    });
    return res.data;
  },

  // Allocations & AI evaluations
  async getAllocations(): Promise<AssetAllocation[]> {
    const res = await api.get<AssetAllocation[]>('/bot/allocations');
    return res.data;
  },

  async updateAllocations(payload: {
    symbol?: string;
    manual_amount_usd?: string | number | null;
    manual_percentage?: string | number | null;
    mode?: string;
  }): Promise<AssetAllocation[]> {
    const res = await api.post<AssetAllocation[]>('/bot/allocations', payload);
    return res.data;
  },

  async getEvaluations(): Promise<CoinRankingResult> {
    const res = await api.get<CoinRankingResult>('/bot/evaluations');
    return res.data;
  },

  async triggerEvaluation(): Promise<CoinRankingResult> {
    const res = await api.post<CoinRankingResult>('/bot/evaluate');
    return res.data;
  },

  // Analytics & charts
  async getAnalytics(): Promise<PortfolioAnalytics> {
    const res = await api.get<PortfolioAnalytics>('/bot/analytics');
    return res.data;
  },

  // Sentiment
  async getSentiment(): Promise<SentimentResult> {
    const res = await api.get<SentimentResult>('/sentiment');
    return res.data;
  },

  async refreshSentiment(): Promise<SentimentResult> {
    const res = await api.post<SentimentResult>('/sentiment/refresh');
    return res.data;
  },

  // Configuration
  async getConfig(): Promise<DynamicConfig> {
    const res = await api.get<DynamicConfig>('/config');
    return res.data;
  },

  async updateConfig(config: DynamicConfig): Promise<DynamicConfig> {
    const res = await api.put<DynamicConfig>('/config', config);
    return res.data;
  },

  // Balances
  async getBalances(): Promise<Record<string, Balance>> {
    const res = await api.get<Record<string, Balance>>('/balances');
    return res.data;
  },

  // Completed trades & history
  async getTrades(symbol?: string): Promise<TradeRecord[]> {
    const params = symbol ? { symbol } : {};
    const res = await api.get<TradeRecord[]>('/bot/trades', { params });
    return res.data;
  },

  async resetHistory(): Promise<BotState> {
    const res = await api.post<BotState>('/bot/reset-history');
    return res.data;
  },

  async startTestMode(): Promise<BotState> {
    const res = await api.post<BotState>('/bot/test-mode');
    return res.data;
  },

  // LLM Token Tracking & Cost
  async getTokenSummary(): Promise<TokenUsageSummary> {
    const res = await api.get<TokenUsageSummary>('/tokens/summary');
    return res.data;
  },

  async getTokenHistory(params?: {
    limit?: number;
    offset?: number;
    caller?: string;
    model?: string;
    date_from?: string;
    date_to?: string;
  }): Promise<TokenUsageRecord[]> {
    const res = await api.get<TokenUsageRecord[]>('/tokens/history', {
      params,
    });
    return res.data;
  },

  async getTokenBreakdown(
    groupBy: GroupByDimension = 'day'
  ): Promise<TokenUsageGroup[]> {
    const res = await api.get<TokenUsageGroup[]>('/tokens/breakdown', {
      params: { group_by: groupBy },
    });
    return res.data;
  },
};
