<template>
  <div class="min-h-screen bg-slate-950 text-slate-100 flex flex-col font-sans">
    <!-- Top Navigation Header -->
    <Navbar />

    <!-- Main Dashboard Container -->
    <main class="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      <!-- Error Notification Banner if any -->
      <div
        v-if="store.error"
        class="p-4 rounded-xl bg-rose-950/80 border border-rose-800 text-rose-200 text-xs font-mono flex items-center justify-between shadow-lg"
      >
        <div class="flex items-center space-x-2">
          <AlertTriangle class="w-4 h-4 text-rose-400 flex-shrink-0" />
          <span>{{ store.error }}</span>
        </div>
        <button
          @click="store.error = null"
          class="text-rose-400 hover:text-white text-xs underline font-sans ml-4"
        >
          Dismiss
        </button>
      </div>

      <!-- Live Ticker Ribbon -->
      <TickerRibbon />

      <!-- Master Command Center (Executive KPIs & Bot Controls) -->
      <CommandCenter />

      <!-- Investment Charts (Allocation & Equity Curve) -->
      <InvestmentCharts />

      <!-- Main Operational Grid (Orders, Allocation, Market Intelligence, Sentiment) -->
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <!-- Left: Active Orders & Capital Allocations (7 cols) -->
        <div class="lg:col-span-7 space-y-6">
          <ActiveOrdersTable />
          <CapitalAllocationCard />
        </div>

        <!-- Right: Market Intelligence & Macro Sentiment (5 cols) -->
        <div class="lg:col-span-5 space-y-6">
          <MarketIntelligenceCard />
          <MacroSentimentCard />
        </div>
      </div>
    </main>

    <!-- Footer -->
    <footer class="border-t border-slate-800/80 bg-slate-900/40 py-4 mt-8">
      <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 flex flex-col sm:flex-row items-center justify-between text-xs text-slate-500 font-mono gap-2">
        <div class="flex items-center space-x-2">
          <span>ANTIGRAVITY QUANT ENGINE</span>
          <span>•</span>
          <span>FastAPI Headless API</span>
          <span>•</span>
          <span>Vue 3 SPA</span>
        </div>
        <div>
          Last heartbeat: {{ store.botState?.last_heartbeat || 'Syncing...' }}
        </div>
      </div>
    </footer>

    <!-- Runtime Dynamic Configuration Modal -->
    <SettingsModal />

    <!-- LLM Token & Cost Tracking Modal -->
    <TokenUsageModal />
  </div>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue';
import { AlertTriangle } from 'lucide-vue-next';
import { useBotStore } from './stores/bot';

import Navbar from './components/Navbar.vue';
import TickerRibbon from './components/TickerRibbon.vue';
import CommandCenter from './components/CommandCenter.vue';
import InvestmentCharts from './components/InvestmentCharts.vue';
import ActiveOrdersTable from './components/ActiveOrdersTable.vue';
import CapitalAllocationCard from './components/CapitalAllocationCard.vue';
import MarketIntelligenceCard from './components/MarketIntelligenceCard.vue';
import MacroSentimentCard from './components/MacroSentimentCard.vue';
import SettingsModal from './components/SettingsModal.vue';
import TokenUsageModal from './components/TokenUsageModal.vue';

const store = useBotStore();

onMounted(async () => {
  await store.fetchInitialData();
  const pollSec = store.config?.poll_interval_seconds ?? 5;
  store.startPolling(pollSec);
});

onUnmounted(() => {
  store.stopPolling();
});
</script>
