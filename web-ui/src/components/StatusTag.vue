<script setup lang="ts">
import { computed } from "vue";
import { NTag, NTooltip } from "naive-ui";
import { tagType } from "@/utils/format";

const props = defineProps<{
  value: string | null | undefined;
  tooltip?: string;
  mono?: boolean;
  size?: "small" | "medium" | "large";
}>();

const type = computed(() => tagType(props.value));
</script>

<template>
  <NTooltip v-if="tooltip" trigger="hover" :style="{ maxWidth: '360px' }">
    <template #trigger>
      <NTag :type="type" :size="size ?? 'small'" :bordered="true" :style="mono ? 'font-family:var(--n-font-family-mono, ui-monospace, monospace)' : ''">
        {{ value ?? "-" }}
      </NTag>
    </template>
    <span style="white-space:pre-wrap">{{ tooltip }}</span>
  </NTooltip>
  <NTag v-else :type="type" :size="size ?? 'small'" :bordered="true">
    {{ value ?? "-" }}
  </NTag>
</template>
