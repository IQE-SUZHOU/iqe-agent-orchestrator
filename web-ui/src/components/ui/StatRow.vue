<script setup lang="ts">
/** 指标行（§2.3 数字 + §2.4 留白分组）：数字 20/700 tabular-nums，标签 12 灰；无卡片无描边。 */
defineProps<{
  items: { label: string; value: string | number; hint?: string }[];
}>();
</script>

<template>
  <dl class="stats">
    <div v-for="it in items" :key="it.label" class="stat">
      <dd class="value tnum">{{ it.value }}</dd>
      <dt class="label">{{ it.label }}</dt>
      <dd v-if="it.hint" class="hint">{{ it.hint }}</dd>
    </div>
  </dl>
</template>

<style scoped>
.stats {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-30);
  margin: 0;
  padding: 0;
}
.stat {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  min-width: 108px;
}
.value {
  margin: 0;
  font-size: var(--fs-block);
  font-weight: 700;
  line-height: 1.2;
  color: var(--text);
}
.label {
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.hint {
  margin: 0;
  font-size: var(--fs-min);
  color: var(--text-secondary);
}
</style>
