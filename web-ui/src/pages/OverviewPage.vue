<script setup lang="ts">
import { h, onBeforeUnmount, onMounted, ref } from "vue";
import { RouterLink } from "vue-router";
import {
  NAlert,
  NButton,
  NCard,
  NDataTable,
  NGrid,
  NGridItem,
  NInput,
  NSelect,
  NSpace,
  NSpin,
  NSwitch,
  NStatistic,
  useMessage,
  type DataTableColumns,
} from "naive-ui";
import { api } from "@/api/client";
import type { CaseRow, Scan, Totals, Workflow } from "@/api/types";
import StatusTag from "@/components/StatusTag.vue";
import StepChain from "@/components/StepChain.vue";
import { fmtTime } from "@/utils/format";

const message = useMessage();

const cases = ref<CaseRow[]>([]);
const scans = ref<Scan[]>([]);
const workflows = ref<Workflow[]>([]);
const totals = ref<Totals | null>(null);
const scenarioOptions = ref<{ label: string; value: string }[]>([]);
const scenario = ref<string>("");
const lookback = ref("24h");
const autoRefresh = ref(true);
const scanMsg = ref("");
const loading = ref(true);
const error = ref("");

let timer: ReturnType<typeof setInterval> | null = null;

async function load() {
  try {
    const [c, s, w, t] = await Promise.all([
      api.cases({ limit: 120 }),
      api.scans(8),
      api.workflows(),
      api.totals(),
    ]);
    cases.value = c.items;
    scans.value = s.items;
    workflows.value = w.items;
    totals.value = t;
    error.value = "";
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    loading.value = false;
  }
}

async function loadScenarios() {
  try {
    const sc = await api.scenarios();
    scenarioOptions.value = [
      ...sc.feed_scenarios,
      "source_unavailable（故意无夹具 → blocked）",
    ].map((v) => ({
      label: v,
      value: v.split("（")[0],
    }));
    if (!scenario.value) scenario.value = sc.feed_scenarios[0] ?? "default";
  } catch {
    scenarioOptions.value = [{ label: "default", value: "default" }];
    scenario.value = "default";
  }
}

async function runScan() {
  scanMsg.value = "扫描中…";
  try {
    const d = await api.runScan({ scenario: scenario.value, lookback: lookback.value, wait: true });
    const counts = d.counts ?? {};
    scanMsg.value =
      `scan=${(d.scan_id || "").slice(0, 10)} status=${d.status} ` +
      `observed=${counts.observed ?? 0} promoted=${counts.errors_promoted ?? counts.promoted ?? 0} ` +
      `suppressed=${counts.suppressed ?? 0} cases=${(d.cases ?? []).length}`;
    message.success("扫描完成");
    await load();
  } catch (e) {
    scanMsg.value = "";
    message.error(`扫描失败：${(e as Error).message}`);
  }
}

async function daily() {
  try {
    const d = await api.triggerDaily();
    message.success(`日报 dispatch=${d.status ?? "?"} day=${d.day ?? "?"}`);
  } catch (e) {
    message.error(`日报触发失败：${(e as Error).message}`);
  }
}

const caseCols: DataTableColumns<CaseRow> = [
  {
    title: "Case",
    key: "case_id",
    render: (r) =>
      h(
        RouterLink,
        { to: `/cases/${r.case_id}`, class: "case-link" },
        { default: () => `${r.case_id.slice(0, 13)}…` },
      ),
  },
  { title: "信号", key: "signal", render: (r) => h(StatusTag, { value: r.signal }) },
  {
    title: "Job / Build",
    key: "job",
    render: (r) => [
      h("span", `${r.job ?? "-"}${r.build != null ? ` #${r.build}` : ""}`),
      r.signature
        ? h("div", { class: "muted small" }, r.signature)
        : null,
    ],
  },
  {
    title: "状态",
    key: "status",
    render: (r) => [
      h(StatusTag, { value: r.status }),
      r.blocked_reason
        ? h("div", { class: "muted small" }, r.blocked_reason.slice(0, 90))
        : null,
    ],
  },
  {
    title: "计划来源",
    key: "plan_source",
    render: (r) => [
      h(StatusTag, { value: r.plan_source ?? "none" }),
      h("span", { class: "muted small" }, ` ${r.workflow_key ?? ""}${r.progress?.degraded ? " (degraded)" : ""}`),
    ],
  },
  {
    title: "计划进度",
    key: "progress",
    render: (r) => h(StepChain, { progress: r.progress }),
  },
  {
    title: "创建时间",
    key: "created_at",
    render: (r) => h("span", { class: "muted small" }, fmtTime(r.created_at, "md")),
  },
];

const scanCols: DataTableColumns<Scan> = [
  { title: "Scan", key: "scan_id", render: (r) => h("span", { class: "small" }, `${r.scan_id.slice(0, 13)}…`) },
  { title: "剧本", key: "scenario" },
  { title: "状态", key: "status", render: (r) => h(StatusTag, { value: r.status === "done" ? "closed" : r.status }) },
  {
    title: "observed / promoted / suppressed / cases",
    key: "counts",
    render: (r) => {
      const c = r.counts ?? {};
      return h(
        "span",
        { class: "small" },
        `${c.observed ?? 0} / ${c.promoted ?? c.errors_promoted ?? 0} / ${c.suppressed ?? 0} / ${c.cases_created ?? 0}`,
      );
    },
  },
];

const workflowCols: DataTableColumns<Workflow> = [
  {
    title: "Key",
    key: "key",
    render: (w) => [h("b", w.key), w.title ? h("div", { class: "muted small" }, w.title) : null],
  },
  { title: "优先级", key: "priority", width: 70 },
  { title: "匹配", key: "match", render: (w) => h("span", { class: "small" }, JSON.stringify(w.match)) },
  {
    title: "步骤",
    key: "steps",
    render: (w) =>
      h(
        "span",
        { class: "small" },
        w.steps.map((s) => `${s.stage}:${s.mode}`).join(" → "),
      ),
  },
];

onMounted(async () => {
  await Promise.all([load(), loadScenarios()]);
  timer = setInterval(() => {
    if (autoRefresh.value && !document.hidden) void load();
  }, 3000);
});

onBeforeUnmount(() => {
  if (timer) clearInterval(timer);
});
</script>

<template>
  <NAlert v-if="error" type="error" title="后端不可达" closable @close="error = ''">
    {{ error }}
  </NAlert>

  <NGrid v-if="totals" cols="2 s:3 m:5" :x-gap="10" :y-gap="10" class="kpis">
    <NGridItem><NStatistic label="Case 总数" :value="totals.cases" /></NGridItem>
    <NGridItem><NStatistic label="Stage 执行记录" :value="totals.stage_runs" /></NGridItem>
    <NGridItem><NStatistic label="已封存计划" :value="totals.plans" /></NGridItem>
    <NGridItem><NStatistic label="证据条目" :value="totals.evidence" /></NGridItem>
    <NGridItem>
      <NStatistic label="DLQ 归档" :value="totals.dlq" value-style="color:#e05c5c" />
    </NGridItem>
  </NGrid>

  <NCard size="small" style="margin-top: 14px">
    <b>触发 Monitor 扫描（手动）</b>
    <NSpace align="center" style="margin-top: 8px">
      <NSelect
        v-model:value="scenario"
        :options="scenarioOptions"
        style="min-width: 260px"
        size="small"
      />
      <NInput v-model:value="lookback" size="small" style="width: 90px" />
      <NButton size="small" type="primary" @click="runScan">执行扫描</NButton>
      <NButton size="small" @click="daily">生成今日日报</NButton>
      <NSpace align="center" size="small">
        <NSwitch v-model:value="autoRefresh" size="small" />
        <span class="muted small">3 秒自动刷新</span>
      </NSpace>
      <span class="muted small">{{ scanMsg }}</span>
    </NSpace>
    <div class="muted small" style="margin-top: 6px">
      剧本决定 Monitor 看到的构建流水；下游 Agent 的剧本由 Case 的 scenario_hint 决定
    </div>
  </NCard>

  <h2>Case 列表（含编排计划与当前进度）</h2>
  <NSpin :show="loading">
    <NDataTable
      :columns="caseCols"
      :data="cases"
      size="small"
      :row-key="(r: CaseRow) => r.case_id"
      :pagination="{ pageSize: 30, showSizePicker: true, pageSizes: [30, 60, 120] }"
    />
  </NSpin>

  <NGrid cols="1 m:2" :x-gap="14" :y-gap="14" style="margin-top: 18px">
    <NGridItem>
      <h2>最近扫描</h2>
      <NDataTable :columns="scanCols" :data="scans" size="small" :row-key="(r: Scan) => r.scan_id" />
    </NGridItem>
    <NGridItem>
      <h2>Workflow 注册表（人工定义，优先于 LLM）</h2>
      <NDataTable
        :columns="workflowCols"
        :data="workflows"
        size="small"
        :row-key="(w: Workflow) => w.key"
      />
    </NGridItem>
  </NGrid>
</template>

<style>
/* 全局：SPA 内共享的小部件样式（表格 muted 文本、Case 链接、标题） */
body {
  margin: 0;
  background: #0f1418;
  color: #d7e2ea;
}
h2 {
  font-size: 16px;
  margin: 22px 0 10px;
  color: #b9c9d6;
}
.muted {
  color: #8ba0b0;
}
.small {
  font-size: 12.5px;
}
.case-link {
  color: #4b9fea;
  text-decoration: none;
  font-family: ui-monospace, Menlo, monospace;
  font-size: 12.5px;
}
.case-link:hover {
  text-decoration: underline;
}
.n-statistic .n-statistic__label {
  font-size: 12px;
}
</style>
