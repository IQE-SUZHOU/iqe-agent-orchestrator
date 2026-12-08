<script setup lang="ts">
import { ICONS, type IconName } from "../icons";

withDefaults(
  defineProps<{
    name: IconName;
    size?: number;
    strokeWidth?: number;
    /** 纯图标按钮必须给 label（规范 §6.3）；不给则 aria-hidden。 */
    label?: string;
  }>(),
  { size: 20, strokeWidth: 1.75 },
);
</script>

<template>
  <svg
    class="icon"
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    :stroke-width="strokeWidth"
    stroke-linecap="round"
    stroke-linejoin="round"
    :aria-label="label"
    :aria-hidden="label ? undefined : 'true'"
    focusable="false"
    v-html="ICONS[name]"
  />
</template>

<style scoped>
.icon {
  display: block;
  flex: none;
}
</style>
