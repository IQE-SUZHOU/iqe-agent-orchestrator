<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useDialog, useMessage } from "naive-ui";
import PageLayout from "../components/ui/PageLayout.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import TabsBar from "../components/ui/TabsBar.vue";
import SpecSwitch from "../components/ui/SpecSwitch.vue";
import StatusTag from "../components/ui/StatusTag.vue";
import ListItem from "../components/ui/ListItem.vue";
import Icon from "../components/ui/Icon.vue";
import { api, ApiError } from "../api/client";
import type { ReviewBreakpoint, ReviewPause, TaskRow } from "../api/types";
import { fmtTime } from "../utils/format";
import { sortTasksByTimeDesc, taskStages, type StageCell } from "../utils/stageChain";
import { t } from "../i18n";

/** 检查点与暂停（review-pauses 分支）：
 *  - 上半：选中任务的阶段链（链 = 编排层 progress.plan_steps，本页不造链），
 *    圆圈点击 = 设/拆断点（per-task per-step，已完成步骤后端拒绝，禁点）；
 *  - 下半：暂停台账收件箱，waiting 行展开可 confirm / override（写接口，二次确认）。
 *  断点是一次性的：命中即拆（graph 命中即 delete_breakpoint），同一步再进入不会二次暂停。 */

const REFRESH_MS = 3000;
const ACTOR_KEY = "iqe.ui.reviewActor";

const tasks = ref<TaskRow[]>([]);
const pauses = ref<ReviewPause[]>([]);
const bps = ref<ReviewBreakpoint[]>([]);
const selectedId = ref("");
const tab = ref<"waiting" | "all">("waiting");
const auto = ref(true);
const busy = ref(false);
const expanded = ref("");
const loadError = ref("");
const overrideDraft = ref<Record<string, string>>({});
const reasonDraft = ref<Record<string, string>>({});

function readActor(): string {
  try {
    return localStorage.getItem(ACTOR_KEY) ?? "";
  } catch {
    return "";
  }
}
const actor = ref(readActor());
function saveActor(): void {
  try {
    localStorage.setItem(ACTOR_KEY, actor.value.trim());
  } catch {
    /* ignore */
  }
}

const dialog = useDialog();
const msg = useMessage();

function errText(e: unknown): string {
  return e instanceof ApiError ? e.message : String(e);
}

const selectedTask = computed(() => tasks.value.find((x) => x.task_id === selectedId.value) ?? null);
const chain = computed(() => (selectedTask.value ? taskStages(selectedTask.value) : []));
const bpSteps = computed(() => new Set(bps.value.map((b) => b.step_id)));
const waitingCount = computed(() => pauses.value.filter((p) => p.status === "waiting").length);
const displayPauses = computed(() =>
  tab.value === "waiting" ? pauses.value.filter((p) => p.status === "waiting") : pauses.value,
);
const tabs = computed(() => [
  { key: "waiting", label: t("checkpoints.tabWaiting") },
  { key: "all", label: t("checkpoints.tabAll") },
]);

function waitingFor(stepId: string): ReviewPause[] {
  return pauses.value.filter(
    (p) => p.task_id === selectedId.value && p.step_id === stepId && p.status === "waiting",
  );
}

async function loadBps(): Promise<void> {
  if (!selectedId.value) {
    bps.value = [];
    return;
  }
  try {
    bps.value = (await api.reviewBreakpoints(selectedId.value)).items;
  } catch (e) {
    loadError.value = t("checkpoints.loadFailed", { msg: errText(e) });
  }
}

async function load(): Promise<void> {
  try {
    const [tr, pr] = await Promise.all([
      api.tasks({ limit: 50 }),
      api.reviewPauses(tab.value === "waiting" ? "waiting" : undefined, 50),
    ]);
    tasks.value = sortTasksByTimeDesc(tr.items);
    pauses.value = pr.items;
    loadError.value = "";
    if (!selectedId.value) {
      // 默认选中：优先一条正在等审核的任务，否则最新一条
      const waiting = tasks.value.find((x) => x.status === "waiting_review");
      selectedId.value = (waiting ?? tasks.value[0])?.task_id ?? "";
    }
    await loadBps();
  } catch (e) {
    loadError.value = t("checkpoints.loadFailed", { msg: errText(e) });
  }
}

watch(selectedId, () => void loadBps());
watch(tab, () => void load());

let timer: number | undefined;
onMounted(() => {
  void load();
  timer = window.setInterval(() => {
    if (document.hidden) return;
    void load();
  }, REFRESH_MS);
});
onBeforeUnmount(() => window.clearInterval(timer));

async function toggleBp(c: StageCell): Promise<void> {
  if (!selectedId.value || busy.value) return;
  // 已完成的步骤后端会 409（step_already_completed），直接禁点
  if (c.state === "done") return;
  busy.value = true;
  try {
    if (bpSteps.value.has(c.key)) {
      await api.deleteReviewBreakpoint(selectedId.value, c.key);
      msg.success(t("checkpoints.bpRemoved", { step: c.stage }));
    } else {
      await api.addReviewBreakpoint(selectedId.value, c.key);
      msg.success(t("checkpoints.bpAdded", { step: c.stage }));
    }
    await loadBps();
  } catch (e) {
    msg.error(errText(e));
  } finally {
    busy.value = false;
  }
}

function onTab(key: string): void {
  tab.value = key === "all" ? "all" : "waiting";
}

function toggleExpand(p: ReviewPause): void {
  expanded.value = expanded.value === p.pause_id ? "" : p.pause_id;
}

function pauseTitle(p: ReviewPause): string {
  return `${p.task_id}#${p.gen} · ${p.step_id}`;
}
function pauseDesc(p: ReviewPause): string {
  return t("checkpoints.pauseDesc", {
    mode: p.mode,
    attempt: p.attempt,
    time: fmtTime(p.created_at, "md"),
  });
}
function pauseToneValue(status: string): string {
  if (status === "waiting") return "waiting_review";
  if (status === "resuming") return "running";
  if (status === "done") return "passed";
  return status;
}
function pauseStatusLabel(status: string): string {
  if (status === "waiting") return t("checkpoints.stateWaiting");
  if (status === "resuming") return t("checkpoints.stateResuming");
  if (status === "done") return t("checkpoints.stateDone");
  return status;
}
function decidedLine(p: ReviewPause): string {
  const d = p.decision ?? {};
  return t("checkpoints.decidedLine", {
    action: String(d.action ?? "-"),
    actor: String(d.actor ?? "-"),
    time: fmtTime(p.decided_at, "md"),
  });
}
function optionLabel(row: TaskRow): string {
  return `${row.task_id} · ${row.status}${row.job ? ` · ${row.job}` : ""}`;
}
function jsonText(v: unknown): string {
  return JSON.stringify(v ?? null, null, 2);
}

function resume(pause: ReviewPause, action: "confirm" | "override"): void {
  if (!actor.value.trim()) {
    msg.error(t("checkpoints.actorMissing"));
    return;
  }
  let output: Record<string, unknown> | undefined;
  if (action === "override") {
    try {
      const parsed: unknown = JSON.parse(overrideDraft.value[pause.pause_id] ?? "");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("shape");
      output = parsed as Record<string, unknown>;
    } catch {
      msg.error(t("checkpoints.jsonBad"));
      return;
    }
  }
  dialog.warning({
    title: t("checkpoints.dialogTitle"),
    content: t("checkpoints.dialogBody", { pause: pause.pause_id, action }),
    positiveText: t("checkpoints.dialogOk"),
    negativeText: t("checkpoints.dialogCancel"),
    onPositiveClick: async () => {
      try {
        await api.resumeReview(pause.pause_id, {
          action,
          actor: actor.value.trim(),
          reason: reasonDraft.value[pause.pause_id]?.trim() || undefined,
          output,
        });
        saveActor();
        msg.success(t("checkpoints.resumeOk"));
        expanded.value = "";
        await load();
      } catch (e) {
        msg.error(errText(e));
      }
    },
  });
}

const STATE_LABEL: Record<StageCell["state"], string> = {
  done: "tasks.stageDone",
  running: "tasks.stageRunning",
  pending: "tasks.stagePending",
  failed: "tasks.stageFailed",
};
function nodeAria(c: StageCell): string {
  const parts = [`${c.stage}`, t(STATE_LABEL[c.state])];
  if (bpSteps.value.has(c.key)) parts.push(t("checkpoints.bpSet"));
  if (waitingFor(c.key).length) parts.push(t("checkpoints.waitingBadge"));
  return parts.join(" · ");
}
</script>

<template>
  <PageLayout type="B">
    <template #head>
      <PageHeader
        :title="t('checkpoints.title')"
        :subtitle="t('checkpoints.subtitle')"
        :hint="t('checkpoints.hint')"
      >
        <template #actions>
          <SpecSwitch
            :checked="auto"
            :label="t('checkpoints.autoRefresh')"
            @update:checked="auto = $event"
          />
          <button
            type="button"
            class="btn-icon"
            :aria-label="t('checkpoints.refresh')"
            @click="load()"
          >
            <Icon name="refresh" :size="18" />
          </button>
        </template>
      </PageHeader>
    </template>

    <p v-if="loadError" class="error-line">{{ loadError }}</p>

    <SectionHeader :title="t('checkpoints.chainTitle')" />
    <p v-if="!tasks.length" class="muted">{{ t("checkpoints.taskNone") }}</p>
    <template v-else>
      <div class="task-bar">
        <label class="task-label" for="cp-task-select">{{ t("checkpoints.taskLabel") }}</label>
        <select id="cp-task-select" v-model="selectedId" class="input select-el">
          <option v-for="row in tasks" :key="row.task_id" :value="row.task_id">
            {{ optionLabel(row) }}
          </option>
        </select>
      </div>

      <div v-if="chain.length" class="chain">
        <template v-for="(c, i) in chain" :key="c.key">
          <span v-if="i > 0" class="link" aria-hidden="true" />
          <button
            type="button"
            class="node"
            :data-state="c.state"
            :data-bp="bpSteps.has(c.key)"
            :data-waiting="waitingFor(c.key).length > 0"
            :data-locked="c.state === 'done'"
            :disabled="busy"
            :aria-label="nodeAria(c)"
            :title="nodeAria(c)"
            @click="toggleBp(c)"
          >
            <span class="circle">
              <Icon
                v-if="bpSteps.has(c.key) || waitingFor(c.key).length > 0"
                name="pause"
                :size="12"
              />
            </span>
            <span class="node-name mono">{{ c.stage }}</span>
            <span v-if="waitingFor(c.key).length" class="wait-pill">
              {{ t("checkpoints.waitingBadge") }}
            </span>
          </button>
        </template>
      </div>
      <p v-else class="muted">{{ t("checkpoints.chainEmpty") }}</p>
    </template>

    <SectionHeader :title="t('checkpoints.sectionPauses')" :count="waitingCount" />
    <TabsBar :items="tabs" :active="tab" @update:active="onTab" />
    <p v-if="!displayPauses.length" class="muted">{{ t("checkpoints.emptyPauses") }}</p>
    <div v-else class="list">
      <div v-for="p in displayPauses" :key="p.pause_id">
        <ListItem
          icon="pause"
          tone="warning"
          interactive
          :title="pauseTitle(p)"
          :description="pauseDesc(p)"
          @click="toggleExpand(p)"
        >
          <template #badge>
            <StatusTag :value="pauseToneValue(p.status)" :label="pauseStatusLabel(p.status)" />
          </template>
        </ListItem>

        <div v-if="expanded === p.pause_id" class="pause-detail">
          <p class="detail-label">{{ t("checkpoints.outputLabel") }}</p>
          <pre class="json-view">{{ jsonText(p.agent_output) }}</pre>

          <template v-if="p.status === 'waiting'">
            <div class="form-row">
              <span class="task-label">{{ t("checkpoints.actorLabel") }}</span>
              <input v-model="actor" class="input" type="text" />
            </div>
            <div class="form-row">
              <span class="task-label">{{ t("checkpoints.reasonLabel") }}</span>
              <input v-model="reasonDraft[p.pause_id]" class="input" type="text" />
            </div>
            <p class="detail-label">{{ t("checkpoints.overrideLabel") }}</p>
            <textarea
              v-model="overrideDraft[p.pause_id]"
              class="input code-area"
              rows="6"
            ></textarea>
            <div class="actions-row">
              <button
                type="button"
                class="btn-secondary"
                :disabled="busy"
                @click="resume(p, 'confirm')"
              >
                {{ t("checkpoints.confirmBtn") }}
              </button>
              <button
                type="button"
                class="btn-secondary"
                :disabled="busy"
                @click="resume(p, 'override')"
              >
                {{ t("checkpoints.overrideBtn") }}
              </button>
            </div>
          </template>
          <template v-else-if="p.decision">
            <p class="muted">{{ decidedLine(p) }}</p>
            <pre class="json-view">{{ jsonText(p.decision) }}</pre>
          </template>
        </div>
      </div>
    </div>
  </PageLayout>
</template>

<style scoped>
.error-line {
  margin-top: var(--sp-12);
  font-size: var(--fs-secondary);
  color: var(--status-danger);
}
.muted {
  font-size: var(--fs-secondary);
  color: var(--text-muted);
}
.task-bar {
  display: flex;
  align-items: center;
  gap: var(--sp-12);
}
.task-label {
  flex: none;
  font-size: var(--fs-secondary);
  color: var(--text-muted);
}
.select-el {
  flex: 1 1 auto;
  min-width: 0;
  max-width: 720px;
  font-family: var(--font-mono);
}

/* 圆圈链：圆 34，连线 1px，圆心与线对齐（17 = 34/2） */
.chain {
  display: flex;
  align-items: flex-start;
  margin-top: var(--sp-24);
  padding: var(--sp-8) 0;
  overflow-x: auto;
}
.node {
  flex: none;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-6);
  padding: 0 var(--sp-8);
  border: none;
  border-radius: var(--r-nav);
  background: none;
  font: inherit;
  cursor: pointer;
}
.node[data-locked="true"] {
  cursor: default;
}
.link {
  flex: 1 1 0;
  min-width: 24px;
  height: 1px;
  margin-top: 17px;
  background: var(--border);
}
.circle {
  width: 34px;
  height: 34px;
  border-radius: var(--r-pill);
  border: 1.5px solid var(--border);
  background: var(--bg);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--text-muted);
  transition: border-color var(--t-hover), background var(--t-hover), color var(--t-hover);
}
.node:hover:not([data-locked="true"]) .circle {
  border-color: var(--text-muted);
}
.node-name {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
  white-space: nowrap;
}
.wait-pill {
  font-size: var(--fs-min);
  color: var(--status-orange);
  border: 1px solid var(--border);
  border-radius: var(--r-pill);
  padding: 1px 8px;
  white-space: nowrap;
}
.node[data-state="done"] .circle {
  background: var(--status-green);
  border-color: var(--status-green);
}
.node[data-state="running"] .circle {
  border-width: 2px;
  border-color: var(--status-blue);
  color: var(--status-blue);
}
.node[data-state="failed"] .circle {
  border-width: 2px;
  border-color: var(--status-danger);
  color: var(--status-danger);
}
/* 等审核与已设断点都要盖在基础态上：waiting 管颜色，bp 只改虚线 */
.node[data-waiting="true"] .circle {
  border-width: 2px;
  border-color: var(--status-orange);
  color: var(--status-orange);
}
.node[data-bp="true"] .circle {
  border-style: dashed;
}
.node[data-bp="true"]:not([data-waiting="true"]) .circle {
  color: var(--accent);
  border-color: var(--accent);
}

.pause-detail {
  margin-left: var(--sp-24);
  padding: var(--sp-8) var(--sp-16) var(--sp-16);
  border-left: 2px solid var(--border);
}
.detail-label {
  margin-top: var(--sp-16);
  font-size: var(--fs-secondary);
  font-weight: 600;
  color: var(--text);
}
.json-view {
  margin-top: var(--sp-8);
  padding: var(--sp-12);
  max-height: 260px;
  overflow: auto;
  white-space: pre;
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  background: var(--surface-subtle);
  font-family: var(--font-mono);
  font-size: var(--fs-aux);
  color: var(--text);
}
.form-row {
  display: flex;
  align-items: center;
  gap: var(--sp-12);
  margin-top: var(--sp-12);
}
.form-row .input {
  flex: 1 1 auto;
}
.code-area {
  height: auto;
  margin-top: var(--sp-8);
  padding: 10px 12px;
  font-family: var(--font-mono);
  resize: vertical;
}
.actions-row {
  display: flex;
  gap: var(--sp-12);
  margin-top: var(--sp-16);
}
</style>
