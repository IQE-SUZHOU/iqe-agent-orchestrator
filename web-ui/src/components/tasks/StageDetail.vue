<script setup lang="ts">
import { computed } from "vue";
import Icon from "../ui/Icon.vue";
import StatusTag from "../ui/StatusTag.vue";
import type { StageRun, SubtaskDetail, SubtaskRow } from "../../api/types";
import type { StageCell } from "../../utils/stageChain";
import { stageInput, stageOutput, stageRuns } from "../../utils/stageChain";
import { fmtTime, textOf } from "../../utils/format";
import { t } from "../../i18n";

/** 单个阶段的三段视图：输入 / 处理过程 / 输出。
 *
 *  诚实性说明（详见 docs/backend-gaps-tasks.md）：后端 trace 只存输出，不存逐阶段入参，
 *  所以「输入」一栏明说是「上一步的输出」或「子任务原始入参」，并附一句来源说明，
 *  不把它伪装成后端记录的入参。 */
const props = defineProps<{
  cell: StageCell;
  /** 该阶段的一份代表子任务详情（trace 里挑出本阶段的运行记录） */
  detail: SubtaskDetail | null;
  subtaskId: string | null;
  /** 跑到过该阶段的子任务，>1 时给一个切换器 */
  subOptions?: SubtaskRow[];
  loading?: boolean;
  error?: string | null;
}>();

const emit = defineEmits<{
  (e: "switch", subtaskId: string): void;
  (e: "close"): void;
}>();

const STATE_KEYS = {
  done: "tasks.stageDone",
  running: "tasks.stageRunning",
  pending: "tasks.stagePending",
  failed: "tasks.stageFailed",
} as const;

const runs = computed<StageRun[]>(() => stageRuns(props.detail ?? null, props.cell));
const input = computed(() => stageInput(props.detail ?? null, props.cell, runs.value));
const output = computed(() => stageOutput(runs.value));

const inputSource = computed(() => {
  if (input.value.kind === "prev_output")
    return t("tasks.inputPrev", { stage: input.value.fromStage ?? "-" });
  if (input.value.kind === "payload") return t("tasks.inputPayload");
  return "";
});

const stateLabel = computed(() => t(STATE_KEYS[props.cell.state]));

/** JSON 展开，超长截断——详情面板不是日志查看器。 */
function pretty(v: unknown): string {
  if (v === null || v === undefined) return "";
  let text: string;
  try {
    text = typeof v === "string" ? v : JSON.stringify(v, null, 2);
  } catch {
    text = String(v);
  }
  return text.length > 4000 ? `${text.slice(0, 4000)}\n…` : text;
}

function onSwitch(e: Event) {
  const id = (e.target as HTMLSelectElement).value;
  if (id) emit("switch", id);
}
</script>

<template>
  <section class="sd" :aria-label="t('tasks.stageDetailTitle', { stage: cell.stage })">
    <header class="sd-head">
      <h3 class="sd-title mono">{{ t("tasks.stageDetailTitle", { stage: cell.stage }) }}</h3>
      <span class="sd-state" :data-state="cell.state">
        <span class="dot" aria-hidden="true" />
        {{ stateLabel }}
      </span>
      <span v-if="cell.mode" class="sd-mode mono">{{ cell.mode }}</span>
      <span v-if="cell.attempts" class="sd-mode mono">{{ t("tasks.runsN", { n: cell.attempts }) }}</span>
      <select
        v-if="(subOptions?.length ?? 0) > 1"
        class="input sd-switch"
        :value="subtaskId"
        :aria-label="t('tasks.stageSwitch')"
        @change="onSwitch"
      >
        <option v-for="o in subOptions" :key="o.subtask_id" :value="o.subtask_id">
          {{ o.subtask_id }}
        </option>
      </select>
      <button type="button" class="btn-icon" :aria-label="t('tasks.closeDetail')" @click="emit('close')">
        <Icon name="close" :size="18" />
      </button>
    </header>

    <p v-if="subtaskId" class="sd-from mono">{{ t("tasks.stageFromSub", { id: subtaskId }) }}</p>
    <p v-else class="sd-from muted">{{ t("tasks.stageNoSub") }}</p>
    <p v-if="error" class="sd-err">{{ t("dash.loadFailed", { msg: error }) }}</p>

    <div v-if="loading && !detail" class="skeleton sk-sd" aria-hidden="true" />

    <div v-else class="sd-cols">
      <!-- 输入 -->
      <div class="sd-col">
        <h4 class="sd-h">
          {{ t("tasks.stageInput") }}
          <span v-if="inputSource" class="sd-sub">{{ inputSource }}</span>
        </h4>
        <p class="sd-gap">{{ t("tasks.inputGap") }}</p>
        <pre v-if="input.kind !== 'none'" class="sd-json mono">{{ pretty(input.value) }}</pre>
        <p v-else class="sd-none">{{ t("tasks.inputNone") }}</p>
      </div>

      <!-- 处理过程 -->
      <div class="sd-col">
        <h4 class="sd-h">
          {{ t("tasks.stageProcess") }}
          <span class="sd-sub">{{ t("tasks.runsN", { n: runs.length }) }}</span>
        </h4>
        <ul v-if="runs.length" class="sd-runs">
          <li v-for="(r, i) in runs" :key="r.id ?? i" class="sd-run">
            <span class="sd-run-top">
              <StatusTag :value="r.status" />
              <span v-if="r.attempt > 1" class="sd-aux mono">
                {{ t("tasks.attemptN", { n: r.attempt }) }}
              </span>
              <span v-if="r.mode" class="sd-aux mono">{{ r.mode }}</span>
              <span v-if="r.latency_ms !== null && r.latency_ms !== undefined" class="sd-aux mono">
                {{ r.latency_ms }} ms
              </span>
            </span>
            <span class="sd-aux mono">
              {{ fmtTime(r.started_at) }}{{ t("common.colon") }}{{ fmtTime(r.finished_at) }}
            </span>
            <span v-if="r.error" class="sd-run-err mono">
              {{ r.error.code ?? "error" }}{{ t("common.colon") }}{{ textOf(r.error.detail, 200) }}
            </span>
          </li>
        </ul>
        <p v-else class="sd-none">{{ t("tasks.noRuns") }}</p>
      </div>

      <!-- 输出 -->
      <div class="sd-col">
        <h4 class="sd-h">{{ t("tasks.stageOutput") }}</h4>
        <pre v-if="output" class="sd-json mono">{{ pretty(output) }}</pre>
        <p v-else class="sd-none">{{ t("tasks.outputNone") }}</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.sd {
  display: flex;
  flex-direction: column;
  gap: var(--sp-8);
  padding: var(--sp-14);
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  background: var(--surface-subtle);
}
.sd-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-8);
}
.sd-title {
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--text);
}
.sd-state {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-6);
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}
.dot {
  width: 7px;
  height: 7px;
  border-radius: var(--r-pill);
  background: var(--text-faint);
}
.sd-state[data-state="done"] .dot {
  background: var(--status-green);
}
.sd-state[data-state="running"] .dot {
  background: var(--status-blue);
}
.sd-state[data-state="failed"] .dot {
  background: var(--status-danger);
}
.sd-mode {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.sd-switch {
  margin-left: auto;
  width: auto;
  max-width: 320px;
}
.sd-from {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sd-from.muted {
  color: var(--text-faint);
}
.sd-err {
  font-size: var(--fs-secondary);
  color: var(--danger);
}
.sk-sd {
  height: 120px;
}
.sd-cols {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: var(--sp-14);
  align-items: start;
}
.sd-col {
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
  min-width: 0;
}
.sd-h {
  font-size: var(--fs-aux);
  font-weight: 600;
  color: var(--text);
}
.sd-sub {
  font-weight: 400;
  color: var(--text-muted);
}
.sd-gap {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.sd-json {
  margin: 0;
  padding: var(--sp-8);
  max-height: 260px;
  overflow: auto;
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-nav);
  background: var(--bg);
  font-size: var(--fs-aux);
  color: var(--text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
}
.sd-runs {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-8);
}
.sd-run {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding: var(--sp-8);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-nav);
  background: var(--bg);
}
.sd-run-top {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-8);
}
.sd-aux {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.sd-run-err {
  font-size: var(--fs-aux);
  color: var(--danger);
  word-break: break-word;
}
.sd-none {
  font-size: var(--fs-aux);
  color: var(--text-faint);
}
</style>
