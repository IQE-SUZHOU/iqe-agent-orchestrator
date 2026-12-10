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
    /** 紧凑行（2026-12-10）：描述并入标题行（省一行），图标块缩到与文字行同高，
     *  行高不再钉 68——暂停台账等「行多、每行信息短」的列表用它省纵向空间 */
    dense?: boolean;
  }>(),
  {
    description: undefined,
    to: undefined,
    href: undefined,
    icon: undefined,
    tone: "neutral",
    tileText: undefined,
    interactive: false,
    dense: false,
  },
);

const emit = defineEmits<{ click: [] }>();

/** dense 图标块边长 = 标题行文字行高（--fs-row 16 × line-height 1.4 ≈ 22.4 → 22），
 *  「图表与文字一样高」（2026-12-10 用户反馈） */
const TILE_DENSE = 22;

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
    :class="{ dense }"
    :data-clickable="clickable"
    @click="onRowClick"
  >
    <IconTile v-if="icon" :name="icon" :tone="tone" :size="dense ? TILE_DENSE : 68" />
    <span v-else-if="tileText" class="fallback-tile tnum" :data-dense="dense">{{ tileText }}</span>
    <span v-else class="spacer" aria-hidden="true" />

    <span class="texts">
      <span class="title-line">
        <span class="title">{{ title }}</span>
        <!-- dense：描述与标题同一行（用户要求合并省空间），长文本各自省略 -->
        <span v-if="description && dense" class="desc desc-inline">{{ description }}</span>
        <slot name="badge" />
      </span>
      <span v-if="description && !dense" class="desc">{{ description }}</span>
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

/* dense 紧凑行：不钉 68 行高（行高 = 文字行 + padding），整行居中对齐；
   图标块尺寸由模板传入 TILE_DENSE（=标题行行高），与文字精确同高 */
.list-item.dense {
  min-height: 0;
  align-items: center;
}
.list-item.dense .fallback-tile {
  width: 22px;
  height: 22px;
  border-radius: var(--r-btn);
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
/* dense：描述收进标题行，行内省略、永不换行（窄屏媒体查询的两行规则不适用） */
.desc-inline {
  flex: 0 1 auto;
  min-width: 0;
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
  .list-item.dense {
    min-height: 0;
  }
  .desc {
    white-space: normal;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
  }
  /* dense 行内描述任何断点都保持单行省略（选择器 3 类压过上面的 .desc 两行规则） */
  .list-item.dense .desc {
    white-space: nowrap;
    display: inline;
    -webkit-line-clamp: unset;
    line-clamp: unset;
    -webkit-box-orient: unset;
  }
}
</style>
