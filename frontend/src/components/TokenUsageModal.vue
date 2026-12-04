<template>
  <div
    v-if="store.isTokenModalOpen"
    class="fixed inset-0 z-50 overflow-y-auto bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-3 sm:p-4"
    @click.self="store.isTokenModalOpen = false"
  >
    <div
      class="bg-slate-900 border border-slate-700/80 rounded-2xl max-w-5xl w-full shadow-2xl overflow-hidden animate-in fade-in zoom-in-95 duration-150 flex flex-col max-h-[90vh]"
    >
      <!-- Header -->
      <div class="px-6 py-4 border-b border-slate-800 flex items-center justify-between bg-slate-900/90 flex-shrink-0">
        <div class="flex items-center space-x-3">
          <div class="w-8 h-8 rounded-lg bg-gradient-to-br from-indigo-500 to-purple-600 flex items-center justify-center shadow-lg shadow-indigo-500/20 text-white">
            <Cpu class="w-4 h-4" />
          </div>
          <div>
            <div class="flex items-center space-x-2">
              <h3 class="text-base font-bold text-white font-mono">LLM Token & Cost Tracking</h3>
              <span class="text-[10px] px-2 py-0.5 rounded-full bg-indigo-500/10 border border-indigo-500/30 text-indigo-300 font-mono font-medium">
                OpenAI Analytics
              </span>
            </div>
            <p class="text-[11px] text-slate-400 font-mono">
              Audit prompt & completion tokens, financial expenditure, and execution history
            </p>
          </div>
        </div>
        <button
          @click="store.isTokenModalOpen = false"
          class="text-slate-400 hover:text-white transition p-1 rounded-lg hover:bg-slate-800 cursor-pointer"
        >
          <X class="w-5 h-5" />
        </button>
      </div>

      <!-- Scrollable Body -->
      <div class="p-6 space-y-6 overflow-y-auto flex-1 font-mono text-xs">
        <!-- Multi-Timeframe KPI Cards (Day, Week, Month, All-Time) -->
        <div class="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
          <!-- Today -->
          <div class="p-3.5 rounded-xl bg-slate-800/60 border border-slate-700/70 relative overflow-hidden">
            <div class="flex items-center justify-between text-slate-400 mb-1">
              <span class="text-[10px] uppercase font-bold tracking-wider">Today</span>
              <Calendar class="w-3.5 h-3.5 text-cyan-400" />
            </div>
            <div class="text-lg font-black text-cyan-300">
              {{ formatCost(summary?.today.cost_usd) }}
            </div>
            <div class="flex items-center justify-between text-[11px] text-slate-400 mt-1">
              <span>{{ formatNumber(summary?.today.total_tokens) }} tokens</span>
              <span class="text-slate-500">{{ summary?.today.request_count || 0 }} calls</span>
            </div>
          </div>

          <!-- This Week -->
          <div class="p-3.5 rounded-xl bg-slate-800/60 border border-slate-700/70 relative overflow-hidden">
            <div class="flex items-center justify-between text-slate-400 mb-1">
              <span class="text-[10px] uppercase font-bold tracking-wider">This Week (7d)</span>
              <Calendar class="w-3.5 h-3.5 text-indigo-400" />
            </div>
            <div class="text-lg font-black text-indigo-300">
              {{ formatCost(summary?.this_week.cost_usd) }}
            </div>
            <div class="flex items-center justify-between text-[11px] text-slate-400 mt-1">
              <span>{{ formatNumber(summary?.this_week.total_tokens) }} tokens</span>
              <span class="text-slate-500">{{ summary?.this_week.request_count || 0 }} calls</span>
            </div>
          </div>

          <!-- This Month -->
          <div class="p-3.5 rounded-xl bg-slate-800/60 border border-slate-700/70 relative overflow-hidden">
            <div class="flex items-center justify-between text-slate-400 mb-1">
              <span class="text-[10px] uppercase font-bold tracking-wider">This Month (30d)</span>
              <Calendar class="w-3.5 h-3.5 text-purple-400" />
            </div>
            <div class="text-lg font-black text-purple-300">
              {{ formatCost(summary?.this_month.cost_usd) }}
            </div>
            <div class="flex items-center justify-between text-[11px] text-slate-400 mt-1">
              <span>{{ formatNumber(summary?.this_month.total_tokens) }} tokens</span>
              <span class="text-slate-500">{{ summary?.this_month.request_count || 0 }} calls</span>
            </div>
          </div>

          <!-- All Time -->
          <div class="p-3.5 rounded-xl bg-slate-800/60 border border-slate-700/70 relative overflow-hidden">
            <div class="flex items-center justify-between text-slate-400 mb-1">
              <span class="text-[10px] uppercase font-bold tracking-wider">All Time</span>
              <Coins class="w-3.5 h-3.5 text-emerald-400" />
            </div>
            <div class="text-lg font-black text-emerald-300">
              {{ formatCost(summary?.all_time.cost_usd) }}
            </div>
            <div class="flex items-center justify-between text-[11px] text-slate-400 mt-1">
              <span>{{ formatNumber(summary?.all_time.total_tokens) }} tokens</span>
              <span class="text-slate-500">{{ summary?.all_time.request_count || 0 }} calls</span>
            </div>
          </div>
        </div>

        <!-- Navigation Tabs (Detailed Messages vs Grouped Summaries) -->
        <div class="flex items-center justify-between border-b border-slate-800 pb-2">
          <div class="flex items-center space-x-2">
            <button
              @click="activeTab = 'detail'"
              class="px-3 py-1.5 rounded-lg text-xs font-bold transition flex items-center space-x-1.5 cursor-pointer"
              :class="activeTab === 'detail' ? 'bg-indigo-600/30 text-indigo-300 border border-indigo-500/40' : 'text-slate-400 hover:text-white'"
            >
              <ListFilter class="w-3.5 h-3.5" />
              <span>Message History Log</span>
            </button>
            <button
              @click="activeTab = 'grouped'"
              class="px-3 py-1.5 rounded-lg text-xs font-bold transition flex items-center space-x-1.5 cursor-pointer"
              :class="activeTab === 'grouped' ? 'bg-indigo-600/30 text-indigo-300 border border-indigo-500/40' : 'text-slate-400 hover:text-white'"
            >
              <Layers class="w-3.5 h-3.5" />
              <span>Grouped Aggregates</span>
            </button>
          </div>

          <button
            @click="refreshData"
            :disabled="loading"
            class="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white border border-slate-700 transition flex items-center space-x-1 cursor-pointer disabled:opacity-50"
            title="Refresh Token History"
          >
            <RefreshCw class="w-3 h-3" :class="{ 'animate-spin': loading }" />
            <span>Refresh</span>
          </button>
        </div>

        <!-- TAB 1: Detailed Message-by-Message Logs with Filters -->
        <div v-if="activeTab === 'detail'" class="space-y-4">
          <!-- Filters Toolbar -->
          <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 p-3 rounded-xl bg-slate-800/40 border border-slate-800">
            <!-- Filter by Service / Caller -->
            <div>
              <label class="block text-[10px] text-slate-400 font-semibold mb-1 uppercase tracking-wider">
                Service Purpose
              </label>
              <select
                v-model="filters.caller"
                @change="fetchHistory"
                class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-indigo-500"
              >
                <option value="">All Services</option>
                <option value="macro_sentiment">Macro Sentiment (News)</option>
                <option value="market_intelligence">Market Intelligence (Ranking)</option>
              </select>
            </div>

            <!-- Filter by Model -->
            <div>
              <label class="block text-[10px] text-slate-400 font-semibold mb-1 uppercase tracking-wider">
                LLM Model
              </label>
              <select
                v-model="filters.model"
                @change="fetchHistory"
                class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-indigo-500"
              >
                <option value="">All Models</option>
                <option value="gpt-4o-mini">gpt-4o-mini</option>
                <option value="gpt-4o">gpt-4o</option>
                <option value="gpt-3.5-turbo">gpt-3.5-turbo</option>
              </select>
            </div>

            <!-- Preset Window Filter -->
            <div>
              <label class="block text-[10px] text-slate-400 font-semibold mb-1 uppercase tracking-wider">
                Timeframe Filter
              </label>
              <select
                v-model="timeframePreset"
                @change="applyTimeframePreset"
                class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-indigo-500"
              >
                <option value="all">All Time</option>
                <option value="today">Today Only</option>
                <option value="7d">Last 7 Days</option>
                <option value="30d">Last 30 Days</option>
              </select>
            </div>
          </div>

          <!-- History Table -->
          <div class="border border-slate-800 rounded-xl overflow-hidden bg-slate-900/50">
            <div class="overflow-x-auto">
              <table class="w-full text-left border-collapse">
                <thead>
                  <tr class="bg-slate-800/80 border-b border-slate-700/80 text-[10px] uppercase text-slate-400">
                    <th class="py-2.5 px-3 font-semibold">Timestamp</th>
                    <th class="py-2.5 px-3 font-semibold">Purpose</th>
                    <th class="py-2.5 px-3 font-semibold">Model</th>
                    <th class="py-2.5 px-3 font-semibold text-right">Prompt</th>
                    <th class="py-2.5 px-3 font-semibold text-right">Completion</th>
                    <th class="py-2.5 px-3 font-semibold text-right">Total</th>
                    <th class="py-2.5 px-3 font-semibold text-right">Cost ($ USD)</th>
                    <th class="py-2.5 px-3 font-semibold text-center">Preview</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-slate-800/60 text-[11px]">
                  <tr v-if="history.length === 0">
                    <td colspan="8" class="text-center py-8 text-slate-500">
                      No token usage records found matching the active filters.
                    </td>
                  </tr>
                  <template v-for="rec in history" :key="rec.id ?? rec.timestamp">
                    <tr class="hover:bg-slate-800/30 transition">
                      <td class="py-2 px-3 text-slate-300 whitespace-nowrap">
                        {{ formatTimestamp(rec.timestamp) }}
                      </td>
                      <td class="py-2 px-3 whitespace-nowrap">
                        <span
                          class="px-2 py-0.5 rounded text-[10px] font-bold"
                          :class="rec.caller === 'macro_sentiment' ? 'bg-cyan-950/80 text-cyan-300 border border-cyan-800/50' : 'bg-purple-950/80 text-purple-300 border border-purple-800/50'"
                        >
                          {{ rec.caller === 'macro_sentiment' ? 'Sentiment' : 'Ranking' }}
                        </span>
                      </td>
                      <td class="py-2 px-3 text-slate-400 whitespace-nowrap">
                        {{ rec.model }}
                      </td>
                      <td class="py-2 px-3 text-right text-slate-400">
                        {{ formatNumber(rec.prompt_tokens) }}
                      </td>
                      <td class="py-2 px-3 text-right text-slate-400">
                        {{ formatNumber(rec.completion_tokens) }}
                      </td>
                      <td class="py-2 px-3 text-right font-bold text-white">
                        {{ formatNumber(rec.total_tokens) }}
                      </td>
                      <td class="py-2 px-3 text-right font-bold text-emerald-400 whitespace-nowrap">
                        {{ formatCost(rec.cost_usd) }}
                      </td>
                      <td class="py-2 px-3 text-center whitespace-nowrap">
                        <button
                          @click="toggleRowPreview(rec.id)"
                          class="text-indigo-400 hover:text-indigo-300 p-1 hover:bg-slate-800 rounded transition cursor-pointer"
                          title="Toggle Message Preview"
                        >
                          <ChevronDown v-if="expandedRowId !== rec.id" class="w-3.5 h-3.5" />
                          <ChevronUp v-else class="w-3.5 h-3.5" />
                        </button>
                      </td>
                    </tr>
                    <!-- Expandable Prompt/Response Preview Row -->
                    <tr v-if="expandedRowId === rec.id" class="bg-slate-950/70 border-b border-indigo-950/50">
                      <td colspan="8" class="p-3.5 space-y-2">
                        <div v-if="rec.prompt_preview">
                          <span class="text-[10px] text-cyan-400 font-bold uppercase tracking-wider">Prompt Preview:</span>
                          <div class="mt-1 p-2 rounded bg-slate-900 border border-slate-800 text-slate-300 text-[10px] font-mono whitespace-pre-wrap max-h-32 overflow-y-auto">
                            {{ rec.prompt_preview }}
                          </div>
                        </div>
                        <div v-if="rec.response_preview">
                          <span class="text-[10px] text-purple-400 font-bold uppercase tracking-wider">Response Preview:</span>
                          <div class="mt-1 p-2 rounded bg-slate-900 border border-slate-800 text-slate-300 text-[10px] font-mono whitespace-pre-wrap max-h-32 overflow-y-auto">
                            {{ rec.response_preview }}
                          </div>
                        </div>
                      </td>
                    </tr>
                  </template>
                </tbody>
              </table>
            </div>

            <!-- Pagination -->
            <div class="px-4 py-2 bg-slate-800/40 border-t border-slate-800 flex items-center justify-between text-slate-400 text-[11px]">
              <div>
                Showing page {{ pagination.page }} ({{ history.length }} entries)
              </div>
              <div class="flex items-center space-x-2">
                <button
                  @click="prevPage"
                  :disabled="pagination.page <= 1"
                  class="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-30 transition cursor-pointer"
                >
                  Previous
                </button>
                <button
                  @click="nextPage"
                  :disabled="history.length < pagination.limit"
                  class="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-30 transition cursor-pointer"
                >
                  Next
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- TAB 2: Grouped Aggregates (By Day, By Caller, By Model) -->
        <div v-if="activeTab === 'grouped'" class="space-y-4">
          <!-- Group Dimension Switcher -->
          <div class="flex items-center space-x-2">
            <span class="text-[10px] text-slate-400 uppercase font-semibold">Group By:</span>
            <button
              @click="setGroupBy('day')"
              class="px-3 py-1 rounded-lg text-xs font-bold transition cursor-pointer"
              :class="groupByDimension === 'day' ? 'bg-cyan-600/30 text-cyan-300 border border-cyan-500/40' : 'bg-slate-800 text-slate-400 hover:text-white'"
            >
              By Day (Date)
            </button>
            <button
              @click="setGroupBy('caller')"
              class="px-3 py-1 rounded-lg text-xs font-bold transition cursor-pointer"
              :class="groupByDimension === 'caller' ? 'bg-cyan-600/30 text-cyan-300 border border-cyan-500/40' : 'bg-slate-800 text-slate-400 hover:text-white'"
            >
              By Service / Purpose
            </button>
            <button
              @click="setGroupBy('model')"
              class="px-3 py-1 rounded-lg text-xs font-bold transition cursor-pointer"
              :class="groupByDimension === 'model' ? 'bg-cyan-600/30 text-cyan-300 border border-cyan-500/40' : 'bg-slate-800 text-slate-400 hover:text-white'"
            >
              By Model
            </button>
          </div>

          <!-- Grouped Table -->
          <div class="border border-slate-800 rounded-xl overflow-hidden bg-slate-900/50">
            <table class="w-full text-left border-collapse">
              <thead>
                <tr class="bg-slate-800/80 border-b border-slate-700/80 text-[10px] uppercase text-slate-400">
                  <th class="py-2.5 px-3 font-semibold">
                    {{ groupByDimension === 'day' ? 'Date' : groupByDimension === 'caller' ? 'Service / Purpose' : 'Model' }}
                  </th>
                  <th class="py-2.5 px-3 font-semibold text-right">Total Requests</th>
                  <th class="py-2.5 px-3 font-semibold text-right">Prompt Tokens</th>
                  <th class="py-2.5 px-3 font-semibold text-right">Completion Tokens</th>
                  <th class="py-2.5 px-3 font-semibold text-right">Total Tokens</th>
                  <th class="py-2.5 px-3 font-semibold text-right">Total Cost ($ USD)</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-slate-800/60 text-[11px]">
                <tr v-if="breakdown.length === 0">
                  <td colspan="6" class="text-center py-8 text-slate-500">
                    No grouped token records found.
                  </td>
                </tr>
                <tr v-for="item in breakdown" :key="item.group_key" class="hover:bg-slate-800/30 transition">
                  <td class="py-2 px-3 font-bold text-white whitespace-nowrap">
                    {{ item.group_key }}
                  </td>
                  <td class="py-2 px-3 text-right text-slate-400">
                    {{ item.request_count }}
                  </td>
                  <td class="py-2 px-3 text-right text-slate-400">
                    {{ formatNumber(item.prompt_tokens) }}
                  </td>
                  <td class="py-2 px-3 text-right text-slate-400">
                    {{ formatNumber(item.completion_tokens) }}
                  </td>
                  <td class="py-2 px-3 text-right font-bold text-white">
                    {{ formatNumber(item.total_tokens) }}
                  </td>
                  <td class="py-2 px-3 text-right font-bold text-emerald-400">
                    {{ formatCost(item.cost_usd) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <!-- Footer -->
      <div class="px-6 py-3 border-t border-slate-800 bg-slate-900/90 flex items-center justify-between flex-shrink-0 text-[11px] text-slate-500 font-mono">
        <span>Pricing baseline: $0.150 / 1M prompt, $0.600 / 1M completion (gpt-4o-mini)</span>
        <button
          @click="store.isTokenModalOpen = false"
          class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white transition cursor-pointer"
        >
          Close
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted } from 'vue';
import {
  Cpu,
  Coins,
  Calendar,
  X,
  RefreshCw,
  ListFilter,
  Layers,
  ChevronDown,
  ChevronUp,
} from 'lucide-vue-next';
import { useBotStore } from '../stores/bot';
import { apiClient } from '../api/client';
import type {
  TokenUsageSummary,
  TokenUsageRecord,
  TokenUsageGroup,
  GroupByDimension,
} from '../types';

const store = useBotStore();

const activeTab = ref<'detail' | 'grouped'>('detail');
const loading = ref(false);

const summary = ref<TokenUsageSummary | null>(null);
const history = ref<TokenUsageRecord[]>([]);
const breakdown = ref<TokenUsageGroup[]>([]);
const expandedRowId = ref<number | null>(null);

const groupByDimension = ref<GroupByDimension>('day');
const timeframePreset = ref<'all' | 'today' | '7d' | '30d'>('all');

const filters = ref({
  caller: '',
  model: '',
  date_from: '',
  date_to: '',
});

const pagination = ref({
  page: 1,
  limit: 25,
});

function formatCost(cost?: string): string {
  const num = parseFloat(cost || '0');
  if (isNaN(num) || num === 0) return '$0.000000';
  return `$${num.toFixed(6)}`;
}

function formatNumber(num?: number): string {
  if (num === undefined || num === null) return '0';
  return num.toLocaleString('en-US');
}

function formatTimestamp(ts: string): string {
  try {
    const d = new Date(ts);
    return d.toLocaleString('en-US', {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    });
  } catch {
    return ts;
  }
}

function toggleRowPreview(id: number | null) {
  if (id === null) return;
  expandedRowId.value = expandedRowId.value === id ? null : id;
}

function applyTimeframePreset() {
  const now = new Date();
  if (timeframePreset.value === 'today') {
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    filters.value.date_from = today.toISOString();
    filters.value.date_to = '';
  } else if (timeframePreset.value === '7d') {
    const d7 = new Date(now.getTime() - 7 * 86400000);
    filters.value.date_from = d7.toISOString();
    filters.value.date_to = '';
  } else if (timeframePreset.value === '30d') {
    const d30 = new Date(now.getTime() - 30 * 86400000);
    filters.value.date_from = d30.toISOString();
    filters.value.date_to = '';
  } else {
    filters.value.date_from = '';
    filters.value.date_to = '';
  }
  pagination.value.page = 1;
  fetchHistory();
}

async function fetchSummary() {
  try {
    summary.value = await apiClient.getTokenSummary();
  } catch (err) {
    console.warn('Failed fetching token summary:', err);
  }
}

async function fetchHistory() {
  loading.value = true;
  try {
    const offset = (pagination.value.page - 1) * pagination.value.limit;
    history.value = await apiClient.getTokenHistory({
      limit: pagination.value.limit,
      offset,
      caller: filters.value.caller || undefined,
      model: filters.value.model || undefined,
      date_from: filters.value.date_from || undefined,
      date_to: filters.value.date_to || undefined,
    });
  } catch (err) {
    console.warn('Failed fetching token history:', err);
  } finally {
    loading.value = false;
  }
}

async function fetchBreakdown() {
  loading.value = true;
  try {
    breakdown.value = await apiClient.getTokenBreakdown(groupByDimension.value);
  } catch (err) {
    console.warn('Failed fetching token breakdown:', err);
  } finally {
    loading.value = false;
  }
}

function setGroupBy(dim: GroupByDimension) {
  groupByDimension.value = dim;
  fetchBreakdown();
}

function prevPage() {
  if (pagination.value.page > 1) {
    pagination.value.page--;
    fetchHistory();
  }
}

function nextPage() {
  pagination.value.page++;
  fetchHistory();
}

async function refreshData() {
  await Promise.all([fetchSummary(), fetchHistory(), fetchBreakdown()]);
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && store.isTokenModalOpen) {
    store.isTokenModalOpen = false;
  }
}

watch(
  () => store.isTokenModalOpen,
  (open) => {
    if (open) {
      refreshData();
    }
  }
);

onMounted(() => {
  window.addEventListener('keydown', onKeydown);
});

onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown);
});
</script>
