<script setup lang="ts">
/** KPI tile strip: one bordered group, the divider colour shows through the 1px gaps. */
</script>

<template>
  <div class="ft-tiles" role="list">
    <slot />
  </div>
</template>

<style scoped>
.ft-tiles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
  gap: 0;
  /* Dividers are drawn by the tiles (right + bottom edge, clipped at the outer border), so an
     incomplete last row shows the panel colour instead of a block of divider colour. */
  background: var(--ft-panel);
  border: 1px solid var(--ft-border);
  border-radius: var(--ft-radius-panel);
  overflow: hidden;
}
.ft-tiles > :deep(*) {
  box-shadow:
    1px 0 0 var(--ft-border),
    0 1px 0 var(--ft-border);
}
@media (max-width: 700px) {
  .ft-tiles {
    grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  }
}
</style>
