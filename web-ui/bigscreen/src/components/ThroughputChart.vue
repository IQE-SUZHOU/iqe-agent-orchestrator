<script setup lang="ts">
import { computed } from "vue";

interface Sample {
  t: number;
  dispatchPerMin: number;
  resultPerMin: number;
}

const props = defineProps<{ samples: Sample[] }>();

const W = 1000;
const H = 120;
const PAD = 6;

const shown = computed(() => props.samples.slice(-72));

const peak = computed(() => {
  let max = 4;
  for (const s of shown.value) max = Math.max(max, s.dispatchPerMin, s.resultPerMin);
  return Math.ceil(max / 4) * 4;
});

function pointsOf(key: "dispatchPerMin" | "resultPerMin"): string {
  const list = shown.value;
  if (list.length < 2) return "";
  const step = (W - PAD * 2) / Math.max(1, list.length - 1);
  return list
    .map((s, i) => {
      const x = PAD + i * step;
      const y = H - PAD - (s[key] / peak.value) * (H - PAD * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

function areaOf(key: "dispatchPerMin" | "resultPerMin"): string {
  const pts = pointsOf(key);
  if (!pts) return "";
  return `M ${PAD},${H - PAD} L ${pts.replace(/ /g, " L ")} L ${W - PAD},${H - PAD} Z`;
}

const last = computed(() => shown.value[shown.value.length - 1] ?? null);
</script>

<template>
  <section class="chart bs-panel">
    <p class="bs-title">
      <span class="bs-dot" data-tone="live" />
      吞吐曲线（条 / 分钟 · 最近 {{ shown.length }} 个采样窗口）
      <span class="bs-chip">峰值 {{ peak }}</span>
      <span class="bs-chip" data-on="true">当前下发 {{ last ? last.dispatchPerMin.toFixed(1) : "—" }}</span>
      <span class="bs-chip">当前回传 {{ last ? last.resultPerMin.toFixed(1) : "—" }}</span>
    </p>

    <svg class="plot" :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none" role="img" aria-label="下发与回传吞吐随时间变化">
      <line
        v-for="g in 4"
        :key="g"
        :x1="PAD"
        :x2="W - PAD"
        :y1="PAD + ((H - PAD * 2) * g) / 4"
        :y2="PAD + ((H - PAD * 2) * g) / 4"
        class="grid"
      />
      <path v-if="areaOf('dispatchPerMin')" :d="areaOf('dispatchPerMin')" class="area-dispatch" />
      <polyline v-if="pointsOf('dispatchPerMin')" :points="pointsOf('dispatchPerMin')" class="line-dispatch" />
      <polyline v-if="pointsOf('resultPerMin')" :points="pointsOf('resultPerMin')" class="line-result" />
    </svg>

    <div class="legend">
      <span><i class="lg lg-dispatch" />命令下发（编排层 → agent）</span>
      <span><i class="lg lg-result" />结果回传（agent → 编排层）</span>
      <span class="lg-note">采样间隔 = 轮询间隔；WebSocket 落地后换成推送窗口</span>
    </div>
  </section>
</template>

<style scoped>
.chart {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
}

.plot {
  width: 100%;
  height: 100%;
  min-height: 96px;
  flex: 1;
}

.grid {
  stroke: var(--bs-line);
  stroke-width: 1;
}

.area-dispatch {
  fill: var(--bs-accent-soft);
  stroke: none;
}

.line-dispatch {
  fill: none;
  stroke: var(--bs-accent);
  stroke-width: 1.8;
  vector-effect: non-scaling-stroke;
}

.line-result {
  fill: none;
  stroke: var(--bs-flow);
  stroke-width: 1.4;
  stroke-dasharray: 6 4;
  vector-effect: non-scaling-stroke;
}

.legend {
  display: flex;
  gap: 16px;
  align-items: center;
  font-size: 10px;
  color: var(--bs-ink-faint);
}

.legend span {
  display: flex;
  align-items: center;
  gap: 5px;
}

.lg {
  width: 14px;
  height: 2px;
}

.lg-dispatch {
  background: var(--bs-accent);
}

.lg-result {
  background: var(--bs-flow);
}

.lg-note {
  margin-left: auto;
}
</style>
