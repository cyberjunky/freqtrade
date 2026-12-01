<script setup lang="ts">
import type { BotSection } from '@/composables/botInfo';
import type { SegmentedItem } from '@/components/ui/FtSegmented.vue';

import SectionSummary from './bot/SectionSummary.vue';
import SectionChart from './bot/SectionChart.vue';
import SectionTrades from './bot/SectionTrades.vue';
import SectionPerformance from './bot/SectionPerformance.vue';
import SectionBalance from './bot/SectionBalance.vue';
import SectionBot from './bot/SectionBot.vue';

const route = useRoute();
const botStore = useBotStore();

const botId = computed(() => String(route.params.botId ?? ''));
const bot = computed(() => botStore.botStores[botId.value]);
/** Sections only render once the wrapper store points at this page's bot. */
const ready = computed(() => !!bot.value && botStore.selectedBot === botId.value);

const section = computed<BotSection>(() => {
  const s = String(route.params.section ?? '');
  const wanted = BOT_SECTIONS.find((x) => x.value === s)?.value ?? 'summary';
  // Bots in webserver mode do not trade - only the chart and bot sections apply.
  if (bot.value?.isWebserverMode && !['chart', 'bot'].includes(wanted)) {
    return 'chart';
  }
  return wanted;
});

const sectionItems = computed<SegmentedItem<BotSection>[]>(() =>
  BOT_SECTIONS.filter((s) => !bot.value?.isWebserverMode || ['chart', 'bot'].includes(s.value)).map(
    (s) => ({
      value: s.value,
      label: s.label,
      to: { name: 'Bot', params: { botId: botId.value, section: s.value } },
    }),
  ),
);

const sectionComponents = {
  summary: SectionSummary,
  chart: SectionChart,
  trades: SectionTrades,
  performance: SectionPerformance,
  balance: SectionBalance,
  bot: SectionBot,
};

const uiState = computed(() => botUiState(bot.value));
const uiMode = computed(() => botUiMode(bot.value));
const { staleMessage, ageMs } = useBotFreshness(() => bot.value);

/** Last successful ping (ms), parsed from the store's "pong <ts>" value. */
const lastPing = computed(() => {
  const ts = Number(String(bot.value?.ping ?? '').split(' ')[1]);
  return Number.isFinite(ts) && ts > 0 ? ts : undefined;
});
const healthOpen = ref(false);
// Opens by itself when something is off
watch(
  staleMessage,
  (msg) => {
    if (msg) healthOpen.value = true;
  },
  { immediate: true },
);
/** A stopped bot with open trades: nothing manages those trades until it is started again. */
const stoppedWithTrades = computed(
  () => uiState.value === 'stopped' && (bot.value?.openTradeCount ?? 0) > 0,
);

const autoRefresh = computed({
  get: () => bot.value?.autoRefresh ?? false,
  set: (val: boolean) => bot.value?.setAutoRefresh(val),
});

const meta = computed(() => {
  const s = bot.value?.botState;
  if (!s || !bot.value?.botStatusAvailable) return [];
  return [
    s.strategy,
    [s.exchange, s.trading_mode, s.demo_trading ? '(demo)' : ''].filter(Boolean).join(' '),
    s.timeframe,
    bot.value.version ? `v${bot.value.version}` : '',
  ].filter(Boolean);
});
</script>

<template>
  <div class="ft-container ft-stack">
    <template v-if="bot && ready">
      <header class="ft-bothead" :class="{ 'is-live': uiMode === 'live' }">
        <div class="ft-bothead-id">
          <h1 class="ft-page-title">{{ bot.uiBotName }}</h1>
          <FtState :state="uiState" />
          <FtMode :mode="uiMode" />
          <span class="ft-botmeta ft-mono">
            <span v-for="m in meta" :key="m">{{ m }}</span>
          </span>
        </div>
        <div class="ft-bothead-ctl">
          <label
            class="ft-autorefresh"
            title="Automatically refresh this bot's data (open trades every 5s, the rest once a minute)"
          >
            <ToggleSwitch v-model="autoRefresh" aria-label="Auto-refresh" />
            <span>Auto-refresh</span>
          </label>
          <BotControls v-if="!bot.isWebserverMode" />
        </div>
      </header>

      <Message v-if="stoppedWithTrades" severity="error" :closable="false">
        The bot is stopped with {{ bot.openTradeCount }} open
        {{ bot.openTradeCount === 1 ? 'trade' : 'trades' }} - nothing manages
        {{ bot.openTradeCount === 1 ? 'it' : 'them' }} (no exits, no stop-loss updates) until the
        bot is started again.
      </Message>
      <Message v-if="staleMessage" severity="warn" :closable="false" class="ft-stale">
        {{ staleMessage }}
      </Message>
      <details
        class="ft-health"
        :open="healthOpen"
        @toggle="healthOpen = ($event.target as HTMLDetailsElement).open"
      >
        <summary class="ft-mono">
          <span :class="bot.isBotOnline ? 'ft-health-ok' : 'ft-health-bad'"
            >API {{ bot.isBotOnline ? 'reachable' : 'not reachable' }}</span
          >
          · data
          {{ ageMs !== undefined ? `${formatAge(ageMs)} old` : 'not received yet' }}
          ·
          <span :class="bot.websocketStarted ? 'ft-health-ok' : 'ft-dim'"
            >WebSocket {{ bot.websocketStarted ? 'connected' : 'not connected' }}</span
          >
        </summary>
        <div class="ft-health-times ft-mono">
          <span
            >Last data update: {{ bot.lastUpdate ? timestampms(bot.lastUpdate) : 'never' }}</span
          >
          <span>Last API answer (ping): {{ lastPing ? timestampms(lastPing) : 'never' }}</span>
          <span>Auto-refresh: {{ bot.autoRefresh ? 'on' : 'off' }}</span>
          <span>Logged in: {{ bot.isBotLoggedIn ? 'yes' : 'no - log in again' }}</span>
        </div>
      </details>

      <FtSegmented :model-value="section" :items="sectionItems" label="Bot sections" />

      <FtPanel v-if="!bot.botStatusAvailable">
        <FtEmpty
          title="No data from this bot yet"
          :text="
            bot.isBotOnline
              ? 'Waiting for the first response...'
              : 'The bot is not reachable. Check that it is running and the API is enabled.'
          "
        />
      </FtPanel>
      <component :is="sectionComponents[section]" v-else :key="`${botId}-${section}`" />
    </template>
    <FtPanel v-else>
      <FtEmpty title="Bot not found" text="This bot is not configured in this browser.">
        <template #actions><RouterLink to="/">Back to overview</RouterLink></template>
      </FtEmpty>
    </FtPanel>
  </div>
</template>

<style scoped>
.ft-bothead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 18px;
}
.ft-bothead-id {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  min-width: 0;
}
.ft-botmeta {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 2px 12px;
  font-size: 12px;
  color: var(--ft-text-2);
}
.ft-bothead-ctl {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 14px;
}
.ft-health {
  font-size: 11.5px;
  color: var(--ft-text-2);
  margin-top: -6px;
}
.ft-health summary {
  cursor: pointer;
  width: fit-content;
}
.ft-health-ok {
  color: var(--ft-success);
}
.ft-health-bad {
  color: var(--ft-danger);
}
.ft-health-times {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 18px;
  padding: 4px 0 0 14px;
  color: var(--ft-muted);
}
.ft-autorefresh {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--ft-text-2);
  cursor: pointer;
  white-space: nowrap;
}
</style>
