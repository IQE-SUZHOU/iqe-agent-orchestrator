<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useMessage } from "naive-ui";
import Icon from "../components/ui/Icon.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import ListItem from "../components/ui/ListItem.vue";
import StatusTag from "../components/ui/StatusTag.vue";
import SpecSwitch from "../components/ui/SpecSwitch.vue";
import StatRow from "../components/ui/StatRow.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import StageRail from "../components/tasks/StageRail.vue";
import StageDetail from "../components/tasks/StageDetail.vue";
import { api } from "../api/client";
import type { TaskDetail, TaskRow, Totals } from "../api/types";
import { fmtNum, relTime, statusTone } from "../utils/format";
import {
  defaultStages,
  defaultStagesFromFlow,
  defaultStagesFromRules,
  dispatchStages,
  flowNote,
  pickBatchRepresentative,
  sortTasksByTimeDesc,
  taskStages,
  type StageCell,
  type TaskStageView,
} from "../utils/stageChain";
import { triggerRandOf } from "../utils/taskId";
import { t } from "../i18n";

/** B 型功能列表页（规范 §4.2 §5.2–§5.8 §8.2）：巡检任务台账。
 *  台账只有一级：一行 = 一条 job 级 task（GET /api/tasks），taskid 三段式，第 2 段就是
 *  这次下发给 monitor 的触发。点开一行看这条任务自己的阶段，以及同一次下发的其它任务
 *  （GET /api/tasks?dispatch_task_id=…）；标题行也可进 /tasks/:id 详情页。 */
const message = useMessage();

const REFRESH_MS = 5000;
const TASK_LIMIT = 100;

type TileTone = "neutral" | "accent" | "success" | "warning" | "danger";
/** 状态点色由 StatusTag 自己出（§2.1）；图标块只取 §5.5 的五档 tone。 */
function tileTone(v: string | null | undefined): TileTone {
  const tone = statusTone(v);
  if (tone === "running") return "accent";
  if (tone === "muted") return "neutral";
  return tone;
}

/* ── task 台账 ── */
const tasks = ref<TaskRow[]>([]);
const totals = ref<Totals | null>(null);
const loading = ref(false);
const error = ref<string | null>(null);
const auto = ref(false);
const taskQuery = ref("");
const selectedTaskId = ref<string | null>(null);

const statItems = computed(() => {
  const tot = totals.value;
  if (!tot) return [];
  return [
    { label: t("common.statTasks"), value: fmtNum(tot.tasks) },
    { label: t("common.statStageRuns"), value: fmtNum(tot.stage_runs) },
    { label: t("nav.plans"), value: fmtNum(tot.plans) },
    { label: t("common.statEvidence"), value: fmtNum(tot.evidence) },
    { label: "DLQ", value: fmtNum(tot.dlq) },
  ];
});

/* ── workflow 阶段：每行自己的 progress + 默认流程占位 ──
 *  007 之后台账行自带 progress（plan_steps / step_status / attempts），阶段轨直接从行里算。
 *  旧版那套「逐行打详情接口聚合任务」的按需载入已经删掉——二级清单没有了。 */
const defaultFlow = ref<StageCell[]>([]);

const filteredTasks = computed(() => {
  // 排序口径：taskid 内嵌时间倒序（最新在前）
  const sorted = sortTasksByTimeDesc(tasks.value);
  const q = taskQuery.value.trim().toLowerCase();
  if (!q) return sorted;
  return sorted.filter(
    (row) =>
      row.task_id.toLowerCase().includes(q) ||
      (row.pipeline ?? "").toLowerCase().includes(q) ||
      (row.scan_id ?? "").toLowerCase().includes(q),
  );
});

/** 台账行的阶段轨：行里有计划步骤就按真实计划画，没有就退回默认流程占位。 */
const rowViews = computed<Record<string, TaskStageView>>(() => {
  const out: Record<string, TaskStageView> = {};
  for (const row of tasks.value) out[row.task_id] = dispatchStages([row], defaultFlow.value);
  return out;
});

async function loadDefaultFlow(): Promise<void> {
  try {
    const res = await api.workflowModes();
    // 后端自带 key="default" 的编排，优先按它占位
    const fromFlow = defaultStagesFromFlow(res.default_flow);
    defaultFlow.value = fromFlow.length ? fromFlow : defaultStages(res.items);
  } catch {
    try {
      const wf = await api.workflows();
      defaultFlow.value = defaultStagesFromRules(wf.mode_rules);
    } catch {
      defaultFlow.value = []; // 都读不到就显式说「暂无阶段数据」，不编造链条
    }
  }
}

function taskDesc(row: TaskRow): string {
  const parts = [
    row.source ?? "-",
    row.job ? `#${row.build ?? "?"}` : "-",
    row.plan_source ?? "-",
    relTime(row.updated_at ?? row.created_at),
  ];
  if (row.blocked_reason) parts.push(String(row.blocked_reason).slice(0, 40));
  return parts.join(" · ");
}


function pick(f: Record<FilterKey, string>, key: FilterKey, value: string) {
  f[key] = value;
}

/* ── 选中 task 的批次视图：同一次下发派生的其它任务（本地筛选沿用台账交互） ── */
const batch = ref<TaskRow[]>([]);
const batchLoading = ref(false);
/** 选中行的下发 id；legacy 形状的 id 没有第 2 段，批次栏就明说「没有批次信息」 */
const batchDispatchId = ref<string | null>(null);

type FilterKey = "status" | "signal" | "source";
// chip 的 label 是后端原始值（closed/blocked…）不翻译；分组名与「全部」是文案，存键
const CHIP_GROUPS: {
  key: FilterKey;
  labelKey: string;
  chips: { value: string; label?: string; labelKey?: string }[];
}[] = [
  {
    key: "status",
    labelKey: "common.status",
    chips: [
      { value: "", labelKey: "common.all" },
      { value: "closed", label: "closed" },
      { value: "triaged", label: "triaged" },
      { value: "in_progress", label: "in_progress" },
      { value: "blocked", label: "blocked" },
      { value: "created", label: "created" },
    ],
  },
  {
    key: "signal",
    labelKey: "common.signal",
    chips: [
      { value: "", labelKey: "common.all" },
      { value: "error", label: "error" },
      { value: "warn", label: "warn" },
      { value: "info", label: "info" },
    ],
  },
  {
    key: "source",
    labelKey: "common.planSource",
    chips: [
      { value: "", labelKey: "common.all" },
      { value: "workflow", label: "workflow" },
      { value: "llm", label: "llm" },
    ],
  },
];

const filters = ref<Record<FilterKey, string>>({ status: "", signal: "", source: "" });
const query = ref("");

const filteredBatch = computed(() => {
  const f = filters.value;
  const q = query.value.trim().toLowerCase();
  return batch.value.filter((c) => {
    if (f.status && c.status !== f.status) return false;
    if (f.signal && (c.signal ?? "") !== f.signal) return false;
    if (f.source && (c.plan_source ?? "") !== f.source) return false;
    if (
      q &&
      !c.task_id.toLowerCase().includes(q) &&
      !(c.job ?? "").toLowerCase().includes(q)
    )
      return false;
    return true;
  });
});

/** 本地过滤后没有结果 ≠ 没有数据：文案区分两种情况。 */
const emptyTitle = computed(() =>
  query.value.trim() || filters.value.status || filters.value.signal || filters.value.source
    ? t("tasks.noMatch")
    : t("tasks.noBatchYet"),
);

function batchDesc(c: TaskRow): string {
  return [
    c.job ?? "-",
    c.signal ?? "-",
    c.plan_source ?? "-",
    c.workflow_key ?? "-",
    relTime(c.updated_at ?? c.created_at),
  ].join(" · ");
}

let seq = 0;
async function load(opts: { quiet?: boolean } = {}): Promise<void> {
  const mine = ++seq;
  loading.value = true;
  try {
    const [res, tot] = await Promise.all([api.tasks({ limit: TASK_LIMIT }), api.totals()]);
    if (mine !== seq) return; // 丢弃过期响应（自动刷新与手动点击可能交错）
    tasks.value = res.items;
    totals.value = tot;
    error.value = null;
    // 选中行不在最新台账里（比如刚被清库）就取消选中
    if (selectedTaskId.value && !res.items.some((x) => x.task_id === selectedTaskId.value)) {
      selectedTaskId.value = null;
    }
    // 选中行还在：它的批次可能刚变，静默跟上
    const selected = res.items.find((x) => x.task_id === selectedTaskId.value);
    if (selected) void loadBatch(selected, { quiet: true });
  } catch (e) {
    if (mine !== seq) return;
    const msg = (e as Error).message;
    error.value = msg; // 保留上次数据，页面不崩
    if (!opts.quiet) message.error(msg);
  } finally {
    if (mine === seq) loading.value = false;
  }
}

let batchSeq = 0;
/** 拉「同一次下发」派生的任务：按 dispatch_task_id 过滤台账（legacy 形状的 id 没有这个字段）。 */
async function loadBatch(row: TaskRow, opts: { quiet?: boolean } = {}): Promise<void> {
  const mine = ++batchSeq;
  batchDispatchId.value = row.dispatch_task_id ?? null;
  batch.value = [row]; // 先把自己摆上：没有批次信息时面板也不空
  if (!row.dispatch_task_id) {
    batchLoading.value = false;
    return;
  }
  batchLoading.value = true;
  try {
    const res = await api.tasks({ dispatch_task_id: row.dispatch_task_id, limit: 50 });
    if (mine !== batchSeq) return;
    batch.value = res.items.length ? res.items : [row];
  } catch (e) {
    if (mine !== batchSeq) return;
    const msg = (e as Error).message;
    if (!opts.quiet) message.error(msg);
    batch.value = [row];
  } finally {
    if (mine === batchSeq) batchLoading.value = false;
  }
}

/* ── 展开视图：task 级阶段轨 + 点某个阶段看输入/处理过程/输出 ── */
const expandedView = computed<TaskStageView>(() => dispatchStages(batch.value, defaultFlow.value));
const pickedStage = ref<number | null>(null);
const pickedCell = computed<StageCell | null>(
  () => (pickedStage.value === null ? null : expandedView.value.stages[pickedStage.value] ?? null),
);
/** 同批里跑到过该阶段的任务，供详情切换器用 */
const stageTaskOptions = computed<TaskRow[]>(() => {
  const cell = pickedCell.value;
  if (!cell) return [];
  return batch.value.filter((c) => taskStages(c).some((x) => x.stage === cell.stage));
});
const stageTaskId = ref<string | null>(null);
const stageDetail = ref<TaskDetail | null>(null);
const stageDetailLoading = ref(false);
const stageDetailError = ref<string | null>(null);

function resetStageDetail() {
  pickedStage.value = null;
  stageTaskId.value = null;
  stageDetail.value = null;
  stageDetailError.value = null;
}

function pickStage(i: number) {
  pickedStage.value = pickedStage.value === i ? null : i;
}

/** 面板根节点（同一时刻只有一条 task 展开，所以一个引用就够） */
const panelEl = ref<HTMLElement | null>(null);
function setPanelRef(el: unknown) {
  panelEl.value = (el as HTMLElement | null) ?? null;
}

const flowNoteText = computed(() => flowNote(expandedView.value));

/** 点台账行上的阶段胶囊：没展开先展开，然后选中这一步并把面板滚进视野。 */
async function openStage(row: TaskRow, i: number) {
  const wasOpen = selectedTaskId.value === row.task_id;
  if (!wasOpen) {
    selectedTaskId.value = row.task_id;
    filters.value = { status: "", signal: "", source: "" };
    query.value = "";
    resetStageDetail();
    await loadBatch(row);
  }
  pickStage(i);
  await nextTick();
  panelEl.value?.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

let sdSeq = 0;
async function loadStageDetail(opts: { quiet?: boolean } = {}): Promise<void> {
  const mine = ++sdSeq;
  const id = stageTaskId.value;
  if (!id) {
    stageDetail.value = null;
    stageDetailError.value = null;
    stageDetailLoading.value = false;
    return;
  }
  stageDetailLoading.value = true;
  try {
    const d = await api.taskDetail(id);
    if (mine !== sdSeq) return;
    stageDetail.value = d;
    stageDetailError.value = null;
  } catch (e) {
    if (mine !== sdSeq) return;
    stageDetail.value = null;
    const msg = (e as Error).message;
    stageDetailError.value = msg;
    if (!opts.quiet) message.error(msg);
  } finally {
    if (mine === sdSeq) stageDetailLoading.value = false;
  }
}

// 换阶段：优先看选中那条；它没跑到这一步，就换同批里最能说明这一步的任务
watch(
  () => pickedCell.value?.key,
  () => {
    const cell = pickedCell.value;
    if (!cell) {
      stageTaskId.value = null;
      void loadStageDetail();
      return;
    }
    const selected = batch.value.find((r) => r.task_id === selectedTaskId.value);
    const selectedReached = selected ? taskStages(selected).some((x) => x.stage === cell.stage) : false;
    stageTaskId.value = selectedReached
      ? (selected as TaskRow).task_id
      : pickBatchRepresentative(batch.value, cell.stage)?.task_id ?? null;
    void loadStageDetail();
  },
);
watch(stageTaskId, () => void loadStageDetail());

function toggleTask(row: TaskRow) {
  if (selectedTaskId.value === row.task_id) {
    selectedTaskId.value = null;
    batch.value = [];
    batchDispatchId.value = null;
    resetStageDetail();
    return;
  }
  selectedTaskId.value = row.task_id;
  resetStageDetail();
  filters.value = { status: "", signal: "", source: "" };
  query.value = "";
  void loadBatch(row);
}

function clearFilters() {
  filters.value = { status: "", signal: "", source: "" };
  query.value = "";
}

function refreshSelected(opts: { quiet?: boolean } = {}) {
  const row = tasks.value.find((x) => x.task_id === selectedTaskId.value);
  if (!row) return;
  void loadBatch(row, opts).then(() => loadStageDetail(opts));
}

function refreshNow() {
  void load();
  refreshSelected();
}

let timer: number | null = null;
function stopTimer() {
  if (timer !== null) {
    window.clearInterval(timer);
    timer = null;
  }
}
function startTimer() {
  stopTimer();
  timer = window.setInterval(() => {
    if (document.hidden) return; // 后台标签页不打扰
    void load({ quiet: true });
    refreshSelected({ quiet: true });
  }, REFRESH_MS);
}

watch(auto, (on) => (on ? startTimer() : stopTimer()));

onMounted(() => {
  void loadDefaultFlow();
  void load();
});
onBeforeUnmount(() => {
  stopTimer();
});
</script>

<template>
  <PageLayout type="B">
    <template #head>
      <PageHeader
        :title="t('nav.tasks')"
        :subtitle="t('tasks.subtitle')"
        :hint="t('tasks.hint')"
      >
        <template #actions>
          <span class="auto-note">{{ t("dash.autoNote") }}</span>
          <SpecSwitch v-model:checked="auto" :label="t('tasks.autoLabel')" />
          <button type="button" class="btn-icon" :aria-label="t('tasks.refreshAria')" @click="refreshNow">
            <Icon name="refresh" :size="20" />
          </button>
        </template>
      </PageHeader>
    </template>

    <!-- 页头下第一块：总量指标（StatRow，无卡片无描边） -->
    <div class="metrics">
      <StatRow v-if="totals" :items="statItems" />
      <div v-else-if="loading" class="skeleton sk-stat" aria-hidden="true" />
    </div>

    <p v-if="error" class="err">{{ t("dash.loadFailed", { msg: error }) }}</p>
    <p v-if="error" class="err-hint">{{ t("dash.loadFailedHint") }}</p>

    <SectionHeader :title="t('tasks.inspections')" :count="filteredTasks.length" />
    <div class="filter-row">
      <label class="filter-label" for="task-filter">{{ t("tasks.localSearch") }}</label>
      <input
        id="task-filter"
        v-model="taskQuery"
        class="input search"
        type="search"
        :placeholder="t('tasks.taskFilterPlaceholder')"
        :aria-label="t('tasks.taskFilterAria')"
      />
    </div>
    <p class="list-note">{{ t("tasks.sortNote") }}</p>
    <div v-if="loading && !tasks.length" class="list" aria-busy="true">
      <div v-for="i in 2" :key="i" class="skeleton sk-row" aria-hidden="true" />
    </div>
    <div v-else-if="filteredTasks.length" class="list">
      <!-- 一张 task 卡：标题行可点（展开/收起这条任务所在的批次），阶段胶囊各自可点（直接看那一步）。
           展开的抽屉就在这一行正下方——之前挂在整张列表末尾，点了看不见。 -->
      <div
        v-for="row in filteredTasks"
        :key="row.task_id"
        :data-task-id="row.task_id"
        class="task-item"
      >
        <div class="task-row" :class="{ picked: selectedTaskId === row.task_id }">
          <button
            type="button"
            class="task-open"
            :aria-expanded="selectedTaskId === row.task_id"
            @click="toggleTask(row)"
          >
            <span class="task-main">
              <span class="task-title mono">{{ row.job ? `${row.pipeline ?? "-"} #${row.build ?? "?"}` : (row.pipeline ?? "-") }}</span>
              <span class="task-desc mono">{{ taskDesc(row) }}</span>
            </span>
            <span class="task-id mono">{{ row.task_id }}</span>
            <StatusTag :value="row.status" />
          </button>
          <!-- 阶段轨：完成 / 进行中 / 未执行（+ 受阻）；点一格直接展开并定位到这一步 -->
          <StageRail
            class="task-rail"
            dense
            interactive
            :stages="rowViews[row.task_id]?.stages ?? []"
            :source="rowViews[row.task_id]?.source ?? 'empty'"
            :workflow-keys="rowViews[row.task_id]?.workflowKeys"
            :picked-index="selectedTaskId === row.task_id ? pickedStage : null"
            @pick="(i: number) => openStage(row, i)"
          />
        </div>

        <div v-if="selectedTaskId === row.task_id" :ref="setPanelRef" class="task-panel">
          <div class="panel-head">
            <span class="panel-title">{{ t("tasks.batchOf", { pipeline: row.pipeline ?? "-" }) }}</span>
            <span class="panel-count tnum">{{ filteredBatch.length }}</span>
          </div>
          <p class="task-context mono">
            taskid {{ row.task_id }}
            <template v-if="row.dispatch_task_id"> · {{ t("tasks.dispatchLabel", { id: row.dispatch_task_id }) }}</template>
            <template v-else> · {{ t("tasks.legacyNoBatch") }}</template>
            <template v-if="triggerRandOf(row.task_id)"> · {{ t("tasks.triggerRandNote", { rand: triggerRandOf(row.task_id) as string }) }}</template>
            <template v-if="row.pipeline_url"> · {{ row.pipeline_url }}</template>
          </p>

          <p class="panel-flow">
            <span>{{ t(flowNoteText.key, flowNoteText.params) }}</span>
            <span v-if="expandedView.stages.length" class="panel-hint">{{ t("tasks.stageHint") }}</span>
          </p>

          <StageDetail
            v-if="pickedCell"
            :cell="pickedCell"
            :detail="stageDetail"
            :task-id="stageTaskId"
            :task-options="stageTaskOptions"
            :loading="stageDetailLoading"
            :error="stageDetailError"
            @switch="(id: string) => (stageTaskId = id)"
            @close="pickedStage = null"
          />

          <div class="filters">
            <div
              v-for="g in CHIP_GROUPS"
              :key="g.key"
              class="filter-row"
              role="group"
              :aria-label="t('tasks.groupAria', { group: t(g.labelKey) })"
            >
              <span class="filter-label">{{ t(g.labelKey) }}</span>
              <button
                v-for="c in g.chips"
                :key="c.value || 'all'"
                type="button"
                class="chip"
                :aria-pressed="filters[g.key] === c.value"
                @click="pick(filters, g.key, c.value)"
              >
                {{ c.labelKey ? t(c.labelKey) : c.label ?? c.value }}
              </button>
            </div>
            <div class="filter-row">
              <label class="filter-label" for="batch-filter">{{ t("tasks.localSearch") }}</label>
              <input
                id="batch-filter"
                v-model="query"
                class="input search"
                type="search"
                :placeholder="t('tasks.batchSearchPlaceholder')"
                :aria-label="t('tasks.batchSearchAria')"
              />
            </div>
          </div>
          <div v-if="batchLoading && !batch.length" class="list" aria-busy="true">
            <div v-for="i in 2" :key="i" class="skeleton sk-row" aria-hidden="true" />
          </div>
          <div v-else-if="filteredBatch.length" class="list">
            <ListItem
              v-for="c in filteredBatch"
              :key="c.task_id"
              :to="`/tasks/${c.task_id}`"
              icon="flask"
              :tone="tileTone(c.status)"
              :title="c.task_id"
              :description="batchDesc(c)"
            >
              <template #control>
                <StatusTag :value="c.status" />
              </template>
            </ListItem>
          </div>
          <EmptyState v-else :title="emptyTitle" :hint="t('tasks.noBatchHint')">
            <template #action>
              <button type="button" class="btn-secondary" @click="clearFilters">{{ t("tasks.clearChipFilters") }}</button>
            </template>
          </EmptyState>
        </div>
      </div>
    </div>
  </PageLayout>
</template>

<style scoped>
/* 页头右侧的开关说明文字（13 灰，不承载状态语义） */
.auto-note {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

/* 页头 → 首个内容块留白（§2.4 靠留白分组） */
.metrics {
  padding-top: var(--sp-26);
}
/* 首次读取的骨架（§6.1 loading） */
.sk-stat {
  height: 44px;
}
.sk-row {
  height: var(--row-h);
}

/* 错误文案（§6.1 error）：danger 文案 + 14 灰说明，不整块变红 */
.err {
  margin-top: var(--sp-16);
  font-size: var(--fs-body);
  color: var(--danger);
}
.err-hint {
  margin-top: var(--sp-8);
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
}

/* task 台账卡：标题行（按钮）+ 阶段轨（一排小按钮），两者都能点，互不嵌套 */
.task-item {
  display: flex;
  flex-direction: column;
  gap: var(--sp-8);
}
.task-row {
  display: flex;
  flex-direction: column;
  gap: var(--sp-8);
  padding: var(--sp-10) var(--sp-12);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-nav);
  background: var(--bg);
  transition: background var(--t-hover), border-color var(--t-hover);
}
.task-row:hover {
  background: var(--surface-subtle);
}
.task-row.picked {
  background: var(--surface-selected);
  border-color: var(--border);
}
.task-open {
  display: flex;
  align-items: center;
  gap: var(--sp-12);
  width: 100%;
  padding: 0;
  border: 0;
  border-radius: var(--r-nav);
  background: none;
  font: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;
}
.task-open:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}
.task-main {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  min-width: 0;
  flex: 1;
}
.task-title {
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--text);
}
.task-desc {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-id {
  flex: none;
  max-width: 40%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}

/* 排序口径说明（13 灰，跟在筛选行后面） */
.list-note {
  margin-top: calc(var(--sp-8) * -1);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

/* 台账行内的阶段轨：紧跟描述行，不抢 taskid 的宽度 */
.task-rail {
  margin-top: var(--sp-6);
}

/* 展开的抽屉：挂在被点那条行的正下方 */
.task-panel {
  display: flex;
  flex-direction: column;
  gap: var(--sp-14);
  padding: var(--sp-14);
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  background: var(--surface-subtle);
}
.panel-head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-8);
}
.panel-title {
  font-size: var(--fs-secondary);
  font-weight: 600;
  color: var(--text);
}
.panel-count {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.panel-flow {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-8) var(--sp-14);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.panel-hint {
  color: var(--text-faint);
}

/* 选中 task 的上下文行：mono 一句，说明当前展开的是哪条 task */
.task-context {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  word-break: break-all;
}

/* 筛选组：留白分组，无底色无分割线（§2.4） */
.filters {
  display: flex;
  flex-direction: column;
  gap: var(--sp-14);
}
.filter-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-8);
}
.filter-row + .filter-row {
  margin-top: var(--sp-14);
}
.filter-label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  min-width: 76px;
}
.search {
  width: min(420px, 100%);
}
</style>
