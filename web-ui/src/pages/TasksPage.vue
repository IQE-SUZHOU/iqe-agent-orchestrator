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
import type { CaseRow, Totals } from "../api/types";
import { fmtNum, relTime, statusTone } from "../utils/format";

/** B 型功能列表页（规范 §4.2 §5.2–§5.8 §8.2）：Case 分诊台账。
 *  筛选交给服务端（GET /api/cases 的 status / signal / plan_source），
 *  搜索框只做已取回结果的本地过滤。本页无主按钮（§8.2 #4）。 */
const message = useMessage();

const REFRESH_MS = 5000;
const CASE_LIMIT = 200;

type TileTone = "neutral" | "accent" | "success" | "warning" | "danger";
/** 状态点色由 StatusTag 自己出（§2.1）；图标块只取 §5.5 的五档 tone。 */
function tileTone(v: string | null | undefined): TileTone {
  const t = statusTone(v);
  if (t === "running") return "accent";
  if (t === "muted") return "neutral";
  return t;
}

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
const cases = ref<CaseRow[]>([]);
const totals = ref<Totals | null>(null);
const loading = ref(false);
const error = ref<string | null>(null);
const auto = ref(false);

const statItems = computed(() => {
  const t = totals.value;
  if (!t) return [];
  return [
    { label: "Case", value: fmtNum(t.cases) },
    { label: "Stage 执行", value: fmtNum(t.stage_runs) },
    { label: "计划", value: fmtNum(t.plans) },
    { label: "证据", value: fmtNum(t.evidence) },
    { label: "DLQ", value: fmtNum(t.dlq) },
  ];
});

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase();
  if (!q) return cases.value;
  return cases.value.filter(
    (c) => c.case_id.toLowerCase().includes(q) || (c.job ?? "").toLowerCase().includes(q),
  );
});

/** 本地过滤后没有结果 ≠ 没有数据：文案区分两种情况。 */
const emptyTitle = computed(() =>
  query.value.trim() ? "没有匹配的 Case" : "当前筛选条件下没有 Case",
);

function caseDesc(c: CaseRow): string {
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
    const [res, t] = await Promise.all([
      api.cases({
        status: filters.value.status || undefined,
        signal: filters.value.signal || undefined,
        plan_source: filters.value.source || undefined,
        limit: CASE_LIMIT,
      }),
      api.totals(),
    ]);
    if (mine !== seq) return; // 丢弃过期响应（自动刷新与手动点击可能交错）
    cases.value = res.items;
    totals.value = t;
    error.value = null;
  } catch (e) {
    if (mine !== seq) return;
    const msg = (e as Error).message;
    error.value = msg; // 保留上次数据，页面不崩
    if (!opts.quiet) message.error(msg);
  } finally {
    if (mine === seq) loading.value = false;
  }
}

function pick(key: FilterKey, value: string) {
  if (filters.value[key] === value) return;
  filters.value = { ...filters.value, [key]: value };
  void load();
}

function clearFilters() {
  filters.value = { status: "", signal: "", source: "" };
  query.value = "";
  void load();
}

function refreshNow() {
  void load();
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
        subtitle="Case 分诊台账：状态、信号与计划来源"
        hint="数据来自 GET /api/cases"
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

    <SectionHeader title="筛选" />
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
          @click="pick(g.key, c.value)"
        >
          {{ c.label }}
        </button>
      </div>
      <div class="filter-row">
        <label class="filter-label" for="case-filter">本地搜索</label>
        <input
          id="case-filter"
          v-model="query"
          class="input search"
          type="search"
          placeholder="按 Case ID 或 job 过滤"
          aria-label="按 Case ID 或 job 过滤"
        />
      </div>
    </div>

    <SectionHeader title="任务" :count="filtered.length" />
    <div v-if="loading && !cases.length" class="list" aria-busy="true">
      <div v-for="i in 2" :key="i" class="skeleton sk-row" aria-hidden="true" />
    </div>
    <div v-else-if="filtered.length" class="list">
      <ListItem
        v-for="c in filtered"
        :key="c.case_id"
        :to="`/cases/${c.case_id}`"
        icon="flask"
        :tone="tileTone(c.status)"
        :title="c.case_id"
        :description="caseDesc(c)"
      >
        <template #control>
          <StatusTag :value="c.status" />
        </template>
      </ListItem>
    </div>
    <EmptyState v-else :title="emptyTitle" hint="放宽筛选条件，或去巡检页建一条巡检计划（到点自动下发），也可以直接「立即跑一轮」。">
      <template #action>
        <button type="button" class="btn-secondary" @click="clearFilters">清除筛选</button>
      </template>
    </EmptyState>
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
.filter-label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  min-width: 76px;
}
.search {
  width: min(420px, 100%);
}
</style>
