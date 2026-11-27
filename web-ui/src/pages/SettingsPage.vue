<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useMessage } from "naive-ui";
import PageLayout from "../components/ui/PageLayout.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import ListItem from "../components/ui/ListItem.vue";
import SpecSwitch from "../components/ui/SpecSwitch.vue";
import StatusTag from "../components/ui/StatusTag.vue";
import { api } from "../api/client";
import type { AppConfig } from "../api/types";
import * as runtime from "../stores/runtime";
import { fmtTime } from "../utils/format";

/** B 型功能页（规范 §4.2）：配置只读快照 + 界面偏好 + 接口直链。
 *  运行配置由环境变量决定，本页不改后端配置（避免误操作生产行为）。 */
const message = useMessage();
const config = ref<AppConfig | null>(null);

const sidebarOpen = ref(readSidebarPref());

function readSidebarPref(): boolean {
  try {
    return localStorage.getItem("iqe.ui.sidebar") === "1";
  } catch {
    return true;
  }
}

function setSidebar(open: boolean) {
  sidebarOpen.value = open;
  try {
    localStorage.setItem("iqe.ui.sidebar", open ? "1" : "0");
  } catch {
    /* ignore */
  }
  window.dispatchEvent(new CustomEvent("iqe:sidebar", { detail: open }));
}

const LINKS = [
  { path: "/api/cases", note: "Case 台账（status / signal / plan_source / limit 过滤）" },
  { path: "/api/cases/{id}/detail", note: "单个 Case 的聚合详情（前端详情页用的就是它）" },
  { path: "/api/stats", note: "按维度分组的计数（cases / stages / tickets / reviews / …）" },
  { path: "/api/totals", note: "总量指标（工作台顶部数字）" },
  { path: "/api/plans", note: "已封存计划" },
  { path: "/api/workflows", note: "Workflow 注册表 + 模式权威 + 路径矩阵" },
  { path: "/api/scans", note: "扫描台账" },
  { path: "/api/dlq", note: "死信队列" },
  { path: "/api/config", note: "只读配置快照" },
  { path: "/api/counters", note: "进程计数器（Prometheus 文本）" },
  { path: "/api/daily-report", note: "某天日报正文（?day=YYYY-MM-DD）" },
  { path: "/openapi.json", note: "接口全量 schema" },
  { path: "/docs", note: "Swagger UI" },
  { path: "/metrics", note: "监控指标" },
];

const configRows = computed(() => {
  const c = config.value;
  return [
    { k: "plan_mode", v: c?.plan_mode ?? "-", note: "sealed=只用注册表 / llm=允许模型出计划" },
    { k: "scan_interval_s", v: c ? `${c.scan_interval_s}s` : "-", note: "Monitor 定周期扫描间隔" },
    { k: "repro_enabled", v: c ? (c.repro_enabled ? "开" : "关") : "-", note: "是否允许复现阶段" },
    { k: "ticket_autocreate", v: c ? (c.ticket_autocreate ? "开" : "关") : "-", note: "是否自动建工单" },
    { k: "started_at", v: fmtTime(runtime.startedAt.value), note: "编排进程启动时间" },
    { k: "workflows", v: runtime.workflowCount.value ?? "-", note: "已加载的 Workflow 数" },
  ];
});

onMounted(async () => {
  await runtime.refreshRuntime();
  try {
    config.value = await api.config();
  } catch (e) {
    message.error((e as Error).message);
  }
});
</script>

<template>
  <PageLayout type="B">
    <template #head>
      <PageHeader
        title="设置"
        subtitle="只读配置快照、界面偏好与接口入口"
        hint="运行配置由环境变量决定，UI 不修改后端配置"
      />
    </template>

    <SectionHeader title="编排运行态" />
    <div class="kv">
      <div class="kv-row">
        <span class="k">healthz / readyz</span>
        <span class="v">
          <StatusTag :value="runtime.ready.value === null ? 'unknown' : runtime.ready.value ? 'ok' : 'error'" />
        </span>
      </div>
      <div v-for="row in configRows" :key="row.k" class="kv-row">
        <span class="k">{{ row.k }}<span class="sub">{{ row.note }}</span></span>
        <span class="v">{{ row.v }}</span>
      </div>
    </div>
    <p v-if="runtime.healthNote.value" class="error">{{ runtime.healthNote.value }}</p>

    <SectionHeader title="界面偏好" />
    <div class="kv">
      <div class="kv-row">
        <span class="k">
          展开左侧栏
          <span class="sub">窗口宽度 ≥1024 可展开到 390；窄窗口强制折叠为图标轨</span>
        </span>
        <span class="v">
          <SpecSwitch :checked="sidebarOpen" label="展开左侧栏" @update:checked="setSidebar" />
        </span>
      </div>
      <div class="kv-row">
        <span class="k">
          深色主题
          <span class="sub">第二期实现：只覆盖 CSS 变量，不改组件结构</span>
        </span>
        <span class="v">
          <SpecSwitch :checked="false" disabled label="深色主题（第二期）" />
        </span>
      </div>
    </div>

    <SectionHeader title="接口直链" :count="LINKS.length" />
    <div class="list">
      <ListItem
        v-for="l in LINKS"
        :key="l.path"
        :href="l.path"
        icon="link"
        :title="l.path"
        :description="l.note"
      />
    </div>

    <SectionHeader title="关于" />
    <div class="kv">
      <div class="kv-row">
        <span class="k">前端栈</span>
        <span class="v">Vue 3 + Naive UI + Vite（TS strict）</span>
      </div>
      <div class="kv-row">
        <span class="k">托管方式</span>
        <span class="v">orchestrator 在 <span class="mono">/ui/*</span> 托管 dist，根路径 <span class="mono">/</span> 302 到 <span class="mono">/ui/</span></span>
      </div>
      <div class="kv-row">
        <span class="k">设计规范</span>
        <span class="v">架构设计 / Web界面布局与色调规划-聊天页-功能页-侧栏.md</span>
      </div>
      <div class="kv-row">
        <span class="k">本期实施计划</span>
        <span class="v mono">web-ui/REDESIGN-PLAN.md</span>
      </div>
      <div class="kv-row">
        <span class="k">聊天后端</span>
        <span class="v">
          <StatusTag :value="runtime.ready.value === null ? 'unknown' : 'pending'" label="未接入（本地演练）" />
        </span>
      </div>
    </div>
  </PageLayout>
</template>

<style scoped>
.sub {
  display: block;
  margin-top: var(--sp-4);
  font-size: var(--fs-aux);
  color: var(--text-muted);
  max-width: 56ch;
}
.error {
  margin-top: var(--sp-14);
  font-size: var(--fs-secondary);
  color: var(--danger);
}
</style>
