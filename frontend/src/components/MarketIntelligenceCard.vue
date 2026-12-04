<template>
  <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col">
    <div class="flex items-center justify-between mb-4">
      <div>
        <div class="flex items-center space-x-2">
          <h3 class="text-sm font-bold text-white uppercase tracking-wider font-mono">Market Intelligence</h3>
          <span class="px-2 py-0.5 rounded text-[10px] font-mono bg-purple-950/80 text-purple-300 border border-purple-800/40">
            LLM SCORING
          </span>
        </div>
        <p class="text-xs text-slate-400">Multi-asset volatility, volume & sentiment quantitative ranking</p>
      </div>

      <button
        @click="store.triggerEvaluation"
        :disabled="store.loading.evaluating"
        class="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg border border-purple-800/50 bg-purple-950/40 hover:bg-purple-900/60 text-purple-300 text-xs font-mono transition disabled:opacity-50"
      >
        <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': store.loading.evaluating }" />
        <span>{{ store.loading.evaluating ? 'Analyzing...' : 'Re-Evaluate' }}</span>
      </button>
    </div>

    <!-- Rankings List -->
    <div v-if="rankings.length > 0" class="space-y-3">
      <div
        v-for="(coin, idx) in rankings"
        :key="coin.symbol"
        class="bg-slate-850/60 border border-slate-800/80 hover:border-slate-700 p-3.5 rounded-lg transition"
      >
        <div class="flex items-center justify-between">
          <div class="flex items-center space-x-3">
            <span class="w-6 text-center font-mono font-bold text-xs" :class="idx === 0 ? 'text-amber-400' : 'text-slate-500'">
              #{{ idx + 1 }}
            </span>
            <div>
              <div class="flex items-center space-x-2">
                <span class="font-bold text-sm text-white font-mono">{{ coin.symbol }}</span>
                <span
                  class="text-[10px] font-mono font-bold px-1.5 py-0.2 rounded"
                  :class="getSentimentClass(coin.sentiment)"
                >
                  {{ coin.sentiment }}
                </span>
              </div>
              <div class="text-[11px] text-slate-400 font-mono mt-0.5">
                Vol: {{ formatPct(coin.volatility_24h_pct) }} | 24h Chg: {{ formatPct(coin.price_change_24h_pct) }}
              </div>
            </div>
          </div>

          <div class="text-right">
            <div class="flex items-center justify-end space-x-2">
              <span class="text-xs text-slate-400 font-mono">Score:</span>
              <span class="text-sm font-bold font-mono text-cyan-400">
                {{ formatScore(coin.score) }}
              </span>
            </div>
            <div class="text-[11px] text-slate-400 font-mono mt-0.5">
              Target: <span class="text-slate-200 font-semibold">{{ formatPct(coin.recommended_allocation_pct) }}</span>
            </div>
          </div>
        </div>

        <!-- Reasoning note -->
        <p v-if="coin.reasoning" class="mt-2 text-[11px] text-slate-400/90 italic bg-slate-900/50 p-2 rounded border border-slate-800/50">
          "{{ coin.reasoning }}"
        </p>
      </div>
    </div>

    <!-- Empty state -->
    <div v-else class="py-8 text-center text-xs text-slate-500 font-mono">
      No algorithmic evaluations available. Click "Re-Evaluate" to analyze monitored assets.
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { RefreshCw } from 'lucide-vue-next';
import { useBotStore } from '../stores/bot';

const store = useBotStore();

const rankings = computed(() => {
  return store.evaluations?.rankings ?? [];
});

function formatPct(val: string) {
  const num = parseFloat(val || '0');
  const sign = num > 0 ? '+' : '';
  return `${sign}${num.toFixed(1)}%`;
}

function formatScore(val: string) {
  const num = parseFloat(val || '0');
  return num.toFixed(1);
}

function getSentimentClass(sent: string) {
  switch (sent?.toUpperCase()) {
    case 'BULLISH':
      return 'bg-emerald-950 text-emerald-400 border border-emerald-800/40';
    case 'BEARISH':
      return 'bg-rose-950 text-rose-400 border border-rose-800/40';
    default:
      return 'bg-slate-800 text-slate-300 border border-slate-700';
  }
}
</script>
