<script setup lang="ts">
import Icon from "./Icon.vue";
import type { IconName } from "../icons";

/** 图标块（规范 §5.5）：68 方、圆角 16、`--bg` + 1px `--border`，内部图标 28。
 *  全站唯一允许多色的位置（§2.2 #4）——状态色只在图标块里出现。 */
withDefaults(
  defineProps<{
    name: IconName;
    tone?: "neutral" | "accent" | "success" | "warning" | "danger";
    size?: number;
  }>(),
  { tone: "neutral", size: 68 },
);
</script>

<template>
  <span class="tile" :data-tone="tone" :style="{ width: `${size}px`, height: `${size}px` }">
    <Icon :name="name" :size="Math.round(size * 0.41)" />
  </span>
</template>

<style scoped>
.tile {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--r-tile);
  background: var(--bg);
  border: 1px solid var(--border);
  color: var(--text);
  flex: none;
}
.tile[data-tone="accent"] {
  color: var(--accent);
}
.tile[data-tone="success"] {
  color: var(--success);
}
.tile[data-tone="warning"] {
  color: var(--warning);
}
.tile[data-tone="danger"] {
  color: var(--danger);
}
</style>
