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
import type { IconName } from "../components/icons";
import type { Scan, Stats, Totals } from "../api/types";
import { fmtNum, fmtTime, statusTone, textOf } from "../utils/format";

/** B 型功能列表页（规范 §4.2 §5.2–§5.8 §8.2）：工作台。
 *  指标 + 「需要注意」入口 + /api/stats 七组分布 + 最近扫描。本页无主按钮（§8.2 #4）。 */
const message = useMessage();

const REFRESH_MS = 5000;
const SCAN_LIMIT = 6;

type TileTone = "neutral" | "accent" | "success" | "warning" | "danger";
/** 状态点色归 StatusTag（§2.1）；图标块只取 §5.5 的五档 tone。 */
function tileTone(v: string | null | undefined): TileTone {
  const t = statusTone(v);
  if (t === "running") return "accent";
  if (t === "muted") return "neutral";
  return t;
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
const loading = ref(false);
const error = ref<string | null>(null);
const auto = ref(false);

const statItems = computed(() => {
  const t = totals.value;
  if (!t) return [];
  return [
    { label: "子任务", value: fmtNum(t.subtasks) },
    { label: "Stage 执行", value: fmtNum(t.stage_runs) },
    { label: "计划", value: fmtNum(t.plans) },
    { label: "证据", value: fmtNum(t.evidence) },
    { label: "DLQ", value: fmtNum(t.dlq) },
  ];
});

/** 「需要注意」：只列有情况的一项，全部干净时用 EmptyState。 */
const attention = computed<Attention[]>(() => {
  const out: Attention[] = [];
  const t = totals.value;
  const s = stats.value;
  const dlq = t?.dlq ?? 0;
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
      title: `DLQ 待处理 ${dlq} 条`,
      description: "死信队列有消息未收口 · 到运行状态页看失败原因",
    });
  }
  if (blocked > 0) {
    out.push({
      key: "blocked",
      to: "/tasks",
      icon: "warning",
      tone: "warning",
      title: `${blocked} 个子任务处于 blocked`,
      description: "编排被阻断 · 到任务台账按 blocked 筛选定位",
    });
  }
  if (degraded > 0) {
    out.push({
      key: "degraded",
      to: "/plans",
      icon: "bolt",
      tone: "warning",
      title: `${degraded} 个计划为 degraded`,
      description: "计划走了降级路径 · 到计划页核对步骤链",
    });
  }
  return out;
});

const subtaskRows = computed<KVRow[]>(() =>
  (stats.value?.subtasks ?? []).map((c) => ({
    k: `${c.status} · ${c.signal} · ${c.plan_source ?? "-"}`,
    v: String(c.n),
  })),
);

const ticketReviewRows = computed<KVRow[]>(() => [
  ...(stats.value?.tickets ?? []).map((t) => ({
    k: `工单 ${t.ticket_status}`,
    v: String(t.n),
  })),
  ...(stats.value?.reviews ?? []).map((r) => ({
    k: `评审 ${r.gate ?? "-"} · ${r.verdict}`,
    v: String(r.n),
  })),
]);

const fixRows = computed<KVRow[]>(() => [
  ...(stats.value?.remediations ?? []).map((r) => ({
    k: `修复 ${r.change_type}`,
    v: String(r.n),
  })),
  ...(stats.value?.regressions ?? []).map((r) => ({
    k: `回归 ${r.mode} · 是否回归：${r.is_regression ? "是" : "否"}`,
    v: String(r.n),
  })),
]);

const knowledgeRows = computed<KVRow[]>(() => [
  ...(stats.value?.kb_entries ?? []).map((e) => ({
    k: `知识 ${e.kind}`,
    v: String(e.n),
  })),
  ...(stats.value?.plans ?? []).map((p) => ({
    k: `计划 ${p.source}`,
    v: `${p.n}${p.degraded ? " (degraded)" : ""}`,
  })),
]);

function scanDesc(s: Scan): string {
  return [s.scenario, s.status, fmtTime(s.started_at, "md"), textOf(s.counts)].join(" · ");
}

let seq = 0;
async function load(opts: { quiet?: boolean } = {}): Promise<void> {
  const mine = ++seq;
  loading.value = true;
  try {
    const [t, s, sc] = await Promise.all([api.totals(), api.stats(), api.scans(SCAN_LIMIT)]);
    if (mine !== seq) return; // 丢弃过期响应
    totals.value = t;
    stats.value = s;
    recentScans.value = sc.items;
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
        title="工作台"
        subtitle="编排运行概览：指标、分布与需要注意的事"
        hint="数据来自 /api/totals 与 /api/stats"
      >
        <template #actions>
          <span class="auto-note">自动刷新 5s</span>
          <SpecSwitch v-model:checked="auto" label="自动刷新工作台（每 5 秒）" />
          <button type="button" class="btn-icon" aria-label="刷新工作台数据" @click="refreshNow">
            <Icon name="refresh" :size="20" />
          </button>
        </template>
      </PageHeader>
    </template>

    <p v-if="error" class="err">读取失败：{{ error }}</p>
    <p v-if="error" class="err-hint">已保留上一次读取结果，可稍后重试。</p>

    <SectionHeader title="指标" />
    <StatRow v-if="totals" :items="statItems" />
    <div v-else-if="loading" class="skeleton sk-stat" aria-hidden="true" />

    <SectionHeader title="需要注意" :count="attention.length" />
    <div v-if="attention.length" class="list">
      <ListItem
        v-for="a in attention"
        :key="a.key"
        :to="a.to"
        :icon="a.icon"
        :tone="a.tone"
        :title="a.title"
        :description="a.description"
      />
    </div>
    <EmptyState v-else title="没有需要注意的异常" hint="DLQ、blocked 子任务与降级计划都为 0。" />

    <SectionHeader title="子任务分布" :count="subtaskRows.length" />
    <div v-if="subtaskRows.length" class="kv">
      <div v-for="row in subtaskRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}</span>
        <span class="v tnum">{{ row.v }}</span>
      </div>
    </div>
    <p v-else class="none">暂无子任务分布</p>

    <SectionHeader title="工单与评审" :count="ticketReviewRows.length" />
    <div v-if="ticketReviewRows.length" class="kv">
      <div v-for="row in ticketReviewRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}</span>
        <span class="v tnum">{{ row.v }}</span>
      </div>
    </div>
    <p v-else class="none">暂无工单与评审记录</p>

    <SectionHeader title="修复与回归" :count="fixRows.length" />
    <div v-if="fixRows.length" class="kv">
      <div v-for="row in fixRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}</span>
        <span class="v tnum">{{ row.v }}</span>
      </div>
    </div>
    <p v-else class="none">暂无修复与回归记录</p>

    <SectionHeader title="知识与计划" :count="knowledgeRows.length" />
    <div v-if="knowledgeRows.length" class="kv">
      <div v-for="row in knowledgeRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}</span>
        <span class="v tnum">{{ row.v }}</span>
      </div>
    </div>
    <p v-else class="none">暂无知识与计划统计</p>

    <SectionHeader title="最近扫描" :count="recentScans.length" />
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
    <p v-else class="none">暂无扫描记录</p>
  </PageLayout>
</template>

<style scoped>
/* 页头右侧开关说明（13 灰） */
.auto-note {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

/* 骨架（§6.1 loading） */
.sk-stat {
  height: 44px;
}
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
</style>
