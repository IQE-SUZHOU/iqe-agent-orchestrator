<script setup lang="ts">
import { onMounted, ref } from "vue";
import { NTag, NTooltip } from "naive-ui";
import { api } from "@/api/client";

interface UiConfig {
  plan_mode?: string;
  scan_interval_s?: number;
  repro_enabled?: boolean;
  ticket_autocreate?: boolean;
  pg?: string;
  amqp?: string;
}

const cfg = ref<UiConfig | null>(null);
const health = ref<{ healthz: string; readyz: string }>({ healthz: "-", readyz: "-" });

onMounted(async () => {
  try {
    cfg.value = await requestCfg();
  } catch {
    /* 后端未就绪时不阻塞页面 */
  }
  try {
    await api.healthz();
    health.value.healthz = "ok";
  } catch {
    health.value.healthz = "down";
  }
  try {
    await api.readyz();
    health.value.readyz = "ready";
  } catch {
    health.value.readyz = "starting";
  }
});

async function requestCfg(): Promise<UiConfig> {
  const res = await fetch("/api/config");
  if (!res.ok) throw new Error(String(res.status));
  return res.json();
}

const nav = [
  { to: "/", label: "任务总览" },
  { to: "/plans", label: "编排计划" },
  { to: "/health", label: "运行状态" },
];
</script>

<template>
  <div class="shell">
    <header class="nav">
      <b class="brand">CI Triage · 编排控制台</b>
      <nav class="links">
        <RouterLink v-for="n in nav" :key="n.to" :to="n.to" class="link" active-class="on">{{
          n.label
        }}</RouterLink>
        <a href="/api/cases" target="_blank" class="link dim">API /api/cases</a>
        <a href="/metrics" target="_blank" class="link dim">/metrics</a>
      </nav>
      <div class="right">
        <NTooltip trigger="hover">
          <template #trigger>
            <NTag size="small" :bordered="true" :type="health.healthz === 'ok' ? 'success' : 'error'">
              healthz {{ health.healthz }}
            </NTag>
          </template>
          GET /healthz
        </NTooltip>
        <NTooltip trigger="hover">
          <template #trigger>
            <NTag
              size="small"
              :bordered="true"
              :type="health.readyz === 'ready' ? 'success' : 'warning'"
            >
              readyz {{ health.readyz }}
            </NTag>
          </template>
          GET /readyz（队列声明 + DB 迁移 + 网关就绪才算 ready）
        </NTooltip>
        <span v-if="cfg?.plan_mode" class="mode">plan_mode={{ cfg.plan_mode }}</span>
      </div>
    </header>
    <main class="main">
      <RouterView />
    </main>
  </div>
</template>

<style scoped>
.shell {
  min-height: 100vh;
}
.nav {
  display: flex;
  gap: 18px;
  align-items: center;
  padding: 12px 22px;
  border-bottom: 1px solid #26313a;
  background: #111820;
  position: sticky;
  top: 0;
  z-index: 10;
}
.brand {
  color: #4b9fea;
  letter-spacing: 0.5px;
  white-space: nowrap;
}
.links {
  display: flex;
  gap: 16px;
  align-items: center;
  flex-wrap: wrap;
}
.link {
  color: #8ba0b0;
  text-decoration: none;
  white-space: nowrap;
}
.link:hover {
  color: #d7e2ea;
}
.link.on {
  color: #d7e2ea;
  font-weight: 600;
}
.right {
  margin-left: auto;
  display: flex;
  gap: 8px;
  align-items: center;
}
.mode {
  color: #8ba0b0;
  font-size: 12.5px;
  white-space: nowrap;
}
.main {
  padding: 20px 22px 60px;
  max-width: 1400px;
  margin: 0 auto;
}
</style>
