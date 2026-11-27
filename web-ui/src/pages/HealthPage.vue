<script setup lang="ts">
import { h, onBeforeUnmount, onMounted, ref } from "vue";
import {
  NAlert,
  NDataTable,
  NSpace,
  NSwitch,
  type DataTableColumns,
} from "naive-ui";
import { api } from "@/api/client";
import type { Stats } from "@/api/types";
import StatusTag from "@/components/StatusTag.vue";

const stats = ref<Stats | null>(null);
const dlq = ref<Record<string, unknown>[]>([]);
const counters = ref("");
const autoRefresh = ref(true);
const error = ref("");
let timer: ReturnType<typeof setInterval> | null = null;

const g = (row: Record<string, unknown>, k: string): string => {
  const v = row[k];
  return v === null || v === undefined ? "-" : String(v);
};

async function load() {
  try {
    const [s, d, c] = await Promise.all([api.stats(), api.dlq(10), api.counters()]);
    stats.value = s;
    dlq.value = d.items;
    counters.value = typeof c === "string" ? c : JSON.stringify(c);
    error.value = "";
  } catch (e) {
    error.value = (e as Error).message;
  }
}

const stageCols: DataTableColumns<Stats["stages"][number]> = [
  { title: "Stage", key: "stage" },
  { title: "结果", key: "status", render: (r) => h(StatusTag, { value: r.status }) },
  { title: "次数", key: "n", width: 80 },
  { title: "平均耗时", key: "avg_ms", render: (r) => (r.avg_ms != null ? `${Math.round(r.avg_ms)} ms` : "-") },
];

const dlqCols: DataTableColumns<Record<string, unknown>> = [
  { title: "#", key: "id", width: 60 },
  { title: "Stage", key: "stage" },
  { title: "幂等键", key: "idempotency_key", render: (r) => h("span", { class: "small" }, g(r, "idempotency_key")) },
  { title: "原因", key: "reason", render: (r) => h("span", { class: "small" }, g(r, "reason")) },
  {
    title: "原文",
    key: "body",
    render: (r) => h("span", { class: "small" }, g(r, "body").slice(0, 240)),
  },
];

onMounted(() => {
  load();
  timer = setInterval(() => {
    if (autoRefresh.value && !document.hidden) void load();
  }, 4000);
});
onBeforeUnmount(() => {
  if (timer) clearInterval(timer);
});
</script>

<template>
  <NAlert v-if="error" type="error" title="后端不可达">{{ error }}</NAlert>

  <NSpace align="center" size="small" style="margin-bottom: 10px">
    <NSwitch v-model:value="autoRefresh" size="small" />
    <span class="muted small">4 秒自动刷新</span>
  </NSpace>

  <h2>Stage 执行情况</h2>
  <NDataTable
    :columns="stageCols"
    :data="stats?.stages ?? []"
    size="small"
    :row-key="(r: Stats['stages'][number]) => `${r.stage}-${r.status}`"
  />

  <h2>DLQ 归档（nack(requeue=false) 的毒消息）</h2>
  <NDataTable
    :columns="dlqCols"
    :data="dlq"
    size="small"
    :row-key="(r: Record<string, unknown>) => String(r.id)"
  />

  <h2>进程内计数器</h2>
  <pre>{{ counters }}</pre>
</template>

<style scoped>
.muted {
  color: #8ba0b0;
}
.small {
  font-size: 12.5px;
}
pre {
  background: #10161c;
  border: 1px solid #26313a;
  border-radius: 8px;
  padding: 10px;
  overflow: auto;
  font-size: 12.5px;
  white-space: pre-wrap;
}
</style>
