<script setup lang="ts">
const props = withDefaults(
  defineProps<{
    label: string;
    /** Preformatted value */
    value?: string | number;
    /** Secondary line below the value */
    sub?: string;
    /** When set the value is treated as a P&L: coloured pos / neg (the sign is part of `value`) */
    profit?: number | null;
    hint?: string;
  }>(),
  { value: undefined, sub: '', profit: undefined, hint: '' },
);

const valueClass = computed(() => (props.profit === undefined ? '' : profitClass(props.profit)));

// A long amount gets smaller letters instead of running out of a narrow tile.
const valueEl = useTemplateRef<HTMLDivElement>('valueEl');
const SIZES = [24, 21, 18, 16, 14];
const sizeIdx = ref(0);
const valueStyle = computed(() =>
  sizeIdx.value > 0 ? { fontSize: `${SIZES[sizeIdx.value]}px` } : {},
);

async function fit() {
  sizeIdx.value = 0;
  await nextTick();
  const el = valueEl.value;
  while (el && el.scrollWidth > el.clientWidth + 1 && sizeIdx.value < SIZES.length - 1) {
    sizeIdx.value += 1;
    await nextTick();
  }
}
useResizeObserver(valueEl, () => fit());
watch(
  () => props.value,
  () => fit(),
);
// Slot content (no `value` prop) can grow too: only ever step the size down here, no reset,
// so an update can't loop.
onUpdated(() => {
  const el = valueEl.value;
  if (el && el.scrollWidth > el.clientWidth + 1 && sizeIdx.value < SIZES.length - 1) {
    sizeIdx.value += 1;
  }
});
</script>

<template>
  <div class="ft-tile" role="listitem" :title="hint || undefined">
    <div class="ft-tile-label">{{ label }}</div>
    <div ref="valueEl" class="ft-tile-value ft-mono" :class="valueClass" :style="valueStyle">
      <slot>{{ value ?? '-' }}</slot>
    </div>
    <div v-if="sub || $slots.sub" class="ft-tile-sub ft-mono">
      <slot name="sub">{{ sub }}</slot>
    </div>
  </div>
</template>

<style scoped>
.ft-tile {
  background: var(--ft-panel);
  padding: 12px 16px 12px;
  min-width: 0;
}
.ft-tile-label {
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--ft-text-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ft-tile-value {
  font-size: 24px;
  font-weight: 600;
  line-height: 1.25;
  margin-top: 4px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ft-tile-sub {
  font-size: 11.5px;
  color: var(--ft-muted);
  margin-top: 2px;
  /* captions wrap instead of being cut off */
  white-space: normal;
  overflow-wrap: anywhere;
}
@media (max-width: 700px) {
  .ft-tile {
    padding: 10px 12px;
  }
  .ft-tile-value {
    font-size: 20px;
  }
}
</style>
