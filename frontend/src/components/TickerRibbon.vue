<template>
  <div class="relative">
    <div class="flex items-center space-x-3 overflow-x-auto pb-2 scrollbar-thin scrollbar-thumb-slate-800 scrollbar-track-transparent">
      <div
        v-for="t in store.tickers"
        :key="t.symbol"
        @click="toggleSymbolFilter(t.symbol)"
        class="flex-shrink-0 cursor-pointer p-3 rounded-lg border transition-all duration-150 min-w-[200px]"
        :class="[
          store.selectedSymbolFilter === t.symbol
            ? 'bg-slate-800/90 border-cyan-500 shadow-lg shadow-cyan-950/40 ring-1 ring-cyan-500'
            : 'bg-slate-900/80 border-slate-800 hover:border-slate-700 hover:bg-slate-850'
        ]"
      >
        <div class="flex items-center justify-between">
          <div class="flex items-center space-x-2">
            <span class="font-bold text-sm text-white font-mono">{{ t.symbol }}</span>
            <span
              v-if="store.topRankedCoin?.symbol === t.symbol"
              class="px-1.5 py-0.5 rounded text-[10px] font-bold font-mono bg-cyan-950 text-cyan-400 border border-cyan-700/60 uppercase"
              title="Top ranked asset by AI evaluation"
            >
              #1 AI Pick
            </span>
          </div>
          <span
            class="text-xs font-mono font-medium px-1.5 py-0.5 rounded"
            :class="isPriceUp(t.price_change_24h_pct) ? 'bg-emerald-950/60 text-emerald-400' : 'bg-rose-950/60 text-rose-400'"
          >
            {{ formatPct(t.price_change_24h_pct) }}
          </span>
        </div>

        <div class="mt-2 flex items-baseline justify-between">
          <span class="text-base font-bold font-mono text-white">
            ${{ formatPrice(t.last) }}
          </span>
          <span class="text-[11px] font-mono text-slate-400">
            Vol: ${{ formatVol(t.volume_24h_usd) }}
          </span>
        </div>
      </div>

      <!-- Quick reset filter button if filter active -->
      <button
        v-if="store.selectedSymbolFilter"
        @click="store.selectedSymbolFilter = ''"
        class="flex-shrink-0 px-3 py-2 rounded-lg border border-slate-700 text-xs font-mono text-cyan-400 hover:text-white bg-slate-850 hover:bg-slate-800 transition"
      >
        Clear filter (Show All)
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useBotStore } from '../stores/bot';

const store = useBotStore();

function toggleSymbolFilter(symbol: string) {
  if (store.selectedSymbolFilter === symbol) {
    store.selectedSymbolFilter = '';
  } else {
    store.selectedSymbolFilter = symbol;
  }
}

function isPriceUp(val: string) {
  return parseFloat(val || '0') >= 0;
}

function formatPct(val: string) {
  const num = parseFloat(val || '0');
  const sign = num > 0 ? '+' : '';
  return `${sign}${num.toFixed(2)}%`;
}

function formatPrice(val: string) {
  const num = parseFloat(val || '0');
  if (num >= 1000) return num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (num >= 1) return num.toFixed(2);
  return num.toFixed(4);
}

function formatVol(val: string) {
  const num = parseFloat(val || '0');
  if (num >= 1_000_000_000) return `${(num / 1_000_000_000).toFixed(1)}B`;
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(1)}M`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K`;
  return num.toFixed(0);
}
</script>
