<script setup lang="ts">
import { computed } from "vue";
import { NTag, NTooltip } from "naive-ui";
import type { Progress, WorkflowStep } from "@/api/types";
import { tagType } from "@/utils/format";

/** 计划步骤链：plan_steps + step_status + attempts → 一行彩色标签（等价旧版 steps 区块）。 */
const props = defineProps<{
  progress?: Progress | null;
  steps?: WorkflowStep[] | null;
}>();

interface StepChip {
  id: string;
  stage: string;
  mode?: string;
  status: string;
  attempt: number;
}

const chips = computed<StepChip[]>(() => {
  const steps = props.steps ?? props.progress?.plan_steps ?? [];
  const st = props.progress?.step_status ?? {};
  const at = props.progress?.attempts ?? {};
  return steps.map((s) => ({
    id: s.id,
    stage: s.stage,
    mode: s.mode,
    status: st[s.id] ?? "",
    attempt: at[s.id] ?? 0,
  }));
});
</script>

<template>
  <div v-if="chips.length" class="steps">
    <template v-for="(c, i) in chips" :key="c.id">
      <NTooltip trigger="hover">
        <template #trigger>
          <NTag :type="tagType(c.status)" size="small" style="cursor:default">
            {{ c.stage }}{{ c.status ? `:${c.status}` : "" }}
          </NTag>
        </template>
        {{ c.id }} · attempt {{ c.attempt }}<template v-if="c.mode"> · {{ c.mode }}</template>
      </NTooltip>
      <span v-if="i < chips.length - 1" class="arrow">→</span>
    </template>
    <span v-if="progress?.review_loop_seq" class="loop">回炉轮次 {{ progress.review_loop_seq }}</span>
  </div>
  <span v-else class="muted">计划未封存</span>
</template>

<style scoped>
.steps {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
.arrow {
  color: rgba(139, 160, 176, 0.8);
  font-size: 12px;
}
.loop {
  color: rgba(139, 160, 176, 0.9);
  font-size: 12px;
  margin-left: 6px;
}
.muted {
  color: rgba(139, 160, 176, 0.9);
  font-size: 12px;
}
</style>
