<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import AgentRail from "./components/AgentRail.vue";
import FlowTicker from "./components/FlowTicker.vue";
import ThroughputChart from "./components/ThroughputChart.vue";
import TopologyStage from "./components/TopologyStage.vue";
import { connectLiveChannel, LiveFeed } from "./live";
import type { AgentMetric, ConnState, DlqItem, FlowItem, TopologyModel, TotalsResponse } from "./types";

const feed = new LiveFeed();

const model = ref<TopologyModel | null>(null);
const agents = ref<AgentMetric[]>([]);
const flow = ref<FlowItem[]>([]);
const pulse = ref<FlowItem[]>([]);
const dlq = ref<DlqItem[]>([]);
const totals = ref<TotalsResponse | null>(null);
const samples = ref<{ t: number; dispatchPerMin: number; resultPerMin: number }[]>([]);
const wsState = ref<ConnState>("connecting");
const pollState = ref<ConnState>("poll");
const lastError = ref("");
const lastSyncAt = ref(0);
const demoOn = ref(true);
const clock = ref(fmtClock(new Date()));

const POLL_MS = 2000;

let pollTimer: number | null = null;
let clockTimer: number | null = null;
let closeChannel: (() => void) | null = null;
let busy = false;

function fmtClock(d: Date): string {
  return `${d.toLocaleDateString("zh-CN")} ${d.toLocaleTimeString("zh-CN", { hour12: false })}`;
}

async function tick() {
  if (!model.value || busy) return;
  busy = true;
  try {
    const r = await feed.poll(model.value);
    agents.value = r.agents;
    flow.value = [...r.flow, ...flow.value].slice(0, 60);
    pulse.value = r.flow;
    dlq.value = r.dlq;
    if (r.totals) totals.value = r.totals;
    samples.value = [...samples.value, r.throughput].slice(-140);
    lastSyncAt.value = Date.now();
    pollState.value = r.countersSource === "live" ? "poll" : "down";
    lastError.value = r.error;
  } catch (err) {
    pollState.value = "down";
    lastError.value = err instanceof Error ? err.message : String(err);
    feed.note(lastError.value);
  } finally {
    busy = false;
  }
}

onMounted(async () => {
  model.value = await feed.loadTopology();
  await tick();
  pollTimer = window.setInterval(tick, POLL_MS);
  closeChannel = connectLiveChannel({
    onFlow: (items) => {
      flow.value = [...items, ...flow.value].slice(0, 60);
      pulse.value = items;
    },
    onAgents: (items) => {
      // WebSocket 到位后：队列深度等字段直接覆盖轮询值
      const patch = new Map(items.map((a) => [a.modeKey, a]));
      agents.value = agents.value.map((a) => {
        const fresh = patch.get(a.modeKey);
        return fresh ? { ...a, ...fresh, depthSource: "live" } : a;
      });
    },
    onState: (state, detail) => {
      wsState.value = state;
      if (state === "down" && detail) lastError.value = detail;
    },
  });
  clockTimer = window.setInterval(() => {
    clock.value = fmtClock(new Date());
  }, 1000);
});

onBeforeUnmount(() => {
  if (pollTimer !== null) window.clearInterval(pollTimer);
  if (clockTimer !== null) window.clearInterval(clockTimer);
  closeChannel?.();
});

function toggleDemo() {
  demoOn.value = !demoOn.value;
  feed.demoEnabled = demoOn.value;
}
</script>

<template>
  <div class="app">
    <header class="bar bs-panel">
      <div class="brand">
        <span class="brand-main">IQE AGENT MESH</span>
        <span class="brand-sub">12 AGENT 三维拓扑 · 队列负载 · 实时数据流转</span>
      </div>

      <div class="stats">
        <span class="stat"><b class="bs-num">{{ totals?.cases ?? "—" }}</b><i>案例</i></span>
        <span class="stat"><b class="bs-num">{{ totals?.stage_runs ?? "—" }}</b><i>阶段执行</i></span>
        <span class="stat"><b class="bs-num">{{ totals?.evidence ?? "—" }}</b><i>证据</i></span>
        <span class="stat" :class="{ bad: (totals?.dlq ?? 0) > 0 }"><b class="bs-num">{{ totals?.dlq ?? "—" }}</b><i>死信</i></span>
      </div>

      <div class="meta">
        <span class="bs-chip" :data-on="model?.source === 'live'">
          编排版本 {{ model?.version ?? "—" }}
        </span>
        <button class="bs-chip" type="button" :aria-pressed="demoOn" :data-warn="demoOn" @click="toggleDemo">
          演示补位 {{ demoOn ? "开" : "关" }}
        </button>
        <span v-if="lastError" class="bs-chip" data-bad="true">{{ lastError }}</span>
        <span class="bs-num clock">{{ clock }}</span>
      </div>
    </header>

    <main class="mid">
      <AgentRail :agents="agents" />
      <TopologyStage :model="model" :agents="agents" :pulse="pulse" :flow-live="wsState === 'live' || pollState === 'poll'" />
      <FlowTicker
        :items="flow"
        :dlq="dlq"
        :notes="model?.notes ?? []"
        :last-sync-at="lastSyncAt"
        :ws-state="wsState"
        :poll-state="pollState"
      />
    </main>

    <footer class="foot">
      <ThroughputChart :samples="samples" />

      <section class="bs-panel status">
        <p class="bs-title">数据源与缺口</p>
        <ul>
          <li>
            <span class="bs-dot" data-tone="live" />
            <span class="bs-num">GET /api/workflows/modes</span>
            <em>{{ model?.source === "mirror" ? "已实现 · 当前不可用，用本机镜像" : "已实现 · 拓扑与分支口径" }}</em>
          </li>
          <li>
            <span class="bs-dot" data-tone="live" />
            <span class="bs-num">GET /api/stats · /api/counters · /api/totals · /api/dlq</span>
            <em>已实现 · 负载与吞吐</em>
          </li>
          <li>
            <span class="bs-dot" :data-tone="wsState === 'live' ? 'live' : 'down'" />
            <span class="bs-num">WS /ws/bigscreen</span>
            <em>{{ wsState === "live" ? "已接入" : "未实现（实测握手失败）· 现退回 2s 轮询" }}</em>
          </li>
          <li>
            <span class="bs-dot" data-tone="down" />
            <span class="bs-num">GET /api/bus/queues</span>
            <em>未实现（实测 404）· 等待量目前只能是{{ demoOn ? "演示值" : "空值" }}</em>
          </li>
        </ul>
        <p class="tip">契约与后端待补清单：web-ui/docs/bigscreen-api.md（本页不属于 /ui 控制台，无跳转）</p>
      </section>
    </footer>
  </div>
</template>

<style scoped>
.app {
  display: grid;
  grid-template-rows: 62px minmax(0, 1fr) 178px;
  gap: var(--bs-gap);
  padding: var(--bs-gap);
  height: 100%;
}

.bar {
  display: grid;
  grid-template-columns: minmax(280px, 1fr) auto minmax(320px, 1fr);
  align-items: center;
  gap: 20px;
  padding: 10px 18px;
}

.brand {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.brand-main {
  font-size: 18px;
  letter-spacing: 0.22em;
  color: var(--bs-ink);
}

.brand-sub {
  font-size: 10px;
  letter-spacing: 0.14em;
  color: var(--bs-ink-faint);
}

.stats {
  display: flex;
  gap: 22px;
}

.stat {
  display: flex;
  flex-direction: column;
  align-items: center;
}

.stat b {
  font-size: 20px;
  color: var(--bs-accent);
}

.stat i {
  font-style: normal;
  font-size: 10px;
  letter-spacing: 0.1em;
  color: var(--bs-ink-faint);
}

.stat.bad b {
  color: var(--bs-danger);
}

.meta {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}

.meta button {
  cursor: pointer;
}

.clock {
  font-size: 11px;
  color: var(--bs-ink-dim);
}

.mid {
  display: grid;
  grid-template-columns: 352px minmax(0, 1fr) 372px;
  gap: var(--bs-gap);
  min-height: 0;
}

.foot {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 420px;
  gap: var(--bs-gap);
  min-height: 0;
}

.status ul {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 7px;
}

.status li {
  display: grid;
  grid-template-columns: 12px minmax(150px, 1fr) minmax(140px, 1.1fr);
  align-items: center;
  gap: 8px;
  font-size: 11px;
}

.status li em {
  font-style: normal;
  color: var(--bs-ink-faint);
  font-size: 10px;
}

.tip {
  margin: 10px 0 0;
  font-size: 10px;
  color: var(--bs-ink-faint);
}

/* 1280 以下（投影到小屏 / 调试窗口）改成上下堆叠，不横向压缩 */
@media (max-width: 1280px) {
  .app {
    grid-template-rows: 62px minmax(0, 1fr) auto;
    height: auto;
    min-height: 100%;
  }

  .mid {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: 420px 320px auto;
  }

  .foot {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
