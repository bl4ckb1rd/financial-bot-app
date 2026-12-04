<template>
  <div
    v-if="store.isConfigModalOpen"
    class="fixed inset-0 z-50 overflow-y-auto bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-4"
  >
    <div
      class="bg-slate-900 border border-slate-700/80 rounded-2xl max-w-2xl w-full shadow-2xl overflow-hidden animate-in fade-in zoom-in-95 duration-150"
    >
      <!-- Modal Header -->
      <div class="px-6 py-4 border-b border-slate-800 flex items-center justify-between">
        <div class="flex items-center space-x-2">
          <Sliders class="w-5 h-5 text-cyan-400" />
          <h3 class="text-base font-bold text-white font-mono">Dynamic Engine Configuration</h3>
        </div>
        <button
          @click="store.isConfigModalOpen = false"
          class="text-slate-400 hover:text-white transition"
        >
          <X class="w-5 h-5" />
        </button>
      </div>

      <!-- Modal Body -->
      <form @submit.prevent="handleSave" class="p-6 space-y-5 max-h-[75vh] overflow-y-auto">
        <!-- AI Test & Benchmark Mode Card -->
        <div class="bg-gradient-to-r from-purple-950/40 via-cyan-950/30 to-slate-900 border border-purple-500/40 p-4 rounded-xl flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 shadow-lg shadow-purple-950/20">
          <div class="space-y-1">
            <div class="flex items-center space-x-2">
              <Sparkles class="w-4 h-4 text-purple-400" />
              <span class="text-xs font-mono font-bold text-white uppercase tracking-wider">
                AI Test & Benchmark Mode
              </span>
              <span
                v-if="store.isTestMode"
                class="text-[9px] px-1.5 py-0.5 rounded font-mono font-bold bg-purple-500/20 text-purple-300 border border-purple-500/30"
              >
                ACTIVE
              </span>
            </div>
            <p class="text-[11px] text-slate-300 font-mono leading-relaxed">
              Launch an automated simulation test with a randomized budget ($100–$500 USD). The LLM autonomously analyzes live market data, selects the best crypto portfolio, and deploys simulated grids to benchmark performance.
            </p>
          </div>
          <button
            type="button"
            @click="handleLaunchTestMode"
            :disabled="isLaunchingTestMode"
            class="whitespace-nowrap px-4 py-2 rounded-lg text-xs font-mono font-bold text-white bg-gradient-to-r from-purple-600 to-cyan-600 hover:from-purple-500 hover:to-cyan-500 shadow-lg shadow-purple-950/40 transition flex items-center space-x-1.5 cursor-pointer disabled:opacity-50"
          >
            <Sparkles class="w-3.5 h-3.5" :class="{ 'animate-spin': isLaunchingTestMode }" />
            <span>{{ isLaunchingTestMode ? 'Starting Test...' : 'Launch AI Test Mode' }}</span>
          </button>
        </div>

        <!-- Balance & Capital Controls -->
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label class="block text-xs font-mono text-slate-300 font-semibold mb-1">
              Max Capital Budget ($ USD)
            </label>
            <input
              v-model="form.max_capital_usd"
              type="number"
              step="10"
              placeholder="Leave empty for unlimited"
              class="w-full bg-slate-850 border border-slate-700 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-cyan-500"
            />
            <p class="text-[11px] text-slate-500 font-mono mt-1">Cap total capital traded by the bot</p>
          </div>

          <div>
            <label class="block text-xs font-mono text-slate-300 font-semibold mb-1">
              Min Allocation Per Coin ($ USD)
            </label>
            <input
              v-model="form.min_coin_allocation_usd"
              type="number"
              step="5"
              min="5"
              class="w-full bg-slate-850 border border-slate-700 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-cyan-500"
            />
            <p class="text-[11px] text-slate-500 font-mono mt-1">Must meet exchange min notional</p>
          </div>
        </div>

        <!-- Real Balance & Asset Discovery Toggles -->
        <div class="bg-slate-850/60 border border-slate-800 p-4 rounded-xl space-y-3">
          <label class="flex items-center justify-between cursor-pointer">
            <div>
              <span class="text-xs font-mono font-semibold text-white">Use Real Exchange Balances</span>
              <p class="text-[11px] text-slate-400 font-mono">Query live Binance wallet balances rather than static budget</p>
            </div>
            <input
              type="checkbox"
              v-model="form.use_real_balance"
              class="w-4 h-4 rounded text-cyan-500 bg-slate-800 border-slate-700 focus:ring-cyan-500"
            />
          </label>

          <label class="flex items-center justify-between cursor-pointer border-t border-slate-800 pt-3">
            <div>
              <span class="text-xs font-mono font-semibold text-white">Auto-Discover Non-Zero Wallet Assets</span>
              <p class="text-[11px] text-slate-400 font-mono">Automatically activate spot grid for any coin held in account</p>
            </div>
            <input
              type="checkbox"
              v-model="form.auto_discover_balance_assets"
              class="w-4 h-4 rounded text-cyan-500 bg-slate-800 border-slate-700 focus:ring-cyan-500"
            />
          </label>
        </div>

        <!-- Grid Engine Parameters -->
        <div class="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div>
            <label class="block text-xs font-mono text-slate-300 font-semibold mb-1">
              Max Active Coins
            </label>
            <input
              v-model.number="form.max_active_coins"
              type="number"
              min="1"
              max="10"
              class="w-full bg-slate-850 border border-slate-700 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-cyan-500"
            />
          </div>

          <div>
            <label class="block text-xs font-mono text-slate-300 font-semibold mb-1">
              Grid Rungs (Levels)
            </label>
            <input
              v-model.number="form.grid_num_levels"
              type="number"
              min="2"
              max="20"
              class="w-full bg-slate-850 border border-slate-700 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-cyan-500"
            />
          </div>

          <div>
            <label class="block text-xs font-mono text-slate-300 font-semibold mb-1">
              Grid Spread (%)
            </label>
            <input
              v-model="form.dynamic_grid_spread_pct"
              type="number"
              step="0.01"
              min="0.005"
              max="0.5"
              class="w-full bg-slate-850 border border-slate-700 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-cyan-500"
            />
          </div>
        </div>

        <!-- Strategy Mode & Poll Interval -->
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label class="block text-xs font-mono text-slate-300 font-semibold mb-1">
              Capital Allocation Mode
            </label>
            <select
              v-model="form.allocation_mode"
              class="w-full bg-slate-850 border border-slate-700 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-cyan-500"
            >
              <option value="autonomous">Autonomous (Fully AI-driven weights)</option>
              <option value="hybrid">Hybrid (Custom overrides + AI)</option>
              <option value="manual">Manual (Strict user allocation)</option>
            </select>
          </div>

          <div>
            <label class="block text-xs font-mono text-slate-300 font-semibold mb-1">
              Engine Heartbeat (Seconds)
            </label>
            <input
              v-model.number="form.poll_interval_seconds"
              type="number"
              min="1"
              max="60"
              class="w-full bg-slate-850 border border-slate-700 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-cyan-500"
            />
          </div>
        </div>

        <!-- Monitored Trading Pairs -->
        <div>
          <label class="block text-xs font-mono text-slate-300 font-semibold mb-1">
            Candidate Trading Pairs (Comma-separated)
          </label>
          <input
            v-model="symbolsText"
            type="text"
            placeholder="LTC/USDT, BTC/USDT, ETH/USDT, SOL/USDT"
            class="w-full bg-slate-850 border border-slate-700 rounded-lg px-3 py-2 text-xs font-mono text-white focus:outline-none focus:border-cyan-500"
          />
          <p class="text-[11px] text-slate-500 font-mono mt-1">Symbols eligible for autonomous ranking and trading</p>
        </div>

        <!-- Modal Footer -->
        <div class="pt-4 border-t border-slate-800 flex items-center justify-end space-x-3">
          <button
            type="button"
            @click="store.isConfigModalOpen = false"
            class="px-4 py-2 rounded-lg border border-slate-700 text-xs font-mono text-slate-300 hover:text-white bg-slate-800 transition"
          >
            Cancel
          </button>
          <button
            type="submit"
            :disabled="store.loading.savingConfig"
            class="px-5 py-2 rounded-lg text-xs font-mono font-bold bg-cyan-600 hover:bg-cyan-500 text-white shadow-lg shadow-cyan-950/40 transition disabled:opacity-50"
          >
            {{ store.loading.savingConfig ? 'Saving...' : 'Save Configuration' }}
          </button>
        </div>
      </form>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue';
import { Sliders, X, Sparkles } from 'lucide-vue-next';
import { useBotStore } from '../stores/bot';
import type { DynamicConfig } from '../types';

const store = useBotStore();
const isLaunchingTestMode = ref(false);

const form = ref<DynamicConfig>({
  max_capital_usd: null,
  use_real_balance: true,
  auto_discover_balance_assets: true,
  custom_symbols: ['LTC/USDT', 'BTC/USDT', 'ETH/USDT', 'SOL/USDT'],
  max_active_coins: 2,
  min_coin_allocation_usd: '25.00',
  grid_num_levels: 5,
  dynamic_grid_spread_pct: '0.05',
  allocation_mode: 'hybrid',
  poll_interval_seconds: 5,
});

const symbolsText = ref('');

watch(
  () => store.config,
  (cfg) => {
    if (cfg) {
      form.value = { ...cfg };
      symbolsText.value = cfg.custom_symbols ? cfg.custom_symbols.join(', ') : '';
    }
  },
  { immediate: true }
);

async function handleSave() {
  try {
    const rawSymbols = symbolsText.value
      .split(',')
      .map((s) => s.trim().toUpperCase())
      .filter((s) => s.length > 0);

    const payload: DynamicConfig = {
      ...form.value,
      max_capital_usd: form.value.max_capital_usd ? String(form.value.max_capital_usd) : null,
      custom_symbols: rawSymbols.length > 0 ? rawSymbols : form.value.custom_symbols,
      min_coin_allocation_usd: String(form.value.min_coin_allocation_usd),
      dynamic_grid_spread_pct: String(form.value.dynamic_grid_spread_pct),
    };

    await store.saveConfig(payload);
  } catch (err) {
    alert(`Failed to save config: ${err instanceof Error ? err.message : 'Unknown error'}`);
  }
}

async function handleLaunchTestMode() {
  if (
    !confirm(
      'Launch AI Test & Benchmark Mode?\n\n' +
      '• Picks a random budget between $100 and $500 USD\n' +
      '• LLM autonomously evaluates live market data and selects top cryptos\n' +
      '• Simulates grid orders against real live Binance market prices\n' +
      '• Resets performance baseline to this test budget'
    )
  ) {
    return;
  }

  isLaunchingTestMode.value = true;
  try {
    await store.startTestMode();
    store.isConfigModalOpen = false;
  } catch (err) {
    alert(`Failed to launch AI test mode: ${err instanceof Error ? err.message : 'Unknown error'}`);
  } finally {
    isLaunchingTestMode.value = false;
  }
}
</script>
