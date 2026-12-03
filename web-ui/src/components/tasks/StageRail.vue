<script setup lang="ts">
import { computed } from "vue";
import { flowNote, type StageCell } from "../../utils/stageChain";
import { t } from "../../i18n";

/** task 的 workflow 阶段轨。
 *
 *  两种形态：
 *  - dense（台账行内）：只读，渲染成 <span>，因为整行本身是个 <button>，不能再嵌交互元素；
 *  - 展开视图：interactive，每格是真 <button>，点了在上面出阶段详情。
 *  阶段名是后端原始值（monitor / triage …），原样显示不翻译；只有状态词与说明走 i18n。 */
const props = withDefaults(
  defineProps<{
    stages: StageCell[];
    /** actual = 子任务真实计划聚合；default = 默认流程占位；empty = 推不出来 */
    source: "actual" | "default" | "empty";
    workflowKeys?: string[];
    /** 台账行的按需载入状态 */
    hydrate?: "ok" | "loading" | "idle" | "failed";
    dense?: boolean;
    interactive?: boolean;
    /** 展开视图里当前选中的阶段下标 */
    pickedIndex?: number | null;
  }>(),
  {
    workflowKeys: () => [],
    hydrate: "ok",
    dense: false,
    interactive: false,
    pickedIndex: null,
  },
);

const emit = defineEmits<{ (e: "pick", index: number): void }>();

const STATE_KEYS: Record<StageCell["state"], string> = {
  done: "tasks.stageDone",
  running: "tasks.stageRunning",
  pending: "tasks.stagePending",
  failed: "tasks.stageFailed",
};

const sourceNote = computed(() => {
  const note = flowNote({ source: props.source, workflowKeys: props.workflowKeys ?? [] });
  return t(note.key, note.params);
});

/** 还没读到数据 / 读失败时，轨上不给假状态，只给一句话。 */
const pendingNote = computed(() => {
  if (props.hydrate === "loading") return t("tasks.flowLoading");
  if (props.hydrate === "failed") return t("tasks.flowFailed");
  if (props.hydrate === "idle") return t("tasks.flowNotLoaded");
  return "";
});

function ariaLabel(c: StageCell): string {
  return t("tasks.stageChipAria", {
    stage: c.stage,
    state: t(STATE_KEYS[c.state]),
    done: c.doneCount,
    total: c.covered,
  });
}
</script>

<template>
  <span class="rail" :class="{ dense, placeholder: !stages.length }" :data-source="source">
    <span v-if="!dense && stages.length" class="rail-note">{{ sourceNote }}</span>

    <span v-if="stages.length" class="cells">
      <template v-if="interactive">
        <button
          v-for="(c, i) in stages"
          :key="c.key"
          type="button"
          class="cell"
          :class="{ picked: pickedIndex === i }"
          :data-state="c.state"
          :aria-label="ariaLabel(c)"
          @click="emit('pick', i)"
        >
          <span class="dot" aria-hidden="true" />
          <span class="name mono">{{ c.stage }}</span>
          <span v-if="c.mode" class="mode mono">{{ c.mode }}</span>
          <span v-if="c.covered > 1" class="cov mono">{{ c.doneCount }}/{{ c.covered }}</span>
        </button>
      </template>
      <span
        v-for="c in stages"
        v-else
        :key="c.key"
        class="cell"
        :data-state="c.state"
        :title="ariaLabel(c)"
      >
        <span class="dot" aria-hidden="true" />
        <span class="name mono">{{ c.stage }}</span>
        <span v-if="c.covered > 1" class="cov mono">{{ c.doneCount }}/{{ c.covered }}</span>
      </span>
    </span>

    <span v-else class="rail-note muted">
      {{ pendingNote || t("tasks.flowEmpty") }}
    </span>
  </span>
</template>

<style scoped>
.rail {
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
  min-width: 0;
}
.rail-note {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.rail-note.muted {
  color: var(--text-faint);
}
.cells {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-6);
  min-width: 0;
}
.cell {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-6);
  padding: 2px var(--sp-8);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-pill);
  background: var(--surface-subtle);
  font: inherit;
  color: var(--text-secondary);
  white-space: nowrap;
}
button.cell {
  cursor: pointer;
  transition: background var(--t-hover), border-color var(--t-hover);
}
button.cell:hover {
  background: var(--accent-bg);
  border-color: var(--border);
}
button.cell:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}
.dot {
  width: 7px;
  height: 7px;
  border-radius: var(--r-pill);
  background: var(--text-faint);
  flex: none;
}
.name {
  font-size: var(--fs-aux);
  color: var(--text);
}
.mode,
.cov {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.rail[data-source="default"] .cell {
  border-style: dashed;
}
.cell[data-state="done"] .dot {
  background: var(--status-green);
}
.cell[data-state="running"] .dot {
  background: var(--status-blue);
}
.cell[data-state="failed"] .dot {
  background: var(--status-danger);
}
.cell[data-state="failed"] {
  border-color: var(--border);
}
.cell[data-state="pending"] .name {
  color: var(--text-muted);
}
button.cell.picked {
  background: var(--accent-bg);
  border-color: var(--accent-weak);
}
</style>
