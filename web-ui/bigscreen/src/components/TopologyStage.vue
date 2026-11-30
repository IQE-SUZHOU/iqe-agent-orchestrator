<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { MeshEngine, paletteFromCss } from "../engine3d";
import type { AgentMetric, FlowItem, MeshNode, TopologyModel } from "../types";

const props = defineProps<{
  model: TopologyModel | null;
  agents: AgentMetric[];
  /** 每次轮询/推送拿到的一批流转项，用来点亮边与撒粒子 */
  pulse: FlowItem[];
  flowLive: boolean;
}>();

const canvas = ref<HTMLCanvasElement | null>(null);
const wrap = ref<HTMLDivElement | null>(null);
const engine = shallowRef<MeshEngine | null>(null);
const autoRotate = ref(true);
const selected = ref<MeshNode | null>(null);
const hint = ref("拖拽旋转 · 滚轮缩放 · 点节点看详情");
const palette = shallowRef(paletteFromCss());

let raf = 0;
let last = 0;
let ro: ResizeObserver | null = null;
let dpr = 1;

function sizeCanvas() {
  const cv = canvas.value;
  const host = wrap.value;
  if (!cv || !host) return;
  const rect = host.getBoundingClientRect();
  dpr = Math.min(2, window.devicePixelRatio || 1);
  cv.width = Math.max(320, Math.round(rect.width * dpr));
  cv.height = Math.max(240, Math.round(rect.height * dpr));
  cv.style.width = `${Math.round(rect.width)}px`;
  cv.style.height = `${Math.round(rect.height)}px`;
}

function loop(now: number) {
  const cv = canvas.value;
  const eng = engine.value;
  if (!cv || !eng) {
    raf = requestAnimationFrame(loop);
    return;
  }
  const dt = Math.min(0.05, last > 0 ? (now - last) / 1000 : 0.016);
  last = now;
  const ctx = cv.getContext("2d");
  if (ctx) {
    ctx.save();
    ctx.scale(dpr, dpr);
    eng.draw(ctx, cv.width / dpr, cv.height / dpr, dt, palette.value);
    ctx.restore();
  }
  raf = requestAnimationFrame(loop);
}

onMounted(() => {
  const eng = new MeshEngine();
  engine.value = eng;
  if (props.model) eng.setModel(props.model);
  sizeCanvas();
  ro = new ResizeObserver(sizeCanvas);
  if (wrap.value) ro.observe(wrap.value);
  raf = requestAnimationFrame(loop);
});

onBeforeUnmount(() => {
  cancelAnimationFrame(raf);
  ro?.disconnect();
});

watch(
  () => props.model,
  (model) => {
    if (model && engine.value) {
      engine.value.setModel(model);
      selected.value = null;
    }
  },
);

watch(
  () => props.agents,
  (list) => {
    const eng = engine.value;
    if (!eng) return;
    for (const a of list) {
      eng.setNodeReadings(a.modeKey, {
        dlq: a.dlqTotal,
        ratePerMin: a.ratePerMin,
        queueDepth: a.queueDepth,
        depthDemo: a.depthSource === "demo",
      });
      if (a.ratePerMin !== null && a.ratePerMin > 0) eng.pulseNode(a.modeKey, Math.min(2, a.ratePerMin / 6));
    }
  },
  { deep: false },
);

watch(
  () => props.pulse,
  (items) => {
    const eng = engine.value;
    if (!eng || items.length === 0) return;
    for (const item of items) {
      eng.pulseNode(item.toMode, Math.min(2, item.count / 3));
      if (item.edgeId) eng.pulseEdge(item.edgeId, Math.min(2, item.count / 3));
    }
  },
);

function onPointerDown(ev: PointerEvent) {
  engine.value?.pointerDown(ev.offsetX, ev.offsetY);
}

function onPointerMove(ev: PointerEvent) {
  const eng = engine.value;
  if (!eng) return;
  eng.pointerMove(ev.offsetX, ev.offsetY);
  const cv = canvas.value;
  if (ev.buttons === 0 && cv) {
    const id = eng.hitTest(ev.offsetX, ev.offsetY, cv.width / dpr, cv.height / dpr);
    eng.setHover(id);
  }
}

function onPointerUp(ev: PointerEvent) {
  const eng = engine.value;
  const cv = canvas.value;
  eng?.pointerUp();
  if (!eng || !cv || !props.model) return;
  const id = eng.hitTest(ev.offsetX, ev.offsetY, cv.width / dpr, cv.height / dpr);
  if (id) {
    const node = props.model.nodes.find((n) => n.id === id) ?? null;
    selected.value = node;
    eng.setFocused(node?.modeKey ?? null);
  } else {
    selected.value = null;
    eng.setFocused(null);
  }
}

function onWheel(ev: WheelEvent) {
  engine.value?.zoomBy(ev.deltaY * 0.8);
}

function toggleRotate() {
  autoRotate.value = !autoRotate.value;
  engine.value?.setAutoRotate(autoRotate.value);
}

function resetView() {
  engine.value?.resetView();
}

const selectedMetric = () => (selected.value ? props.agents.find((a) => a.modeKey === selected.value?.modeKey) ?? null : null);
</script>

<template>
  <div ref="wrap" class="stage bs-panel">
    <div class="stage-head">
      <p class="bs-title">
        <span class="bs-dot" :data-tone="flowLive ? 'live' : 'down'" />
        12 AGENT 三维拓扑
        <span class="bs-chip" :data-on="model?.source === 'live'">
          {{ model ? (model.source === "live" ? "取自 /api/workflows/modes" : "本机镜像（接口不可用）") : "读取中" }}
        </span>
      </p>
      <div class="stage-tools">
        <button class="bs-tool" type="button" :aria-pressed="autoRotate" :data-on="autoRotate" @click="toggleRotate">
          自动旋转
        </button>
        <button class="bs-tool" type="button" @click="resetView">重置视角</button>
        <span class="bs-hint">{{ hint }}</span>
      </div>
    </div>

    <canvas
      ref="canvas"
      class="mesh"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @wheel.prevent="onWheel"
    />

    <div v-if="selected" class="detail">
      <p class="detail-title">
        <span class="bs-num">{{ selected.order }}</span>
        {{ selected.label }}
        <span class="bs-num detail-key">{{ selected.modeKey }}</span>
      </p>
      <p class="detail-sum">{{ selected.summary }}</p>
      <div class="detail-grid">
        <div><span>泳道</span><b>{{ selected.lane }}</b></div>
        <div v-if="selectedMetric()">
          <span>处理速度</span>
          <b class="bs-num">{{ (selectedMetric()?.ratePerMin ?? 0).toFixed(1) }} /min</b>
        </div>
        <div v-if="selectedMetric()">
          <span>平均耗时</span>
          <b class="bs-num">{{ selectedMetric()?.avgMs !== null ? `${Math.round(selectedMetric()?.avgMs ?? 0)} ms` : "—" }}</b>
        </div>
        <div v-if="selectedMetric()">
          <span>等待处理</span>
          <b class="bs-num" :class="{ demo: selectedMetric()?.depthSource === 'demo' }">
            {{ selectedMetric()?.queueDepth ?? "未接入" }}
            <em v-if="selectedMetric()?.depthSource === 'demo'">演示</em>
          </b>
        </div>
        <div v-if="selectedMetric()">
          <span>已下发</span>
          <b class="bs-num">{{ selectedMetric()?.dispatchTotal ?? "—" }}</b>
        </div>
        <div v-if="selectedMetric()">
          <span>死信</span>
          <b class="bs-num" :class="{ bad: (selectedMetric()?.dlqTotal ?? 0) > 0 }">{{ selectedMetric()?.dlqTotal ?? 0 }}</b>
        </div>
      </div>
      <p v-if="model" class="detail-note">
        前驱：{{ (model.predecessors[selected.modeKey] ?? []).join(" / ") || "流水线入口" }}
      </p>
    </div>

    <div class="legend">
      <span><i class="lg lg-flow" />有数据流过</span>
      <span><i class="lg lg-idle" />静默</span>
      <span><i class="lg lg-danger" />该 agent 有死信</span>
      <span class="lg-note">{{ model?.title ?? "" }} · 节点高度 = 分支泳道（上：内部修复支路 / 下：外部取证支路）</span>
    </div>
  </div>
</template>

<style scoped>
.stage {
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 10px 12px 8px;
}

.stage-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.stage-head .bs-title {
  margin: 0;
}

.stage-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.bs-tool {
  font-family: var(--bs-mono);
  font-size: 10px;
  letter-spacing: 0.08em;
  color: var(--bs-ink-dim);
  background: var(--bs-accent-wash);
  border: 1px solid var(--bs-line);
  border-radius: 999px;
  padding: 4px 10px;
  cursor: pointer;
}

.bs-tool:hover {
  color: var(--bs-ink);
  border-color: var(--bs-line-strong);
}

.bs-tool[data-on="true"] {
  color: var(--bs-accent);
  border-color: var(--bs-accent);
  box-shadow: var(--bs-glow-accent);
}

.bs-hint {
  font-size: 10px;
  color: var(--bs-ink-faint);
}

.mesh {
  flex: 1;
  min-height: 0;
  width: 100%;
  touch-action: none;
  cursor: grab;
}

.detail {
  position: absolute;
  left: 18px;
  bottom: 44px;
  width: 340px;
  padding: 10px 12px;
  background: var(--bs-scrim);
  border: 1px solid var(--bs-line-strong);
  border-radius: var(--bs-r);
}

.detail-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 0 0 6px;
  font-size: 14px;
}

.detail-title .bs-num {
  color: var(--bs-accent);
}

.detail-key {
  margin-left: auto;
  font-size: 11px;
  color: var(--bs-ink-faint);
}

.detail-sum {
  margin: 0 0 8px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--bs-ink-dim);
}

.detail-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px 10px;
}

.detail-grid span {
  display: block;
  font-size: 10px;
  color: var(--bs-ink-faint);
}

.detail-grid b {
  font-size: 13px;
}

.detail-grid b.demo {
  color: var(--bs-warn);
}

.detail-grid b.demo em {
  font-style: normal;
  font-size: 9px;
  margin-left: 4px;
}

.detail-grid b.bad {
  color: var(--bs-danger);
}

.detail-note {
  margin: 8px 0 0;
  font-size: 10px;
  color: var(--bs-ink-faint);
}

.legend {
  display: flex;
  align-items: center;
  gap: 14px;
  padding-top: 6px;
  font-size: 10px;
  color: var(--bs-ink-faint);
}

.legend span {
  display: flex;
  align-items: center;
  gap: 5px;
}

.lg {
  width: 12px;
  height: 2px;
  border-radius: 2px;
}

.lg-flow {
  background: var(--bs-flow);
  box-shadow: var(--bs-glow-flow);
}

.lg-idle {
  background: var(--bs-idle);
}

.lg-danger {
  background: var(--bs-danger);
}

.lg-note {
  margin-left: auto;
}
</style>
