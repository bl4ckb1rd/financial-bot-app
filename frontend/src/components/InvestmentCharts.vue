<template>
  <div class="space-y-6">
    <!-- Row 1: Allocation Donut & Equity Performance Curve -->
    <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
      <!-- Allocation Donut Card -->
      <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col">
        <div class="flex items-center justify-between mb-4">
          <div>
            <h3 class="text-sm font-bold text-white uppercase tracking-wider font-mono">Portfolio Allocation</h3>
            <p class="text-xs text-slate-400">Current capital distribution across active coins and quote currency</p>
          </div>
          <PieChart class="w-4 h-4 text-cyan-400" />
        </div>

        <div class="flex-1 flex flex-col sm:flex-row items-center justify-center gap-6 min-h-[220px]">
          <div class="w-48 h-48 relative flex items-center justify-center">
            <Doughnut
              v-if="doughnutData.labels && doughnutData.labels.length > 0"
              :data="doughnutData"
              :options="doughnutOptions"
            />
            <!-- Centered value display inside donut hole -->
            <div
              v-if="doughnutData.labels && doughnutData.labels.length > 0"
              class="absolute inset-0 flex flex-col items-center justify-center pointer-events-none text-center"
            >
              <span class="text-[10px] text-slate-400 uppercase tracking-widest font-mono">Portfolio</span>
              <span class="text-base font-bold text-white font-mono tracking-tight">{{ store.totalEquity }}</span>
              <span class="text-[9px] text-emerald-400 font-mono">Live Net Worth</span>
            </div>
            <div v-else class="text-xs text-slate-500 font-mono text-center">
              No allocation data available
            </div>
          </div>

          <!-- Custom allocation legend -->
          <div class="flex flex-col space-y-2 w-full sm:w-auto">
            <div
              v-for="(label, idx) in doughnutData.labels"
              :key="label as string"
              class="flex items-center justify-between sm:justify-start space-x-3 text-xs font-mono"
            >
              <div class="flex items-center space-x-2">
                <span
                  class="w-3 h-3 rounded-full"
                  :style="{ backgroundColor: (doughnutData.datasets[0].backgroundColor as string[])[idx] }"
                ></span>
                <span class="text-slate-300 font-medium">{{ label }}</span>
              </div>
              <span class="text-white font-bold">
                {{ doughnutData.datasets[0].data[idx] }}%
              </span>
            </div>
          </div>
        </div>
      </div>

      <!-- Equity Curve Line Card -->
      <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col">
        <div class="flex items-center justify-between mb-4">
          <div>
            <h3 class="text-sm font-bold text-white uppercase tracking-wider font-mono">Performance & Equity</h3>
            <p class="text-xs text-slate-400">Total portfolio valuation history and cumulative realized gains</p>
          </div>
          <div class="flex items-center space-x-2">
            <button
              @click="handleResetHistory"
              :disabled="isResetting"
              title="Reset Equity History & Baseline"
              class="text-xs px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white border border-slate-700 transition flex items-center space-x-1.5 cursor-pointer disabled:opacity-50"
            >
              <RotateCcw class="w-3 h-3 text-cyan-400" :class="{ 'animate-spin': isResetting }" />
              <span class="hidden sm:inline">Reset Baseline</span>
            </button>
            <TrendingUp class="w-4 h-4 text-emerald-400" />
          </div>
        </div>

        <div class="flex-1 min-h-[220px] relative">
          <Line
            v-if="lineData.labels && lineData.labels.length > 0"
            :data="lineData"
            :options="lineOptions"
          />
          <div v-else class="h-full flex items-center justify-center text-xs text-slate-500 font-mono">
            Accumulating equity history...
          </div>
        </div>
      </div>
    </div>

    <!-- Row 2: Trade PnL Distribution & Market Opportunity Ranking -->
    <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
      <!-- Trade PnL Distribution Bar Card -->
      <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col">
        <div class="flex items-center justify-between mb-4">
          <div>
            <div class="flex items-center space-x-2">
              <h3 class="text-sm font-bold text-white uppercase tracking-wider font-mono">Trade Realized PnL</h3>
              <span
                v-if="tradeStats.count > 0"
                class="text-[10px] px-2 py-0.5 rounded-full font-mono font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"
              >
                {{ tradeStats.winRate }} Win Rate ({{ tradeStats.count }} trades)
              </span>
            </div>
            <p class="text-xs text-slate-400">Net profit/loss per completed round-trip execution (after fees)</p>
          </div>
          <BarChart3 class="w-4 h-4 text-cyan-400" />
        </div>

        <div class="flex-1 min-h-[220px] relative">
          <Bar
            v-if="tradeBarData.labels && tradeBarData.labels.length > 0"
            :data="tradeBarData"
            :options="tradeBarOptions"
          />
          <div v-else class="h-full flex items-center justify-center text-xs text-slate-500 font-mono">
            No completed trades yet. Profit bars will appear as grid orders fill.
          </div>
        </div>

        <div v-if="tradeStats.count > 0" class="mt-3 pt-3 border-t border-slate-800/80 flex items-center justify-between text-xs font-mono text-slate-400">
          <span>Total Executed: <strong class="text-white">{{ tradeStats.count }}</strong></span>
          <span>Fees Paid: <strong class="text-amber-400">{{ tradeStats.totalFees }}</strong></span>
        </div>
      </div>

      <!-- Market Opportunity Ranking Bar Card -->
      <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col">
        <div class="flex items-center justify-between mb-4">
          <div>
            <h3 class="text-sm font-bold text-white uppercase tracking-wider font-mono">Market Opportunity Ranking</h3>
            <p class="text-xs text-slate-400">Algorithmic selection score & 24h volatility across candidate pairs</p>
          </div>
          <Activity class="w-4 h-4 text-purple-400" />
        </div>

        <div class="flex-1 min-h-[220px] relative">
          <Bar
            v-if="opportunityBarData.labels && opportunityBarData.labels.length > 0"
            :data="opportunityBarData"
            :options="opportunityBarOptions"
          />
          <div v-else class="h-full flex items-center justify-center text-xs text-slate-500 font-mono">
            Awaiting algorithmic market evaluation...
          </div>
        </div>

        <div class="mt-3 pt-3 border-t border-slate-800/80 flex items-center justify-between text-xs font-mono text-slate-400">
          <span class="flex items-center space-x-1.5">
            <span class="w-2.5 h-2.5 rounded-sm bg-cyan-500"></span>
            <span>AI Score (-1.0 to +1.0)</span>
          </span>
          <span class="flex items-center space-x-1.5">
            <span class="w-2.5 h-2.5 rounded-sm bg-purple-500"></span>
            <span>24h Volatility (%)</span>
          </span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue';
import {
  Chart as ChartJS,
  Title,
  Tooltip,
  Legend,
  ArcElement,
  LineElement,
  PointElement,
  BarElement,
  LinearScale,
  CategoryScale,
  Filler,
} from 'chart.js';
import { Doughnut, Line, Bar } from 'vue-chartjs';
import { PieChart, TrendingUp, RotateCcw, BarChart3, Activity } from 'lucide-vue-next';
import { useBotStore } from '../stores/bot';

ChartJS.register(
  Title,
  Tooltip,
  Legend,
  ArcElement,
  LineElement,
  PointElement,
  BarElement,
  LinearScale,
  CategoryScale,
  Filler
);

const store = useBotStore();
const isResetting = ref(false);

const handleResetHistory = async () => {
  if (
    !confirm(
      'Reset performance equity baseline to current portfolio value? ' +
        'This will clear old snapshots and establish a clean baseline.'
    )
  ) {
    return;
  }
  isResetting.value = true;
  try {
    await store.resetHistory();
  } catch (err) {
    console.error('Failed to reset history:', err);
  } finally {
    isResetting.value = false;
  }
};

const fallbackColors = [
  '#06b6d4', // cyan
  '#3b82f6', // blue
  '#10b981', // emerald
  '#f59e0b', // amber
  '#8b5cf6', // purple
  '#ec4899', // pink
  '#64748b', // slate
];

// --- 1. ALLOCATION DONUT ---
const doughnutData = computed(() => {
  const analytics = store.analytics;
  if (!analytics || !analytics.allocation_labels || analytics.allocation_labels.length === 0) {
    return {
      labels: ['USDT (Quote)'],
      datasets: [
        {
          data: [100],
          backgroundColor: ['#10b981'],
          borderColor: '#0f172a',
          borderWidth: 2,
        },
      ],
    };
  }

  const pcts = analytics.allocation_percentages.map((p) => parseFloat(p || '0'));
  const colors = analytics.allocation_colors && analytics.allocation_colors.length > 0
    ? analytics.allocation_colors
    : fallbackColors;

  return {
    labels: analytics.allocation_labels,
    datasets: [
      {
        data: pcts,
        backgroundColor: colors.slice(0, pcts.length),
        borderColor: '#0f172a',
        borderWidth: 2,
      },
    ],
  };
});

const doughnutOptions = {
  responsive: true,
  maintainAspectRatio: false,
  plugins: {
    legend: {
      display: false,
    },
    tooltip: {
      callbacks: {
        label: (context: any) => ` ${context.label}: ${context.raw}%`,
      },
    },
  },
  cutout: '72%',
};

// --- 2. PERFORMANCE & EQUITY LINE ---
const lineData = computed(() => {
  const analytics = store.analytics;
  if (!analytics || !analytics.equity_timestamps || analytics.equity_timestamps.length === 0) {
    return { labels: [], datasets: [] };
  }

  // Format timestamps nicely with seconds to eliminate duplicate minute labels
  const labels = analytics.equity_timestamps.map((t) => {
    if (!t) return '';
    try {
      const d = new Date(t);
      if (!isNaN(d.getTime())) {
        return d.toLocaleTimeString([], {
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
        });
      }
    } catch {
      // Fallback
    }
    return t.length > 8 ? t.slice(-8) : t;
  });

  const equityValues = analytics.equity_values.map((v) => parseFloat(v || '0'));
  const pnlValues = analytics.cumulative_pnl_values.map((v) => parseFloat(v || '0'));

  return {
    labels,
    datasets: [
      {
        label: 'Equity (USD)',
        data: equityValues,
        borderColor: '#06b6d4',
        backgroundColor: 'rgba(6, 182, 212, 0.1)',
        fill: true,
        tension: 0.25,
        pointRadius: 2,
        pointHoverRadius: 5,
        yAxisID: 'y',
      },
      {
        label: 'Cumulative PnL (USD)',
        data: pnlValues,
        borderColor: '#10b981',
        borderDash: [4, 4],
        backgroundColor: 'transparent',
        tension: 0.25,
        pointRadius: 2,
        pointHoverRadius: 4,
        yAxisID: 'y1',
      },
    ],
  };
});

const lineOptions = computed(() => {
  const analytics = store.analytics;
  const equityVals = analytics?.equity_values?.map((v) => parseFloat(v || '0')) || [];
  const minEquity = equityVals.length > 0 ? Math.min(...equityVals) : 0;
  const maxEquity = equityVals.length > 0 ? Math.max(...equityVals) : 20;
  const span = maxEquity - minEquity;

  // Add buffer to keep subtle cent-level variations in reasonable perspective
  const buffer = span < 0.5 ? 0.2 : span * 0.15;
  const suggestedMin = Math.max(0, parseFloat((minEquity - buffer).toFixed(2)));
  const suggestedMax = parseFloat((maxEquity + buffer).toFixed(2));

  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: {
      mode: 'index' as const,
      intersect: false,
    },
    plugins: {
      legend: {
        display: true,
        position: 'top' as const,
        labels: {
          color: '#94a3b8',
          font: { family: 'JetBrains Mono', size: 10 },
        },
      },
      tooltip: {
        backgroundColor: '#0f172a',
        titleColor: '#f8fafc',
        bodyColor: '#94a3b8',
        borderColor: '#334155',
        borderWidth: 1,
        callbacks: {
          label: (context: any) => {
            const label = context.dataset.label || '';
            const val = Number(context.raw);
            if (label.includes('Equity')) {
              return ` ${label}: $${val.toFixed(2)}`;
            }
            const sign = val > 0 ? '+' : '';
            return ` ${label}: ${sign}$${val.toFixed(4)}`;
          },
        },
      },
    },
    scales: {
      x: {
        grid: { color: 'rgba(51, 65, 85, 0.2)' },
        ticks: {
          color: '#64748b',
          font: { family: 'JetBrains Mono', size: 10 },
          maxTicksLimit: 6,
          maxRotation: 0,
          autoSkip: true,
        },
      },
      y: {
        type: 'linear' as const,
        display: true,
        position: 'left' as const,
        suggestedMin,
        suggestedMax,
        grid: { color: 'rgba(51, 65, 85, 0.2)' },
        ticks: {
          color: '#64748b',
          font: { family: 'JetBrains Mono', size: 10 },
          precision: 2,
          callback: (val: any) => `$${Number(val).toFixed(2)}`,
        },
      },
      y1: {
        type: 'linear' as const,
        display: true,
        position: 'right' as const,
        grid: { drawOnChartArea: false },
        ticks: {
          color: '#10b981',
          font: { family: 'JetBrains Mono', size: 10 },
          callback: (val: any) => {
            const num = Number(val);
            if (Math.abs(num) < 0.0001) return '$0.00';
            if (num < 0) return `-$${Math.abs(num).toFixed(2)}`;
            return `+$${num.toFixed(2)}`;
          },
        },
      },
    },
  };
});

// --- 3. TRADE PNL BAR CHART ---
const tradeStats = computed(() => {
  const trades = store.trades || [];
  if (trades.length === 0) {
    return { count: 0, winRate: '0%', totalFees: '$0.00' };
  }
  let wins = 0;
  let fees = 0;
  for (const t of trades) {
    const pnl = parseFloat(t.pnl || '0');
    if (pnl > 0) wins++;
    fees += parseFloat(t.fee || '0');
  }
  const winRate = ((wins / trades.length) * 100).toFixed(0);
  return {
    count: trades.length,
    winRate: `${winRate}%`,
    totalFees: `$${fees.toFixed(4)}`,
  };
});

const tradeBarData = computed(() => {
  const trades = [...(store.trades || [])].slice(0, 15).reverse();
  if (trades.length === 0) {
    return { labels: [], datasets: [] };
  }

  const labels = trades.map((t, idx) => {
    const base = t.symbol.split('/')[0] || t.symbol;
    return `${base} #${idx + 1}`;
  });

  const pnlVals = trades.map((t) => parseFloat(t.pnl || '0'));
  const bgColors = pnlVals.map((val) => (val >= 0 ? '#10b981' : '#f43f5e'));
  const borderColors = pnlVals.map((val) => (val >= 0 ? '#059669' : '#e11d48'));

  return {
    labels,
    datasets: [
      {
        label: 'Net PnL ($)',
        data: pnlVals,
        backgroundColor: bgColors,
        borderColor: borderColors,
        borderWidth: 1,
        borderRadius: 4,
      },
    ],
  };
});

const tradeBarOptions = computed(() => {
  const trades = [...(store.trades || [])].slice(0, 15).reverse();

  return {
    responsive: true,
    maintainAspectRatio: false,
    plugins: {
      legend: { display: false },
      tooltip: {
        backgroundColor: '#0f172a',
        titleColor: '#f8fafc',
        bodyColor: '#94a3b8',
        borderColor: '#334155',
        borderWidth: 1,
        callbacks: {
          title: (items: any[]) => {
            const idx = items[0]?.dataIndex;
            const t = trades[idx];
            if (!t) return '';
            const dateStr = t.timestamp
              ? new Date(t.timestamp).toLocaleTimeString([], {
                  hour: '2-digit',
                  minute: '2-digit',
                  second: '2-digit',
                })
              : '';
            return `${t.symbol} • ${dateStr}`;
          },
          label: (context: any) => {
            const val = Number(context.raw);
            const sign = val > 0 ? '+' : '';
            return ` Net PnL: ${sign}$${val.toFixed(5)}`;
          },
          afterLabel: (context: any) => {
            const idx = context.dataIndex;
            const t = trades[idx];
            if (!t) return '';
            return `Buy: $${t.buy_price} | Sell: $${t.sell_price} | Fee: $${Number(t.fee).toFixed(4)}`;
          },
        },
      },
    },
    scales: {
      x: {
        grid: { color: 'rgba(51, 65, 85, 0.2)' },
        ticks: { color: '#94a3b8', font: { family: 'JetBrains Mono', size: 10 } },
      },
      y: {
        grid: { color: 'rgba(51, 65, 85, 0.2)' },
        ticks: {
          color: '#64748b',
          font: { family: 'JetBrains Mono', size: 10 },
          callback: (val: any) => {
            const num = Number(val);
            if (num === 0) return '$0.00';
            const sign = num > 0 ? '+' : '-';
            return `${sign}$${Math.abs(num).toFixed(4)}`;
          },
        },
      },
    },
  };
});

// --- 4. MARKET OPPORTUNITY BAR CHART ---
const opportunityBarData = computed(() => {
  const rankings = store.evaluations?.rankings || [];
  if (rankings.length === 0) {
    return { labels: [], datasets: [] };
  }

  const labels = rankings.map((r) => r.symbol.split('/')[0] || r.symbol);
  const scoreVals = rankings.map((r) => parseFloat(r.score || '0'));
  const volatilityVals = rankings.map((r) => parseFloat(r.volatility_24h_pct || '0'));

  return {
    labels,
    datasets: [
      {
        label: 'AI Score (-1.0 to +1.0)',
        data: scoreVals,
        backgroundColor: '#06b6d4',
        borderRadius: 4,
        yAxisID: 'y',
      },
      {
        label: '24h Volatility (%)',
        data: volatilityVals,
        backgroundColor: '#a855f7',
        borderRadius: 4,
        yAxisID: 'y1',
      },
    ],
  };
});

const opportunityBarOptions = {
  responsive: true,
  maintainAspectRatio: false,
  plugins: {
    legend: {
      display: true,
      position: 'top' as const,
      labels: {
        color: '#94a3b8',
        font: { family: 'JetBrains Mono', size: 10 },
      },
    },
    tooltip: {
      backgroundColor: '#0f172a',
      titleColor: '#f8fafc',
      bodyColor: '#94a3b8',
      borderColor: '#334155',
      borderWidth: 1,
      callbacks: {
        afterLabel: (context: any) => {
          const rankings = store.evaluations?.rankings || [];
          const r = rankings[context.dataIndex];
          if (!r) return '';
          return `Sentiment: ${r.sentiment} | 24h Change: +${r.price_change_24h_pct}%`;
        },
      },
    },
  },
  scales: {
    x: {
      grid: { color: 'rgba(51, 65, 85, 0.2)' },
      ticks: { color: '#94a3b8', font: { family: 'JetBrains Mono', size: 10 } },
    },
    y: {
      type: 'linear' as const,
      display: true,
      position: 'left' as const,
      grid: { color: 'rgba(51, 65, 85, 0.2)' },
      ticks: {
        color: '#06b6d4',
        font: { family: 'JetBrains Mono', size: 10 },
        callback: (val: any) => Number(val).toFixed(2),
      },
      suggestedMin: -1,
      suggestedMax: 1,
    },
    y1: {
      type: 'linear' as const,
      display: true,
      position: 'right' as const,
      grid: { drawOnChartArea: false },
      ticks: {
        color: '#a855f7',
        font: { family: 'JetBrains Mono', size: 10 },
        callback: (val: any) => `${Number(val).toFixed(1)}%`,
      },
      suggestedMin: 0,
    },
  },
};
</script>
