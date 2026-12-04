<template>
  <header class="bg-slate-900/80 backdrop-blur-md border-b border-slate-800 sticky top-0 z-40">
    <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between">
      <!-- Brand & Title -->
      <div class="flex items-center space-x-3">
        <div class="w-9 h-9 rounded-lg bg-gradient-to-br from-cyan-500 to-blue-600 flex items-center justify-center shadow-lg shadow-cyan-500/20 text-white font-black tracking-wider">
          AG
        </div>
        <div>
          <div class="flex items-center space-x-2">
            <span class="font-bold tracking-tight text-white text-base sm:text-lg">ANTIGRAVITY</span>
            <span class="text-xs px-1.5 py-0.5 rounded bg-cyan-950/80 border border-cyan-700/50 text-cyan-400 font-mono font-medium">QUANT v0.3</span>
          </div>
          <p class="text-[10px] text-slate-400 font-mono tracking-wide uppercase hidden sm:block">Autonomous Multi-Asset Spot Grid Terminal</p>
        </div>
      </div>

      <!-- Center Status Badges -->
      <div class="flex items-center space-x-2 sm:space-x-3">
        <!-- Paper Trading / Real Badge -->
        <span
          v-if="store.isTestMode"
          class="inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium bg-purple-500/10 text-purple-400 border border-purple-500/30 font-mono"
        >
          <span class="w-1.5 h-1.5 rounded-full bg-purple-400 mr-1.5 animate-pulse"></span>
          AI TEST MODE
        </span>
        <span
          v-else-if="store.dryRun"
          class="inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium bg-amber-500/10 text-amber-400 border border-amber-500/20 font-mono"
        >
          <span class="w-1.5 h-1.5 rounded-full bg-amber-400 mr-1.5 animate-pulse"></span>
          PAPER TRADING
        </span>
        <span
          v-else
          class="inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 font-mono"
        >
          <span class="w-1.5 h-1.5 rounded-full bg-emerald-400 mr-1.5"></span>
          LIVE TRADING
        </span>

        <!-- Engine Status Pulse -->
        <span
          v-if="store.isRunning"
          class="inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 font-mono"
        >
          <span class="w-2 h-2 rounded-full bg-emerald-400 mr-1.5 animate-ping"></span>
          ACTIVE
        </span>
        <span
          v-else
          class="inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium bg-slate-800 text-slate-400 border border-slate-700 font-mono"
        >
          <span class="w-2 h-2 rounded-full bg-slate-500 mr-1.5"></span>
          PAUSED
        </span>
      </div>

      <!-- Actions -->
      <div class="flex items-center space-x-2">
        <button
          @click="store.isTokenModalOpen = true"
          type="button"
          class="inline-flex items-center px-3 py-1.5 border border-indigo-700/60 hover:border-indigo-500 text-indigo-300 hover:text-white rounded-lg text-xs font-medium bg-indigo-950/40 hover:bg-indigo-900/40 transition-all duration-150 shadow-sm cursor-pointer"
          title="Open AI Token & Cost Tracking"
        >
          <Cpu class="w-3.5 h-3.5 mr-1.5 text-indigo-400" />
          <span class="hidden sm:inline">AI Tokens</span>
          <span
            v-if="store.todayTokens > 0"
            class="ml-1.5 px-1.5 py-0.2 rounded-full text-[10px] bg-indigo-500/20 text-indigo-300 font-mono"
          >
            {{ store.todayCost }}
          </span>
        </button>

        <button
          @click="store.isConfigModalOpen = true"
          type="button"
          class="inline-flex items-center px-3 py-1.5 border border-slate-700 hover:border-cyan-500/50 text-slate-300 hover:text-white rounded-lg text-xs font-medium bg-slate-800/80 hover:bg-slate-750 transition-all duration-150 shadow-sm cursor-pointer"
          title="Open Runtime Configuration"
        >
          <Sliders class="w-3.5 h-3.5 mr-1.5 text-cyan-400" />
          <span class="hidden sm:inline">Settings</span>
        </button>
      </div>
    </div>
  </header>
</template>

<script setup lang="ts">
import { Sliders, Cpu } from 'lucide-vue-next';
import { useBotStore } from '../stores/bot';

const store = useBotStore();
</script>
