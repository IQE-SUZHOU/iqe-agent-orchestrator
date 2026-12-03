<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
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
import { api } from "../api/client";
import type { SubtaskRow, TaskRow, Totals } from "../api/types";
import { fmtNum, relTime, statusTone } from "../utils/format";
import { t } from "../i18n";

/** B 型功能列表页（规范 §4.2 §5.2–§5.8 §8.2）：巡检任务台账。
 *  两级视图：上层是 pipeline 级 task 台账（GET /api/tasks，每 pipeline 一条），
 *  点开一条后下方内嵌该 task 的 job 级 subtask 列表（GET /api/tasks/{id}），
 *  subtask 行点击进 /subtasks/:id 详情。筛选/搜索沿用原台账交互。 */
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
    { label: t("common.statSubtasks"), value: fmtNum(tot.subtasks) },
    { label: t("common.statStageRuns"), value: fmtNum(tot.stage_runs) },
    { label: t("nav.plans"), value: fmtNum(tot.plans) },
    { label: t("common.statEvidence"), value: fmtNum(tot.evidence) },
    { label: "DLQ", value: fmtNum(tot.dlq) },
  ];
});

const filteredTasks = computed(() => {
  const q = taskQuery.value.trim().toLowerCase();
  if (!q) return tasks.value;
  return tasks.value.filter(
    (row) =>
      row.task_id.toLowerCase().includes(q) ||
      row.pipeline.toLowerCase().includes(q) ||
      (row.scan_id ?? "").toLowerCase().includes(q),
  );
});

const selectedTask = computed(
  () => tasks.value.find((row) => row.task_id === selectedTaskId.value) ?? null,
);

function taskDesc(row: TaskRow): string {
  const n = row.subtask_count ?? 0;
  const done = row.subtask_closed ?? 0;
  const parts = [
    row.source ?? "-",
    t("tasks.subtaskCount", { done, n }),
    relTime(row.updated_at ?? row.created_at),
  ];
  const err = row.error as { code?: string } | null;
  if (err?.code) parts.push(err.code);
  return parts.join(" · ");
}

function pick(f: Record<FilterKey, string>, key: FilterKey, value: string) {
  f[key] = value;
}

/* ── 选中 task 的 subtask 列表（本地筛选/搜索沿用原台账交互） ── */
const subtasks = ref<SubtaskRow[]>([]);
const subtasksLoading = ref(false);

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

const filteredSubtasks = computed(() => {
  const f = filters.value;
  const q = query.value.trim().toLowerCase();
  return subtasks.value.filter((c) => {
    if (f.status && c.status !== f.status) return false;
    if (f.signal && (c.signal ?? "") !== f.signal) return false;
    if (f.source && (c.plan_source ?? "") !== f.source) return false;
    if (
      q &&
      !c.subtask_id.toLowerCase().includes(q) &&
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
    : t("tasks.noSubtasksYet"),
);

function subtaskDesc(c: SubtaskRow): string {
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
  } catch (e) {
    if (mine !== seq) return;
    const msg = (e as Error).message;
    error.value = msg; // 保留上次数据，页面不崩
    if (!opts.quiet) message.error(msg);
  } finally {
    if (mine === seq) loading.value = false;
  }
}

let subSeq = 0;
async function loadSubtasks(taskId: string, opts: { quiet?: boolean } = {}): Promise<void> {
  const mine = ++subSeq;
  subtasksLoading.value = true;
  try {
    const res = await api.taskDetail(taskId);
    if (mine !== subSeq) return;
    subtasks.value = res.subtasks;
  } catch (e) {
    if (mine !== subSeq) return;
    const msg = (e as Error).message;
    if (!opts.quiet) message.error(msg);
    subtasks.value = [];
  } finally {
    if (mine === subSeq) subtasksLoading.value = false;
  }
}

function toggleTask(row: TaskRow) {
  if (selectedTaskId.value === row.task_id) {
    selectedTaskId.value = null;
    subtasks.value = [];
    return;
  }
  selectedTaskId.value = row.task_id;
  filters.value = { status: "", signal: "", source: "" };
  query.value = "";
  void loadSubtasks(row.task_id);
}

function clearFilters() {
  filters.value = { status: "", signal: "", source: "" };
  query.value = "";
}

function refreshNow() {
  void load();
  if (selectedTaskId.value) void loadSubtasks(selectedTaskId.value);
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
    if (selectedTaskId.value) void loadSubtasks(selectedTaskId.value, { quiet: true });
  }, REFRESH_MS);
}

watch(auto, (on) => (on ? startTimer() : stopTimer()));

onMounted(() => {
  void load();
});
onBeforeUnmount(stopTimer);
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
    <div v-if="loading && !tasks.length" class="list" aria-busy="true">
      <div v-for="i in 2" :key="i" class="skeleton sk-row" aria-hidden="true" />
    </div>
    <div v-else-if="filteredTasks.length" class="list">
      <button
        v-for="row in filteredTasks"
        :key="row.task_id"
        type="button"
        class="task-row"
        :class="{ picked: selectedTaskId === row.task_id }"
        :aria-pressed="selectedTaskId === row.task_id"
        @click="toggleTask(row)"
      >
        <span class="task-main">
          <span class="task-title mono">{{ row.pipeline }}</span>
          <span class="task-desc mono">{{ taskDesc(row) }}</span>
        </span>
        <span class="task-id mono">{{ row.task_id }}</span>
        <StatusTag :value="row.status" />
      </button>
    </div>
    <EmptyState
      v-else
      :title="t('tasks.noTasks')"
      :hint="t('tasks.noTasksHint')"
    >
      <template #action>
        <button type="button" class="btn-secondary" @click="clearFilters">{{ t("tasks.clearFilter") }}</button>
      </template>
    </EmptyState>

    <!-- 选中 task 后内嵌的 subtask 视图（原 Case 台账逻辑，筛选/搜索沿用） -->
    <template v-if="selectedTask">
      <SectionHeader
        :title="t('tasks.subtasksOf', { pipeline: selectedTask.pipeline })"
        :count="filteredSubtasks.length"
      />
      <p class="task-context mono">
        taskid {{ selectedTask.task_id }}
        <template v-if="selectedTask.pipeline_url"> · {{ selectedTask.pipeline_url }}</template>
      </p>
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
          <label class="filter-label" for="subtask-filter">{{ t("tasks.localSearch") }}</label>
          <input
            id="subtask-filter"
            v-model="query"
            class="input search"
            type="search"
            :placeholder="t('tasks.subtaskFilterPlaceholder')"
            :aria-label="t('tasks.subtaskFilterAria')"
          />
        </div>
      </div>
      <div v-if="subtasksLoading && !subtasks.length" class="list" aria-busy="true">
        <div v-for="i in 2" :key="i" class="skeleton sk-row" aria-hidden="true" />
      </div>
      <div v-else-if="filteredSubtasks.length" class="list">
        <ListItem
          v-for="c in filteredSubtasks"
          :key="c.subtask_id"
          :to="`/subtasks/${c.subtask_id}`"
          icon="flask"
          :tone="tileTone(c.status)"
          :title="c.subtask_id"
          :description="subtaskDesc(c)"
        >
          <template #control>
            <StatusTag :value="c.status" />
          </template>
        </ListItem>
      </div>
      <EmptyState v-else :title="emptyTitle" :hint="t('tasks.noSubtasksHint')">
        <template #action>
          <button type="button" class="btn-secondary" @click="clearFilters">{{ t("tasks.clearChipFilters") }}</button>
        </template>
      </EmptyState>
    </template>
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

/* task 台账行：整行可点（展开 subtask 视图），选中态用浅底 */
.task-row {
  display: flex;
  align-items: center;
  gap: var(--sp-12);
  width: 100%;
  padding: var(--sp-10) var(--sp-12);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-nav);
  background: var(--bg);
  cursor: pointer;
  text-align: left;
  transition: background var(--t-hover), border-color var(--t-hover);
}
.task-row:hover {
  background: var(--surface-subtle);
}
.task-row.picked {
  background: var(--surface-selected);
  border-color: var(--border);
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

/* 选中 task 的上下文行：mono 一句，说明当前展开的是哪条 task */
.task-context {
  margin-top: calc(var(--sp-8) * -1);
  font-size: var(--fs-aux);
  color: var(--text-muted);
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
