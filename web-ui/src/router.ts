import { createRouter, createWebHistory } from "vue-router";
import { featureShown } from "./featureFlags";

/**
 * 信息架构（REDESIGN-PLAN.md §1）：
 * `/` 预留给聊天（A 型会话页），其余功能按分类进左侧栏。
 * 生产形态由 orchestrator 在 /ui/* 下托管 dist（vite base=/ui/），SPA 深链接直接可访问。
 */
export const router = createRouter({
  history: createWebHistory("/ui/"),
  routes: [
    { path: "/", name: "chat", component: () => import("./pages/ChatPage.vue") },
    { path: "/dashboard", name: "dashboard", component: () => import("./pages/DashboardPage.vue") },
    { path: "/tasks", name: "tasks", component: () => import("./pages/TasksPage.vue") },
    // job 级分诊任务（原 Case）详情：/ui/tasks/:id；旧 /ui/cases/:id 书签回落到这里
    { path: "/tasks/:id", name: "task", component: () => import("./pages/TaskDetailPage.vue") },
    // 检查点与暂停（review-pauses 分支）：任务链上设断点 + 待裁决收件箱
    {
      path: "/checkpoints",
      name: "checkpoints",
      component: () => import("./pages/CheckpointsPage.vue"),
    },
    {
      path: "/cases/:id",
      redirect: (to) => ({ name: "task", params: { id: to.params.id } }),
    },
    // 「计划」功能暂时下线（开关在 featureFlags.ts）：/plans 回落工作台，
    // PlansPage.vue 与其接口调用原样保留，删掉开关里的登记即可恢复。
    ...(featureShown("plans")
      ? [{ path: "/plans", name: "plans", component: () => import("./pages/PlansPage.vue") }]
      : [{ path: "/plans", redirect: "/dashboard" }]),
    { path: "/scans", name: "scans", component: () => import("./pages/ScansPage.vue") },
    { path: "/reports", name: "reports", component: () => import("./pages/ReportsPage.vue") },
    { path: "/ops", name: "ops", component: () => import("./pages/OpsPage.vue") },
    { path: "/workflows", name: "workflows", component: () => import("./pages/WorkflowPage.vue") },
    { path: "/agents", name: "agents", component: () => import("./pages/AgentSettingsPage.vue") },
    // 调试页「点我试试」：给单个 agent 投模拟数据（发送接口待补，见 docs/debug-send-api.md）
    { path: "/debug", name: "debug", component: () => import("./pages/DebugPage.vue") },
    // Event Bus 配置页：每个 agent 的队列 / 绑定键 / 并发度（读写接口均已实现，契约见 docs/event-bus-api.md）
    { path: "/bus", name: "bus", component: () => import("./pages/BusPage.vue") },
    { path: "/settings", name: "settings", component: () => import("./pages/SettingsLauncher.vue") },

    // 旧路由保留可访问（书签/文档链接）：总览 → 工作台，探活 → 运行状态
    { path: "/overview", redirect: "/dashboard" },
    { path: "/health", redirect: "/ops" },

    {
      path: "/:pathMatch(.*)*",
      name: "not-found",
      component: () => import("./pages/NotFoundPage.vue"),
    },
  ],
});
