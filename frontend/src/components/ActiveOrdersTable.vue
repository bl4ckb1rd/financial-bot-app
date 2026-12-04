<template>
  <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 shadow-lg flex flex-col">
    <!-- Header with tab switcher & controls -->
    <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-4">
      <div class="flex items-center space-x-6 border-b border-slate-800 pb-2 sm:border-none sm:pb-0">
        <!-- Active Orders Tab -->
        <button
          @click="activeTab = 'orders'"
          class="flex items-center space-x-2 text-xs font-mono uppercase tracking-wider pb-1 transition-colors relative"
          :class="activeTab === 'orders' ? 'text-white font-bold' : 'text-slate-400 hover:text-slate-200'"
        >
          <span>Active Orders</span>
          <span
            class="px-2 py-0.5 rounded-full text-[11px] font-mono border"
            :class="activeTab === 'orders' ? 'bg-cyan-950/80 text-cyan-300 border-cyan-800/60' : 'bg-slate-800 text-slate-400 border-slate-700'"
          >
            {{ store.filteredOrders.length }}
          </span>
          <div
            v-if="activeTab === 'orders'"
            class="absolute bottom-0 left-0 right-0 h-0.5 bg-cyan-400 -mb-1 sm:-mb-2"
          ></div>
        </button>

        <!-- Trade History Tab -->
        <button
          @click="activeTab = 'trades'"
          class="flex items-center space-x-2 text-xs font-mono uppercase tracking-wider pb-1 transition-colors relative"
          :class="activeTab === 'trades' ? 'text-white font-bold' : 'text-slate-400 hover:text-slate-200'"
        >
          <span>Trade History</span>
          <span
            class="px-2 py-0.5 rounded-full text-[11px] font-mono border"
            :class="activeTab === 'trades' ? 'bg-emerald-950/80 text-emerald-300 border-emerald-800/60' : 'bg-slate-800 text-slate-400 border-slate-700'"
          >
            {{ store.filteredTrades.length }}
          </span>
          <div
            v-if="activeTab === 'trades'"
            class="absolute bottom-0 left-0 right-0 h-0.5 bg-emerald-400 -mb-1 sm:-mb-2"
          ></div>
        </button>
      </div>

      <!-- Filters & Actions -->
      <div class="flex items-center space-x-3">
        <!-- Symbol filter -->
        <select
          v-model="store.selectedSymbolFilter"
          class="bg-slate-850 border border-slate-700 text-slate-200 text-xs font-mono rounded-lg px-2.5 py-1.5 focus:outline-none focus:border-cyan-500"
        >
          <option value="">
            All Pairs ({{ activeTab === 'orders' ? store.orders.length : store.trades.length }})
          </option>
          <option
            v-for="sym in availableSymbols"
            :key="sym"
            :value="sym"
          >
            {{ sym }}
          </option>
        </select>
      </div>
    </div>

    <!-- Active Orders Table Container -->
    <div v-if="activeTab === 'orders'" class="overflow-x-auto">
      <table class="w-full text-left text-xs font-mono">
        <thead class="bg-slate-850/80 text-slate-400 uppercase text-[10px] tracking-wider border-y border-slate-800">
          <tr>
            <th class="py-2.5 px-3">Pair</th>
            <th class="py-2.5 px-3">Side</th>
            <th class="py-2.5 px-3">Order Price</th>
            <th class="py-2.5 px-3">Amount</th>
            <th class="py-2.5 px-3">Total Notional</th>
            <th class="py-2.5 px-3">Filled</th>
            <th class="py-2.5 px-3 text-right">Action</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-800/60">
          <tr
            v-for="order in store.filteredOrders"
            :key="order.id"
            class="hover:bg-slate-850/50 transition-colors"
          >
            <td class="py-3 px-3 font-bold text-white">
              {{ order.symbol }}
            </td>
            <td class="py-3 px-3">
              <span
                class="px-2 py-0.5 rounded text-[10px] font-bold uppercase tracking-wider"
                :class="order.side.toLowerCase() === 'buy' ? 'bg-emerald-950/80 text-emerald-400 border border-emerald-800/50' : 'bg-rose-950/80 text-rose-400 border border-rose-800/50'"
              >
                {{ order.side }}
              </span>
            </td>
            <td class="py-3 px-3 font-medium text-slate-200">
              ${{ formatNum(order.price) }}
            </td>
            <td class="py-3 px-3 text-slate-300">
              {{ formatAmount(order.amount) }}
            </td>
            <td class="py-3 px-3 font-medium text-cyan-300">
              ${{ calculateNotional(order.price, order.amount) }}
            </td>
            <td class="py-3 px-3">
              <div class="w-24 bg-slate-800 rounded-full h-1.5 overflow-hidden">
                <div
                  class="bg-cyan-500 h-1.5 rounded-full"
                  :style="{ width: `${calculateFilledPct(order)}%` }"
                ></div>
              </div>
            </td>
            <td class="py-3 px-3 text-right">
              <button
                @click="handleCancel(order.id, order.symbol)"
                :disabled="cancelingId === order.id"
                class="px-2.5 py-1 text-[11px] font-mono rounded border border-rose-800/40 bg-rose-950/30 text-rose-400 hover:bg-rose-900/50 hover:text-white transition disabled:opacity-50"
              >
                {{ cancelingId === order.id ? 'Canceling...' : 'Cancel' }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>

      <!-- Empty State -->
      <div
        v-if="store.filteredOrders.length === 0"
        class="py-12 flex flex-col items-center justify-center text-center px-4"
      >
        <div class="w-12 h-12 rounded-full bg-slate-850 border border-slate-750 flex items-center justify-center text-slate-500 mb-3">
          <Inbox class="w-6 h-6" />
        </div>
        <h4 class="text-sm font-semibold text-slate-300 font-mono">No Active Orders</h4>
        <p class="text-xs text-slate-500 max-w-sm mt-1">
          {{ store.isRunning ? 'Grid engine is scanning market order books to deploy optimal rungs.' : 'Trading engine is paused. Click START BOT in the command center to deploy grid orders.' }}
        </p>
      </div>
    </div>

    <!-- Trade History Table Container -->
    <div v-else class="overflow-x-auto">
      <table class="w-full text-left text-xs font-mono">
        <thead class="bg-slate-850/80 text-slate-400 uppercase text-[10px] tracking-wider border-y border-slate-800">
          <tr>
            <th class="py-2.5 px-3">Timestamp</th>
            <th class="py-2.5 px-3">Pair</th>
            <th class="py-2.5 px-3">Buy Price</th>
            <th class="py-2.5 px-3">Sell Price</th>
            <th class="py-2.5 px-3">Amount</th>
            <th class="py-2.5 px-3">Fee</th>
            <th class="py-2.5 px-3 text-right">Profit / PnL</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-800/60">
          <tr
            v-for="(trade, idx) in store.filteredTrades"
            :key="idx"
            class="hover:bg-slate-850/50 transition-colors"
          >
            <td class="py-3 px-3 text-slate-400 text-[11px]">
              {{ formatTimestamp(trade.timestamp) }}
            </td>
            <td class="py-3 px-3 font-bold text-white">
              {{ trade.symbol }}
            </td>
            <td class="py-3 px-3 text-slate-300">
              ${{ formatNum(trade.buy_price) }}
            </td>
            <td class="py-3 px-3 text-slate-300">
              ${{ formatNum(trade.sell_price) }}
            </td>
            <td class="py-3 px-3 text-slate-300">
              {{ formatAmount(trade.amount) }}
            </td>
            <td class="py-3 px-3 text-slate-400">
              ${{ formatNum(trade.fee) }}
            </td>
            <td class="py-3 px-3 text-right">
              <span
                class="px-2 py-0.5 rounded text-[11px] font-bold"
                :class="parseFloat(trade.pnl || '0') >= 0 ? 'bg-emerald-950/80 text-emerald-400 border border-emerald-800/50' : 'bg-rose-950/80 text-rose-400 border border-rose-800/50'"
              >
                {{ parseFloat(trade.pnl || '0') >= 0 ? '+' : '' }}${{ formatNum(trade.pnl) }}
              </span>
            </td>
          </tr>
        </tbody>
      </table>

      <!-- Empty State -->
      <div
        v-if="store.filteredTrades.length === 0"
        class="py-12 flex flex-col items-center justify-center text-center px-4"
      >
        <div class="w-12 h-12 rounded-full bg-slate-850 border border-slate-750 flex items-center justify-center text-slate-500 mb-3">
          <TrendingUp class="w-6 h-6 text-emerald-500/60" />
        </div>
        <h4 class="text-sm font-semibold text-slate-300 font-mono">No Trade History Yet</h4>
        <p class="text-xs text-slate-500 max-w-sm mt-1">
          Once buy and sell limit rungs execute a completed round, profitable trades will be recorded and displayed here.
        </p>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed } from 'vue';
import { Inbox, TrendingUp } from 'lucide-vue-next';
import { useBotStore } from '../stores/bot';
import type { Order } from '../types';

const store = useBotStore();
const activeTab = ref<'orders' | 'trades'>('orders');
const cancelingId = ref<string | null>(null);

const availableSymbols = computed(() => {
  const set = new Set<string>();
  if (activeTab.value === 'orders') {
    store.orders.forEach((o) => set.add(o.symbol));
  } else {
    store.trades.forEach((t) => set.add(t.symbol));
  }
  return Array.from(set);
});

function formatNum(val: string) {
  const num = parseFloat(val || '0');
  if (num >= 1000) return num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (num >= 1) return num.toFixed(2);
  return num.toFixed(4);
}

function formatAmount(val: string) {
  const num = parseFloat(val || '0');
  return num.toFixed(4);
}

function calculateNotional(price: string, amount: string) {
  const p = parseFloat(price || '0');
  const a = parseFloat(amount || '0');
  return (p * a).toFixed(2);
}

function calculateFilledPct(order: Order) {
  const filled = parseFloat(order.filled || '0');
  const amount = parseFloat(order.amount || '0');
  if (amount <= 0) return 0;
  return Math.min(100, (filled / amount) * 100);
}

function formatTimestamp(t: string) {
  if (!t) return '';
  if (/^\d{1,2}:\d{2}(:\d{2})?$/.test(t)) return t;
  try {
    const d = new Date(t);
    if (!isNaN(d.getTime())) {
      return d.toLocaleDateString([], { month: 'short', day: 'numeric' }) + ' ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }
  } catch {}
  return t;
}

async function handleCancel(orderId: string, symbol: string) {
  cancelingId.value = orderId;
  try {
    await store.cancelOrder(orderId, symbol);
  } catch (err) {
    alert(`Failed to cancel order: ${err instanceof Error ? err.message : 'Unknown'}`);
  } finally {
    cancelingId.value = null;
  }
}
</script>
