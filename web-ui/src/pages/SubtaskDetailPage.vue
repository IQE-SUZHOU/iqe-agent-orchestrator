<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { useDialog, useMessage } from "naive-ui";
import Icon from "../components/ui/Icon.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import TabsBar from "../components/ui/TabsBar.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import StatusTag from "../components/ui/StatusTag.vue";
import { ApiError, api } from "../api/client";
import type { SubtaskDetail, TaskRow } from "../api/types";
import { fmtTime, outputSummary, stepChainSummary, textOf } from "../utils/format";
import { t } from "../i18n";

/** A 型长文页（规范 §4.1 §5.10）：子任务详情 = 一次 /detail 请求 + 4 个 Tab 分摊 680 窄列。
 *  头部展示 subtaskid 与所属 task（taskid + pipeline）；legacy 数据没有 task 关联时照实说。 */
const route = useRoute();
const message = useMessage();
const dialog = useDialog();

const TABS = computed(() => [
  { key: "overview", label: t("subtask.tabOverview") },
  { key: "steps", label: t("subtask.tabSteps") },
  { key: "findings", label: t("subtask.tabFindings") },
  { key: "output", label: t("subtask.tabOutput") },
]);
const tab = ref("overview");

const subtaskId = computed(() => String(route.params.id ?? ""));
const detail = ref<SubtaskDetail | null>(null);
const taskInfo = ref<TaskRow | null>(null);
const loading = ref(false);
const notFound = ref(false);
const replaying = ref(false);

async function load() {
  loading.value = true;
  notFound.value = false;
  try {
    detail.value = await api.subtaskDetail(subtaskId.value);
    taskInfo.value = null;
    const tid = detail.value?.subtask.task_id;
    if (tid) {
      // 所属 task 的 pipeline 名：单独拉一次，失败不挡详情页
      try {
        taskInfo.value = (await api.taskDetail(tid)).task;
      } catch {
        /* task 台账读不到就只显示 taskid */
      }
    }
  } catch (e) {
    detail.value = null;
    if (e instanceof ApiError && e.status === 404) notFound.value = true;
    else message.error((e as Error).message);
  } finally {
    loading.value = false;
  }
}

function downloadYaml() {
  const yaml = detail.value?.plan_yaml;
  if (!yaml) return;
  const blob = new Blob([yaml], { type: "text/yaml;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${subtaskId.value}.plan.yaml`;
  a.click();
  URL.revokeObjectURL(url);
}

function askReplay() {
  const id = subtaskId.value;
  dialog.warning({
    title: t("subtask.replayTitle"),
    content: t("subtask.replayContent", { id }),
    positiveText: t("subtask.replayConfirm"),
    negativeText: t("common.cancel"),
    onPositiveClick: async () => {
      replaying.value = true;
      try {
        const res = await api.replay(id);
        message.success(res.ok ? t("subtask.replayDone") : t("subtask.replayRejected"));
        await load();
      } catch (e) {
        message.error(t("subtask.replayFailed", { msg: (e as Error).message }));
      } finally {
        replaying.value = false;
      }
    },
  });
}

const overviewRows = computed<{ k: string; status?: string; text?: string }[]>(() => {
  const c = detail.value?.subtask;
  if (!c) return [];
  const task = c.task_id
    ? `${c.task_id}${taskInfo.value?.pipeline ? ` · ${taskInfo.value.pipeline}` : ""}`
    : t("subtask.legacyNoTask");
  return [
    { k: t("common.status"), status: c.status },
    { k: t("common.signal"), status: c.signal ?? "-" },
    { k: t("subtask.kTaskPipeline"), text: task },
    { k: t("common.planSource"), text: c.plan_source ?? "-" },
    { k: t("subtask.kWorkflow"), text: c.workflow_key ?? t("subtask.workflowNone") },
    { k: t("subtask.kScenario"), text: c.scenario_hint ?? "-" },
    { k: t("subtask.kSourceJobBuild"), text: `${c.source ?? "-"} · ${c.job ?? "-"} · ${c.build ?? "-"}` },
    { k: t("subtask.kSignature"), text: c.signature ?? "-" },
    { k: t("subtask.kBlocked"), text: c.blocked_reason ?? "-" },
    { k: t("subtask.kCreatedUpdated"), text: `${fmtTime(c.created_at)} → ${fmtTime(c.updated_at)}` },
  ];
});

const chain = computed(() => stepChainSummary(detail.value?.plan?.steps));

const planRows = computed(() => {
  const p = detail.value?.plan;
  if (!p) return [];
  return [
    { k: "plan_id", text: p.plan_id },
    { k: t("subtask.kSource"), text: `${p.source}${p.degraded ? " (degraded)" : ""}` },
    { k: t("subtask.kModelValidator"), text: `${p.model ?? "-"} · ${p.validator ?? "-"}` },
    { k: t("subtask.kRationale"), text: p.rationale ?? "-" },
    { k: "YAML sha256", text: p.yaml_sha256 ?? "-" },
  ];
});

const evidenceRows = computed(() =>
  (detail.value?.evidence ?? []).map((e) => ({
    key: `${e.id}`,
    label: `${e.stage} · ${e.kind}`,
    value: e.uri ?? e.excerpt ?? textOf(e.meta, 80),
    at: fmtTime(e.created_at, "md"),
  })),
);

const reviewRows = computed(() =>
  (detail.value?.reviews ?? []).map((r) => ({
    key: `${r.id ?? r.gate}`,
    label: `${t("common.gate")} ${r.gate ?? "-"}${r.loop_seq ? ` · ${t("subtask.round", { n: r.loop_seq })}` : ""}`,
    value: `${r.verdict}${r.reason_code ? ` (${r.reason_code})` : ""}`,
  })),
);

const findingRows = computed(() => {
  const d = detail.value;
  if (!d) return [];
  const rows: { key: string; label: string; value: string }[] = [];
  for (const v of d.verifications) {
    rows.push({
      key: `v${v.id ?? rows.length}`,
      label: t("subtask.verifyLabel", { mode: v.mode }),
      value: `${t("subtask.reproducible", { v: v.reproducible ?? "-" })} · ${t("subtask.fixVerified", { v: v.fix_verified ?? "-" })}`,
    });
  }
  for (const r of d.remediations) {
    rows.push({
      key: `r${r.id ?? rows.length}`,
      label: t("subtask.remediationLabel", { type: r.change_type ?? "-" }),
      value: `${r.target ?? "-"} · ${t("subtask.riskValue", { v: r.risk ?? "-" })} · ${r.fixed ? t("subtask.fixed") : t("subtask.unconfirmed")}${r.work_item_key ? ` · ${r.work_item_key}` : ""}`,
    });
  }
  for (const g of d.regressions) {
    rows.push({
      key: `g${g.id ?? rows.length}`,
      label: t("subtask.regressionLabel", { mode: g.mode }),
      value: `${g.is_regression ? t("subtask.isRegression") : t("subtask.notRegression")} · ${g.guilty_commit ?? t("subtask.commitUnknown")}`,
    });
  }
  return rows;
});

const ticketRows = computed(() =>
  (detail.value?.tickets ?? []).map((tk) => ({
    key: `${tk.id ?? tk.external_key}`,
    label: tk.external_key ?? t("subtask.ticketNone"),
    value: `${tk.ticket_status ?? "-"} · ${tk.ticket_priority ?? "-"} · ${tk.assignee_team ?? "-"} · ${tk.backend ?? "-"}`,
    url: tk.url ?? null,
  })),
);

const kbRows = computed(() =>
  (detail.value?.kb_entries ?? []).map((k) => ({
    key: `${k.id ?? k.signature}`,
    label: `${k.kind} · ${k.component ?? "-"}`,
    value: k.summary ?? "-",
  })),
);

onMounted(load);
</script>

<template>
  <PageLayout type="A">
    <template #head>
      <div class="head-row">
        <div class="head-titles">
          <h1 class="title mono">{{ subtaskId }}</h1>
          <p v-if="taskInfo || detail?.subtask.task_id" class="task-line mono">
            taskid {{ detail?.subtask.task_id }}<template v-if="taskInfo?.pipeline"> · {{ taskInfo.pipeline }}</template>
          </p>
        </div>
        <div class="controls">
          <button
            v-if="detail?.plan_yaml"
            type="button"
            class="btn-icon"
            :aria-label="t('subtask.downloadYamlAria')"
            @click="downloadYaml"
          >
            <Icon name="download" :size="18" />
          </button>
          <button
            type="button"
            class="btn-icon"
            :aria-label="t('subtask.replayAria')"
            :disabled="replaying"
            @click="askReplay"
          >
            <Icon name="replay" :size="18" />
          </button>
          <RouterLink to="/tasks" class="btn-secondary">{{ t("subtask.backToList") }}</RouterLink>
        </div>
      </div>
      <TabsBar v-model:active="tab" :items="TABS" />
    </template>

    <div v-if="loading" class="loading" aria-live="polite">
      <div class="skeleton line-40" />
      <div class="skeleton line-full" />
      <div class="skeleton line-full" />
      <div class="skeleton line-60" />
    </div>

    <EmptyState
      v-else-if="notFound"
      :title="t('subtask.notFound', { id: subtaskId })"
      :hint="t('subtask.notFoundHint')"
    >
      <template #action>
        <RouterLink to="/tasks" class="btn-secondary">{{ t("subtask.goTasks") }}</RouterLink>
      </template>
    </EmptyState>

    <template v-else-if="detail">
      <!-- 概览 -->
      <template v-if="tab === 'overview'">
        <h2 class="block">{{ t("subtask.progressTitle") }}</h2>
        <p class="chain mono">{{ chain }}</p>
        <div class="kv">
          <div v-for="row in overviewRows" :key="row.k" class="kv-row">
            <span class="k">{{ row.k }}</span>
            <span class="v">
              <StatusTag v-if="row.status" :value="row.status" />
              <template v-else>{{ row.text }}</template>
            </span>
          </div>
        </div>

        <h2 class="block">{{ t("subtask.planTitle") }}</h2>
        <template v-if="planRows.length">
          <div class="kv">
            <div v-for="row in planRows" :key="row.k" class="kv-row">
              <span class="k">{{ row.k }}</span>
              <span class="v">{{ row.text }}</span>
            </div>
          </div>
          <details v-if="detail.plan_yaml" class="fold">
            <summary>
              <Icon name="file" :size="18" />
              {{ t("subtask.planYaml") }}
            </summary>
            <div class="fold-body">
              <pre class="code mono">{{ detail.plan_yaml }}</pre>
            </div>
          </details>
        </template>
        <EmptyState
            v-else
            :title="t('subtask.noPlanTitle')"
            :hint="t('subtask.noPlanHint')"
          />
      </template>

      <!-- 步骤 -->
      <template v-else-if="tab === 'steps'">
        <h2 class="block">{{ t("subtask.traceTitle", { n: detail.trace.length }) }}</h2>
        <div class="table-wrap">
          <table v-if="detail.trace.length" class="spec-table">
            <thead>
              <tr>
                <th>Stage</th>
                <th>Mode</th>
                <th>Attempt</th>
                <th>{{ t("common.status") }}</th>
                <th>{{ t("common.duration") }}</th>
                <th>{{ t("subtask.colKeyOutput") }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(tr, i) in detail.trace" :key="tr.id ?? i">
                <td>{{ tr.stage }}</td>
                <td>{{ tr.mode ?? "-" }}</td>
                <td class="tnum">{{ tr.attempt }}</td>
                <td>
                  <StatusTag :value="tr.status" />
                </td>
                <td class="tnum">{{ tr.latency_ms === null || tr.latency_ms === undefined ? "-" : `${tr.latency_ms} ms` }}</td>
                <td class="mono">{{ outputSummary(tr) || "-" }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <EmptyState v-if="!detail.trace.length" :title="t('subtask.noTrace')" />
      </template>

      <!-- 证据与结论 -->
      <template v-else-if="tab === 'findings'">
        <h2 class="block">{{ t("subtask.evidenceTitle", { n: evidenceRows.length }) }}</h2>
        <div class="kv">
          <div v-for="row in evidenceRows" :key="row.key" class="kv-row">
            <span class="k">{{ row.label }}<span class="sub tnum">{{ row.at }}</span></span>
            <span class="v">{{ row.value }}</span>
          </div>
        </div>
        <EmptyState v-if="!evidenceRows.length" :title="t('subtask.noEvidence')" />

        <h2 class="block">{{ t("subtask.reviewsTitle", { n: reviewRows.length }) }}</h2>
        <div class="kv">
          <div v-for="row in reviewRows" :key="row.key" class="kv-row">
            <span class="k">{{ row.label }}</span>
            <span class="v">{{ row.value }}</span>
          </div>
        </div>
        <EmptyState v-if="!reviewRows.length" :title="t('subtask.noReviews')" />

        <h2 class="block">{{ t("subtask.findingsTitle") }}</h2>
        <div class="kv">
          <div v-for="row in findingRows" :key="row.key" class="kv-row">
            <span class="k">{{ row.label }}</span>
            <span class="v">{{ row.value }}</span>
          </div>
        </div>
        <EmptyState v-if="!findingRows.length" :title="t('subtask.noFindings')" />
      </template>

      <!-- 产物 -->
      <template v-else>
        <h2 class="block">{{ t("subtask.ticketsTitle", { n: ticketRows.length }) }}</h2>
        <div class="kv">
          <div v-for="row in ticketRows" :key="row.key" class="kv-row">
            <span class="k">{{ row.label }}</span>
            <span class="v">
              <a v-if="row.url" class="link" :href="row.url" target="_blank" rel="noreferrer">{{ row.value }}</a>
              <template v-else>{{ row.value }}</template>
            </span>
          </div>
        </div>
        <EmptyState v-if="!ticketRows.length" :title="t('subtask.noTickets')" />

        <h2 class="block">{{ t("subtask.kbTitle", { n: kbRows.length }) }}</h2>
        <div class="kv">
          <div v-for="row in kbRows" :key="row.key" class="kv-row">
            <span class="k">{{ row.label }}</span>
            <span class="v">{{ row.value }}</span>
          </div>
        </div>
        <EmptyState v-if="!kbRows.length" :title="t('subtask.noKb')" />
      </template>
    </template>
  </PageLayout>
</template>

<style scoped>
.head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
  min-height: 40px;
}
.head-titles {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  min-width: 0;
}
.title {
  font-size: var(--fs-row);
  font-weight: 600;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-line {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.controls {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  flex: none;
}

/* §5.10：正文区块标题 20/700，上 32 下 20 */
.block {
  margin-top: var(--sp-32);
  margin-bottom: var(--sp-20);
  font-size: var(--fs-block);
  font-weight: 700;
  color: var(--text);
}
.chain {
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
  margin-bottom: var(--sp-16);
}
.sub {
  display: block;
  margin-top: var(--sp-4);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.link {
  color: var(--accent-strong);
  text-decoration: none;
}
.link:hover {
  text-decoration: underline;
}
.table-wrap {
  overflow-x: auto;
}
.code {
  margin: 0;
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  padding: var(--sp-14) var(--sp-16);
  font-size: var(--fs-secondary);
  line-height: 1.5;
  color: var(--text);
  white-space: pre-wrap;
  overflow-x: auto;
  background: var(--bg);
}
.loading {
  display: flex;
  flex-direction: column;
  gap: var(--sp-14);
  padding-top: var(--sp-26);
}
.line-40 {
  height: 22px;
  width: 40%;
}
.line-full {
  height: 14px;
  width: 100%;
}
.line-60 {
  height: 14px;
  width: 60%;
}
</style>
