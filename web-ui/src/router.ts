import { createRouter, createWebHistory } from "vue-router";

export const router = createRouter({
  // 生产形态由 orchestrator 在 /ui/* 下托管 dist（vite base=/ui/），SPA 深链接直接可访问。
  history: createWebHistory("/ui/"),
  routes: [
    { path: "/", name: "overview", component: () => import("./pages/OverviewPage.vue") },
    { path: "/cases/:id", name: "case", component: () => import("./pages/CaseDetailPage.vue") },
    { path: "/plans", name: "plans", component: () => import("./pages/PlansPage.vue") },
    { path: "/health", name: "health", component: () => import("./pages/HealthPage.vue") },
    { path: "/:pathMatch(.*)*", name: "not-found", component: () => import("./pages/NotFoundPage.vue") },
  ],
});
