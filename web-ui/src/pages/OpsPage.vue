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
const KINDS: { key: InjectRequest["kind"]; label: string; note: string }[] = [
  { key: "duplicate_command", label: "重复命令（幂等）", note: "同 idempotency_key 连发多次，只应落一份证据" },
  { key: "bad_command", label: "非法 mode（进 DLQ）", note: "发一个不存在的 mode，应进死信队列；幂等键必须没被消费过" },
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

const kindNote = computed(() => KINDS.find((k) => k.key === kind.value)?.note ?? "");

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
      message.warning(
        `已发布但没进 DLQ：幂等键 ${r.idempotency_key} 已被消费过，换 subtask_id / step / attempt 再试`,
      );
    } else {
      message.success(`注入完成：${r.subtask_id}`);
    }
    await load();
  } catch (e) {
    message.error(`注入失败：${(e as Error).message}`);
  } finally {
    injecting.value = false;
  }
}

const stageRows = computed(() =>
  (stats.value?.stages ?? []).map((s) => ({
    key: `${s.stage}·${s.status}`,
    label: `${s.stage} · ${s.status}`,
    value: `${s.n} 次 · 平均 ${s.avg_ms === null ? "-" : Math.round(s.avg_ms)} ms`,
  })),
);

const probeRows = computed<{ k: string; status?: string; text?: string }[]>(() => [
  { k: "healthz", status: health.value?.status ?? "unknown" },
  { k: "readyz", status: readyz.value?.status ?? "unknown" },
  { k: "plan_mode", text: readyz.value?.plan_mode ?? "-" },
  { k: "scheduler_enabled", text: readyz.value?.scheduler_enabled === undefined ? "-" : readyz.value.scheduler_enabled ? "开" : "关" },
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
        title="运行状态"
        subtitle="Stage 执行分布、死信队列、探活与进程计数器"
        hint="数据来自 /api/stats、/api/dlq、/api/counters、/healthz、/readyz"
      >
        <template #actions>
          <label class="auto">
            <span>自动刷新</span>
            <SpecSwitch :checked="auto" label="自动刷新运行状态" @update:checked="onAutoChange" />
          </label>
          <button type="button" class="btn-icon" aria-label="刷新" @click="load">
            <Icon name="refresh" :size="18" />
          </button>
        </template>
      </PageHeader>
    </template>

    <SectionHeader title="Stage 执行" :count="stageRows.length" />
    <div class="kv">
      <div v-for="row in stageRows" :key="row.key" class="kv-row">
        <span class="k">{{ row.label }}</span>
        <span class="v">{{ row.value }}</span>
      </div>
    </div>
    <EmptyState v-if="!stageRows.length" title="还没有 stage_runs 记录" />

    <SectionHeader title="死信队列 DLQ" :count="dlq.length" />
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
    <EmptyState v-if="!dlq.length" title="DLQ 为空" hint="说明总线命令都被正常消费；注入演练的 bad_command 会往这里写一条。" />

    <SectionHeader title="探活" />
    <div class="kv">
      <div v-for="row in probeRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}</span>
        <span class="v">
          <StatusTag v-if="row.status" :value="row.status" />
          <template v-else>{{ row.text }}</template>
        </span>
      </div>
    </div>

    <SectionHeader title="进程计数器" />
    <pre class="code mono">{{ counters || "（无数据）" }}</pre>

    <details class="fold inject">
      <summary>
        <Icon name="bolt" :size="18" />
        故障注入演练（POST /api/ops/inject）
      </summary>
      <div class="fold-body">
        <p class="warn">这会<strong>真的往总线发命令</strong>，用来验证幂等去重与 DLQ 落库；请先确认当前环境可以接收测试子任务。</p>

        <div class="chips" role="group" aria-label="注入类型">
          <button
            v-for="k in KINDS"
            :key="k.key"
            type="button"
            class="chip"
            :aria-pressed="kind === k.key"
            @click="kind = k.key"
          >
            {{ k.label }}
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
            <span>subtask_id（留空自动生成）</span>
            <input v-model="subtaskId" class="input" type="text" placeholder="inject-xxxxxxxxxxxx" />
          </label>
        </div>

        <button type="button" class="btn-primary" :disabled="injecting" @click="inject">
          {{ injecting ? "注入中…" : "执行注入" }}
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
            <span class="k">已发命令</span>
            <span class="v tnum">{{ injectResult.published }} 次</span>
          </div>
          <div class="kv-row">
            <span class="k">落库证据</span>
            <span class="v tnum">{{ injectResult.evidence_rows }} 行</span>
          </div>
          <div class="kv-row">
            <span class="k">进入 DLQ</span>
            <span class="v tnum">{{ injectResult.dlq_rows }} 行</span>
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
