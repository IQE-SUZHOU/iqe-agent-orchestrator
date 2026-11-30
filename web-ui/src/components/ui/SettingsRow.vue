<script setup lang="ts">
/** 设置行（参考原生设置面板）：左侧标题 + 说明，右侧控件，行间 1px 分隔。
 *  stacked：控件需要独占一行时使用（如外观多卡片选择）。
 *  mono：标题按等宽渲染（配置键名、接口路径）。 */
withDefaults(
  defineProps<{
    label: string;
    desc?: string;
    stacked?: boolean;
    mono?: boolean;
  }>(),
  { desc: undefined, stacked: false, mono: false },
);
</script>

<template>
  <div class="row" :data-stacked="stacked">
    <div class="meta">
      <div class="label" :class="{ mono }">{{ label }}</div>
      <p v-if="desc" class="desc">{{ desc }}</p>
    </div>
    <div class="control">
      <slot />
    </div>
  </div>
</template>

<style scoped>
.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-32);
  padding: var(--sp-20) 0;
  border-bottom: 1px solid var(--border-field);
}
.row:last-child {
  border-bottom: none;
}
.meta {
  min-width: 0;
}
.label {
  font-size: var(--fs-body);
  line-height: 1.35;
  color: var(--text);
}
.desc {
  margin-top: var(--sp-4);
  max-width: 56ch;
  font-size: var(--fs-aux);
  line-height: 1.45;
  color: var(--text-muted);
}

.control {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--sp-8);
}

.row[data-stacked="true"] {
  flex-direction: column;
  align-items: stretch;
  gap: var(--sp-14);
}
/* 独占一行的控件要铺满整行（否则网格只按内容宽度收缩） */
.row[data-stacked="true"] .control {
  width: 100%;
  align-items: stretch;
}

/* 窄窗口：控件换行到标题下方，避免右侧控件把标题挤成竖排 */
@media (max-width: 900px) {
  .row {
    flex-direction: column;
    align-items: stretch;
    gap: var(--sp-12);
  }
}
</style>