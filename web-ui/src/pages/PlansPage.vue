<script setup lang="ts">
import { h, onMounted, ref } from "vue";
import { RouterLink } from "vue-router";
import { NAlert, NDataTable, type DataTableColumns } from "naive-ui";
import { api } from "@/api/client";
import type { PlanRow, Workflow } from "@/api/types";
import StatusTag from "@/components/StatusTag.vue";

const plans = ref<PlanRow[]>([]);
const workflows = ref<Workflow[]>([]);
const registryDir = ref("");
const error = ref("");

async function load() {
  try {
    const [p, w] = await Promise.all([api.plans(60), api.workflows()]);
    plans.value = p.items;
    workflows.value = w.items;
    registryDir.value = w.registry_dir;
    error.value = "";
  } catch (e) {
    error.value = (e as Error).message;
  }
}

const wfCols: DataTableColumns<Workflow> = [
  { title: "Key", key: "key", render: (w) => h("b", w.key) },
  { title: "标题", key: "title" },
  {
    title: "启用",
    key: "enabled",
    width: 60,
    render: (w) => (w.enabled ? "是" : "否"),
  },
  { title: "优先级", key: "priority", width: 70 },
  { title: "匹配条件", key: "match", render: (w) => h("span", { class: "small" }, JSON.stringify(w.match)) },
  {
    title: "步骤序列",
    key: "steps",
    render: (w) =>
      h(
        "span",
        { class: "small" },
        w.steps.map((s) => `${s.id}:${s.stage}:${s.mode}`).join(" → "),
      ),
  },
];

const planCols: DataTableColumns<PlanRow> = [
  { title: "plan_id", key: "plan_id", render: (p) => h("span", { class: "small" }, p.plan_id) },
  {
    title: "Case",
    key: "case_id",
    render: (p) => {
      const cid = p.case_id;
      return cid
        ? h(
            RouterLink,
            { to: `/cases/${cid}`, class: "case-link" },
            { default: () => `${cid.slice(0, 10)}…` },
          )
        : "-";
    },
  },
  {
    title: "来源",
    key: "source",
    render: (p) => [
      h(StatusTag, { value: p.source }),
      p.workflow_key ? h("span", { class: "muted small" }, ` ${p.workflow_key}`) : null,
    ],
  },
  { title: "degraded", key: "degraded", width: 80, render: (p) => (p.degraded ? "是" : "否") },
  {
    title: "步骤",
    key: "steps",
    render: (p) =>
      h(
        "span",
        { class: "small" },
        (p.steps ?? p.plan?.steps ?? [])
          .map((s) => `${s.id}:${s.stage}:${s.mode}${s.on?.length ? "(on)" : ""}`)
          .join(" → "),
      ),
  },
  {
    title: "rationale",
    key: "rationale",
    render: (p) => h("span", { class: "small" }, (p.rationale ?? "").slice(0, 160)),
  },
  {
    title: "文件 / sha256",
    key: "file_path",
    render: (p) =>
      h("span", { class: "small" }, [
        p.file_path ?? "-",
        h("br"),
        (p.yaml_sha256 ?? "").slice(0, 16),
      ]),
  },
];

onMounted(load);
</script>

<template>
  <NAlert v-if="error" type="error" title="后端不可达">{{ error }}</NAlert>

  <h2>Workflow 注册表（人工定义，PR 评审后生效；优先级高者胜）</h2>
  <NDataTable :columns="wfCols" :data="workflows" size="small" :row-key="(w: Workflow) => w.key" />
  <div v-if="registryDir" class="muted small" style="margin-top: 6px">注册表目录：{{ registryDir }}</div>

  <h2>已封存计划（workflow 与 LLM 同契约，执行期不再调用模型）</h2>
  <NDataTable
    :columns="planCols"
    :data="plans"
    size="small"
    :row-key="(p: PlanRow) => p.plan_id"
    :pagination="{ pageSize: 20, showSizePicker: true, pageSizes: [20, 50, 100] }"
  />
</template>

<style scoped>
.muted {
  color: #8ba0b0;
}
.small {
  font-size: 12.5px;
}
</style>
