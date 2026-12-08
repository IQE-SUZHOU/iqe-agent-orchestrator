<script setup lang="ts">
import { computed } from "vue";
import { RouterLink } from "vue-router";
import IconTile from "./IconTile.vue";
import type { IconName } from "../icons";

/** 列表行（规范 §5.5）：行高 68、图标块 68、文本列距块 22、描述单行省略。
 *  整行可点（`to` 走 RouterLink、`href` 走外链、否则 emit click），
 *  右侧控件区 stopPropagation，避免开关/按钮触发整行跳转。 */
const props = withDefaults(
  defineProps<{
    title: string;
    description?: string;
    to?: string;
    href?: string;
    icon?: IconName;
    tone?: "neutral" | "accent" | "success" | "warning" | "danger";
    /** 无图标时的数字/短文本占位（保持同一视觉位置） */
    tileText?: string;
    /** 无链接但可点（例如点开折叠） */
    interactive?: boolean;
  }>(),
  {
    description: undefined,
    to: undefined,
    href: undefined,
    icon: undefined,
    tone: "neutral",
    tileText: undefined,
    interactive: false,
  },
);

const emit = defineEmits<{ click: [] }>();

const clickable = computed(() => Boolean(props.to || props.href || props.interactive));

function onRowClick() {
  if (!props.to && !props.href) emit("click");
}

function stopRow(event: MouseEvent) {
  event.stopPropagation();
}
</script>

<template>
  <component
    :is="to ? RouterLink : href ? 'a' : 'div'"
    v-bind="to ? { to } : href ? { href } : {}"
    class="list-item"
    :data-clickable="clickable"
    @click="onRowClick"
  >
    <IconTile v-if="icon" :name="icon" :tone="tone" />
    <span v-else-if="tileText" class="fallback-tile tnum">{{ tileText }}</span>
    <span v-else class="spacer" aria-hidden="true" />

    <span class="texts">
      <span class="title-line">
        <span class="title">{{ title }}</span>
        <slot name="badge" />
      </span>
      <span v-if="description" class="desc">{{ description }}</span>
    </span>

    <span class="controls" @click="stopRow">
      <slot name="control" />
    </span>
  </component>
</template>

<style scoped>
.list-item {
  display: flex;
  align-items: flex-start;
  gap: var(--sp-22);
  min-height: var(--row-h);
  padding: var(--sp-8) var(--sp-12);
  border-radius: var(--r-nav);
  color: inherit;
  text-decoration: none;
  transition: background var(--t-hover);
}
.list-item[data-clickable="true"] {
  cursor: pointer;
}
.list-item[data-clickable="true"]:hover {
  background: var(--surface-subtle);
}

.fallback-tile {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: var(--tile);
  height: var(--tile);
  border-radius: var(--r-tile);
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--text);
  font-size: var(--fs-section);
  flex: none;
}
.spacer {
  display: none;
}

.texts {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
}
.title-line {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  min-width: 0;
}
.title {
  font-size: var(--fs-row);
  font-weight: 600;
  line-height: 1.4;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.desc {
  font-size: var(--fs-body);
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.controls {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--sp-16);
  align-self: center;
}

@media (max-width: 1023px) {
  /* §6.2：窄屏行高 88，描述可两行 */
  .list-item {
    min-height: 88px;
  }
  .desc {
    white-space: normal;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
  }
}
</style>
