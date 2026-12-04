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
import NoteCard from "../components/dash/NoteCard.vue";
import StageRail from "../components/tasks/StageRail.vue";
import { api } from "../api/client";
import type { IconName } from "../components/icons";
import type {
  BigscreenSnapshot,
  InspectionPlanList,
  Scan,
  SnapshotAgent,
  Stats,
  TaskRow,
  Totals,
} from "../api/types";
import { fmtNum, fmtTime, relTime, statusTone, textOf } from "../utils/format";
import {
  defaultStages,
  defaultStagesFromFlow,
  flowNote,
  sortTasksByTimeDesc,
  taskStages,
  type StageCell,
  type TaskStageView,
} from "../utils/stageChain";
import { t } from "../i18n";

/** B 型功能列表页（规范 §4.2 §5.2–§5.8 §8.2）：工作台。
 *
 *  上半页 = 便签墙：一张便签讲一处系统状态（最新任务进展 / 需要注意 / Agent 状态 /
 *  台账总量 / Agent 处理速度 / 巡检调度），每张便签的脚注写明数据出处，
 *  涉及别的工作页面的就整张可点跳过去。下半页保留 /api/stats 的分布明细与最近扫描。
 *  本页无主按钮（§8.2 #4）。 */
const message = useMessage();

const REFRESH_MS = 5000;
const SCAN_LIMIT = 6;
/** 进展便签只关心最新几条任务，别把整个台账拉回来 */
const TOP_TASK_LIMIT = 4;

type TileTone = "neutral" | "accent" | "success" | "warning" | "danger";
type Hydrate = "ok" | "loading" | "idle" | "failed";

/** 状态点色归 StatusTag（§2.1）；图标块只取 §5.5 的五档 tone。 */
function tileTone(v: string | null | undefined): TileTone {
  const tone = statusTone(v);
  if (tone === "running") return "accent";
  if (tone === "muted") return "neutral";
  return tone;
}

/** 毫秒说人话：<1s 用 ms，<60s 用 s，再往上走「分秒」。没有值就认「无数据」。 */
function fmtMs(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return t("common.na");
  if (v < 1000) return `${Math.round(v)} ms`;
  if (v < 60000) return `${(v / 1000).toFixed(v < 10000 ? 1 : 0)} s`;
  const m = Math.floor(v / 60000);
  const s = Math.round((v % 60000) / 1000);
  return `${m}m${String(s).padStart(2, "0")}s`;
}

interface Attention {
  key: string;
  to: string;
  icon: IconName;
  tone: TileTone;
  title: string;
  description: string;
}
interface KVRow {
  k: string;
  v: string;
}

const totals = ref<Totals | null>(null);
const stats = ref<Stats | null>(null);
const recentScans = ref<Scan[]>([]);
const snapshot = ref<BigscreenSnapshot | null>(null);
const topTasks = ref<TaskRow[]>([]);
const inspections = ref<InspectionPlanList | null>(null);
const loading = ref(false);
const error = ref<string | null>(null);
const auto = ref(false);

/* ── 便签①　最新任务进展 ─────────────────────────────────────────────── */

const latestTasks = computed(() => sortTasksByTimeDesc(topTasks.value));
const latestTask = computed<TaskRow | null>(() => latestTasks.value[0] ?? null);
/** 最新一条之下再带两条，让「进展」有前后关系 */
const olderTasks = computed(() => latestTasks.value.slice(1, 3));
const latestTone = computed<TileTone>(() => tileTone(latestTask.value?.status));
const latestPct = computed(() => {
  const row = latestTask.value;
  const total = row?.subtask_count ?? 0;
  if (!total) return 0;
  return Math.min(100, Math.round(((row?.subtask_closed ?? 0) / total) * 100));
});
const latestError = computed(() =>
  latestTask.value?.error ? textOf(latestTask.value.error, 140) : "",
);

/** 阶段轨要读子任务的 progress，得单独取一次 taskDetail（台账列表里没有）。 */
const latestStages = ref<TaskStageView | null>(null);
const latestHydrate = ref<Hydrate>("idle");
const latestFlow = computed(() => {
  const v = latestStages.value;
  if (!v) return "";
  const n = flowNote(v);
  return t(n.key, n.params);
});

/** 子任务一条都没有时，阶段轨不能空着——退回默认流程占位（虚线=还没轮到）。 */
const fallbackStages = ref<StageCell[]>([]);
let fallbackPromise: Promise<StageCell[]> | null = null;

async function ensureFallbackStages(): Promise<StageCell[]> {
  if (fallbackStages.value.length) return fallbackStages.value;
  fallbackPromise ??= (async () => {
    try {
      const res = await api.workflowModes();
      const fromFlow = defaultStagesFromFlow(res.default_flow);
      return fromFlow.length ? fromFlow : defaultStages(res.items);
    } catch {
      return [] as StageCell[];
    }
  })();
  const out = await fallbackPromise;
  if (out.length) fallbackStages.value = out;
  else fallbackPromise = null; // 空结果不缓存，下轮刷新再试
  return out;
}

let hydrateSeq = 0;
let hydrateKey = "";

async function hydrateLatest(row: TaskRow): Promise<void> {
  const key = `${row.task_id}|${row.updated_at ?? row.created_at}|${row.subtask_closed ?? ""}|${
    row.subtask_count ?? ""
  }`;
  if (key === hydrateKey) return; // 自动刷新时数据没变就别重复打接口
  hydrateKey = key;
  const mine = ++hydrateSeq;
  if (row.subtask_count === 0) {
    const fallback = await ensureFallbackStages();
    if (mine !== hydrateSeq) return;
    latestStages.value = taskStages([], fallback);
    latestHydrate.value = "ok";
    return;
  }
  latestHydrate.value = "loading";
  try {
    const [res, fallback] = await Promise.all([
      api.taskDetail(row.task_id),
      ensureFallbackStages(),
    ]);
    if (mine !== hydrateSeq) return;
    latestStages.value = taskStages(res.subtasks ?? [], fallback);
    latestHydrate.value = "ok";
  } catch {
    if (mine !== hydrateSeq) return;
    latestStages.value = null;
    latestHydrate.value = "failed";
    hydrateKey = ""; // 失败了允许下一轮重试
  }
}

watch(
  latestTask,
  (row) => {
    if (!row) {
      latestStages.value = null;
      latestHydrate.value = "idle";
      hydrateKey = "";
      return;
    }
    void hydrateLatest(row);
  },
  { immediate: true },
);

/* ── 便签③　Agent 状态（大屏快照） ────────────────────────────────────── */

const agents = computed<SnapshotAgent[]>(() =>
  [...(snapshot.value?.agents ?? [])].sort((a, b) => {
    const oa = Number(a.order);
    const ob = Number(b.order);
    if (Number.isFinite(oa) && Number.isFinite(ob) && oa !== ob) return oa - ob;
    return a.mode_key < b.mode_key ? -1 : 1;
  }),
);
/** broker 不可达：队列字段全是 null，这时候不能说「消费者为 0」，只能说读不到。 */
const brokerDown = computed(() => snapshot.value !== null && snapshot.value.broker_reachable === false);
const agentOnline = computed(() => agents.value.filter((a) => (a.consumers ?? 0) > 0).length);
const agentBusy = computed(() => agents.value.filter((a) => a.status === "processing").length);
const agentStuck = computed(() =>
  agents.value.filter((a) => a.status === "blocked" || a.status === "error").length,
);
const cmdBacklogTotal = computed(() =>
  agents.value.reduce((acc, a) => acc + (a.queue_depth ?? 0), 0),
);
const replyBacklogTotal = computed(() =>
  agents.value.reduce((acc, a) => acc + (a.reply_depth ?? 0), 0),
);
/** 便签阈值：个位数的积压多半是瞬时抖动，别让它天天挂在「需要注意」上。
 *  阈值只影响「需要注意」这一张便签——Agent 状态便签上的徽标照画不误。 */
const CMD_BACKLOG_MIN = 10;
const REPLY_BACKLOG_MIN = 5;
const agentsTone = computed<TileTone>(() => {
  if (!agents.value.length) return "neutral";
  if (brokerDown.value || agentStuck.value > 0 || agentOnline.value < agents.value.length)
    return "danger";
  return cmdBacklogTotal.value >= CMD_BACKLOG_MIN ? "warning" : "success";
});

function agentTitle(a: SnapshotAgent): string {
  const c = t("common.colon");
  const parts = [
    a.label ? `${a.agent} · ${a.label}` : a.queue,
    `${t("dash.agentConsumers")}${c}${a.consumers ?? "-"}`,
    `${t("dash.agentDepthLabel")}${c}${a.queue_depth ?? "-"}`,
    `${t("dash.agentUnackedLabel")}${c}${a.unacked ?? "-"}`,
    `${t("dash.agentReplyDepthLabel")}${c}${a.reply_depth ?? "-"}`,
  ];
  if (a.subtask_id) parts.push(`${t("dash.agentOn")}${c}${a.subtask_id}`);
  return parts.join(" · ");
}

/* ── 便签⑤　Agent 处理速度 ───────────────────────────────────────────── */

const speedRows = computed(() => {
  const rows = agents.value.map((a) => ({
    key: a.mode_key,
    avg_ms: a.avg_ms ?? null,
    done_n: a.done_n ?? 0,
    late_n: a.late_n ?? 0,
    blocked_n: a.blocked_n ?? 0,
    rate: a.rate_per_min ?? 0,
  }));
  const max = Math.max(1, ...rows.map((r) => r.avg_ms ?? 0));
  return rows.map((r) => ({
    ...r,
    pct: r.avg_ms ? Math.max(3, Math.round(((r.avg_ms as number) / max) * 100)) : 0,
  }));
});
const speedMax = computed(() => fmtMs(Math.max(0, ...speedRows.value.map((r) => r.avg_ms ?? 0))));
function speedTitle(r: { avg_ms: number | null; done_n: number; late_n: number; blocked_n: number; rate: number }): string {
  const c = t("common.colon");
  const bits = [
    `${t("dash.speedAvgLabel")}${c}${fmtMs(r.avg_ms)}`,
    `${t("dash.speedDone", { n: r.done_n })}`,
    `${t("dash.speedRate", { n: r.rate })}`,
  ];
  if (r.late_n) bits.push(`late ${r.late_n}`);
  if (r.blocked_n) bits.push(`blocked ${r.blocked_n}`);
  return bits.join(" · ");
}
const e2eText = computed(() => {
  const ms = snapshot.value?.e2e_avg_ms ?? totals.value?.e2e_avg_ms;
  if (ms === null || ms === undefined) return t("dash.e2eUnknown");
  const n = snapshot.value?.e2e_n ?? totals.value?.e2e_n ?? 0;
  return t("dash.e2eAvg", { ms: fmtMs(ms), n: fmtNum(n) });
});

/* ── 便签④　台账总量 ─────────────────────────────────────────────────── */

const totalRows = computed<KVRow[]>(() => {
  // /api/totals 是权威源（键最全），快照那份只作兜底
  const t0 = totals.value;
  const s = snapshot.value?.totals;
  const rows: { label: string; v: number | null | undefined }[] = [
    { label: t("dash.totalTasks"), v: t0?.tasks ?? s?.tasks },
    { label: t("common.statSubtasks"), v: t0?.subtasks ?? s?.subtasks },
    { label: t("common.statStageRuns"), v: t0?.stage_runs ?? s?.stage_runs },
    { label: t("nav.plans"), v: t0?.plans ?? s?.plans },
    { label: t("common.statEvidence"), v: t0?.evidence ?? s?.evidence },
    { label: "DLQ", v: t0?.dlq ?? s?.dlq },
  ];
  return rows
    .filter((r) => r.v !== null && r.v !== undefined)
    .map((r) => ({ k: r.label, v: fmtNum(r.v) }));
});

/* ── 便签⑥　巡检调度 ─────────────────────────────────────────────────── */

const schedTotal = computed(() => inspections.value?.items.length ?? 0);
const schedEnabled = computed(() =>
  (inspections.value?.items ?? []).filter((p) => p.enabled).length,
);
const schedOn = computed(() => inspections.value?.scheduler_enabled ?? false);
/** 下一次自动触发：取 enabled 计划里最早的 next_run_at */
const schedNext = computed(() => {
  const list = (inspections.value?.items ?? [])
    .filter((p) => p.enabled && p.next_run_at)
    .sort((a, b) => String(a.next_run_at).localeCompare(String(b.next_run_at)));
  return list[0] ?? null;
});
const schedLast = computed(() => {
  const xs = (inspections.value?.items ?? [])
    .map((p) => p.last_run_at)
    .filter((x): x is string => Boolean(x))
    .sort();
  return xs.length ? xs[xs.length - 1] : null;
});
const schedFailing = computed(() =>
  (inspections.value?.items ?? []).filter((p) => p.enabled && p.last_error).length,
);

/* ── 便签②　需要注意 ─────────────────────────────────────────────────── */

/** 只列真的有情况的一项；全干净时便签给「一切正常」，不留空洞。 */
const attention = computed<Attention[]>(() => {
  const out: Attention[] = [];
  const dlq = totals.value?.dlq ?? snapshot.value?.totals?.dlq ?? 0;
  const s = stats.value;
  const blocked = s
    ? s.subtasks.filter((c) => c.status === "blocked").reduce((acc, c) => acc + c.n, 0)
    : 0;
  const degraded = s
    ? s.plans.filter((p) => p.degraded).reduce((acc, p) => acc + p.n, 0)
    : 0;

  if (dlq > 0) {
    out.push({
      key: "dlq",
      to: "/ops",
      icon: "inbox",
      tone: "danger",
      title: t("dash.attentionDlq", { n: dlq }),
      description: t("dash.attentionDlqDesc"),
    });
  }
  if (blocked > 0) {
    out.push({
      key: "blocked",
      to: "/tasks",
      icon: "warning",
      tone: "danger",
      title: t("dash.attentionBlocked", { n: blocked }),
      description: t("dash.attentionBlockedDesc"),
    });
  }
  if (brokerDown.value) {
    out.push({
      key: "broker",
      to: "/bus",
      icon: "warning",
      tone: "danger",
      title: t("dash.attentionBroker"),
      description: t("dash.attentionBrokerDesc"),
    });
  }
  if (replyBacklogTotal.value >= REPLY_BACKLOG_MIN) {
    out.push({
      key: "reply",
      to: "/bus",
      icon: "clock",
      tone: "warning",
      title: t("dash.attentionReply", { n: replyBacklogTotal.value }),
      description: t("dash.attentionReplyDesc"),
    });
  }
  if (!brokerDown.value && cmdBacklogTotal.value >= CMD_BACKLOG_MIN) {
    out.push({
      key: "cmd",
      to: "/bus",
      icon: "layers",
      tone: "warning",
      title: t("dash.attentionCmd", { n: cmdBacklogTotal.value }),
      description: t("dash.attentionCmdDesc"),
    });
  }
  if (degraded > 0) {
    out.push({
      key: "degraded",
      to: "/workflows",
      icon: "bolt",
      tone: "warning",
      title: t("dash.attentionDegraded", { n: degraded }),
      description: t("dash.attentionDegradedDesc"),
    });
  }
  if (schedFailing.value > 0) {
    out.push({
      key: "sched",
      to: "/scans",
      icon: "clock",
      tone: "warning",
      title: t("dash.attentionSched", { n: schedFailing.value }),
      description: t("dash.attentionSchedDesc"),
    });
  }
  return out;
});
const attentionTone = computed<TileTone>(() => {
  if (!attention.value.length) return "success";
  return attention.value.some((a) => a.tone === "danger") ? "danger" : "warning";
});

/* ── 下半页：/api/stats 分布明细 ─────────────────────────────────────── */

const subtaskRows = computed<KVRow[]>(() =>
  (stats.value?.subtasks ?? []).map((c) => ({
    k: `${c.status} · ${c.signal} · ${c.plan_source ?? "-"}`,
    v: String(c.n),
  })),
);

const ticketReviewRows = computed<KVRow[]>(() => [
  ...(stats.value?.tickets ?? []).map((tk) => ({
    k: t("dash.rowTicket", { status: tk.ticket_status }),
    v: String(tk.n),
  })),
  ...(stats.value?.reviews ?? []).map((r) => ({
    k: t("dash.rowReview", { gate: r.gate ?? "-", verdict: r.verdict }),
    v: String(r.n),
  })),
]);

const fixRows = computed<KVRow[]>(() => [
  ...(stats.value?.remediations ?? []).map((r) => ({
    k: t("dash.rowFix", { type: r.change_type }),
    v: String(r.n),
  })),
  ...(stats.value?.regressions ?? []).map((r) => ({
    k: t("dash.rowRegression", {
      mode: r.mode,
      flag: r.is_regression ? t("common.yes") : t("common.no"),
    }),
    v: String(r.n),
  })),
]);

const knowledgeRows = computed<KVRow[]>(() => [
  ...(stats.value?.kb_entries ?? []).map((e) => ({
    k: t("dash.rowKnowledge", { kind: e.kind }),
    v: String(e.n),
  })),
  ...(stats.value?.plans ?? []).map((p) => ({
    k: t("dash.rowPlan", { source: p.source }),
    v: `${p.n}${p.degraded ? " (degraded)" : ""}`,
  })),
]);

function scanDesc(s: Scan): string {
  return [s.scenario, s.status, fmtTime(s.started_at, "md"), textOf(s.counts)].join(" · ");
}

/** 快照采集时刻：便签墙上的数是不是「刚刚的」，看这一行。 */
const collectedText = computed(() =>
  snapshot.value?.ts ? fmtTime(new Date(snapshot.value.ts).toISOString(), "hms") : "-",
);

let seq = 0;
async function load(opts: { quiet?: boolean } = {}): Promise<void> {
  const mine = ++seq;
  loading.value = true;
  // 六个源各管一张便签：一个挂了别把整页拖黑
  const jobs = await Promise.allSettled([
    api.totals(),
    api.stats(),
    api.scans(SCAN_LIMIT),
    api.bigscreenSnapshot(),
    api.tasks({ limit: TOP_TASK_LIMIT }),
    api.inspections(),
  ]);
  if (mine !== seq) return; // 丢弃过期响应
  loading.value = false;

  const failed: string[] = [];
  function take<X>(i: number): X | null {
    const r = jobs[i];
    if (r.status === "fulfilled") return r.value as X;
    failed.push((r.reason as Error).message);
    return null;
  }
  const tot = take<Totals>(0);
  if (tot) totals.value = tot;
  const st = take<Stats>(1);
  if (st) stats.value = st;
  const sc = take<{ items: Scan[] }>(2);
  if (sc) recentScans.value = sc.items;
  const snap = take<BigscreenSnapshot>(3);
  if (snap) snapshot.value = snap;
  const tk = take<{ items: TaskRow[] }>(4);
  if (tk) topTasks.value = tk.items;
  const ins = take<InspectionPlanList>(5);
  if (ins) inspections.value = ins;

  error.value = failed.length ? failed[0] : null;
  if (failed.length && !opts.quiet) message.error(failed[0]);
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
        :title="t('nav.dashboard')"
        :subtitle="t('dash.subtitle')"
        :hint="t('dash.hint')"
      >
        <template #actions>
          <span class="auto-note">{{ t("dash.autoNote") }}</span>
          <SpecSwitch v-model:checked="auto" :label="t('dash.autoLabel')" />
          <button type="button" class="btn-icon" :aria-label="t('dash.refreshAria')" @click="refreshNow">
            <Icon name="refresh" :size="20" />
          </button>
        </template>
      </PageHeader>
    </template>

    <p v-if="error" class="err">{{ t("dash.loadFailed", { msg: error }) }}</p>
    <p v-if="error" class="err-hint">{{ t("dash.loadFailedHint") }}</p>

    <!-- ══ 上半页：便签墙 ══════════════════════════════════════════════ -->
    <SectionHeader :title="t('dash.wall')" />
    <p class="wall-note">
      {{ t("dash.wallHint", { at: collectedText }) }}
    </p>

    <div class="note-grid">
      <!-- ① 最新任务进展 -->
      <NoteCard
        wide
        icon="tasks"
        :tone="latestTone"
        :title="t('dash.noteLatest')"
        :hint="t('dash.noteLatestHint')"
        to="/tasks"
        :busy="loading && !latestTask"
      >
        <template v-if="latestTask">
          <div class="nt-line nt-lead">
            <span class="mono nt-id">{{ latestTask.task_id }}</span>
            <StatusTag :value="latestTask.status" />
            <span class="nt-when">{{ relTime(latestTask.updated_at ?? latestTask.created_at) }}</span>
          </div>
          <p class="nt-sub">{{ latestTask.pipeline }} · {{ latestTask.source }}</p>
          <div class="nt-line">
            <span class="nt-bar" aria-hidden="true">
              <i :style="{ width: `${latestPct}%` }" />
            </span>
            <span class="nt-num mono tnum">
              {{ t("dash.latestSubs", { done: latestTask.subtask_closed ?? 0, total: latestTask.subtask_count ?? 0 }) }}
            </span>
          </div>
          <p v-if="latestFlow" class="nt-flow">{{ latestFlow }}</p>
          <StageRail
            class="nt-rail"
            dense
            :stages="latestStages?.stages ?? []"
            :source="latestStages?.source ?? 'empty'"
            :workflow-keys="latestStages?.workflowKeys ?? []"
            :hydrate="latestHydrate"
          />
          <p v-if="latestError" class="nt-bad mono">{{ latestError }}</p>
          <div v-if="olderTasks.length" class="nt-older">
            <div v-for="o in olderTasks" :key="o.task_id" class="nt-line nt-dim">
              <StatusTag :value="o.status" dot-only />
              <span class="mono nt-id">{{ o.task_id }}</span>
              <span class="nt-when">{{ relTime(o.updated_at ?? o.created_at) }}</span>
            </div>
          </div>
        </template>
        <p v-else class="nt-none">{{ t("dash.latestNone") }}</p>
        <template #foot>{{ t("dash.footTasks") }}</template>
      </NoteCard>

      <!-- ② 需要注意（每行各自跳自己的页面） -->
      <NoteCard
        icon="warning"
        :tone="attentionTone"
        :title="t('dash.attention')"
        :hint="attention.length ? t('dash.attentionHint') : t('dash.noAttentionHint')"
      >
        <RouterLink v-for="a in attention" :key="a.key" :to="a.to" class="nt-link">
          <StatusTag :value="a.tone === 'danger' ? 'failed' : 'degraded'" dot-only />
          <span class="nt-link-text">
            <span class="nt-link-title">{{ a.title }}</span>
            <span class="nt-link-desc">{{ a.description }}</span>
          </span>
        </RouterLink>
        <p v-if="!attention.length" class="nt-ok">
          <Icon name="check" :size="14" />
          {{ t("dash.noAttention") }}
        </p>
        <template #foot>{{ t("dash.footAttention") }}</template>
      </NoteCard>

      <!-- ③ Agent 状态 -->
      <NoteCard
        wide
        icon="flow"
        :tone="agentsTone"
        :title="t('dash.noteAgents')"
        :hint="t('dash.noteAgentsHint')"
        to="/bus"
        :busy="loading && !agents.length"
      >
        <p v-if="agents.length" class="nt-line">
          <span class="nt-num mono tnum">{{ t("dash.agentSummary", { total: agents.length, online: agentOnline, busy: agentBusy, stuck: agentStuck }) }}</span>
        </p>
        <p v-if="brokerDown" class="nt-bad">{{ t("dash.agentBrokerDown") }}</p>
        <div v-if="agents.length" class="ag-grid">
          <div v-for="a in agents" :key="a.mode_key" class="ag-row" :title="agentTitle(a)">
            <StatusTag :value="a.status" dot-only />
            <span class="ag-name mono">{{ a.mode_key }}</span>
            <span
              v-if="(a.queue_depth ?? 0) > 0"
              class="ag-badge mono tnum"
              :title="t('dash.agentDepth', { n: a.queue_depth ?? 0 })"
            >{{ a.queue_depth }}</span>
            <span
              v-if="(a.reply_depth ?? 0) > 0"
              class="ag-badge reply mono tnum"
              :title="t('dash.agentReplyDepth', { n: a.reply_depth ?? 0 })"
            >{{ a.reply_depth }}</span>
            <span class="ag-cons mono tnum" :class="{ off: !(a.consumers ?? 0) }">
              {{ a.consumers ?? "-" }}
            </span>
          </div>
        </div>
        <p v-if="agents.length" class="nt-legend">{{ t("dash.agentLegend") }}</p>
        <p v-else class="nt-none">{{ t("dash.noAgents") }}</p>
        <template #foot>{{ t("dash.footSnapshot") }}</template>
      </NoteCard>

      <!-- ④ 台账总量 -->
      <NoteCard
        icon="layers"
        tone="neutral"
        :title="t('dash.noteTotals')"
        :hint="t('dash.noteTotalsHint')"
        to="/tasks"
      >
        <div v-if="totalRows.length" class="nt-kv">
          <div v-for="r in totalRows" :key="r.k" class="nt-kv-row">
            <span class="nt-kv-k">{{ r.k }}</span>
            <span class="nt-kv-v mono tnum">{{ r.v }}</span>
          </div>
        </div>
        <p v-else class="nt-none">{{ t("dash.noTotals") }}</p>
        <template #foot>{{ t("dash.footTotals") }}</template>
      </NoteCard>

      <!-- ⑤ Agent 处理速度 -->
      <NoteCard
        wide
        icon="gauge"
        tone="accent"
        :title="t('dash.noteSpeed')"
        :hint="t('dash.noteSpeedHint')"
        to="/ops"
        :busy="loading && !speedRows.length"
      >
        <p v-if="snapshot || totals" class="nt-line nt-lead">{{ e2eText }}</p>
        <div v-if="speedRows.length" class="sp-head">
          <span class="sp-col-name">{{ t("dash.colStage") }}</span>
          <span class="sp-col-bar">{{ t("dash.colAvgBar", { max: speedMax }) }}</span>
          <span class="sp-col-avg">{{ t("dash.colAvg") }}</span>
          <span class="sp-col-done">{{ t("dash.colDone") }}</span>
          <span class="sp-col-flag" />
        </div>
        <div v-if="speedRows.length" class="sp-list">
          <div
            v-for="r in speedRows"
            :key="r.key"
            class="sp-row"
            :title="speedTitle(r)"
          >
            <span class="sp-name mono">{{ r.key }}</span>
            <span class="sp-bar" aria-hidden="true"><i :style="{ width: `${r.pct}%` }" /></span>
            <span class="sp-avg mono tnum">{{ fmtMs(r.avg_ms) }}</span>
            <span class="sp-done mono tnum">{{ fmtNum(r.done_n) }}</span>
            <span class="sp-flag">
              <span
                v-if="r.late_n || r.blocked_n"
                class="ag-badge mono tnum"
                :title="`late ${r.late_n} · blocked ${r.blocked_n}`"
              >!</span>
            </span>
          </div>
        </div>
        <p v-else class="nt-none">{{ t("dash.noSpeed") }}</p>
        <template #foot>{{ t("dash.footSpeed") }}</template>
      </NoteCard>

      <!-- ⑥ 巡检调度 -->
      <NoteCard
        icon="clock"
        :tone="schedTotal ? (schedOn ? 'success' : 'warning') : 'neutral'"
        :title="t('dash.noteSchedule')"
        :hint="t('dash.noteScheduleHint')"
        to="/scans"
      >
        <template v-if="inspections">
          <p class="nt-line">
            <StatusTag
              :value="schedOn ? 'ready' : 'blocked'"
              :label="schedOn ? t('dash.schedOn') : t('dash.schedOff')"
            />
          </p>
          <p class="nt-sub">
            {{ t("dash.schedCount", { done: schedEnabled, total: schedTotal }) }}
            {{ t("common.colon") }}{{ t("dash.schedTick", { n: inspections.inspection_tick_s }) }}
          </p>
          <p v-if="schedNext" class="nt-line">
            {{ t("dash.schedNext") }}{{ t("common.colon") }}<span class="mono">{{ fmtTime(schedNext.next_run_at) }}</span>
          </p>
          <p v-if="schedNext" class="nt-sub">{{ schedNext.name }}</p>
          <p v-if="schedLast" class="nt-sub">
            {{ t("dash.schedLast") }}{{ t("common.colon") }}<span class="mono">{{ fmtTime(schedLast) }}</span>
          </p>
        </template>
        <p v-else class="nt-none">{{ t("dash.noSchedule") }}</p>
        <template #foot>{{ t("dash.footInspections") }}</template>
      </NoteCard>
    </div>

    <!-- ══ 下半页：分布明细 ════════════════════════════════════════════ -->
    <SectionHeader :title="t('dash.subtaskDist')" :count="subtaskRows.length" />
    <div v-if="subtaskRows.length" class="kv">
      <div v-for="row in subtaskRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}</span>
        <span class="v tnum">{{ row.v }}</span>
      </div>
    </div>
    <p v-else class="none">{{ t("dash.noSubtaskDist") }}</p>

    <SectionHeader :title="t('dash.ticketsReviews')" :count="ticketReviewRows.length" />
    <div v-if="ticketReviewRows.length" class="kv">
      <div v-for="row in ticketReviewRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}</span>
        <span class="v tnum">{{ row.v }}</span>
      </div>
    </div>
    <p v-else class="none">{{ t("dash.noTickets") }}</p>

    <SectionHeader :title="t('dash.fixRegressions')" :count="fixRows.length" />
    <div v-if="fixRows.length" class="kv">
      <div v-for="row in fixRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}</span>
        <span class="v tnum">{{ row.v }}</span>
      </div>
    </div>
    <p v-else class="none">{{ t("dash.noFix") }}</p>

    <SectionHeader :title="t('dash.kbPlans')" :count="knowledgeRows.length" />
    <div v-if="knowledgeRows.length" class="kv">
      <div v-for="row in knowledgeRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}</span>
        <span class="v tnum">{{ row.v }}</span>
      </div>
    </div>
    <p v-else class="none">{{ t("dash.noKb") }}</p>

    <SectionHeader :title="t('dash.recentScans')" :count="recentScans.length" />
    <div v-if="loading && !recentScans.length" class="list" aria-busy="true">
      <div v-for="i in 2" :key="i" class="skeleton sk-row" aria-hidden="true" />
    </div>
    <div v-else-if="recentScans.length" class="list">
      <ListItem
        v-for="s in recentScans"
        :key="s.scan_id"
        icon="scans"
        :tone="tileTone(s.status)"
        :title="s.scan_id"
        :description="scanDesc(s)"
      >
        <template #control>
          <StatusTag :value="s.status" />
        </template>
      </ListItem>
    </div>
    <p v-else class="none">{{ t("dash.noScans") }}</p>
  </PageLayout>
</template>

<style scoped>
/* 页头右侧开关说明（13 灰） */
.auto-note {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

/* 骨架（§6.1 loading） */
.sk-row {
  height: var(--row-h);
}

/* 错误文案（§6.1 error） */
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

/* 分布为空时的一行说明（14 灰，不画块） */
.none {
  font-size: var(--fs-secondary);
  color: var(--text-muted);
}

/* ── 便签墙 ─────────────────────────────────────────────────────────── */
.wall-note {
  margin-top: var(--sp-6);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.note-grid {
  display: grid;
  /* 固定三列：wide 便签占两列、普通便签占一列，两列刚好配成一行。
     用 auto-fill 会让宽屏变成 4~5 列，wide 便签就不止「一张半」了。 */
  grid-template-columns: repeat(3, minmax(0, 1fr));
  grid-auto-flow: row dense;
  gap: var(--sp-14);
  margin-top: var(--sp-14);
}
@media (max-width: 1180px) {
  .note-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 720px) {
  .note-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

/* 便签内部通用行 */
.nt-line {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  min-width: 0;
  font-size: var(--fs-secondary);
  color: var(--text);
}
.nt-lead {
  font-weight: 600;
}
.nt-sub {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nt-dim {
  color: var(--text-secondary);
}
.nt-none {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.nt-ok {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
}
.nt-bad {
  font-size: var(--fs-aux);
  color: var(--danger);
  overflow-wrap: anywhere;
}
.nt-id {
  font-size: var(--fs-min);
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}
.nt-when {
  flex: none;
  font-size: var(--fs-min);
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}
.nt-flow {
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.nt-rail {
  width: 100%;
}
.nt-older {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  padding-top: var(--sp-6);
  border-top: 1px solid var(--border-subtle);
}
/* 进度条：底槽 --surface-skeleton，进度用主色，不引入新色 */
.nt-bar {
  flex: 1;
  height: 4px;
  border-radius: var(--r-pill);
  background: var(--surface-skeleton);
  overflow: hidden;
}
.nt-bar i {
  display: block;
  height: 100%;
  background: var(--accent);
}
.nt-num {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
  white-space: nowrap;
}
.nt-legend {
  font-size: var(--fs-min);
  color: var(--text-faint);
}

/* 需要注意：每行自己跳对应页面 */
.nt-link {
  display: flex;
  align-items: flex-start;
  gap: var(--sp-8);
  padding: var(--sp-6);
  margin: 0 calc(-1 * var(--sp-6));
  border-radius: var(--r-nav);
  color: inherit;
  text-decoration: none;
  transition: background var(--t-hover);
}
.nt-link:hover {
  background: var(--surface-subtle);
}
.nt-link:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}
.nt-link-text {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  min-width: 0;
}
.nt-link-title {
  font-size: var(--fs-secondary);
  color: var(--text);
}
.nt-link-desc {
  font-size: var(--fs-min);
  color: var(--text-muted);
}

/* KV 便签（台账总量） */
.nt-kv {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}
.nt-kv-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-8);
  font-size: var(--fs-aux);
}
.nt-kv-k {
  color: var(--text-secondary);
}
.nt-kv-v {
  color: var(--text);
}

/* Agent 状态：两列排 12 条 */
.ag-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-4) var(--sp-16);
}
@media (max-width: 520px) {
  .ag-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
.ag-row {
  display: flex;
  align-items: center;
  gap: var(--sp-6);
  min-width: 0;
  font-size: var(--fs-min);
}
.ag-name {
  flex: 1;
  min-width: 0;
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ag-cons {
  flex: none;
  min-width: 18px;
  text-align: right;
  color: var(--text-muted);
}
.ag-cons.off {
  color: var(--danger);
  font-weight: 600;
}
.ag-badge {
  flex: none;
  padding: 0 var(--sp-6);
  border: 1px solid var(--status-orange);
  border-radius: var(--r-pill);
  color: var(--warning);
  font-size: var(--fs-min);
  line-height: 16px;
}
.ag-badge.reply {
  border-style: dashed;
}

/* 处理速度：一行一个 mode */
.sp-head,
.sp-row {
  display: grid;
  grid-template-columns: minmax(88px, 1.1fr) minmax(48px, 1fr) 56px 44px 22px;
  align-items: center;
  gap: var(--sp-8);
  min-width: 0;
}
.sp-head {
  font-size: var(--fs-min);
  color: var(--text-faint);
}
.sp-list {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}
.sp-row {
  font-size: var(--fs-min);
}
.sp-name {
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sp-bar {
  height: 4px;
  border-radius: var(--r-pill);
  background: var(--surface-skeleton);
  overflow: hidden;
}
.sp-bar i {
  display: block;
  height: 100%;
  background: var(--accent);
}
.sp-avg,
.sp-done {
  text-align: right;
  color: var(--text);
}
.sp-flag {
  display: flex;
  justify-content: flex-end;
}
</style>
