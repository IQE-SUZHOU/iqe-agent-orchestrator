<script setup lang="ts">
/** 空态（§6.1 empty）：居中 15 灰文案 + 可选 Secondary 按钮；不画插画。 */
withDefaults(defineProps<{ title: string; hint?: string }>(), { hint: undefined });
</script>

<template>
  <div class="empty">
    <p>{{ title }}</p>
    <p v-if="hint" class="hint">{{ hint }}</p>
    <slot name="action" />
  </div>
</template>

<style scoped>
.hint {
  font-size: var(--fs-secondary);
  color: var(--text-muted);
  max-width: 46ch;
}
</style>
