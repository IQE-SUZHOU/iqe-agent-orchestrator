<script setup lang="ts">
import type { AgentMetric } from "../types";

const props = defineProps<{ agents: AgentMetric[] }>();

const R = 21;
const CX = 27;
const CY = 27;
const START = 135;
const SPAN = 270;

/** 队列深度刻度：超过 40 条就顶格（真接口落地后可按 broker 实际水位调） */
const DEPTH_SCALE = 40;
/** 处理速度刻度：20 条/分钟顶格 */
const RATE_SCALE = 20;

function polar(r: number, deg: number) {
  const a = (deg * Math.PI) / 180;
  return { x: CX + r * Math.cos(a), y: CY + r * Math.sin(a) };
}

function arc(r: number, from: number, to: number): string {
  const p0 = polar(r, from);
  const p1 = polar(r, to);
  const large = to - from > 180 ? 1 : 0;
  return `M ${p0.x.toFixed(2)} ${p0.y.toFixed(2)} A ${r} ${r} 0 ${large} 1 ${p1.x.toFixed(2)} ${p1.y.toFixed(2)}`;
}

function clamp01(v: number): number {
  return Math.max(0, Math.min(1, v));
}

function track(): string {
  return arc(R, START, START + SPAN);
}

function valueArc(ratio: number): string {
  if (ratio <= 0) return "";
  return arc(R, START, START + SPAN * clamp01(ratio));
}
</script>

<template>
  <section class="rail bs-panel bs-scroll">
    <p class="bs-title">
      <span class="bs-dot" data-tone="live" />
      AGENT 负载 · 12
      <span class="bs-chip">等待量 / 处理速度</span>
    </p>

    <div v-for="a in props.agents" :key="a.modeKey" class="agent">
      <div class="who">
        <span class="bs-num ord">{{ a.order }}</span>
        <span class="name">{{ a.label }}</span>
        <span class="bs-num key">{{ a.modeKey }}</span>
      </div>

      <div class="dials">
        <div class="dial" :class="{ demo: a.depthSource === 'demo', none: a.depthSource === 'none' }">
          <svg viewBox="0 0 54 54" width="54" height="54" role="img" :aria-label="`等待处理数据量 ${a.queueDepth ?? '未知'}`">
            <path :d="track()" class="dial-track" />
            <path :d="valueArc((a.queueDepth ?? 0) / DEPTH_SCALE)" class="dial-depth" />
          </svg>
          <b class="bs-num">{{ a.queueDepth === null ? "未接入" : a.queueDepth }}</b>
          <span>等待量<em v-if="a.depthSource === 'demo'">演示</em></span>
        </div>

        <div class="dial">
          <svg viewBox="0 0 54 54" width="54" height="54" role="img" :aria-label="`处理速度 ${a.ratePerMin ?? 0} 条每分钟`">
            <path :d="track()" class="dial-track" />
            <path :d="valueArc((a.ratePerMin ?? 0) / RATE_SCALE)" class="dial-rate" />
          </svg>
          <b class="bs-num">{{ a.ratePerMin === null ? "—" : a.ratePerMin.toFixed(1) }}</b>
          <span>条/分钟</span>
        </div>
      </div>

      <div class="counts bs-num">
        <span v-if="a.doneN !== null" data-tone="done">完成 {{ a.doneN }}</span>
        <span v-if="a.lateN" data-tone="late">迟到 {{ a.lateN }}</span>
        <span v-if="a.blockedN" data-tone="blocked">阻塞 {{ a.blockedN }}</span>
        <span v-if="a.avgMs !== null">均耗时 {{ Math.round(a.avgMs) }}ms</span>
        <span v-if="a.dispatchTotal !== null">下发 {{ a.dispatchTotal }}</span>
        <span v-if="a.dlqTotal > 0" data-tone="dlq">死信 {{ a.dlqTotal }}</span>
      </div>
    </div>

    <p class="foot">
      速度 = 两次轮询之间 <span class="bs-num">ci_dispatch_total</span> 的增量；
      完成/迟到/阻塞取自 <span class="bs-num">/api/stats.stages</span>（按 stage 计，同 stage 的多个模式共用该读数）。
      等待量需要 <span class="bs-num">GET /api/bus/queues</span>（未实现）——斜纹环 + 「演示」标记的读数不是 broker 真值。
    </p>
  </section>
</template>

<style scoped>
.rail {
  display: flex;
  flex-direction: column;
  min-height: 0;
  gap: 8px;
}

.agent {
  display: grid;
  grid-template-columns: 1fr auto;
  grid-template-areas:
    "who dials"
    "counts counts";
  gap: 4px 10px;
  padding: 8px 0;
  border-top: 1px solid var(--bs-line);
}

.who {
  grid-area: who;
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}

.ord {
  color: var(--bs-accent);
  font-size: 12px;
}

.name {
  font-size: 12px;
  color: var(--bs-ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.key {
  margin-left: auto;
  font-size: 10px;
  color: var(--bs-ink-faint);
}

.dials {
  grid-area: dials;
  display: flex;
  gap: 6px;
}

.dial {
  position: relative;
  width: 54px;
  text-align: center;
}

.dial svg {
  display: block;
}

.dial-track {
  fill: none;
  stroke: var(--bs-idle);
  stroke-width: 3;
  opacity: 0.55;
}

.dial-depth {
  fill: none;
  stroke: var(--bs-accent);
  stroke-width: 3.4;
  stroke-linecap: round;
  filter: drop-shadow(0 0 5px var(--bs-accent));
}

.dial-rate {
  fill: none;
  stroke: var(--bs-flow);
  stroke-width: 3.4;
  stroke-linecap: round;
  filter: drop-shadow(0 0 5px var(--bs-flow));
}

.dial b {
  display: block;
  margin-top: -30px;
  font-size: 13px;
  color: var(--bs-ink);
}

.dial span {
  display: block;
  font-size: 9px;
  letter-spacing: 0.06em;
  color: var(--bs-ink-faint);
}

.dial span em {
  font-style: normal;
  color: var(--bs-warn);
  margin-left: 3px;
}

.dial.demo b {
  color: var(--bs-warn);
}

.dial.demo .dial-depth {
  stroke: var(--bs-warn);
  stroke-dasharray: 4 3;
  filter: none;
}

.dial.none b {
  font-size: 10px;
  color: var(--bs-ink-faint);
}

.counts {
  grid-area: counts;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 10px;
  color: var(--bs-ink-dim);
}

.counts span[data-tone="late"] {
  color: var(--bs-warn);
}

.counts span[data-tone="blocked"],
.counts span[data-tone="dlq"] {
  color: var(--bs-danger);
}

.foot {
  margin: 4px 0 0;
  font-size: 10px;
  line-height: 1.6;
  color: var(--bs-ink-faint);
}
</style>
