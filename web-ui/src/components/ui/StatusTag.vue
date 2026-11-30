<script setup lang="ts">
import { statusTone } from "../../utils/format";

/** 状态 = 饱和色小圆点 + 文字。
 *  规范 §2.1：状态点与「浅底胶囊标签」（Pill）是两套视觉语言，不可互换。 */
withDefaults(
  defineProps<{
    value: string | null | undefined;
    /** 覆盖显示文字（默认显示原值） */
    label?: string;
    /** 只显示点 */
    dotOnly?: boolean;
  }>(),
  { label: undefined, dotOnly: false },
);
</script>

<template>
  <span class="status" :data-tone="statusTone(value)">
    <span class="dot" aria-hidden="true" />
    <span v-if="!dotOnly" class="text">{{ label ?? value ?? "-" }}</span>
  </span>
</template>

<style scoped>
.status {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-8);
  font-size: var(--fs-secondary);
  color: var(--text);
  white-space: nowrap;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: var(--r-pill);
  background: var(--text-faint);
  flex: none;
}
.status[data-tone="success"] .dot {
  background: var(--status-green);
}
.status[data-tone="warning"] .dot {
  background: var(--status-orange);
}
.status[data-tone="danger"] .dot {
  background: var(--status-danger);
}
.status[data-tone="running"] .dot {
  background: var(--status-blue);
}
.status[data-tone="muted"] {
  color: var(--text-muted);
}
</style>
