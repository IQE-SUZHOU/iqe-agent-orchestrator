<script setup lang="ts">
import Icon from "../ui/Icon.vue";
import { t } from "../../i18n";
import { agentLabel } from "../../data/agentText";
import type { AgentContract } from "../../data/agent-contracts";
import { NODE_W, type FlowNode } from "../../data/workflow";
import { branchText } from "../../utils/branchText";

/**
 * 画布节点卡片：左端口收、右端口按分支发（一个分支 = 一个输出口）。
 * 高度必须与 data/workflow.ts 的 nodeHeight() 一致，否则连线端点会错位。
 */
const props = defineProps<{
  node: FlowNode;
  contract: AgentContract;
  selected: boolean;
  /** 空格待命（画布抓取平移）：此时节点/端口一律不吞事件，让画布接走做平移 */
  panMode?: boolean;
}>();

const emit = defineEmits<{
  (e: "select", id: string): void;
  (e: "drag-start", id: string, ev: PointerEvent): void;
  (e: "port-down", id: string, branchId: string, ev: PointerEvent): void;
}>();

/**
 * 只有「左键 + 非平移态」才归节点管。
 * 原先模板上是写死的 @pointerdown.stop，中键（button=1）也被吞掉：画布收不到事件，
 * 于是中键在卡片上落不进抓取平移，反而触发浏览器的中键自动滚动，手感像 bug。
 */
function onHeadDown(ev: PointerEvent) {
  if (props.panMode || ev.button !== 0) return;
  ev.stopPropagation();
  emit("drag-start", props.node.id, ev);
}

function onPortDown(ev: PointerEvent, branchId: string) {
  if (props.panMode || ev.button !== 0) return;
  ev.stopPropagation();
  emit("port-down", props.node.id, branchId, ev);
}

function onCardDown(ev: PointerEvent) {
  if (ev.button !== 0) return;
  emit("select", props.node.id);
}

</script>

<template>
  <div
    class="node"
    :data-node-id="node.id"
    :data-selected="selected"
    :style="{ left: node.x + 'px', top: node.y + 'px', width: NODE_W + 'px' }"
    @pointerdown="onCardDown"
  >
    <div class="head" @pointerdown="onHeadDown">
      <Icon :name="contract.icon" :size="16" />
      <span class="title">{{ agentLabel(contract) }}</span>
      <span class="mode mono">{{ contract.mode }}</span>
    </div>

    <div class="meta">
      <span class="mono">{{ contract.key }}</span>
    </div>

    <div class="branches">
      <div v-for="b in node.branches" :key="b.id" class="branch">
        <span class="branch-label" :data-fallback="b.fallback === true" :title="branchText(b)">
          {{ branchText(b) }}
        </span>
        <button
          type="button"
          class="port"
          :aria-label="t('workflow.portAria', { branch: branchText(b) })"
          :title="t('workflow.portDragTitle', { branch: branchText(b) })"
          @pointerdown="onPortDown($event, b.id)"
        />
      </div>
      <p v-if="!node.branches.length" class="branch empty">{{ t("workflow.noBranches") }}</p>
    </div>

    <span class="port-in" aria-hidden="true" />
  </div>
</template>

<style scoped>
.node {
  position: absolute;
  z-index: 1;
  border-radius: var(--r-btn);
  background: var(--bg);
  /* 描边用 inset 环而不是 border：border 会让内容整体下移 1px，连线端点（portPoint 走几何常量）会错开。 */
  box-shadow: var(--elev-raised), inset 0 0 0 1px var(--border);
  cursor: default;
  user-select: none;
  transition: box-shadow var(--t-hover);
}
.node:hover {
  box-shadow: var(--elev-raised), inset 0 0 0 1px var(--text-faint);
}
.node[data-selected="true"] {
  box-shadow: var(--elev-selected), inset 0 0 0 1.5px var(--text-secondary);
}

.head {
  height: 46px;
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  padding: 0 var(--sp-10) 0 var(--sp-12);
  border-bottom: 1px solid var(--border-subtle);
  cursor: grab;
}
.head:active {
  cursor: grabbing;
}
.title {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-secondary);
  line-height: 1.3;
  color: var(--text);
}
.mode {
  flex: none;
  font-size: var(--fs-min);
  color: var(--text-muted);
}

.meta {
  height: 32px;
  display: flex;
  align-items: center;
  padding: 0 var(--sp-12);
  font-size: var(--fs-min);
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.branches {
  padding-bottom: 8px;
}
.branch {
  position: relative;
  height: 26px;
  display: flex;
  align-items: center;
  padding: 0 var(--sp-12);
}
.branch-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--font-mono);
  font-size: var(--fs-min);
  color: var(--text-secondary);
}
.branch-label[data-fallback="true"] {
  font-family: var(--font-sans);
  color: var(--text-muted);
}
.branch.empty {
  margin: 0;
  padding: 0 var(--sp-12);
  line-height: 26px;
  font-size: var(--fs-min);
  color: var(--text-muted);
}

/* 输出端口：贴在右边缘，垂直居中于所在分支行 */
.port {
  position: absolute;
  right: -6px;
  top: 50%;
  width: 12px;
  height: 12px;
  transform: translateY(-50%);
  padding: 0;
  border: 1px solid var(--border-rail);
  border-radius: var(--r-pill);
  background: var(--bg);
  cursor: crosshair;
  transition: background var(--t-hover), border-color var(--t-hover), transform var(--t-hover);
}
.port:hover {
  background: var(--text);
  border-color: var(--text);
  transform: translateY(-50%) scale(1.15);
}

/* 输入端口：卡片左边缘垂直居中 */
.port-in {
  position: absolute;
  left: -6px;
  top: 50%;
  width: 12px;
  height: 12px;
  margin-top: -6px;
  border: 1px solid var(--border-rail);
  border-radius: var(--r-pill);
  background: var(--bg);
  pointer-events: none;
}
</style>
