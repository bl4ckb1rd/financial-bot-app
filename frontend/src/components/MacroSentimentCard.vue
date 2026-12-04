<template>
  <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col">
    <div class="flex items-center justify-between mb-4">
      <div>
        <div class="flex items-center space-x-2">
          <h3 class="text-sm font-bold text-white uppercase tracking-wider font-mono">Macro Sentiment & Risk</h3>
          <span
            class="px-2 py-0.5 rounded text-[10px] font-mono font-bold"
            :class="riskBadgeClass"
          >
            RISK: {{ store.sentiment?.risk_level ?? 'LOW' }}
          </span>
        </div>
        <p class="text-xs text-slate-400">Real-time news headlines sentiment and automatic risk guards</p>
      </div>

      <button
        @click="store.refreshSentiment"
        :disabled="store.loading.sentiment"
        class="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg border border-slate-700 bg-slate-800/80 hover:bg-slate-750 text-slate-300 text-xs font-mono transition disabled:opacity-50"
      >
        <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': store.loading.sentiment }" />
        <span>{{ store.loading.sentiment ? 'Scanning...' : 'Refresh' }}</span>
      </button>
    </div>

    <!-- Sentiment dial / meter -->
    <div class="bg-slate-850/60 border border-slate-800 p-4 rounded-lg">
      <div class="flex items-center justify-between mb-2">
        <span class="text-xs font-mono text-slate-400">Market Mood</span>
        <span
          class="text-xs font-mono font-bold px-2 py-0.5 rounded"
          :class="sentimentBadgeClass"
        >
          {{ store.sentiment?.sentiment ?? 'NEUTRAL' }} ({{ formattedScore }})
        </span>
      </div>

      <!-- Linear Gauge -->
      <div class="w-full bg-slate-800 rounded-full h-2 relative overflow-hidden my-3">
        <div class="absolute inset-y-0 left-1/2 w-0.5 bg-slate-600 z-10"></div>
        <div
          class="h-full rounded-full transition-all duration-500"
          :class="scoreBarColor"
          :style="scoreBarStyle"
        ></div>
      </div>

      <!-- Risk explanation alert if HIGH or MEDIUM -->
      <div
        v-if="store.sentiment?.risk_level === 'HIGH'"
        class="mt-3 p-2.5 rounded bg-rose-950/40 border border-rose-800/50 flex items-start space-x-2 text-rose-300 text-xs"
      >
        <ShieldAlert class="w-4 h-4 text-rose-400 flex-shrink-0 mt-0.5" />
        <div>
          <span class="font-bold">High Risk Detected:</span> Grid buy orders are defensively paused or tightened to protect capital from adverse downside.
        </div>
      </div>

      <!-- Reasoning text -->
      <p class="mt-3 text-xs text-slate-400 leading-relaxed font-sans">
        {{ store.sentiment?.reasoning || 'Market news indicators stable within expected volatility bounds.' }}
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { RefreshCw, ShieldAlert } from 'lucide-vue-next';
import { useBotStore } from '../stores/bot';

const store = useBotStore();

const formattedScore = computed(() => {
  const s = parseFloat(store.sentiment?.score || '0');
  const sign = s > 0 ? '+' : '';
  return `${sign}${s.toFixed(2)}`;
});

const riskBadgeClass = computed(() => {
  const r = store.sentiment?.risk_level;
  if (r === 'HIGH') return 'bg-rose-950 text-rose-300 border border-rose-800/60';
  if (r === 'MEDIUM') return 'bg-amber-950 text-amber-300 border border-amber-800/60';
  return 'bg-emerald-950 text-emerald-300 border border-emerald-800/60';
});

const sentimentBadgeClass = computed(() => {
  const s = store.sentiment?.sentiment;
  if (s === 'BULLISH') return 'bg-emerald-950 text-emerald-400 border border-emerald-800/40';
  if (s === 'BEARISH') return 'bg-rose-950 text-rose-400 border border-rose-800/40';
  return 'bg-slate-800 text-slate-300 border border-slate-700';
});

const scoreBarColor = computed(() => {
  const s = parseFloat(store.sentiment?.score || '0');
  if (s > 0.15) return 'bg-emerald-500';
  if (s < -0.15) return 'bg-rose-500';
  return 'bg-cyan-500';
});

const scoreBarStyle = computed(() => {
  // Score is between -1.0 and 1.0. Normalize to 0 - 100%
  const s = Math.max(-1, Math.min(1, parseFloat(store.sentiment?.score || '0')));
  const pct = ((s + 1) / 2) * 100;
  return {
    width: `${pct}%`,
  };
});
</script>
