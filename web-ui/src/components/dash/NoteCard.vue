<script setup lang="ts">
import Icon from "../ui/Icon.vue";
import IconTile from "../ui/IconTile.vue";
import type { IconName } from "../../components/icons";

/** 工作台便签（规范 §2.7 抬升 / §5.5 图标块是唯一多色处）。
 *
 *  一张便签 = 一件事：图标块出状态色，标题说清是什么，正文放最关键的一两个数，
 *  脚注写数据是从哪来的、什么时候刷的（不写就等于让用户猜）。
 *  给了 `to` 就整张可点（跳对应功能页），没给就是纯展示。 */
withDefaults(
  defineProps<{
    title: string;
    icon?: IconName;
    tone?: "neutral" | "accent" | "success" | "warning" | "danger";
    /** 跳转目标（如 /tasks）；给了才渲染成 router-link */
    to?: string;
    /** 标题下的一句说明 */
    hint?: string;
    /** 占两格（进展类便签内容多） */
    wide?: boolean;
    /** 数据正在后台刷新：轻微压暗，不闪骨架 */
    busy?: boolean;
  }>(),
  { icon: undefined, tone: "neutral", to: undefined, hint: undefined, wide: false, busy: false },
);
</script>

<template>
  <component
    :is="to ? 'RouterLink' : 'div'"
    class="note"
    :class="{ wide, busy }"
    :to="to"
  >
    <div class="note-head">
      <IconTile v-if="icon" :name="icon" :tone="tone" :size="30" />
      <span class="note-title">{{ title }}</span>
      <Icon v-if="to" name="chevronRight" :size="16" class="note-go" />
    </div>
    <p v-if="hint" class="note-hint">{{ hint }}</p>

    <div class="note-body">
      <slot />
    </div>

    <footer v-if="$slots.foot" class="note-foot">
      <slot name="foot" />
    </footer>
  </component>
</template>

<style scoped>
.note {
  display: flex;
  flex-direction: column;
  gap: var(--sp-10);
  padding: var(--sp-14);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-btn);
  background: var(--bg);
  box-shadow: var(--elev-raised);
  color: inherit;
  text-decoration: none;
  transition: box-shadow var(--t-hover), border-color var(--t-hover), opacity var(--t-hover);
}
a.note:hover {
  border-color: var(--border);
  box-shadow: var(--elev-selected);
}
a.note:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}
.note.wide {
  grid-column: span 2;
}
.note.busy {
  opacity: 0.72;
}
.note-head {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  min-width: 0;
}
.note-title {
  flex: 1;
  min-width: 0;
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.note-go {
  color: var(--text-faint);
  flex: none;
}
.note-hint {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.note-body {
  display: flex;
  flex-direction: column;
  gap: var(--sp-8);
  min-width: 0;
}
.note-foot {
  margin-top: auto;
  font-size: var(--fs-min);
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
@media (max-width: 720px) {
  .note.wide {
    grid-column: span 1;
  }
}
</style>
