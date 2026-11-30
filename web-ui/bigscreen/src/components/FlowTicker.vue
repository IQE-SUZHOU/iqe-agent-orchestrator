<script setup lang="ts">
import type { ConnState, DlqItem, FlowItem } from "../types";

const props = defineProps<{
  items: FlowItem[];
  dlq: DlqItem[];
  notes: string[];
  lastSyncAt: number;
  wsState: ConnState;
  pollState: ConnState;
}>();

function clockOf(ts: number): string {
  return new Date(ts).toLocaleTimeString("zh-CN", { hour12: false });
}

function shortMode(mode: string): string {
  if (mode === "编排层") return "编排层";
  if (mode === "q.dlq") return "死信队列";
  return mode.replace(".", " · ");
}

function kindLabel(kind: FlowItem["kind"]): string {
  if (kind === "command") return "命令下发";
  if (kind === "result") return "结果回传";
  return "死信";
}
</script>

<template>
  <aside class="side">
    <section class="bs-panel flows">
      <p class="bs-title">
        <span class="bs-dot" :data-tone="props.wsState === 'live' ? 'live' : 'poll'" />
        AGENT 间实时数据流转
        <span class="bs-chip" :data-on="props.wsState === 'live'" :data-bad="props.wsState === 'down'">
          {{ props.wsState === "live" ? "WebSocket" : props.wsState === "connecting" ? "WS 连接中" : "轮询 2s（WS 未接入）" }}
        </span>
      </p>

      <ul class="flow-list bs-scroll">
        <li v-for="(f, i) in props.items.slice(0, 14)" :key="`${f.ts}-${f.toMode}-${i}`" class="flow" :class="{ demo: f.demo }">
          <span class="bs-num t">{{ clockOf(f.ts) }}</span>
          <span class="kind" :data-kind="f.kind">{{ kindLabel(f.kind) }}</span>
          <span class="route">
            <b>{{ shortMode(f.fromMode) }}</b>
            <i class="arrow" />
            <b>{{ shortMode(f.toMode) }}</b>
          </span>
          <span class="bs-num n">×{{ f.count }}</span>
          <span v-if="f.latencyMs !== null" class="bs-num ms">{{ Math.round(f.latencyMs) }}ms</span>
          <span v-if="f.demo" class="bs-chip" data-warn="true">演示</span>
        </li>
        <li v-if="props.items.length === 0" class="empty">最近窗口没有观测到数据流动（计数器无增量）</li>
      </ul>

      <p class="src">
        命令下发 = <span class="bs-num">ci_dispatch_total{mode,stage}</span> 增量；结果回传 =
        <span class="bs-num">ci_results_inbound_total{stage,status}</span> 增量。逐条消息级流转需要
        <span class="bs-num">WS /ws/bigscreen</span>（未实现）。
      </p>
    </section>

    <section class="bs-panel dlq">
      <p class="bs-title">
        <span class="bs-dot" :data-tone="props.dlq.length ? 'down' : 'live'" />
        死信队列 q.dlq
        <span class="bs-chip" :data-bad="props.dlq.length > 0">{{ props.dlq.length }} 条</span>
      </p>
      <ul class="dlq-list bs-scroll">
        <li v-for="d in props.dlq.slice(0, 6)" :key="d.id" class="dlq-row">
          <span class="bs-num stage">{{ d.stage }}</span>
          <span class="reason">{{ d.reason }}</span>
          <span class="bs-num case">{{ d.case_id ?? "—" }}</span>
        </li>
        <li v-if="props.dlq.length === 0" class="empty">死信队列为空</li>
      </ul>
    </section>

    <section class="bs-panel notes">
      <p class="bs-title">编排口径（来自 workflow 编排）</p>
      <ul>
        <li v-for="(n, i) in props.notes" :key="i">{{ n }}</li>
      </ul>
      <p class="sync bs-num">
        最近同步 {{ props.lastSyncAt ? clockOf(props.lastSyncAt) : "—" }} · 轮询
        {{ props.pollState === "poll" ? "正常" : "异常" }}
      </p>
    </section>
  </aside>
</template>

<style scoped>
.side {
  display: grid;
  grid-template-rows: minmax(0, 1.25fr) minmax(0, 0.75fr) auto;
  gap: var(--bs-gap);
  min-height: 0;
}

.flows,
.dlq,
.notes {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.flow-list,
.dlq-list {
  list-style: none;
  margin: 0;
  padding: 0;
  min-height: 0;
  flex: 1;
}

.flow {
  display: grid;
  grid-template-columns: 62px 56px 1fr 34px auto auto;
  align-items: center;
  gap: 8px;
  padding: 5px 0;
  border-top: 1px solid var(--bs-line);
  font-size: 11px;
}

.flow .t {
  font-size: 10px;
  color: var(--bs-ink-faint);
}

.kind {
  font-size: 10px;
  padding: 2px 6px;
  border-radius: 4px;
  border: 1px solid var(--bs-line);
  color: var(--bs-ink-dim);
  text-align: center;
}

.kind[data-kind="command"] {
  color: var(--bs-accent);
  border-color: var(--bs-accent-edge);
}

.kind[data-kind="result"] {
  color: var(--bs-flow);
  border-color: var(--bs-flow-edge);
}

.kind[data-kind="event"] {
  color: var(--bs-danger);
  border-color: var(--bs-danger-edge);
}

.route {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.arrow {
  width: 14px;
  height: 1px;
  background: var(--bs-line-strong);
  position: relative;
}

.arrow::after {
  content: "";
  position: absolute;
  right: 0;
  top: -3px;
  border-left: 5px solid var(--bs-line-strong);
  border-top: 3px solid transparent;
  border-bottom: 3px solid transparent;
}

.n {
  color: var(--bs-ink);
}

.ms {
  color: var(--bs-ink-faint);
  font-size: 10px;
}

.flow.demo {
  border-radius: 6px;
}

.src,
.sync {
  margin: 8px 0 0;
  font-size: 10px;
  line-height: 1.6;
  color: var(--bs-ink-faint);
}

.dlq-row {
  display: grid;
  grid-template-columns: 86px 1fr 96px;
  gap: 8px;
  align-items: center;
  padding: 5px 0;
  border-top: 1px solid var(--bs-line);
  font-size: 11px;
}

.dlq-row .stage {
  color: var(--bs-danger);
}

.dlq-row .reason {
  color: var(--bs-ink-dim);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.dlq-row .case {
  color: var(--bs-ink-faint);
  text-align: right;
  font-size: 10px;
}

.notes ul {
  margin: 0;
  padding-left: 16px;
  font-size: 10px;
  line-height: 1.7;
  color: var(--bs-ink-dim);
}

.empty {
  padding: 12px 0;
  font-size: 11px;
  color: var(--bs-ink-faint);
}
</style>
