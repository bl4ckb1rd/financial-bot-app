<template>
  <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-xl relative overflow-hidden">
    <!-- Subtle background accent glow -->
    <div
      class="absolute top-0 right-0 w-96 h-96 bg-cyan-500/5 rounded-full blur-3xl pointer-events-none -mr-20 -mt-20"
    ></div>

    <div class="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-6 relative z-10">
      <!-- Left: Portfolio Executive KPIs -->
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-4 flex-1">
        <!-- Total Equity -->
        <div class="bg-slate-850/80 border border-slate-800 p-4 rounded-lg">
          <div class="flex items-center justify-between text-slate-400 text-xs font-mono uppercase tracking-wider mb-1">
            <div class="flex items-center space-x-1.5">
              <span>Portfolio Value</span>
              <span
                v-if="store.isTestMode"
                class="text-[9px] px-1 py-0.2 rounded font-bold bg-purple-500/20 text-purple-300 border border-purple-500/30"
              >
                TEST
              </span>
            </div>
            <Wallet class="w-4 h-4 text-cyan-400" />
          </div>
          <div class="flex items-baseline space-x-2">
            <span class="text-2xl font-bold font-mono tracking-tight text-white">
              {{ store.totalEquity }}
            </span>
            <span
              v-if="store.roiVal !== 0 || store.netProfitVal !== 0"
              class="text-[11px] font-mono font-bold px-1.5 py-0.5 rounded"
              :class="store.netProfitVal >= 0 ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20' : 'bg-rose-500/10 text-rose-400 border border-rose-500/20'"
            >
              {{ store.netProfit }} ({{ store.roiPct }})
            </span>
          </div>
          <div class="text-[11px] text-slate-500 font-mono mt-1 flex items-center justify-between">
            <span>Base: {{ store.startingCapital }}</span>
            <span v-if="store.unrealizedVal !== 0" :class="store.unrealizedVal >= 0 ? 'text-emerald-500/90' : 'text-rose-500/90'">
              Float: {{ store.unrealizedPnl }}
            </span>
            <span v-else>{{ store.isTestMode ? 'Simulation Test' : 'USDT + Spot' }}</span>
          </div>
        </div>

        <!-- Realized PnL -->
        <div class="bg-slate-850/80 border border-slate-800 p-4 rounded-lg">
          <div class="flex items-center justify-between text-slate-400 text-xs font-mono uppercase tracking-wider mb-1">
            <span>Realized PnL</span>
            <TrendingUp v-if="isPnlPositive" class="w-4 h-4 text-emerald-400" />
            <TrendingDown v-else class="w-4 h-4 text-rose-400" />
          </div>
          <div
            class="text-2xl font-bold font-mono tracking-tight"
            :class="isPnlPositive ? 'text-emerald-400' : isPnlNegative ? 'text-rose-400' : 'text-slate-300'"
          >
            {{ store.realizedPnl }}
          </div>
          <div class="text-[11px] text-slate-500 font-mono mt-1 flex items-center justify-between">
            <span>Closed grid rounds</span>
            <span class="text-slate-400 font-mono">{{ store.trades.length }} fills</span>
          </div>
        </div>

        <!-- Open Orders -->
        <div class="bg-slate-850/80 border border-slate-800 p-4 rounded-lg">
          <div class="flex items-center justify-between text-slate-400 text-xs font-mono uppercase tracking-wider mb-1">
            <span>Open Orders</span>
            <Layers class="w-4 h-4 text-indigo-400" />
          </div>
          <div class="text-2xl font-bold font-mono tracking-tight text-white">
            {{ store.botState?.open_orders_count ?? 0 }}
          </div>
          <div class="text-[11px] font-mono mt-1 flex items-center justify-between">
            <span v-if="store.sentiment?.risk_level === 'HIGH' && store.sentiment?.sentiment === 'BEARISH'" class="text-amber-400 font-bold text-[10px]">
              🛡️ Risk Guard Active
            </span>
            <span v-else class="text-slate-500">Active limit rungs</span>
          </div>
        </div>

        <!-- Active Symbols -->
        <div class="bg-slate-850/80 border border-slate-800 p-4 rounded-lg">
          <div class="flex items-center justify-between text-slate-400 text-xs font-mono uppercase tracking-wider mb-1">
            <span>Active Pairs</span>
            <Activity class="w-4 h-4 text-amber-400" />
          </div>
          <div class="flex flex-wrap gap-1 mt-1">
            <template v-if="store.activeSymbols.length > 0">
              <span
                v-for="sym in store.activeSymbols"
                :key="sym"
                class="px-2 py-0.5 rounded text-xs font-mono bg-cyan-950/60 border border-cyan-800/40 text-cyan-300"
              >
                {{ sym.split('/')[0] }}
              </span>
            </template>
            <span v-else class="text-xs text-slate-500 font-mono italic">None</span>
          </div>
          <div class="text-[11px] text-slate-500 font-mono mt-1">
            Autonomous multi-asset
          </div>
        </div>
      </div>

      <!-- Right: Master Bot Controls -->
      <div class="flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
        <!-- Start / Stop Button -->
        <button
          v-if="!store.isRunning"
          @click="handleStart"
          :disabled="store.loading.action"
          class="relative group overflow-hidden px-6 py-3.5 rounded-lg bg-gradient-to-r from-emerald-600 to-teal-500 hover:from-emerald-500 hover:to-teal-400 text-white font-bold text-sm tracking-wider uppercase font-mono shadow-lg shadow-emerald-950/50 hover:shadow-emerald-500/25 transition-all duration-200 disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center space-x-2"
        >
          <Play class="w-4 h-4 fill-white text-white" />
          <span>{{ store.loading.action ? 'Deploying...' : 'START BOT' }}</span>
        </button>

        <button
          v-else
          @click="handleStop"
          :disabled="store.loading.action"
          class="relative group overflow-hidden px-6 py-3.5 rounded-lg bg-gradient-to-r from-rose-600 to-red-600 hover:from-rose-500 hover:to-red-500 text-white font-bold text-sm tracking-wider uppercase font-mono shadow-lg shadow-rose-950/50 hover:shadow-rose-500/25 transition-all duration-200 disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center space-x-2"
        >
          <Square class="w-4 h-4 fill-white text-white" />
          <span>{{ store.loading.action ? 'Halting...' : 'STOP BOT' }}</span>
        </button>

        <!-- Quick Rebalance Trigger -->
        <button
          @click="store.triggerEvaluation"
          :disabled="store.loading.evaluating"
          class="px-4 py-3.5 rounded-lg border border-slate-700 hover:border-cyan-500/40 bg-slate-800/80 hover:bg-slate-750 text-slate-300 hover:text-white text-xs font-mono font-medium transition-all duration-150 flex items-center justify-center space-x-2 disabled:opacity-50"
          title="Force market re-evaluation and portfolio rebalancing"
        >
          <RefreshCw
            class="w-4 h-4 text-cyan-400"
            :class="{ 'animate-spin': store.loading.evaluating }"
          />
          <span class="hidden sm:inline">Evaluate</span>
        </button>
      </div>
    </div>

    <!-- Risk Guard Alert Banner -->
    <div
      v-if="store.sentiment?.risk_level === 'HIGH' && store.sentiment?.sentiment === 'BEARISH'"
      class="mt-4 p-3 rounded-lg bg-amber-500/10 border border-amber-500/30 flex items-center justify-between text-xs font-mono text-amber-300 relative z-10"
    >
      <div class="flex items-center space-x-2">
        <ShieldAlert class="w-4 h-4 text-amber-400 shrink-0" />
        <span><strong>Risk Guard Engaged:</strong> Macro market sentiment is Bearish with High Risk. New buy orders are paused to safeguard capital.</span>
      </div>
      <span class="text-[10px] px-2 py-0.5 rounded bg-amber-500/20 text-amber-200 border border-amber-500/40 shrink-0 uppercase tracking-wider font-bold">
        Capital Shielded
      </span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import {
  Wallet,
  TrendingUp,
  TrendingDown,
  Layers,
  Activity,
  Play,
  Square,
  RefreshCw,
  ShieldAlert,
} from 'lucide-vue-next';
import { useBotStore } from '../stores/bot';

const store = useBotStore();

const isPnlPositive = computed(() => {
  const val = parseFloat(store.botState?.realized_pnl || '0');
  return val > 0;
});

const isPnlNegative = computed(() => {
  const val = parseFloat(store.botState?.realized_pnl || '0');
  return val < 0;
});

async function handleStart() {
  try {
    await store.startBot();
  } catch (e) {
    alert(`Failed to start bot: ${e instanceof Error ? e.message : 'Unknown error'}`);
  }
}

async function handleStop() {
  if (confirm('Are you sure you want to stop the trading bot? All open grid orders will be canceled.')) {
    try {
      await store.stopBot();
    } catch (e) {
      alert(`Failed to stop bot: ${e instanceof Error ? e.message : 'Unknown error'}`);
    }
  }
}
</script>
