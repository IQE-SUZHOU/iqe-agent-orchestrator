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
import type { TaskRow, TaskRow, Totals } from "../api/types";
import { fmtNum, relTime, statusTone } from "../utils/format";

/** B 型功能列表页（规范 §4.2 §5.2–§5.8 §8.2）：巡检任务台账。
 *  两级视图：上层是 pipeline 级 task 台账（GET /api/tasks，每 pipeline 一条），
 *  点开一条后下方内嵌该 task 的 job 级 task 列表（GET /api/tasks/{id}），
 *  task 行点击进 /tasks/:id 详情。筛选/搜索沿用原台账交互。 */
const message = useMessage();

const REFRESH_MS = 5000;
const TASK_LIMIT = 100;

type TileTone = "neutral" | "accent" | "success" | "warning" | "danger";
/** 状态点色由 StatusTag 自己出（§2.1）；图标块只取 §5.5 的五档 tone。 */
function tileTone(v: string | null | undefined): TileTone {
  const t = statusTone(v);
  if (t === "running") return "accent";
  if (t === "muted") return "neutral";
  return t;
}

/* ── task 台账 ── */
const tasks = ref<TaskRow[]>([]);
const totals = ref<Totals | null>(null);
const loading = ref(false);
const error = ref<string | null>(null);
const auto = ref(false);
const taskQuery = ref("");
const selectedTaskId = ref<string | null>(null);
// 只记得 taskid 最后 16 位时的反查：GET /api/trigger/{rand16}
const randQuery = ref("");
const lookupRand = ref<string | null>(null);
const batchNote = ref("");
const lookupNote = ref("");

const statItems = computed(() => {
  const t = totals.value;
  if (!t) return [];
  return [
    { label: "子任务", value: fmtNum(t.tasks) },
    { label: "Stage 执行", value: fmtNum(t.stage_runs) },
    { label: "计划", value: fmtNum(t.plans) },
    { label: "证据", value: fmtNum(t.evidence) },
    { label: "DLQ", value: fmtNum(t.dlq) },
  ];
});

const filteredTasks = computed(() => {
  const q = taskQuery.value.trim().toLowerCase();
  if (!q) return tasks.value;
  return tasks.value.filter(
    (t) =>
      t.task_id.toLowerCase().includes(q) ||
      t.pipeline.toLowerCase().includes(q) ||
      (t.scan_id ?? "").toLowerCase().includes(q),
  );
});

const selectedTask = computed(
  () => tasks.value.find((t) => t.task_id === selectedTaskId.value) ?? null,
);

function taskDesc(t: TaskRow): string {
  const n = t.task_count ?? 0;
  const done = t.task_closed ?? 0;
  const parts = [
    t.source ?? "-",
    `子任务 ${done}/${n}`,
    relTime(t.updated_at ?? t.created_at),
  ];
  const err = t.error as { code?: string } | null;
  if (err?.code) parts.push(err.code);
  return parts.join(" · ");
}

function pick(f: Record<FilterKey, string>, key: FilterKey, value: string) {
  f[key] = value;
}

/* ── 选中 task 的 task 列表（本地筛选/搜索沿用原台账交互） ── */
const tasks = ref<TaskRow[]>([]);
const tasksLoading = ref(false);

type FilterKey = "status" | "signal" | "source";
const CHIP_GROUPS: { key: FilterKey; label: string; chips: { value: string; label: string }[] }[] = [
  {
    key: "status",
    label: "状态",
    chips: [
      { value: "", label: "全部" },
      { value: "closed", label: "closed" },
      { value: "triaged", label: "triaged" },
      { value: "in_progress", label: "in_progress" },
      { value: "blocked", label: "blocked" },
      { value: "created", label: "created" },
    ],
  },
  {
    key: "signal",
    label: "信号",
    chips: [
      { value: "", label: "全部" },
      { value: "error", label: "error" },
      { value: "warn", label: "warn" },
      { value: "info", label: "info" },
    ],
  },
  {
    key: "source",
    label: "计划来源",
    chips: [
      { value: "", label: "全部" },
      { value: "workflow", label: "workflow" },
      { value: "llm", label: "llm" },
    ],
  },
];

const filters = ref<Record<FilterKey, string>>({ status: "", signal: "", source: "" });
const query = ref("");

const filteredTasks = computed(() => {
  const f = filters.value;
  const q = query.value.trim().toLowerCase();
  return tasks.value.filter((c) => {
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
    ? "没有匹配的子任务"
    : "这条 task 下还没有子任务",
);

function taskDesc(c: TaskRow): string {
  return [
    c.job ?? "-",
    c.signal ?? "-",
    c.plan_source ?? "-",
    c.workflow_key ?? "-",
    relTime(c.updated_at ?? c.created_at),
  ].join(" · ");
}

function clearLookup(): void {
  lookupRand.value = null;
  lookupNote.value = "";
  batchNote.value = "";
  randQuery.value = "";
  void load();
}

/** 反查：输入 taskid 的最后 16 位（第二段的触发随机），列回当时那一批派生的任务 */
async function lookupByRand(): Promise<void> {
  const rand = randQuery.value.trim().toLowerCase();
  if (!/^[0-9a-f]{16}$/.test(rand)) {
    message.error("批次段是 16 位十六进制小写（taskid 的最后一段）");
    return;
  }
  try {
    const r = await api.triggerRand(rand);
    lookupRand.value = rand;
    batchNote.value = "";
    tasks.value = r.items;
    lookupNote.value =
      `批次 ${rand} → 下发 ${r.dispatch_task_id ?? "（legacy 无下发记录）"} · 派生 ${r.task_count} 条任务`;
  } catch (e) {
    message.error((e as Error).message);
  }
}

let seq = 0;
async function load(opts: { quiet?: boolean } = {}): Promise<void> {
  const mine = ++seq;
  loading.value = true;
  try {
    const [res, t] = await Promise.all([
      lookupRand.value ? api.triggerRand(lookupRand.value) : api.tasks({ limit: TASK_LIMIT }),
      api.totals(),
    ]);
    if (mine !== seq) return; // 丢弃过期响应（自动刷新与手动点击可能交错）
    tasks.value = res.items;
    totals.value = t;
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
/** 点开一条任务：看它所属那次下发（dispatch_task_id）派生的整批任务；legacy 形状退回同一次巡检。 */
async function loadTasks(taskId: string, opts: { quiet?: boolean } = {}): Promise<void> {
  const mine = ++subSeq;
  tasksLoading.value = true;
  try {
    const one = await api.task(taskId);
    const dispatch = one.task.dispatch_task_id ?? null;
    const res = dispatch
      ? await api.tasks({ limit: TASK_LIMIT, dispatch_task_id: dispatch })
      : await api.tasks({ limit: TASK_LIMIT, scan_id: one.task.scan_id ?? undefined });
    if (mine !== subSeq) return;
    batchNote.value = dispatch
      ? `同批下发 …${dispatch.slice(-16)} · 这一批共 ${res.count} 条任务`
      : "这条任务没有下发批次段（legacy），按同一次巡检显示";
    tasks.value = res.items;
  } catch (e) {
    if (mine !== subSeq) return;
    const msg = (e as Error).message;
    if (!opts.quiet) message.error(msg);
    tasks.value = [];
  } finally {
    if (mine === subSeq) tasksLoading.value = false;
  }
}

function toggleTask(t: TaskRow) {
  if (selectedTaskId.value === t.task_id) {
    selectedTaskId.value = null;
    tasks.value = [];
    return;
  }
  selectedTaskId.value = t.task_id;
  filters.value = { status: "", signal: "", source: "" };
  query.value = "";
  void loadTasks(t.task_id);
}

function clearFilters() {
  filters.value = { status: "", signal: "", source: "" };
  query.value = "";
}

function refreshNow() {
  void load();
  if (selectedTaskId.value) void loadTasks(selectedTaskId.value);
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
    if (selectedTaskId.value) void loadTasks(selectedTaskId.value, { quiet: true });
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
        title="任务"
        subtitle="任务台账：只有一级 taskid（三段式）；点开一条看它那次下发的整批任务"
        hint="数据来自 GET /api/tasks"
      >
        <template #actions>
          <span class="auto-note">自动刷新 5s</span>
          <SpecSwitch v-model:checked="auto" label="自动刷新任务台账（每 5 秒）" />
          <button type="button" class="btn-icon" aria-label="刷新任务与指标" @click="refreshNow">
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

    <p v-if="error" class="err">读取失败：{{ error }}</p>
    <p v-if="error" class="err-hint">已保留上一次读取结果，可稍后重试。</p>

    <SectionHeader title="巡检任务" :count="filteredTasks.length" />
    <div class="filter-row">
      <label class="filter-label" for="task-filter">本地搜索</label>
      <input
        id="task-filter"
        v-model="taskQuery"
        class="input search"
        type="search"
        placeholder="按 taskid / pipeline / scan 过滤"
        aria-label="按 taskid 或 pipeline 过滤"
      />
      <label class="filter-label" for="task-rand">批次反查</label>
      <input
        id="task-rand"
        v-model="randQuery"
        class="input search"
        type="search"
        maxlength="16"
        placeholder="taskid 最后 16 位"
        aria-label="用 taskid 最后 16 位反查当时下发的整批任务"
      />
      <button type="button" class="btn-icon" aria-label="按批次反查任务" @click="lookupByRand">
        <Icon name="search" :size="18" />
      </button>
      <button v-if="lookupRand" type="button" class="btn-icon" aria-label="退回全部任务" @click="clearLookup">
        <Icon name="close" :size="18" />
      </button>
    </div>
    <p v-if="lookupRand || batchNote" class="err-hint">{{ lookupNote || batchNote }}</p>
    <div v-if="loading && !tasks.length" class="list" aria-busy="true">
      <div v-for="i in 2" :key="i" class="skeleton sk-row" aria-hidden="true" />
    </div>
    <div v-else-if="filteredTasks.length" class="list">
      <button
        v-for="t in filteredTasks"
        :key="t.task_id"
        type="button"
        class="task-row"
        :class="{ picked: selectedTaskId === t.task_id }"
        :aria-pressed="selectedTaskId === t.task_id"
        @click="toggleTask(t)"
      >
        <span class="task-main">
          <span class="task-title mono">{{ t.pipeline }}</span>
          <span class="task-desc mono">{{ taskDesc(t) }}</span>
        </span>
        <span class="task-id mono">{{ t.task_id }}</span>
        <StatusTag :value="t.status" />
      </button>
    </div>
    <EmptyState
      v-else
      title="还没有巡检任务"
      hint="去巡检页建一条巡检计划（到点自动下发），或直接「手动跑一轮」——每个 pipeline 会拆出一个 task。"
    >
      <template #action>
        <button type="button" class="btn-secondary" @click="clearFilters">清除过滤</button>
      </template>
    </EmptyState>

    <!-- 选中 task 后内嵌的 task 视图（原 Case 台账逻辑，筛选/搜索沿用） -->
    <template v-if="selectedTask">
      <SectionHeader
        :title="`子任务 · ${selectedTask.pipeline}`"
        :count="filteredTasks.length"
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
          :aria-label="`${g.label}筛选`"
        >
          <span class="filter-label">{{ g.label }}</span>
          <button
            v-for="c in g.chips"
            :key="c.value || 'all'"
            type="button"
            class="chip"
            :aria-pressed="filters[g.key] === c.value"
            @click="pick(filters, g.key, c.value)"
          >
            {{ c.label }}
          </button>
        </div>
        <div class="filter-row">
          <label class="filter-label" for="task-filter">本地搜索</label>
          <input
            id="task-filter"
            v-model="query"
            class="input search"
            type="search"
            placeholder="按 taskid 或 job 过滤"
            aria-label="按 taskid 或 job 过滤"
          />
        </div>
      </div>
      <div v-if="tasksLoading && !tasks.length" class="list" aria-busy="true">
        <div v-for="i in 2" :key="i" class="skeleton sk-row" aria-hidden="true" />
      </div>
      <div v-else-if="filteredTasks.length" class="list">
        <ListItem
          v-for="c in filteredTasks"
          :key="c.task_id"
          :to="`/tasks/${c.task_id}`"
          icon="flask"
          :tone="tileTone(c.status)"
          :title="c.task_id"
          :description="taskDesc(c)"
        >
          <template #control>
            <StatusTag :value="c.status" />
          </template>
        </ListItem>
      </div>
      <EmptyState v-else :title="emptyTitle" hint="放宽筛选条件，或回到巡检页再跑一轮。">
        <template #action>
          <button type="button" class="btn-secondary" @click="clearFilters">清除筛选</button>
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

/* task 台账行：整行可点（展开 task 视图），选中态用浅底 */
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
