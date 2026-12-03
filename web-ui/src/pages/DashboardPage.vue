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
import { t } from "../i18n";

/** B 型功能列表页（规范 §4.2 §5.2–§5.8 §8.2）：工作台。
 *  指标 + 「需要注意」入口 + /api/stats 七组分布 + 最近扫描。本页无主按钮（§8.2 #4）。 */
const message = useMessage();

const REFRESH_MS = 5000;
const SCAN_LIMIT = 6;

type TileTone = "neutral" | "accent" | "success" | "warning" | "danger";
/** 状态点色归 StatusTag（§2.1）；图标块只取 §5.5 的五档 tone。 */
function tileTone(v: string | null | undefined): TileTone {
  const tone = statusTone(v);
  if (tone === "running") return "accent";
  if (tone === "muted") return "neutral";
  return tone;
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

/** 「需要注意」：只列有情况的一项，全部干净时用 EmptyState。 */
const attention = computed<Attention[]>(() => {
  const out: Attention[] = [];
  const tot = totals.value;
  const s = stats.value;
  const dlq = tot?.dlq ?? 0;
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
      tone: "warning",
      title: t("dash.attentionBlocked", { n: blocked }),
      description: t("dash.attentionBlockedDesc"),
    });
  }
  if (degraded > 0) {
    out.push({
      key: "degraded",
      to: "/plans",
      icon: "bolt",
      tone: "warning",
      title: t("dash.attentionDegraded", { n: degraded }),
      description: t("dash.attentionDegradedDesc"),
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

let seq = 0;
async function load(opts: { quiet?: boolean } = {}): Promise<void> {
  const mine = ++seq;
  loading.value = true;
  try {
    const [tot, s, sc] = await Promise.all([api.totals(), api.stats(), api.scans(SCAN_LIMIT)]);
    if (mine !== seq) return; // 丢弃过期响应
    totals.value = tot;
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

    <SectionHeader :title="t('dash.metrics')" />
    <StatRow v-if="totals" :items="statItems" />
    <div v-else-if="loading" class="skeleton sk-stat" aria-hidden="true" />

    <SectionHeader :title="t('dash.attention')" :count="attention.length" />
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
    <EmptyState
      v-else
      :title="t('dash.noAttention')"
      :hint="t('dash.noAttentionHint')"
    />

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
