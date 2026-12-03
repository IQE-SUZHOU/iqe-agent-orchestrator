<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useMessage } from "naive-ui";
import Icon from "../components/ui/Icon.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import ListItem from "../components/ui/ListItem.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import SpecSwitch from "../components/ui/SpecSwitch.vue";
import StatusTag from "../components/ui/StatusTag.vue";
import { api } from "../api/client";
import type { DlqItem, HealthStatus, InjectRequest, InjectResult, Stats } from "../api/types";
import { fmtTime, relTime, textOf } from "../utils/format";
import { t } from "../i18n";

/** B 型功能页（规范 §4.2）：运行状态 = Stage 执行 / DLQ / 探活 / 计数器 + 注入演练。 */
const message = useMessage();

const stats = ref<Stats | null>(null);
const dlq = ref<DlqItem[]>([]);
const health = ref<HealthStatus | null>(null);
const readyz = ref<HealthStatus | null>(null);
const counters = ref("");
const auto = ref(true);
const loading = ref(false);

let timer: number | undefined;

async function load() {
  loading.value = true;
  try {
    const [s, d, h, r, c] = await Promise.all([
      api.stats(),
      api.dlq(20),
      api.healthz(),
      api.readyz(),
      api.counters(),
    ]);
    stats.value = s;
    dlq.value = d.items;
    health.value = h;
    readyz.value = r;
    counters.value = c;
  } catch (e) {
    message.error((e as Error).message);
  } finally {
    loading.value = false;
  }
}

/* ---------------- 故障注入演练 ---------------- */
// 文案存键，渲染时才取（模块顶层调 t() 会把语言冻在第一次求值）
const KINDS: { key: InjectRequest["kind"]; labelKey: string; noteKey: string }[] = [
  { key: "duplicate_command", labelKey: "ops.kindDuplicate", noteKey: "ops.kindDuplicateNote" },
  { key: "bad_command", labelKey: "ops.kindBad", noteKey: "ops.kindBadNote" },
];
const kind = ref<InjectRequest["kind"]>("duplicate_command");
const stage = ref("triage");
const mode = ref("classify");
const stepId = ref("s1");
const attempt = ref(1);
const publishTimes = ref(2);
const subtaskId = ref("");
const injecting = ref(false);
const injectResult = ref<InjectResult | null>(null);

const kindNote = computed(() => {
  const k = KINDS.find((x) => x.key === kind.value);
  return k ? t(k.noteKey) : "";
});

async function inject() {
  if (injecting.value) return;
  injecting.value = true;
  try {
    injectResult.value = await api.inject({
      kind: kind.value,
      stage: stage.value.trim() || "triage",
      mode: mode.value.trim() || "classify",
      subtask_id: subtaskId.value.trim() || null,
      step_id: stepId.value.trim() || "s1",
      attempt: Number(attempt.value) || 1,
      publish_times: Number(publishTimes.value) || 1,
    });
    const r = injectResult.value;
    if (kind.value === "bad_command" && r.dlq_rows === 0) {
      // 幂等层（claim / has_result）先命中就 ack 了，消息根本走不到契约校验，自然不进 DLQ
      message.warning(t("ops.injectNotInDlq", { key: r.idempotency_key ?? "" }));
    } else {
      message.success(t("ops.injectOk", { id: r.subtask_id }));
    }
    await load();
  } catch (e) {
    message.error(t("ops.injectFailed", { msg: (e as Error).message }));
  } finally {
    injecting.value = false;
  }
}

const stageRows = computed(() =>
  (stats.value?.stages ?? []).map((s) => ({
    key: `${s.stage}·${s.status}`,
    label: `${s.stage} · ${s.status}`,
    value: t("ops.stageValue", { n: s.n, avg: s.avg_ms === null ? "-" : Math.round(s.avg_ms) }),
  })),
);

const probeRows = computed<{ k: string; status?: string; text?: string }[]>(() => [
  { k: "healthz", status: health.value?.status ?? "unknown" },
  { k: "readyz", status: readyz.value?.status ?? "unknown" },
  { k: "plan_mode", text: readyz.value?.plan_mode ?? "-" },
  { k: "scheduler_enabled", text: readyz.value?.scheduler_enabled === undefined ? "-" : readyz.value.scheduler_enabled ? t("common.on") : t("common.off") },
  { k: "workflows", text: String(readyz.value?.workflows ?? "-") },
  { k: "started_at", text: fmtTime(readyz.value?.started_at ?? health.value?.started_at) },
]);

function startAuto() {
  stopAuto();
  timer = window.setInterval(() => {
    if (document.hidden) return;
    void load();
  }, 4000);
}
function stopAuto() {
  if (timer !== undefined) {
    window.clearInterval(timer);
    timer = undefined;
  }
}
function onAutoChange(on: boolean) {
  auto.value = on;
  if (on) void startAuto();
  else stopAuto();
}

onMounted(() => {
  void load();
  if (auto.value) startAuto();
});
onBeforeUnmount(stopAuto);
</script>

<template>
  <PageLayout type="B">
    <template #head>
      <PageHeader
        :title="t('nav.ops')"
        :subtitle="t('ops.subtitle')"
        :hint="t('ops.hint')"
      >
        <template #actions>
          <label class="auto">
            <span>{{ t("common.autoRefresh") }}</span>
            <SpecSwitch
              :checked="auto"
              :label="t('ops.autoRefreshLabel')"
              @update:checked="onAutoChange"
            />
          </label>
          <button type="button" class="btn-icon" :aria-label="t('common.refresh')" @click="load">
            <Icon name="refresh" :size="18" />
          </button>
        </template>
      </PageHeader>
    </template>

    <SectionHeader :title="t('ops.stageExecutions')" :count="stageRows.length" />
    <div class="kv">
      <div v-for="row in stageRows" :key="row.key" class="kv-row">
        <span class="k">{{ row.label }}</span>
        <span class="v">{{ row.value }}</span>
      </div>
    </div>
    <EmptyState v-if="!stageRows.length" :title="t('ops.noStageRuns')" />

    <SectionHeader :title="t('ops.dlq')" :count="dlq.length" />
    <div class="list">
      <ListItem
        v-for="d in dlq"
        :key="d.id"
        icon="inbox"
        tone="danger"
        :title="d.reason ?? d.idempotency_key ?? `#${d.id}`"
        :description="`${d.stage ?? '-'} · ${d.subtask_id ?? '-'} · ${textOf(d.body, 120)}`"
      >
        <template #control>
          <span class="tnum muted">{{ relTime(d.created_at) }}</span>
        </template>
      </ListItem>
    </div>
    <EmptyState
      v-if="!dlq.length"
      :title="t('ops.dlqEmpty')"
      :hint="t('ops.dlqEmptyHint')"
    />

    <SectionHeader :title="t('ops.probes')" />
    <div class="kv">
      <div v-for="row in probeRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}</span>
        <span class="v">
          <StatusTag v-if="row.status" :value="row.status" />
          <template v-else>{{ row.text }}</template>
        </span>
      </div>
    </div>

    <SectionHeader :title="t('ops.counters')" />
    <pre class="code mono">{{ counters || t("ops.noData") }}</pre>

    <details class="fold inject">
      <summary>
        <Icon name="bolt" :size="18" />
        {{ t("ops.injectSummary") }}
      </summary>
      <div class="fold-body">
        <p class="warn">{{ t("ops.injectWarnA") }}<strong>{{ t("ops.injectWarnBold") }}</strong>{{
          t("ops.injectWarnB")
        }}</p>

        <div class="chips" role="group" :aria-label="t('ops.injectGroupAria')">
          <button
            v-for="k in KINDS"
            :key="k.key"
            type="button"
            class="chip"
            :aria-pressed="kind === k.key"
            @click="kind = k.key"
          >
            {{ t(k.labelKey) }}
          </button>
        </div>
        <p class="note">{{ kindNote }}</p>

        <div class="form">
          <label>
            <span>stage</span>
            <input v-model="stage" class="input" type="text" />
          </label>
          <label>
            <span>mode</span>
            <input v-model="mode" class="input" type="text" />
          </label>
          <label>
            <span>step_id</span>
            <input v-model="stepId" class="input" type="text" />
          </label>
          <label>
            <span>attempt</span>
            <input v-model.number="attempt" class="input tnum" type="number" min="1" />
          </label>
          <label>
            <span>publish_times</span>
            <input v-model.number="publishTimes" class="input tnum" type="number" min="1" />
          </label>
          <label>
            <span>{{ t("ops.subtaskIdLabel") }}</span>
            <input v-model="subtaskId" class="input" type="text" placeholder="inject-xxxxxxxxxxxx" />
          </label>
        </div>

        <button type="button" class="btn-primary" :disabled="injecting" @click="inject">
          {{ injecting ? t("ops.injecting") : t("ops.injectNow") }}
        </button>

        <div v-if="injectResult" class="kv result">
          <div class="kv-row">
            <span class="k">idempotency_key</span>
            <span class="v mono">{{ injectResult.idempotency_key }}</span>
          </div>
          <div class="kv-row">
            <span class="k">subtask_id</span>
            <span class="v mono">{{ injectResult.subtask_id }}</span>
          </div>
          <div class="kv-row">
            <span class="k">{{ t("ops.publishedLabel") }}</span>
            <span class="v tnum">{{ t("ops.timesUnit", { n: injectResult.published }) }}</span>
          </div>
          <div class="kv-row">
            <span class="k">{{ t("ops.evidenceLabel") }}</span>
            <span class="v tnum">{{ t("ops.rowsUnit", { n: injectResult.evidence_rows }) }}</span>
          </div>
          <div class="kv-row">
            <span class="k">{{ t("ops.dlqRowsLabel") }}</span>
            <span class="v tnum">{{ t("ops.rowsUnit", { n: injectResult.dlq_rows }) }}</span>
          </div>
        </div>
      </div>
    </details>
  </PageLayout>
</template>

<style scoped>
.auto {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-8);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.muted {
  color: var(--text-muted);
  font-size: var(--fs-aux);
}
.sub {
  display: block;
  margin-top: var(--sp-4);
  font-size: var(--fs-aux);
  color: var(--text-muted);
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
.inject {
  margin-top: var(--sp-40);
}
.warn {
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
  margin-bottom: var(--sp-16);
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-8);
}
.note {
  margin-top: var(--sp-8);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.form {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-16);
  margin: var(--sp-16) 0 var(--sp-14);
}
.form label {
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
  font-size: var(--fs-aux);
  color: var(--text-muted);
  min-width: 150px;
}
.result {
  margin-top: var(--sp-16);
}
</style>
