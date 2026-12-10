<script setup lang="ts">
import Icon from "./Icon.vue";

/** 页头（规范 §5.2）：标题 30/700 + 副标题 15 `--text-secondary`(+ⓘ) + 右侧图标按钮 + 唯一主按钮。 */
withDefaults(
  defineProps<{
    title: string;
    subtitle?: string;
    /** ⓘ 说明文案（有值才渲染 info 图标） */
    hint?: string;
  }>(),
  { subtitle: undefined, hint: undefined },
);
</script>

<template>
  <div class="page-header">
    <div class="titles">
      <h1 class="title">{{ title }}</h1>
      <p v-if="subtitle || hint" class="subtitle">
        <span>{{ subtitle }}</span>
        <Icon v-if="hint" name="info" :size="14" :label="hint" />
        <!-- 副标题行尾内联附加内容（如检查点页的效能 KPI 条），不换行续在 ⓘ 之后 -->
        <slot name="subtitle-extra" />
      </p>
    </div>
    <div class="actions">
      <slot name="actions" />
    </div>
  </div>
</template>

<style scoped>
.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-24);
}
.title {
  font-size: var(--fs-page);
  font-weight: 700;
  line-height: 1.2;
  color: var(--text);
}
.subtitle {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  margin-top: var(--sp-14);
  font-size: var(--fs-body);
  color: var(--text-secondary);
}
.actions {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  flex: none;
}
</style>
