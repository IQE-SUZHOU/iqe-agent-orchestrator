<script setup lang="ts">
/** 分组头（规范 §5.4）：标题 18/600 + 计数 14/400，间距 8；无分割线无底色。 */
withDefaults(defineProps<{ title: string; count?: number | string }>(), { count: undefined });
</script>

<template>
  <h2 class="section-header">
    <span class="title">{{ title }}</span>
    <span v-if="count !== undefined" class="count tnum">{{ count }}</span>
  </h2>
</template>

<style scoped>
.section-header {
  display: flex;
  align-items: baseline;
  gap: var(--sp-8);
  margin-top: var(--sp-48);
  margin-bottom: var(--sp-30);
}
.title {
  font-size: var(--fs-section);
  font-weight: 600;
  line-height: 1.3;
  color: var(--text);
}
.count {
  font-size: var(--fs-secondary);
  color: var(--text-muted);
}
</style>
