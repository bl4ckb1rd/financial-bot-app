import { defineStore } from 'pinia';
import { apiClient } from '../api/client';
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
  TokenUsageSummary,
} from '../types';

export const useBotStore = defineStore('bot', {
  state: () => ({
    botState: null as BotState | null,
    tickers: [] as MarketTickerSummary[],
    orders: [] as Order[],
    trades: [] as TradeRecord[],
    allocations: [] as AssetAllocation[],
    evaluations: null as CoinRankingResult | null,
    analytics: null as PortfolioAnalytics | null,
    sentiment: null as SentimentResult | null,
    config: null as DynamicConfig | null,
    balances: {} as Record<string, Balance>,
    tokenSummary: null as TokenUsageSummary | null,

    loading: {
      action: false,
      evaluating: false,
      sentiment: false,
      savingConfig: false,
      initial: true,
    },
    error: null as string | null,
    selectedSymbolFilter: '' as string,
    isConfigModalOpen: false,
    isTokenModalOpen: false,
    pollIntervalId: null as number | null,
  }),

  getters: {
    isRunning: (state) => !!state.botState?.is_running,
    dryRun: (state) => !!state.botState?.dry_run,
    totalEquity: (state) => {
      const val = parseFloat(state.botState?.total_equity_usd || '0');
      return isNaN(val) ? '$0.00' : `$${val.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    },
    realizedPnl: (state) => {
      const val = parseFloat(state.botState?.realized_pnl || '0');
      const sign = val > 0 ? '+' : '';
      return isNaN(val) ? '$0.00' : `${sign}$${val.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    },
    netProfit: (state) => {
      const val = parseFloat(state.botState?.net_profit_usd || '0');
      const sign = val > 0 ? '+' : '';
      return isNaN(val) ? '$0.00' : `${sign}$${val.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    },
    netProfitVal: (state) => parseFloat(state.botState?.net_profit_usd || '0'),
    roiPct: (state) => {
      const val = parseFloat(state.botState?.roi_pct || '0');
      const sign = val > 0 ? '+' : '';
      return isNaN(val) ? '0.00%' : `${sign}${val.toFixed(2)}%`;
    },
    roiVal: (state) => parseFloat(state.botState?.roi_pct || '0'),
    startingCapital: (state) => {
      const val = parseFloat(state.botState?.starting_capital_usd || '0');
      return isNaN(val) ? '$0.00' : `$${val.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    },
    unrealizedPnl: (state) => {
      const val = parseFloat(state.botState?.unrealized_pnl || '0');
      const sign = val > 0 ? '+' : '';
      return isNaN(val) ? '$0.00' : `${sign}$${val.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    },
    unrealizedVal: (state) => parseFloat(state.botState?.unrealized_pnl || '0'),
    isTestMode: (state) => state.config !== null && !state.config.use_real_balance,
    filteredOrders: (state) => {
      if (!state.selectedSymbolFilter) return state.orders;
      return state.orders.filter((o) => o.symbol === state.selectedSymbolFilter);
    },
    filteredTrades: (state) => {
      if (!state.selectedSymbolFilter) return state.trades;
      return state.trades.filter((t) => t.symbol === state.selectedSymbolFilter);
    },
    topRankedCoin: (state) => {
      if (!state.evaluations?.rankings || state.evaluations.rankings.length === 0) {
        return null;
      }
      return state.evaluations.rankings[0];
    },
    activeSymbols: (state) => {
      if (state.botState?.active_symbols && state.botState.active_symbols.length > 0) {
        return state.botState.active_symbols;
      }
      return state.allocations.filter((a) => a.is_active).map((a) => a.symbol);
    },
    todayTokens: (state) => state.tokenSummary?.today.total_tokens || 0,
    todayCost: (state) => {
      const val = parseFloat(state.tokenSummary?.today.cost_usd || '0');
      return isNaN(val) ? '$0.00' : `$${val.toFixed(4)}`;
    },
  },

  actions: {
    async fetchInitialData() {
      this.loading.initial = true;
      this.error = null;
      try {
        const [botRes, tickersRes, ordersRes, allocsRes, analyticsRes, sentRes, cfgRes, balRes, tradesRes] =
          await Promise.allSettled([
            apiClient.getBotStatus(),
            apiClient.getTickers(),
            apiClient.getOrders(),
            apiClient.getAllocations(),
            apiClient.getAnalytics(),
            apiClient.getSentiment(),
            apiClient.getConfig(),
            apiClient.getBalances(),
            apiClient.getTrades(),
          ]);

        if (botRes.status === 'fulfilled') this.botState = botRes.value;
        if (tickersRes.status === 'fulfilled') this.tickers = tickersRes.value;
        if (ordersRes.status === 'fulfilled') this.orders = ordersRes.value;
        if (allocsRes.status === 'fulfilled') this.allocations = allocsRes.value;
        if (analyticsRes.status === 'fulfilled') this.analytics = analyticsRes.value;
        if (sentRes.status === 'fulfilled') this.sentiment = sentRes.value;
        if (cfgRes.status === 'fulfilled') this.config = cfgRes.value;
        if (balRes.status === 'fulfilled') this.balances = balRes.value;
        if (tradesRes.status === 'fulfilled') this.trades = tradesRes.value;

        // Fetch evaluations and token summary in background
        this.fetchEvaluations();
        this.fetchTokenSummary();
      } catch (err: unknown) {
        this.error = err instanceof Error ? err.message : 'Failed to fetch dashboard data';
      } finally {
        this.loading.initial = false;
      }
    },

    async pollCycle() {
      try {
        const [botState, tickers, orders, analytics, trades] = await Promise.all([
          apiClient.getBotStatus(),
          apiClient.getTickers(),
          apiClient.getOrders(),
          apiClient.getAnalytics(),
          apiClient.getTrades(),
        ]);
        this.botState = botState;
        this.tickers = tickers;
        this.orders = orders;
        this.analytics = analytics;
        this.trades = trades;
        this.allocations = botState.allocations;
        this.fetchTokenSummary();
      } catch {
        // Silently tolerate background poll failure
      }
    },

    async fetchTokenSummary() {
      try {
        this.tokenSummary = await apiClient.getTokenSummary();
      } catch {
        // Silently tolerate failure
      }
    },

    async fetchTrades(symbol?: string) {
      try {
        this.trades = await apiClient.getTrades(symbol);
      } catch (err: unknown) {
        console.warn('Failed to fetch trades:', err);
      }
    },

    async resetHistory() {
      this.loading.action = true;
      this.error = null;
      try {
        this.botState = await apiClient.resetHistory();
        await this.pollCycle();
      } catch (err: unknown) {
        this.error = err instanceof Error ? err.message : 'Failed to reset history';
        throw err;
      } finally {
        this.loading.action = false;
      }
    },

    async startTestMode() {
      this.loading.action = true;
      this.error = null;
      try {
        this.botState = await apiClient.startTestMode();
        this.config = await apiClient.getConfig();
        this.evaluations = await apiClient.getEvaluations();
        await this.pollCycle();
      } catch (err: unknown) {
        this.error = err instanceof Error ? err.message : 'Failed to launch AI test mode';
        throw err;
      } finally {
        this.loading.action = false;
      }
    },

    startPolling(seconds = 5) {
      this.stopPolling();
      const interval = Math.max(seconds, 2) * 1000;
      this.pollIntervalId = window.setInterval(() => {
        this.pollCycle();
      }, interval);
    },

    stopPolling() {
      if (this.pollIntervalId !== null) {
        clearInterval(this.pollIntervalId);
        this.pollIntervalId = null;
      }
    },

    async startBot() {
      this.loading.action = true;
      try {
        this.botState = await apiClient.startBot();
        await this.pollCycle();
      } catch (err: unknown) {
        this.error = err instanceof Error ? err.message : 'Failed to start bot';
        throw err;
      } finally {
        this.loading.action = false;
      }
    },

    async stopBot() {
      this.loading.action = true;
      try {
        this.botState = await apiClient.stopBot();
        await this.pollCycle();
      } catch (err: unknown) {
        this.error = err instanceof Error ? err.message : 'Failed to stop bot';
        throw err;
      } finally {
        this.loading.action = false;
      }
    },

    async cancelOrder(orderId: string, symbol: string) {
      try {
        await apiClient.cancelOrder(orderId, symbol);
        this.orders = this.orders.filter((o) => o.id !== orderId);
        if (this.botState) {
          this.botState.open_orders_count = Math.max(0, this.botState.open_orders_count - 1);
        }
      } catch (err: unknown) {
        this.error = err instanceof Error ? err.message : 'Failed to cancel order';
        throw err;
      }
    },

    async fetchEvaluations() {
      try {
        this.evaluations = await apiClient.getEvaluations();
      } catch {
        // Evaluations may be running
      }
    },

    async triggerEvaluation() {
      this.loading.evaluating = true;
      try {
        this.evaluations = await apiClient.triggerEvaluation();
        await this.pollCycle();
      } catch (err: unknown) {
        this.error = err instanceof Error ? err.message : 'Re-evaluation failed';
      } finally {
        this.loading.evaluating = false;
      }
    },

    async refreshSentiment() {
      this.loading.sentiment = true;
      try {
        this.sentiment = await apiClient.refreshSentiment();
      } catch (err: unknown) {
        this.error = err instanceof Error ? err.message : 'Sentiment refresh failed';
      } finally {
        this.loading.sentiment = false;
      }
    },

    async updateAllocation(payload: {
      symbol?: string;
      manual_amount_usd?: string | number | null;
      manual_percentage?: string | number | null;
      mode?: string;
    }) {
      this.loading.action = true;
      try {
        this.allocations = await apiClient.updateAllocations(payload);
        await this.pollCycle();
      } catch (err: unknown) {
        this.error = err instanceof Error ? err.message : 'Allocation update failed';
        throw err;
      } finally {
        this.loading.action = false;
      }
    },

    async saveConfig(newConfig: DynamicConfig) {
      this.loading.savingConfig = true;
      try {
        this.config = await apiClient.updateConfig(newConfig);
        this.isConfigModalOpen = false;
        await this.pollCycle();
      } catch (err: unknown) {
        this.error = err instanceof Error ? err.message : 'Config save failed';
        throw err;
      } finally {
        this.loading.savingConfig = false;
      }
    },
  },
});
