<template>
  <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col">
    <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-5">
      <div>
        <h3 class="text-sm font-bold text-white uppercase tracking-wider font-mono">Capital Allocation</h3>
        <p class="text-xs text-slate-400">Configure capital distribution strategy across candidate assets</p>
      </div>

      <!-- Mode selector pills -->
      <div class="inline-flex rounded-lg bg-slate-850 p-1 border border-slate-800">
        <button
          v-for="mode in modes"
          :key="mode.id"
          @click="selectMode(mode.id)"
          type="button"
          class="px-3 py-1 text-xs font-mono font-medium rounded-md transition-all capitalize"
          :class="[
            currentMode === mode.id
              ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/40 shadow-sm'
              : 'text-slate-400 hover:text-white'
          ]"
        >
          {{ mode.label }}
        </button>
      </div>
    </div>

    <!-- Allocations List -->
    <div class="space-y-4">
      <div
        v-for="alloc in store.allocations"
        :key="alloc.symbol"
        class="bg-slate-850/60 border border-slate-800 p-3.5 rounded-lg flex flex-col sm:flex-row sm:items-center justify-between gap-3"
      >
        <div class="flex items-center space-x-3">
          <div class="w-8 h-8 rounded-lg bg-slate-800 flex items-center justify-center font-bold text-xs font-mono text-cyan-400 border border-slate-700">
            {{ alloc.symbol.split('/')[0] }}
          </div>
          <div>
            <div class="flex items-center space-x-2">
              <span class="font-bold text-sm text-white font-mono">{{ alloc.symbol }}</span>
              <span
                class="text-[10px] font-mono px-1.5 py-0.2 rounded"
                :class="alloc.is_active ? 'bg-emerald-950 text-emerald-400' : 'bg-slate-800 text-slate-500'"
              >
                {{ alloc.is_active ? 'ACTIVE' : 'IDLE' }}
              </span>
            </div>
            <div class="text-xs text-slate-400 font-mono mt-0.5">
              Allocated: <span class="text-white font-semibold">${{ parseFloat(alloc.allocated_usd || '0').toFixed(2) }}</span>
            </div>
          </div>
        </div>

        <!-- Manual Budget Adjustment Input (Visible in Hybrid and Manual) -->
        <div v-if="currentMode !== 'autonomous'" class="flex items-center space-x-2">
          <div class="relative">
            <span class="absolute inset-y-0 left-0 pl-2 flex items-center pointer-events-none text-slate-500 text-xs font-mono">$</span>
            <input
              type="number"
              min="0"
              step="5"
              :value="manualInputs[alloc.symbol] ?? (alloc.manual_amount || '')"
              @input="onInputChange(alloc.symbol, ($event.target as HTMLInputElement).value)"
              placeholder="Auto"
              class="w-24 pl-5 pr-2 py-1 text-xs font-mono bg-slate-900 border border-slate-700 rounded text-white focus:outline-none focus:border-cyan-500"
            />
          </div>
          <button
            @click="applyAllocation(alloc.symbol)"
            :disabled="store.loading.action"
            class="px-2.5 py-1 text-xs font-mono bg-cyan-600 hover:bg-cyan-500 text-white rounded transition disabled:opacity-50"
          >
            Apply
          </button>
        </div>

        <div v-else class="text-right">
          <span class="text-xs font-mono text-cyan-400 font-semibold">Autonomous AI</span>
          <p class="text-[10px] text-slate-500 font-mono">Dynamic weights</p>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed } from 'vue';
import { useBotStore } from '../stores/bot';

const store = useBotStore();

const modes = [
  { id: 'autonomous', label: 'Autonomous' },
  { id: 'hybrid', label: 'Hybrid' },
  { id: 'manual', label: 'Manual' },
];

const manualInputs = ref<Record<string, string>>({});

const currentMode = computed(() => {
  return store.config?.allocation_mode || store.evaluations?.mode || 'hybrid';
});

async function selectMode(mode: string) {
  try {
    await store.updateAllocation({ mode });
  } catch (err) {
    alert(`Failed to change mode: ${err instanceof Error ? err.message : 'Unknown'}`);
  }
}

function onInputChange(symbol: string, val: string) {
  manualInputs.value[symbol] = val;
}

async function applyAllocation(symbol: string) {
  const val = manualInputs.value[symbol];
  const num = val ? parseFloat(val) : null;
  try {
    await store.updateAllocation({
      symbol,
      manual_amount_usd: num,
    });
  } catch (err) {
    alert(`Failed to set allocation: ${err instanceof Error ? err.message : 'Unknown'}`);
  }
}
</script>
