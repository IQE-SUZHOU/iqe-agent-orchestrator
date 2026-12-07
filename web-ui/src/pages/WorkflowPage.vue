<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useDialog, useMessage } from "naive-ui";
import FlowCard from "../components/workflow/FlowNode.vue";
import Icon from "../components/ui/Icon.vue";
import { ApiError, api } from "../api/client";
import type { WorkflowDraft, WorkflowMode, WorkflowVersion } from "../api/types";
import { AGENT_CONTRACTS, type AgentContract } from "../data/agent-contracts";
import { agentLabel, agentSummary } from "../data/agentText";
import {
  BRANCH_H,
  BRANCH_HINT,
  BRANCH_OPS,
  NODE_HEAD,
  NODE_META,
  NODE_W,
  TEMPLATE,
  createNode,
  fallbackBranch,
  nodeHeight,
  uid,
  type BranchHint,
  type BranchOp,
  type FlowBranch,
  type FlowEdge,
  type FlowNode,
} from "../data/workflow";
import { cycleNodes, layeredLayout, reachable, type FlowIssue } from "../utils/dag";
import { branchText, opLabel } from "../utils/branchText";
import { t } from "../i18n";

/**
 * Workflow 编排（DAG 画布）：从左侧把 12 个 agent 拖进画布，节点之间有向连线构成 DAG；
 * 每个节点的输出端口按「输出参数条件」分支（如 reviewer.gate1 的 decision == internal），
 * 因此分支由参数决定，而不是随便画线。
 *
 * 目录与流程来自后端：``GET /api/workflows/modes`` 给 palette（12 个 mode 的输出端口 +
 * 建议分支）和内置默认流程；``GET/PUT /api/workflows/drafts/{key}`` 存草稿。断网时退回
 * data/workflow.ts 的离线模板，草稿落 localStorage（页头会标明是哪种落点）。
 */

const STORE_KEY = "iqe.workflow.draft";
/** 服务端草稿 key：default 是内置只读流程，用户改动写到 draft */
const DRAFT_KEY = "draft";
const DND_KEY = "application/x-iqe-mode";

const message = useMessage();
const dialog = useDialog();

const nodes = ref<FlowNode[]>([]);
const edges = ref<FlowEdge[]>([]);
const selected = ref<{ type: "node" | "edge"; id: string } | null>(null);
const search = ref("");
const wrapEl = ref<HTMLElement | null>(null);
const canvasEl = ref<HTMLElement | null>(null);
const pending = ref<{ from: string; branch: string; x: number; y: number } | null>(null);
const dirty = ref(false);
const paramTab = ref<"in" | "out">("in");
const savedAt = ref("");
const saving = ref(false);
/** 草稿落点：server = config_revisions；local = 本机降级 */
const savedTo = ref<"server" | "local" | "">("");
/** 12 个 agent 的目录：后端 palette 优先，断网用本地样例 */
const CATALOG = ref<AgentContract[]>(AGENT_CONTRACTS);
/** 后端 palette 明细（输出字段 / 建议分支 / 必填入参） */
const MODES = ref<Record<string, WorkflowMode>>({});
/* 画布接管（发布/版本）：active = 当前生效版本；versions = 版本抽屉数据 */
const publishing = ref(false);
const versionsOpen = ref(false);
const versionsBusy = ref(false);
const versions = ref<WorkflowVersion[]>([]);
const takeoverOn = ref(true);
const activeVersion = ref<number | null>(null);

/* ---------------------------------------------------------------- 基础派生 */

/** 任何 agent 都能产出的字段集合；不在其中的必填项视为编排层注入（build/job 之类）。 */
const MODE_MAP_R = computed<Record<string, AgentContract>>(() =>
  Object.fromEntries(CATALOG.value.map((a) => [a.key, a])),
);
/** 任何 agent 都能产出的字段集合，随目录变化。 */
const ALL_OUTPUT = computed(
  () => new Set(CATALOG.value.flatMap((a) => Object.keys(a.output))),
);

const nodeMap = computed(() => new Map(nodes.value.map((n) => [n.id, n])));
const heights = computed<Record<string, number>>(() =>
  Object.fromEntries(nodes.value.map((n) => [n.id, nodeHeight(n.branches.length)])),
);

function contractOf(modeKey: string): AgentContract {
  return MODE_MAP_R.value[modeKey] ?? CATALOG.value[0] ?? AGENT_CONTRACTS[0];
}

/** 分支建议：后端按契约过滤过，优先用它；断网才用本地 BRANCH_HINT。 */
function hintOf(modeKey: string): BranchHint | undefined {
  const remote = MODES.value[modeKey]?.branch_hints?.[0];
  if (remote) return { field: remote.field, op: remote.op as BranchOp, value: remote.value };
  return BRANCH_HINT[modeKey];
}

function labelOf(id: string): string {
  const n = nodeMap.value.get(id);
  return n ? agentLabel(contractOf(n.modeKey)) : id;
}

const filteredAgents = computed(() => {
  const q = search.value.trim().toLowerCase();
  if (!q) return CATALOG.value;
  return CATALOG.value.filter(
    (a) =>
      a.label.toLowerCase().includes(q) ||
      a.key.toLowerCase().includes(q) ||
      a.mode.toLowerCase().includes(q),
  );
});

/* ---------------------------------------------------------------- 校验 */

const issues = computed<FlowIssue[]>(() => {
  const out: FlowIssue[] = [];
  const ids = nodes.value.map((n) => n.id);

  const cyclic = cycleNodes(ids, edges.value);
  if (cyclic.length) {
    out.push({
      level: "error",
      nodeId: cyclic[0],
      text: t("workflow.issueCycle", { nodes: cyclic.map(labelOf).join(" → ") }),
    });
  }

  for (const n of nodes.value) {
    const seen = new Set<string>();
    for (const b of n.branches) {
      if (b.fallback) continue;
      const key = `${b.field}|${b.op}|${b.value}`;
      if (seen.has(key))
        out.push({ level: "error", nodeId: n.id, text: t("workflow.issueDuplicateBranch", { branch: branchText(b) }) });
      seen.add(key);
    }
  }

  const roots = nodes.value.filter((n) => !edges.value.some((e) => e.to === n.id));
  if (roots.length > 1) {
    const names = roots.map((n) => agentLabel(contractOf(n.modeKey))).join(t("workflow.listSep"));
    out.push({ level: "warn", text: t("workflow.issueMultiRoot", { n: roots.length, nodes: names }) });
  }
  if (roots.length) {
    const seen = reachable(roots.map((n) => n.id), edges.value);
    for (const n of nodes.value) {
      if (!seen.has(n.id)) out.push({ level: "warn", nodeId: n.id, text: t("workflow.issueUnreachable") });
    }
  }

  for (const n of nodes.value) {
    const incoming = edges.value.filter((e) => e.to === n.id);
    if (!incoming.length) continue; // 起点参数由编排层注入
    const provided = new Set<string>();
    for (const e of incoming) {
      const src = nodeMap.value.get(e.from);
      if (src) for (const k of Object.keys(contractOf(src.modeKey).output)) provided.add(k);
    }
    const missing = contractOf(n.modeKey).requiredInput.filter(
      (k) => !provided.has(k) && ALL_OUTPUT.value.has(k),
    );
    if (missing.length) {
      const fields = missing.slice(0, 4).join(t("workflow.listSep")) + (missing.length > 4 ? " …" : "");
      out.push({ level: "warn", nodeId: n.id, text: t("workflow.issueUpstreamMissing", { fields }) });
    }
  }
  return out;
});

const errors = computed(() => issues.value.filter((i) => i.level === "error").length);
const warns = computed(() => issues.value.filter((i) => i.level === "warn").length);

/* ---------------------------------------------------------------- 画布几何 */

const canvasSize = computed(() => {
  let w = 960;
  let h = 560;
  for (const n of nodes.value) {
    w = Math.max(w, n.x + NODE_W + 200);
    h = Math.max(h, n.y + nodeHeight(n.branches.length) + 200);
  }
  return { w, h };
});
const canvasStyle = computed(() => ({
  width: `${canvasSize.value.w}px`,
  height: `${canvasSize.value.h}px`,
  transform: `scale(${zoom.value})`,
  transformOrigin: "0 0",
}));

/* 缩放：canvas 用 transform 缩放，外层 scaler 承担真实滚动尺寸，坐标换算统一除以 zoom。
   上限原先是 1.4，放大后分支条件/端口文字仍然偏小；这里放宽到 2，下限给到 0.3 方便一次看全 12 节点。 */
const ZOOM_MIN = 0.3;
const ZOOM_MAX = 2;
const zoom = ref(1);

const scalerStyle = computed(() => ({
  width: `${canvasSize.value.w * zoom.value}px`,
  height: `${canvasSize.value.h * zoom.value}px`,
}));

/**
 * 缩放并锁住锚点。anchor 传客户端坐标（滚轮/捏合时是光标位置，画面跟着手指走）；
 * 不传则锚在可见区中心（工具栏按钮、键盘缩放应保持视野中心不动）。
 */
function setZoom(next: number, anchor?: { x: number; y: number }) {
  const wrap = wrapEl.value;
  const z = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, next));
  if (!wrap || Math.abs(z - zoom.value) < 0.001) return;
  const rect = wrap.getBoundingClientRect();
  const ax = anchor ? anchor.x - rect.left : wrap.clientWidth / 2;
  const ay = anchor ? anchor.y - rect.top : wrap.clientHeight / 2;
  const cx = (wrap.scrollLeft + ax) / zoom.value;
  const cy = (wrap.scrollTop + ay) / zoom.value;
  zoom.value = z;
  void nextTick(() => {
    wrap.scrollLeft = Math.max(0, cx * z - ax);
    wrap.scrollTop = Math.max(0, cy * z - ay);
  });
}

function zoomStep(dir: number) {
  setZoom(Math.round((zoom.value + dir * 0.1) * 100) / 100);
}

/**
 * 全部节点落进视口（留呼吸位）。首次进入不让缩得过小（保持可读），
 * 点「适应」才允许压到下限（ZOOM_MIN）看全图。
 */
function fitView(allowSmall = true) {
  const wrap = wrapEl.value;
  if (!wrap || !nodes.value.length) return;
  const pad = 40;
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const n of nodes.value) {
    minX = Math.min(minX, n.x);
    minY = Math.min(minY, n.y);
    maxX = Math.max(maxX, n.x + NODE_W);
    maxY = Math.max(maxY, n.y + nodeHeight(n.branches.length));
  }
  const availW = Math.max(160, wrap.clientWidth - pad * 2);
  const availH = Math.max(160, wrap.clientHeight - pad * 2);
  const z = Math.min(availW / Math.max(1, maxX - minX), availH / Math.max(1, maxY - minY), 1);
  const floor = allowSmall ? ZOOM_MIN : 0.65;
  const next = Math.max(floor, Math.min(ZOOM_MAX, Math.floor(z * 20) / 20));
  zoom.value = next;
  void nextTick(() => {
    wrap.scrollLeft = Math.max(0, minX * next - pad);
    wrap.scrollTop = Math.max(0, minY * next - pad);
  });
}

/**
 * 滚轮 = 缩放（跟随光标），这是编辑器通用手感；找不到的 Agent 靠抓取平移或 Shift+滚轮滚动。
 * 触控板捏合被浏览器报成 ctrl+wheel 且 delta 很小，必须按 delta 连续化，
 * 否则每次事件都硬跳 10%，捏一下就直接冲到边界。
 */
function onWheel(e: WheelEvent) {
  const wrap = wrapEl.value;
  if (!wrap) return;
  if (e.shiftKey && !e.ctrlKey && !e.metaKey) {
    e.preventDefault();
    wrap.scrollTop += e.deltaY;
    wrap.scrollLeft += e.deltaX || e.deltaY;
    return;
  }
  e.preventDefault();
  const raw = e.ctrlKey || e.metaKey ? e.deltaY * 0.2 : e.deltaY;
  const step = Math.max(-0.12, Math.min(0.12, -raw * 0.0025));
  setZoom(zoom.value * (1 + step), { x: e.clientX, y: e.clientY });
}

interface EdgeGeom {
  edge: FlowEdge;
  d: string;
  label: string;
  lx: number;
  ly: number;
}

function portPoint(node: FlowNode, branchId: string): { x: number; y: number } | null {
  const bi = node.branches.findIndex((b) => b.id === branchId);
  if (bi < 0) return null;
  return {
    x: node.x + NODE_W,
    y: node.y + NODE_HEAD + NODE_META + bi * BRANCH_H + BRANCH_H / 2,
  };
}

const edgeGeoms = computed<EdgeGeom[]>(() => {
  const out: EdgeGeom[] = [];
  for (const edge of edges.value) {
    const from = nodeMap.value.get(edge.from);
    const to = nodeMap.value.get(edge.to);
    if (!from || !to) continue;
    const branch = from.branches.find((b) => b.id === edge.branch);
    const start = portPoint(from, edge.branch);
    if (!branch || !start) continue;
    const end = { x: to.x, y: to.y + nodeHeight(to.branches.length) / 2 };
    const dx = Math.max(48, Math.abs(end.x - start.x) * 0.45);
    const d = `M ${start.x} ${start.y} C ${start.x + dx} ${start.y}, ${end.x - dx} ${end.y}, ${end.x} ${end.y}`;
    out.push({
      edge,
      d,
      label: branchText(branch),
      lx: (start.x + 3 * (start.x + dx) + 3 * (end.x - dx) + end.x) / 8,
      ly: (start.y + end.y) / 2,
    });
  }
  return out;
});

const pendingPath = computed(() => {
  const p = pending.value;
  if (!p) return "";
  const node = nodeMap.value.get(p.from);
  if (!node) return "";
  const start = portPoint(node, p.branch);
  if (!start) return "";
  const dx = Math.max(40, Math.abs(p.x - start.x) * 0.45);
  return `M ${start.x} ${start.y} C ${start.x + dx} ${start.y}, ${p.x - dx} ${p.y}, ${p.x} ${p.y}`;
});

const selectedNode = computed<FlowNode | null>(() =>
  selected.value?.type === "node" ? nodeMap.value.get(selected.value.id) ?? null : null,
);
const selectedEdge = computed<FlowEdge | null>(() =>
  selected.value?.type === "edge"
    ? edges.value.find((e) => e.id === selected.value?.id) ?? null
    : null,
);
/** 选中连线所对应的那条分支条件。放在 script 里算：模板里嵌套箭头函数会让 TS 丢掉
 *  selectedEdge 的非空收窄（TS18047），而且模板规则要求复杂表达式挪进 script。 */
const selectedEdgeBranch = computed(() => {
  const edge = selectedEdge.value;
  if (!edge) return null;
  return nodeMap.value.get(edge.from)?.branches.find((b) => b.id === edge.branch) ?? null;
});

/* ---------------------------------------------------------------- 选择 */

function selectNode(id: string) {
  selected.value = { type: "node", id };
  paramTab.value = "in";
  // 属性栏出现后画布变窄，把刚选中的节点带回视野
  void nextTick(() => {
    canvasEl.value
      ?.querySelector<HTMLElement>(`[data-node-id="${id}"]`)
      ?.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "smooth" });
  });
}
function selectEdge(id: string) {
  selected.value = { type: "edge", id };
}

/* ---------------------------------------------------------------- 抓取平移 */

/** 空格按住 = 节点上也能抓（标准画布编辑器习惯）；grabbing 用于锁手型与禁选中。 */
const spaceDown = ref(false);
const grabbing = ref(false);
let pan: { sx: number; sy: number; sl: number; st: number; moved: boolean; bg: boolean } | null = null;
/** 抓取落点是否踩在节点卡片正文上（这种情况按下时节点自己已选中，松手不能再清掉选中） */
const panOverNode = ref(false);

/**
 * 哪些面可以「抓取平移」。
 * 只排除真正有拖拽语义的东西：节点标题栏（移动节点）、分支端口（拉线）、连线本体（选中）。
 * 放大到 200% 时背景缝隙只剩几像素，若要求"必须抓空白处"基本拖不动，所以节点卡片的
 * 正文区（meta / 分支文字）也允许抓取——按下时仍会照常选中，只有真拖了才平移。
 */
function isPanSurface(target: EventTarget | null): boolean {
  const el = target as Element | null;
  if (!el) return false;
  if (el.closest(".head, .port, .edge-hit, button, a, input, textarea, select")) return false;
  return !!el.closest(".canvas-wrap");
}

function onStagePointerDown(e: PointerEvent) {
  const wrap = wrapEl.value;
  if (!wrap) return;
  const bg = isPanSurface(e.target);
  // 起手式：可抓面左键（含节点正文）、任意处中键、空格+左键
  if (!(e.button === 1 || (e.button === 0 && (spaceDown.value || bg)))) return;
  // 取消 pointerdown 会一并抑制派生的 mousedown：中键自动滚动、Linux 中键粘贴都不会触发
  e.preventDefault();
  panOverNode.value = !!(e.target as Element | null)?.closest?.("[data-node-id]");
  pan = { sx: e.clientX, sy: e.clientY, sl: wrap.scrollLeft, st: wrap.scrollTop, moved: false, bg };
  grabbing.value = true;
  window.addEventListener("pointermove", onPanMove);
  window.addEventListener("pointerup", onPanEnd, { once: true });
}

function onPanMove(e: PointerEvent) {
  const wrap = wrapEl.value;
  if (!wrap || !pan) return;
  const dx = e.clientX - pan.sx;
  const dy = e.clientY - pan.sy;
  // 3px 死区：手抖不该被当成平移，否则点空白取消选中就废了
  if (!pan.moved && Math.hypot(dx, dy) < 3) return;
  pan.moved = true;
  wrap.scrollLeft = pan.sl - dx;
  wrap.scrollTop = pan.st - dy;
}

function onPanEnd() {
  // 真·点击画布空白（没移动、且落点不在节点上）才取消选中；平移过程保留选中，检视面板不闪断
  if (
    pan && !pan.moved && pan.bg &&
    !(panOverNode.value)
  ) selected.value = null;
  panOverNode.value = false;
  pan = null;
  grabbing.value = false;
  window.removeEventListener("pointermove", onPanMove);
}

function focusIssue(issue: FlowIssue) {
  if (!issue.nodeId) return;
  selectNode(issue.nodeId);
  const el = canvasEl.value?.querySelector<HTMLElement>(`[data-node-id="${issue.nodeId}"]`);
  el?.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "smooth" });
}

/* ---------------------------------------------------------------- 拖拽与连线 */

const snap = (v: number) => Math.max(0, Math.round(v / 8) * 8);

function canvasPoint(e: PointerEvent | DragEvent): { x: number; y: number } {
  const el = canvasEl.value;
  if (!el) return { x: 0, y: 0 };
  const rect = el.getBoundingClientRect();
  return { x: (e.clientX - rect.left) / zoom.value, y: (e.clientY - rect.top) / zoom.value };
}

let drag: { id: string; dx: number; dy: number } | null = null;

function onNodeDragStart(id: string, e: PointerEvent) {
  if (e.button !== 0) return;
  const node = nodeMap.value.get(id);
  if (!node) return;
  selectNode(id);
  const p = canvasPoint(e);
  drag = { id, dx: p.x - node.x, dy: p.y - node.y };
  e.preventDefault();
  window.addEventListener("pointermove", onDragMove);
  window.addEventListener("pointerup", onDragEnd, { once: true });
}

function onDragMove(e: PointerEvent) {
  if (!drag) return;
  const node = nodeMap.value.get(drag.id);
  if (!node) return;
  const p = canvasPoint(e);
  node.x = snap(p.x - drag.dx);
  node.y = snap(p.y - drag.dy);
}

function onDragEnd() {
  drag = null;
  window.removeEventListener("pointermove", onDragMove);
}

function onPortDown(nodeId: string, branchId: string, e: PointerEvent) {
  if (e.button !== 0) return;
  e.preventDefault();
  const p = canvasPoint(e);
  pending.value = { from: nodeId, branch: branchId, x: p.x, y: p.y };
  window.addEventListener("pointermove", onConnectMove);
  window.addEventListener("pointerup", onConnectUp, { once: true });
}

function onConnectMove(e: PointerEvent) {
  if (!pending.value) return;
  const p = canvasPoint(e);
  pending.value = { ...pending.value, x: p.x, y: p.y };
}

function onConnectUp(e: PointerEvent) {
  window.removeEventListener("pointermove", onConnectMove);
  const from = pending.value;
  pending.value = null;
  if (!from) return;
  const target = document.elementFromPoint(e.clientX, e.clientY) as HTMLElement | null;
  const host = target?.closest<HTMLElement>("[data-node-id]");
  if (!host?.dataset.nodeId) return;
  connect(from.from, from.branch, host.dataset.nodeId);
}

function connect(fromId: string, branchId: string, toId: string) {
  if (fromId === toId) {
    message.error(t("workflow.connectSelf"));
    return;
  }
  if (edges.value.some((e) => e.from === fromId && e.to === toId)) {
    message.info(t("workflow.connectExists"));
    return;
  }
  const trial: FlowEdge = { id: "__trial", from: fromId, branch: branchId, to: toId };
  if (cycleNodes(nodes.value.map((n) => n.id), [...edges.value, trial]).length) {
    message.error(t("workflow.connectCycle"));
    return;
  }
  const kept = edges.value.filter((e) => !(e.from === fromId && e.branch === branchId));
  const edge: FlowEdge = { ...trial, id: uid("e") };
  edges.value = [...kept, edge];
  selectEdge(edge.id);
}

function onPaletteDrag(modeKey: string, e: DragEvent) {
  e.dataTransfer?.setData(DND_KEY, modeKey);
  if (e.dataTransfer) e.dataTransfer.effectAllowed = "copy";
}

function onDrop(e: DragEvent) {
  const modeKey = e.dataTransfer?.getData(DND_KEY);
  if (!modeKey || !MODE_MAP_R.value[modeKey]) return;
  e.preventDefault();
  const p = canvasPoint(e);
  addNode(modeKey, p.x - NODE_W / 2, p.y - NODE_HEAD / 2);
}

function addNode(modeKey: string, x: number, y: number) {
  const node = createNode(modeKey, snap(x), snap(y));
  nodes.value = [...nodes.value, node];
  selectNode(node.id);
  return node;
}

function addFromPalette(modeKey: string) {
  const wrap = wrapEl.value;
  const offset = (nodes.value.length % 6) * 24;
  addNode(modeKey, (wrap?.scrollLeft ?? 0) + 120 + offset, (wrap?.scrollTop ?? 0) + 120 + offset);
}

/* ---------------------------------------------------------------- 编辑 */

function addBranch(node: FlowNode, field?: string) {
  const keys = Object.keys(contractOf(node.modeKey).output);
  const hint = hintOf(node.modeKey);
  const pick = field && keys.includes(field) ? field : hint && keys.includes(hint.field) ? hint.field : keys[0];
  const matched = !!hint && pick === hint.field;
  const branch: FlowBranch = {
    id: uid("b"),
    field: pick,
    op: matched ? hint.op : "==",
    value: matched ? hint.value : "",
  };
  const fallbackAt = node.branches.findIndex((b) => b.fallback);
  if (fallbackAt >= 0) node.branches.splice(fallbackAt, 0, branch);
  else node.branches.push(branch);
}

function removeBranch(node: FlowNode, branchId: string) {
  node.branches = node.branches.filter((b) => b.id !== branchId);
  edges.value = edges.value.filter((e) => !(e.from === node.id && e.branch === branchId));
}

function addFallback(node: FlowNode) {
  if (node.branches.some((b) => b.fallback)) return;
  node.branches.push(fallbackBranch());
}

function removeNode(id: string) {
  nodes.value = nodes.value.filter((n) => n.id !== id);
  edges.value = edges.value.filter((e) => e.from !== id && e.to !== id);
  if (selected.value?.id === id) selected.value = null;
}

function removeEdge(id: string) {
  edges.value = edges.value.filter((e) => e.id !== id);
  if (selected.value?.id === id) selected.value = null;
}

function lockOf(node: FlowNode, field: string): { tone: "upstream" | "missing" | "env"; text: string } {
  const incoming = edges.value.filter((e) => e.to === node.id);
  for (const e of incoming) {
    const src = nodeMap.value.get(e.from);
    if (src && field in contractOf(src.modeKey).output) return { tone: "upstream", text: t("workflow.toneUpstream") };
  }
  if (!ALL_OUTPUT.value.has(field)) return { tone: "env", text: t("workflow.toneInjected") };
  return { tone: "missing", text: incoming.length ? t("workflow.toneMissing") : t("workflow.toneNoIncoming") };
}

/* ---------------------------------------------------------------- 工具栏 */

function autoLayout() {
  const pos = layeredLayout(nodes.value, edges.value, heights.value);
  if (!Object.keys(pos).length) {
    message.error(t("workflow.layoutCycleError"));
    return;
  }
  for (const n of nodes.value) {
    const p = pos[n.id];
    if (p) {
      n.x = p.x;
      n.y = p.y;
    }
  }
  message.success(t("workflow.layoutDone"));
  void nextTick(fitView);
}

function clearAll() {
  dialog.warning({
    title: t("workflow.clearTitle"),
    content: t("workflow.clearContent"),
    positiveText: t("workflow.clear"),
    negativeText: t("common.cancel"),
    onPositiveClick: () => {
      nodes.value = [];
      edges.value = [];
      selected.value = null;
      message.success(t("workflow.clearedMsg"));
    },
  });
}

function exportJson() {
  const payload = {
    key: "draft",
    exported_at: new Date().toISOString(),
    nodes: nodes.value.map((n) => ({
      id: n.id,
      mode: n.modeKey,
      agent: contractOf(n.modeKey).agent,
      x: n.x,
      y: n.y,
      branches: n.branches.map((b) => ({
        id: b.id,
        field: b.field,
        op: b.op,
        value: b.value,
        fallback: b.fallback === true,
      })),
    })),
    edges: edges.value.map((e) => ({ from: e.from, branch: e.branch, to: e.to })),
    validation: {
      errors: errors.value,
      warnings: warns.value,
      issues: issues.value.map((i) => ({ level: i.level, node: i.nodeId ?? null, text: i.text })),
    },
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "workflow-draft.json";
  a.click();
  URL.revokeObjectURL(url);
}

/** 本机缓存：自动保存只写这里，避免每次拖动都打服务端。 */
function saveLocal() {
  try {
    const now = new Date().toISOString();
    localStorage.setItem(STORE_KEY, JSON.stringify({ nodes: nodes.value, edges: edges.value, saved_at: now }));
    savedAt.value = now;
    savedTo.value = "local";
  } catch {
    /* 隐私模式写不进去，忽略 */
  }
}

/** 草稿标题：后端台账里的固定值，与 agents_catalog 的默认编排标题一致，不随界面语言变。 */
const DRAFT_TITLE = "默认编排：12 agent · 两分支三闸门"; // i18n-allow 写进 config_revisions 的数据，不是界面文案

/** 保存草稿：优先写服务端 config_revisions，没连库就退回本机。 */
async function save() {
  if (saving.value) return;
  const payload = {
    // i18n-allow 写进服务端 config_revisions 的数据，不是界面文案；
    // 与后端 agents_catalog 里的默认标题逐字保持一致，切语言不该改台账里的记录。
    title: DRAFT_TITLE,
    nodes: nodes.value.map((n) => ({
      id: n.id,
      mode: n.modeKey,
      x: n.x,
      y: n.y,
      branches: n.branches.map((b) => ({
        id: b.id,
        field: b.field,
        op: b.op,
        value: b.value,
        fallback: b.fallback === true,
      })),
    })),
    edges: edges.value.map((e) => ({ from: e.from, branch: e.branch, to: e.to })),
  };
  saving.value = true;
  try {
    const res = await api.saveWorkflowDraft(DRAFT_KEY, payload);
    savedAt.value = res.draft?.saved_at ?? new Date().toISOString();
    savedTo.value = "server";
    dirty.value = false;
    message.success(t("workflow.savedServerMsg", { sha: res.sha256.slice(0, 8) }));
  } catch (e) {
    if (e instanceof ApiError && e.status === 422) {
      message.error(t("workflow.serverValidationFailed", { msg: e.message }));
    } else if (e instanceof ApiError && (e.status === 503 || e.status === 0)) {
      saveLocal();
      dirty.value = false;
      message.warning(t("workflow.savedLocalMsg"));
    } else {
      message.error(t("workflow.saveFailed", { msg: e instanceof ApiError ? e.message : String(e) }));
    }
  } finally {
    saving.value = false;
  }
}

/* ---------------------------------------------------------------- 发布与版本（画布接管执行） */

/** 422 的逐条违规拼成一行文案（payload.errors 来自后端 compile 双闸门）。 */
function serverErrors(e: unknown): string {
  if (e instanceof ApiError && e.payload && Array.isArray(e.payload.errors)) {
    return (e.payload.errors as { message?: string }[])
      .map((x) => x.message ?? JSON.stringify(x))
      .slice(0, 4)
      .join("；");
  }
  return e instanceof ApiError ? e.message : String(e);
}

/** 发布 = 先确保草稿已存服务端，再创建新版本并立即接管。 */
function publishFlow() {
  if (publishing.value) return;
  if (savedTo.value === "local") {
    message.error(t("workflow.publishNeedsServer"));
    return;
  }
  dialog.warning({
    title: t("workflow.publishConfirmTitle"),
    content: t("workflow.publishConfirmBody"),
    positiveText: t("workflow.publishGo"),
    negativeText: t("common.cancel"),
    onPositiveClick: () => {
      void doPublish();
    },
  });
}

async function doPublish() {
  publishing.value = true;
  try {
    if (dirty.value) {
      await save();
      if (dirty.value || savedTo.value !== "server") return; // 没存上服务端就不发布
    }
    const res = await api.publishWorkflowDraft(DRAFT_KEY);
    message.success(t("workflow.publishedMsg", { name: res.version_name, steps: res.step_count }));
    await Promise.all([loadActive(), loadVersions()]);
  } catch (e) {
    message.error(t("workflow.publishFailed", { msg: serverErrors(e) }));
  } finally {
    publishing.value = false;
  }
}

async function loadActive() {
  try {
    const info = await api.workflowActive();
    takeoverOn.value = info.takeover;
    activeVersion.value = info.version;
  } catch {
    activeVersion.value = null;
  }
}

async function loadVersions() {
  versionsBusy.value = true;
  try {
    const res = await api.workflowVersions();
    versions.value = res.items;
    takeoverOn.value = res.takeover;
  } catch (e) {
    message.error(t("workflow.verFailed", { msg: serverErrors(e) }));
  } finally {
    versionsBusy.value = false;
  }
}

function toggleVersions() {
  versionsOpen.value = !versionsOpen.value;
  if (versionsOpen.value) void loadVersions();
}

async function activateVersion(v: number) {
  try {
    await api.activateWorkflowVersion(v);
    message.success(t("workflow.verActivated", { v }));
    await Promise.all([loadActive(), loadVersions()]);
  } catch (e) {
    message.error(t("workflow.verFailed", { msg: serverErrors(e) }));
  }
}

async function deactivateTakeover() {
  try {
    const res = await api.deactivateWorkflow();
    message.success(t("workflow.verDeactivated", { v: res.retired_version }));
    await Promise.all([loadActive(), loadVersions()]);
  } catch (e) {
    message.error(t("workflow.verFailed", { msg: serverErrors(e) }));
  }
}

/** load() 期间不要让 watch 把 dirty 打上。 */
let hydrating = true;
let saveTimer: number | undefined;
watch(
  [nodes, edges],
  () => {
    if (hydrating) return;
    dirty.value = true;
    window.clearTimeout(saveTimer);
    saveTimer = window.setTimeout(saveLocal, 500);
  },
  { deep: true },
);

/* ---------------------------------------------------------------- 持久化 */

function sanitizeNodes(raw: unknown): FlowNode[] {
  if (!Array.isArray(raw)) return [];
  const out: FlowNode[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const n = item as Record<string, unknown>;
    const mode = typeof n.modeKey === "string" ? n.modeKey : typeof n.mode === "string" ? n.mode : "";
    if (!MODE_MAP_R.value[mode]) continue;
    const branches: FlowBranch[] = [];
    if (Array.isArray(n.branches)) {
      for (const b of n.branches) {
        if (!b || typeof b !== "object") continue;
        const bb = b as Record<string, unknown>;
        branches.push({
          id: typeof bb.id === "string" ? bb.id : uid("b"),
          field: typeof bb.field === "string" ? bb.field : "",
          op: (typeof bb.op === "string" ? bb.op : "exists") as BranchOp,
          value: typeof bb.value === "string" ? bb.value : "",
          fallback: bb.fallback === true,
        });
      }
    }
    out.push({
      id: typeof n.id === "string" ? n.id : uid("n"),
      modeKey: mode,
      x: Number(n.x) || 0,
      y: Number(n.y) || 0,
      branches: branches.length ? branches : [fallbackBranch()],
    });
  }
  return out;
}

function sanitizeEdges(raw: unknown, list: FlowNode[]): FlowEdge[] {
  if (!Array.isArray(raw)) return [];
  const byId = new Map(list.map((n) => [n.id, n]));
  const out: FlowEdge[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const e = item as Record<string, unknown>;
    if (typeof e.from !== "string" || typeof e.to !== "string" || typeof e.branch !== "string") continue;
    const from = byId.get(e.from);
    if (!from || !byId.has(e.to) || !from.branches.some((b) => b.id === e.branch)) continue;
    out.push({ id: typeof e.id === "string" ? e.id : uid("e"), from: e.from, branch: e.branch, to: e.to });
  }
  return out;
}

/** palette 项 → 画布用的 AgentContract（输出的键集够画端口与分支）。 */
function contractFromMode(m: WorkflowMode): AgentContract {
  return {
    key: m.mode_key,
    label: m.label,
    agent: m.agent,
    mode: m.mode,
    icon: m.icon as AgentContract["icon"],
    summary: m.summary,
    source: "",
    input: {},
    output: Object.fromEntries((m.output_fields ?? []).map((f) => [f.name, null])),
    requiredInput: m.required_input ?? [],
    requiredOutput: [],
    order: m.order,
    role: m.role,
    lane: m.lane,
    duties: m.duties,
  };
}

/** 后端 palette + 内置默认流程；断网返回 null（调用方退回离线模板）。 */
async function loadCatalog(): Promise<WorkflowDraft | null> {
  try {
    const res = await api.workflowModes();
    const items = res.items ?? [];
    if (items.length) {
      MODES.value = Object.fromEntries(items.map((m) => [m.mode_key, m]));
      CATALOG.value = items.map(contractFromMode);
    }
    return res.default_flow ?? null;
  } catch (e) {
    message.warning(
      t("workflow.offlineTemplateMsg", { msg: e instanceof ApiError ? e.message : String(e) }),
    );
    return null;
  }
}

/** 用户存过的草稿（config_revisions.workflow_drafts）；没有或没连库都返回 null。 */
async function loadRemoteDraft(): Promise<WorkflowDraft | null> {
  try {
    return await api.workflowDraft(DRAFT_KEY);
  } catch {
    return null;
  }
}

function applyDraft(d: WorkflowDraft): boolean {
  const list = sanitizeNodes(d.nodes);
  if (!list.length) return false;
  nodes.value = list;
  edges.value = sanitizeEdges(d.edges, list);
  if (typeof d.saved_at === "string") savedAt.value = d.saved_at;
  if (d.source === "db") savedTo.value = "server";
  return true;
}

async function load() {
  try {
    const builtin = await loadCatalog();
    const remote = await loadRemoteDraft();
    if (remote && applyDraft(remote)) return;
    if (builtin && applyDraft(builtin)) return;
    try {
      const raw = localStorage.getItem(STORE_KEY);
      if (raw) {
        const data = JSON.parse(raw) as { nodes?: unknown; edges?: unknown; saved_at?: unknown };
        const list = sanitizeNodes(data.nodes);
        if (list.length) {
          nodes.value = list;
          edges.value = sanitizeEdges(data.edges, list);
          if (typeof data.saved_at === "string") savedAt.value = data.saved_at;
          savedTo.value = "local";
          return;
        }
      }
    } catch {
      /* 坏档直接回落到示例 */
    }
    nodes.value = TEMPLATE.nodes.map((n) => ({ ...n, branches: n.branches.map((b) => ({ ...b })) }));
    edges.value = TEMPLATE.edges.map((e) => ({ ...e }));
  } finally {
    // 等本轮渲染副作用走完再放开 watch
    await nextTick();
    hydrating = false;
    dirty.value = false;
  }
}

/* ---------------------------------------------------------------- 生命周期 */

function onKeydown(e: KeyboardEvent) {
  // 局部变量别叫 t：会遮蔽 i18n 的 t()
  const el = e.target as HTMLElement | null;
  if (el && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) return;
  if (e.code === "Space") {
    spaceDown.value = true;
    // 焦点在按钮/链接/弹窗里时空格是「激活」语义，不能拦；只有画布上才拿来当抓取修饰键
    const ae = document.activeElement as HTMLElement | null;
    if (!ae || !ae.closest("button, a, [role='dialog']")) e.preventDefault();
    return;
  }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
    e.preventDefault();
    void save();
    return;
  }
  if (e.key === "Escape") {
    pending.value = null;
    return;
  }
  if (e.key !== "Delete" && e.key !== "Backspace") return;
  if (!selected.value) return;
  e.preventDefault();
  if (selected.value.type === "node") removeNode(selected.value.id);
  else removeEdge(selected.value.id);
}

function onKeyup(e: KeyboardEvent) {
  if (e.code === "Space") spaceDown.value = false;
}

onMounted(() => {
  // 节点是 load() 异步灌进来的：原先这里在 onMounted 同步排一次 fitView，那一刻 nodes 还是空数组，
  // fitView 直接 return，首屏就停在 100% —— 12 个 Agent 只露 3 个，看起来像「节点被裁掉了」。
  // 放到 load 之后再 fit，首屏即整图可见（floor 0.65 保证文字仍可读），要看细节再抓取平移/滚轮放大。
  void load().finally(() => {
    void nextTick(() => requestAnimationFrame(() => fitView(false)));
  });
  void loadActive();
  window.addEventListener("keydown", onKeydown);
  window.addEventListener("keyup", onKeyup);
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeydown);
  window.removeEventListener("keyup", onKeyup);
  window.removeEventListener("pointermove", onPanMove);
  spaceDown.value = false;
  window.clearTimeout(saveTimer);
  if (dirty.value) saveLocal();
});
</script>

<template>
  <div class="wf-page">
    <header class="wf-head">
      <div class="head-title">
        <h1>{{ t("nav.workflows") }}</h1>
        <p class="sub">
          {{ t("workflow.sub") }}
        </p>
      </div>
      <div class="head-actions">
        <span class="tag" :data-level="errors ? 'error' : warns ? 'warn' : 'ok'">
          {{ errors ? t("workflow.errorsCount", { n: errors }) : warns ? t("workflow.warnsCount", { n: warns }) : t("workflow.checkPassed") }}
        </span>
        <span class="tag mono tnum">{{ t("workflow.countNodesEdges", { nodes: nodes.length, edges: edges.length }) }}</span>
        <button type="button" class="btn-secondary" @click="autoLayout">
          <Icon name="refresh" :size="15" />
          {{ t("workflow.autoLayout") }}
        </button>
        <button type="button" class="btn-secondary" @click="exportJson">
          <Icon name="download" :size="15" />
          {{ t("workflow.export") }}
        </button>
        <button type="button" class="btn-secondary" @click="clearAll">{{ t("workflow.clear") }}</button>
        <button type="button" class="btn-secondary" :disabled="saving" @click="save">
          <Icon name="check" :size="15" />
          {{ t("workflow.saveDraft") }}
        </button>
        <button type="button" class="btn-primary" :disabled="publishing" @click="publishFlow">
          {{ publishing ? t("workflow.publishing") : t("workflow.publishDraft") }}
        </button>
        <button type="button" class="btn-secondary" @click="toggleVersions">
          {{ t("workflow.versionsBtn") }}
        </button>
        <span v-if="activeVersion" class="tag mono tnum" data-level="ok">
          {{ t("workflow.activeBadge", { v: activeVersion }) }}
        </span>
        <span v-else class="tag mono">{{ t("workflow.noActive") }}</span>
        <span class="saved" :data-dirty="dirty">
          {{ saving ? t("common.saving") : dirty ? t("workflow.dirty") : savedAt ? (savedTo === "server" ? t("workflow.savedServer") : t("workflow.savedLocal")) : t("common.notSaved") }}
        </span>
      </div>
    </header>

    <section v-if="versionsOpen" class="ver-panel" :aria-label="t('workflow.versionsBtn')">
      <div class="ver-head">
        <span>{{ t("workflow.versionsTitle") }}</span>
        <button type="button" class="btn-secondary" @click="toggleVersions">{{ t("common.close") }}</button>
      </div>
      <p v-if="versionsBusy && !versions.length" class="ver-empty">{{ t("common.loading") }}</p>
      <p v-else-if="!versions.length" class="ver-empty">{{ t("workflow.verEmpty") }}</p>
      <ul v-else class="ver-list">
        <li v-for="v in versions" :key="v.version" :data-active="v.active">
          <span class="mono tnum">v{{ v.version }}</span>
          <span class="ver-note">{{ v.note || "—" }}</span>
          <span class="mono">{{ v.step_count }} steps</span>
          <span class="mono ver-sha">{{ (v.sha256 || "").slice(0, 8) }}</span>
          <span v-if="v.active" class="tag" data-level="ok">{{ t("workflow.verActive") }}</span>
          <button v-else type="button" class="btn-secondary" @click="activateVersion(v.version)">
            {{ t("workflow.verActivate") }}
          </button>
        </li>
      </ul>
      <button v-if="activeVersion" type="button" class="btn-secondary ver-deactivate" @click="deactivateTakeover">
        {{ t("workflow.verDeactivate") }}
      </button>
    </section>

    <div class="wf-body">
      <aside class="palette" :aria-label="t('workflow.paletteAria')">
        <div class="palette-head">
          <span class="palette-title">Agent · {{ CATALOG.length }}</span>
          <input
            v-model="search"
            class="input"
            type="search"
            :placeholder="t('workflow.searchPlaceholder')"
            :aria-label="t('workflow.searchAria')"
          />
        </div>
        <div class="palette-list">
          <button
            v-for="a in filteredAgents"
            :key="a.key"
            type="button"
            class="agent"
            draggable="true"
            :title="t('workflow.dragToAdd', { key: a.key })"
            @dragstart="onPaletteDrag(a.key, $event)"
            @click="addFromPalette(a.key)"
          >
            <Icon :name="a.icon" :size="16" />
            <span class="agent-text">
              <span class="agent-label">{{ agentLabel(a) }}</span>
              <span class="agent-mode mono">{{ a.key }}</span>
            </span>
            <span class="agent-plus" aria-hidden="true"><Icon name="plus" :size="14" /></span>
          </button>
          <p v-if="!filteredAgents.length" class="palette-empty">{{ t("workflow.paletteEmpty") }}</p>
        </div>
        <p class="palette-hint">{{ t("workflow.paletteHint") }}</p>
      </aside>

      <section class="stage" :aria-label="t('workflow.stageAria')">
        <div
          ref="wrapEl"
          class="canvas-wrap"
          :data-grabbing="grabbing"
          :data-space="spaceDown"
          @dragover.prevent
          @drop="onDrop"
          @wheel="onWheel"
          @pointerdown="onStagePointerDown"
        >
          <div class="canvas-scaler" :style="scalerStyle">
            <div ref="canvasEl" class="canvas" :style="canvasStyle">
              <svg class="edges" aria-hidden="true">
                <defs>
                  <marker id="wf-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 0 L 10 5 L 0 10 z" class="arrow" />
                  </marker>
                  <marker id="wf-arrow-on" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                    <path d="M 0 0 L 10 5 L 0 10 z" class="arrow-on" />
                  </marker>
                </defs>
                <g v-for="g in edgeGeoms" :key="g.edge.id">
                  <path class="edge-hit" :d="g.d" @pointerdown.stop="selectEdge(g.edge.id)" />
                  <path
                    class="edge"
                    :d="g.d"
                    :data-selected="selected?.type === 'edge' && selected.id === g.edge.id"
                    :marker-end="selected?.type === 'edge' && selected.id === g.edge.id ? 'url(#wf-arrow-on)' : 'url(#wf-arrow)'"
                  />
                </g>
                <path v-if="pending" class="edge pending" :d="pendingPath" />
              </svg>

              <div
                v-for="g in edgeGeoms"
                :key="'l' + g.edge.id"
                class="edge-label"
                :data-selected="selected?.type === 'edge' && selected.id === g.edge.id"
                :style="{ left: g.lx + 'px', top: g.ly + 'px' }"
              >
                {{ g.label }}
              </div>

              <FlowCard
                v-for="n in nodes"
                :key="n.id"
                :node="n"
                :contract="contractOf(n.modeKey)"
                :selected="selected?.type === 'node' && selected.id === n.id"
                :pan-mode="spaceDown"
                @select="selectNode"
                @drag-start="onNodeDragStart"
                @port-down="onPortDown"
              />
            </div>
          </div>
        </div>

        <div class="zoom-bar" role="group" :aria-label="t('workflow.zoomAria')">
          <button type="button" :aria-label="t('workflow.zoomOut')" @click="zoomStep(-1)">
            <Icon name="minus" :size="12" />
          </button>
          <span class="zoom-pct">{{ Math.round(zoom * 100) }}%</span>
          <button type="button" :aria-label="t('workflow.zoomIn')" @click="zoomStep(1)">
            <Icon name="plus" :size="12" />
          </button>
          <button type="button" class="zoom-fit" @click="fitView()">{{ t("workflow.zoomFit") }}</button>
        </div>
        <p v-if="!nodes.length" class="stage-empty">{{ t("workflow.stageEmpty") }}</p>

        <aside v-if="!selected" class="issues-dock" :aria-label="t('workflow.dockAria')">
          <p class="dock-hint">{{ t("workflow.dockHint") }}</p>
          <section class="ins-block issues">
            <h3>{{ t("workflow.validationTitle") }} <span>{{ t("workflow.issueCounts", { errors, warns }) }}</span></h3>
            <button
              v-for="(it, i) in issues"
              :key="i"
              type="button"
              class="issue"
              :data-level="it.level"
              @click="focusIssue(it)"
            >
              <Icon :name="it.level === 'error' ? 'warning' : 'info'" :size="14" />
              <span class="issue-text">{{ it.nodeId ? `${labelOf(it.nodeId)}${t("common.colon")}` : "" }}{{ it.text }}</span>
            </button>
            <p v-if="!issues.length" class="ok-note">
              <Icon name="check" :size="14" />
              {{ t("workflow.allChecksPass") }}
            </p>
          </section>
        </aside>
      </section>

      <aside v-if="selected" class="inspector" :aria-label="t('workflow.inspectorAria')">
        <!-- 选中节点 -->
        <template v-if="selectedNode">
          <div class="ins-head">
            <h2>{{ agentLabel(contractOf(selectedNode.modeKey)) }}</h2>
            <span class="tag mono">{{ contractOf(selectedNode.modeKey).mode }}</span>
          </div>
          <p class="ins-desc">{{ agentSummary(contractOf(selectedNode.modeKey)) }}</p>

          <div class="param-tabs" role="tablist" :aria-label="t('workflow.paramsAria')">
            <button
              type="button"
              role="tab"
              :aria-selected="paramTab === 'in'"
              :data-on="paramTab === 'in'"
              @click="paramTab = 'in'"
            >
              {{ t("workflow.tabInput") }} <span class="tnum">{{ contractOf(selectedNode.modeKey).requiredInput.length }}</span>
            </button>
            <button
              type="button"
              role="tab"
              :aria-selected="paramTab === 'out'"
              :data-on="paramTab === 'out'"
              @click="paramTab = 'out'"
            >
              {{ t("workflow.tabOutput") }} <span class="tnum">{{ Object.keys(contractOf(selectedNode.modeKey).output).length }}</span>
            </button>
          </div>

          <section v-if="paramTab === 'in'" class="ins-block">
            <ul class="params">
              <li v-for="f in contractOf(selectedNode.modeKey).requiredInput" :key="f">
                <span class="mono">{{ f }}</span>
                <span class="pstate" :data-tone="lockOf(selectedNode, f).tone">{{ lockOf(selectedNode, f).text }}</span>
              </li>
            </ul>
          </section>

          <section v-else class="ins-block">
            <ul class="params">
              <li v-for="f in Object.keys(contractOf(selectedNode.modeKey).output)" :key="f">
                <span class="mono">{{ f }}</span>
                <button type="button" class="mini" @click="addBranch(selectedNode, f)">{{ t("workflow.addBranchBtn") }}</button>
              </li>
            </ul>
            <p class="params-note">{{ t("workflow.paramsNote") }}</p>
          </section>

          <section class="ins-block">
            <h3>{{ t("workflow.branchesTitle") }} <span>{{ selectedNode.branches.length }}</span></h3>
            <div v-for="b in selectedNode.branches" :key="b.id" class="branch-edit">
              <template v-if="b.fallback">
                <span class="fallback">{{ t("workflow.fallbackLabel") }}</span>
              </template>
              <template v-else>
                <select v-model="b.field" class="mini-field mono" :aria-label="t('workflow.branchFieldAria')">
                  <option v-for="f in Object.keys(contractOf(selectedNode.modeKey).output)" :key="f" :value="f">{{ f }}</option>
                </select>
                <select v-model="b.op" class="mini-field" :aria-label="t('workflow.branchOpAria')">
                  <option v-for="op in BRANCH_OPS" :key="op.value" :value="op.value">{{ opLabel(op.value) }}</option>
                </select>
                <input
                  v-if="b.op !== 'exists'"
                  v-model="b.value"
                  class="mini-field mono"
                  :placeholder="t('workflow.valuePlaceholder')"
                  :aria-label="t('workflow.valueAria')"
                />
              </template>
              <button type="button" class="mini-btn" :aria-label="t('workflow.removeBranchAria')" @click="removeBranch(selectedNode, b.id)">
                <Icon name="close" :size="12" />
              </button>
            </div>
            <div class="branch-actions">
              <button type="button" class="btn-secondary small" @click="addBranch(selectedNode)">{{ t("workflow.addParamBranch") }}</button>
              <button type="button" class="btn-secondary small" @click="addFallback(selectedNode)">{{ t("workflow.addFallbackBranch") }}</button>
            </div>
          </section>

          <button type="button" class="btn-secondary danger" @click="removeNode(selectedNode.id)">{{ t("workflow.removeNode") }}</button>
        </template>

        <!-- 选中连线 -->
        <template v-else-if="selectedEdge">
          <div class="ins-head">
            <h2>{{ t("workflow.edgeTitle") }}</h2>
            <span class="tag mono">{{ selectedEdge.id }}</span>
          </div>
          <div class="ins-block">
            <h3>{{ t("workflow.edgeDirection") }}</h3>
            <p class="edge-path">
              {{ labelOf(selectedEdge.from) }} <span class="arrow">→</span> {{ labelOf(selectedEdge.to) }}
            </p>
            <p class="ins-desc">
              {{ t("workflow.edgeCondition") }}
              <span class="mono">
                {{ selectedEdgeBranch ? branchText(selectedEdgeBranch) : t("workflow.branchGone") }}
              </span>
            </p>
            <p class="ins-desc">{{ t("workflow.edgeConditionNote") }}</p>
          </div>
          <button type="button" class="btn-secondary danger" @click="removeEdge(selectedEdge.id)">{{ t("workflow.removeEdge") }}</button>
        </template>

        <section class="ins-block issues">
          <h3>{{ t("workflow.validationTitle") }} <span>{{ t("workflow.issueCounts", { errors, warns }) }}</span></h3>
          <button
            v-for="(it, i) in issues"
            :key="i"
            type="button"
            class="issue"
            :data-level="it.level"
            @click="focusIssue(it)"
          >
            <Icon :name="it.level === 'error' ? 'warning' : 'info'" :size="14" />
            <span class="issue-text">{{ it.nodeId ? `${labelOf(it.nodeId)}${t("common.colon")}` : "" }}{{ it.text }}</span>
          </button>
          <p v-if="!issues.length" class="ok-note">
            <Icon name="check" :size="14" />
            {{ t("workflow.allChecksPass") }}
          </p>
        </section>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.wf-page {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--bg);
}

/* ---- 顶栏 ---- */
.wf-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
  padding: var(--sp-14) var(--sp-24);
  border-bottom: 1px solid var(--border-subtle);
}
.head-title {
  min-width: 0;
}
.wf-head h1 {
  font-size: var(--fs-block);
  font-weight: 600;
  line-height: 1.3;
  color: var(--text);
}
.sub {
  margin-top: var(--sp-2);
  font-size: var(--fs-aux);
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.sub code {
  font-family: var(--font-mono);
  font-size: var(--fs-min);
  color: var(--text-secondary);
}
.head-actions {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--sp-8);
}
.tag {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 var(--sp-8);
  border-radius: var(--r-pill);
  background: var(--surface-round);
  color: var(--text-secondary);
  font-size: var(--fs-min);
  white-space: nowrap;
}
.tag[data-level="ok"] {
  background: rgba(47, 158, 111, 0.1);
  color: var(--success);
}
.tag[data-level="warn"] {
  background: rgba(184, 114, 31, 0.1);
  color: var(--warning);
}
.tag[data-level="error"] {
  background: rgba(207, 74, 74, 0.1);
  color: var(--danger);
}
.saved {
  font-size: var(--fs-min);
  color: var(--text-muted);
  min-width: 76px;
  text-align: right;
}
.saved[data-dirty="true"] {
  color: var(--warning);
}

/* 本页滚动区域多，滚动条收细（不改全局） */
.canvas-wrap::-webkit-scrollbar,
.palette-list::-webkit-scrollbar,
.inspector::-webkit-scrollbar,
.params::-webkit-scrollbar {
  width: 10px;
  height: 10px;
}
.canvas-wrap::-webkit-scrollbar-thumb,
.palette-list::-webkit-scrollbar-thumb,
.inspector::-webkit-scrollbar-thumb,
.params::-webkit-scrollbar-thumb {
  border: 3px solid transparent;
  border-radius: var(--r-pill);
  background-clip: content-box;
  background-color: var(--border-rail);
}
.canvas-wrap::-webkit-scrollbar-thumb:hover,
.palette-list::-webkit-scrollbar-thumb:hover,
.inspector::-webkit-scrollbar-thumb:hover,
.params::-webkit-scrollbar-thumb:hover {
  background-color: var(--text-faint);
}

/* ---- 三栏 ---- */
.wf-body {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
}

/* 左侧 palette */
.palette {
  flex: none;
  width: 248px;
  min-height: 0;
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--border-subtle);
}
.palette-head {
  flex: none;
  padding: var(--sp-12) var(--sp-12) var(--sp-8);
  display: flex;
  flex-direction: column;
  gap: var(--sp-8);
}
.palette-title {
  font-size: var(--fs-min);
  letter-spacing: 0.04em;
  color: var(--text-muted);
}
.palette-list {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 0 var(--sp-8);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.agent {
  display: flex;
  align-items: center;
  gap: var(--sp-10);
  padding: var(--sp-8) var(--sp-10);
  border: none;
  border-radius: var(--r-rail-hover);
  background: transparent;
  color: var(--text-secondary);
  text-align: left;
  cursor: grab;
  transition: background var(--t-hover), color var(--t-hover);
}
.agent:hover {
  background: var(--surface-hover-rail);
  color: var(--text);
}
.agent:active {
  cursor: grabbing;
}
.agent-text {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.agent-label {
  font-size: var(--fs-secondary);
  line-height: 1.3;
}
.agent-mode {
  font-size: var(--fs-min);
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.agent-plus {
  flex: none;
  opacity: 0;
  transition: opacity var(--t-hover);
}
.agent:hover .agent-plus {
  opacity: 1;
}
.palette-empty {
  padding: var(--sp-12) var(--sp-10);
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.palette-hint {
  flex: none;
  margin: 0;
  padding: var(--sp-10) var(--sp-12) var(--sp-12);
  border-top: 1px solid var(--border-subtle);
  font-size: var(--fs-min);
  line-height: 1.5;
  color: var(--text-muted);
}

/* 画布 */
.stage {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  background: var(--surface-rail);
}
.canvas-wrap {
  position: absolute;
  inset: 0;
  display: flex;
  overflow: auto;
}
/* 空格待命 → 给"可抓"手型；平移中整块画布锁 grabbing，并压掉拖出来的文本选中 */
.canvas-wrap[data-space="true"],
.canvas-wrap[data-space="true"] .canvas {
  cursor: grab;
}
/* 节点正文也是可抓面：标题栏与端口保留各自手型，不被这里覆盖 */
.canvas-wrap .canvas .node:not(:has(.head:hover)):not(:has(.port:hover)) {
  cursor: grab;
}
.canvas-wrap[data-grabbing="true"] {
  cursor: grabbing;
  user-select: none;
}
.canvas-wrap[data-grabbing="true"] .canvas,
.canvas-wrap[data-grabbing="true"] .node {
  cursor: grabbing;
}
/* margin:auto 让内容小于视口时居中；flex:none 防止被 flex 压缩 */
.canvas-scaler {
  flex: none;
  margin: auto;
}
.canvas {
  position: relative;
  background-image: radial-gradient(circle, var(--border) 1px, transparent 1px);
  background-size: 16px 16px;
  background-position: 8px 8px;
}
/* 未选中时贴左下（模板节点多在画布中部，右下会挡住复现/复核节点） */
.issues-dock {
  position: absolute;
  left: var(--sp-16);
  bottom: 58px;
  z-index: 3;
  width: 304px;
  max-height: 44%;
  overflow-y: auto;
  padding: var(--sp-10) var(--sp-12) var(--sp-12);
  border: 1px solid var(--border-field);
  border-radius: var(--r-tile);
  background: var(--bg);
  box-shadow: var(--elev-float);
}
.dock-hint {
  margin: 0 0 var(--sp-6);
  font-size: var(--fs-min);
  line-height: 1.5;
  color: var(--text-muted);
}
.issues-dock::-webkit-scrollbar {
  width: 10px;
}
.issues-dock::-webkit-scrollbar-thumb {
  border: 3px solid transparent;
  border-radius: var(--r-pill);
  background-clip: content-box;
  background-color: var(--border-rail);
}

.zoom-bar {
  position: absolute;
  left: var(--sp-16);
  bottom: var(--sp-16);
  z-index: 3;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2);
  border: 1px solid var(--border-field);
  border-radius: var(--r-btn);
  background: var(--bg);
  box-shadow: var(--elev-raised);
}
.zoom-bar button {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  padding: 0;
  border: 0;
  border-radius: var(--r-code);
  background: transparent;
  color: var(--text-secondary);
}
.zoom-bar button:hover {
  background: var(--surface-round);
  color: var(--text);
}
.zoom-pct {
  min-width: 40px;
  text-align: center;
  font-size: var(--fs-min);
  font-variant-numeric: tabular-nums;
  color: var(--text-muted);
}
.zoom-bar .zoom-fit {
  width: auto;
  flex: none;
  padding: 0 var(--sp-8);
  font-size: var(--fs-min);
  white-space: nowrap;
  color: var(--text-secondary);
}

.stage-empty {
  position: absolute;
  left: 50%;
  top: 42%;
  transform: translate(-50%, -50%);
  margin: 0;
  padding: var(--sp-10) var(--sp-16);
  border: 1px dashed var(--border-rail);
  border-radius: var(--r-btn);
  background: var(--bg);
  font-size: var(--fs-secondary);
  color: var(--text-muted);
  pointer-events: none;
}

.edges {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}
.edge {
  fill: none;
  stroke: var(--border-rail);
  stroke-width: 1.5;
  pointer-events: none;
}
.edge[data-selected="true"] {
  stroke: var(--text-secondary);
  stroke-width: 1.75;
}
.edge.pending {
  stroke: var(--accent);
  stroke-dasharray: 4 3;
}
.arrow {
  fill: var(--text-faint);
}
.arrow-on {
  fill: var(--text-secondary);
}
.edge-hit {
  fill: none;
  stroke: transparent;
  stroke-width: 14;
  pointer-events: stroke;
  cursor: pointer;
}
.edge-label {
  position: absolute;
  transform: translate(-50%, -50%);
  padding: 1px var(--sp-6);
  border: 1px solid var(--border);
  border-radius: var(--r-code);
  background: var(--bg);
  font-family: var(--font-mono);
  font-size: var(--fs-min);
  color: var(--text-secondary);
  white-space: nowrap;
  pointer-events: none;
}
.edge-label[data-selected="true"] {
  border-color: var(--text-faint);
  color: var(--text);
}

/* 右侧属性面板 */
.inspector {
  flex: none;
  width: 320px;
  min-height: 0;
  overflow-y: auto;
  padding: var(--sp-16) var(--sp-16) var(--sp-24);
  border-left: 1px solid var(--border-subtle);
  display: flex;
  flex-direction: column;
  gap: var(--sp-14);
}
.ins-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-8);
}
.ins-head .tag {
  flex: none;
  max-width: 48%;
  overflow: hidden;
  text-overflow: ellipsis;
  display: block;
}
.ins-head h2 {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-row);
  font-weight: 600;
  line-height: 1.35;
  color: var(--text);
}
.ins-desc {
  margin: 0;
  font-size: var(--fs-aux);
  line-height: 1.5;
  color: var(--text-muted);
}
.ins-block h3 {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-8);
  margin-bottom: var(--sp-6);
  font-size: var(--fs-min);
  font-weight: 500;
  color: var(--text-secondary);
}
.ins-block h3 span {
  color: var(--text-muted);
}
.param-tabs {
  display: flex;
  gap: 2px;
  padding: 2px;
  border-radius: var(--r-btn);
  background: var(--surface-round);
}
.param-tabs button {
  flex: 1 1 0;
  height: 26px;
  padding: 0;
  border: 0;
  border-radius: var(--r-code);
  background: transparent;
  font-size: var(--fs-min);
  color: var(--text-muted);
  transition: color var(--t-hover), background var(--t-hover), box-shadow var(--t-hover);
}
.param-tabs button:hover {
  color: var(--text-secondary);
}
.param-tabs button[data-on="true"] {
  background: var(--bg);
  color: var(--text);
  box-shadow: var(--elev-raised);
}
.param-tabs button span {
  color: var(--text-faint);
}
.params-note {
  margin: var(--sp-8) 0 0;
  font-size: var(--fs-min);
  line-height: 1.5;
  color: var(--text-faint);
}
.params {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 208px;
  overflow-y: auto;
}
.params li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-8);
  padding: 2px 0;
  font-size: var(--fs-min);
  color: var(--text-secondary);
}
.params .mono {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pstate {
  flex: none;
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.pstate[data-tone="upstream"] {
  color: var(--success);
}
.pstate[data-tone="missing"] {
  color: var(--warning);
}
.mini {
  flex: none;
  height: 20px;
  padding: 0 var(--sp-6);
  border: 1px solid var(--border-field);
  border-radius: var(--r-code);
  background: var(--bg);
  font-size: var(--fs-min);
  color: var(--text-faint);
  transition: color var(--t-hover), border-color var(--t-hover);
}
.params li:hover .mini {
  color: var(--text-secondary);
}
.mini:hover {
  border-color: var(--text-faint);
  color: var(--text);
}

.branch-edit {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
  padding: var(--sp-4) 0;
}
.branch-edit select.mini-field:first-of-type {
  flex: 1 1 auto;
  width: auto;
}
.branch-edit .mini-field {
  min-width: 0;
}
.branch-edit select.mini-field:first-of-type {
  flex: 1 1 auto;
}
.mini-field {
  height: 26px;
  padding: 0 var(--sp-4);
  border: 1px solid var(--border-field);
  border-radius: var(--r-code);
  background: var(--bg);
  font-size: var(--fs-min);
  color: var(--text);
  min-width: 0;
}
.branch-edit select.mini-field {
  flex: none;
  width: 60px;
}
.branch-edit input.mini-field {
  flex: none;
  width: 76px;
}
.fallback {
  flex: 1 1 auto;
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.mini-btn {
  flex: none;
  width: 20px;
  height: 20px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  border-radius: var(--r-code);
  background: transparent;
  color: var(--text-muted);
}
.mini-btn:hover {
  background: var(--surface-hover-rail);
  color: var(--danger);
}
.branch-actions {
  display: flex;
  gap: var(--sp-6);
  margin-top: var(--sp-8);
}
.btn-secondary.small {
  height: 26px;
  padding: 0 var(--sp-8);
  font-size: var(--fs-min);
}
.btn-secondary.danger {
  color: var(--danger);
}
.btn-secondary.danger:hover {
  border-color: var(--danger);
}

/* 版本抽屉（画布接管） */
.ver-panel {
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--surface);
  padding: var(--sp-8) var(--sp-12);
  margin: var(--sp-6) 0 0;
}
.ver-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
  margin-bottom: var(--sp-6);
}
.ver-empty {
  color: var(--text-dim);
  font-size: var(--fs-min);
}
.ver-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
}
.ver-list li {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  font-size: var(--fs-min);
}
.ver-list li[data-active="true"] {
  font-weight: 600;
}
.ver-note {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-dim);
}
.ver-sha {
  color: var(--text-dim);
}
.ver-deactivate {
  margin-top: var(--sp-8);
  color: var(--danger);
}

.edge-path {
  margin: 0 0 var(--sp-6);
  font-size: var(--fs-secondary);
  color: var(--text);
}
.edge-path .arrow {
  color: var(--text-muted);
  margin: 0 var(--sp-4);
}

/* 校验区 */
.issues {
  margin-top: auto;
  padding-top: var(--sp-12);
  border-top: 1px solid var(--border-subtle);
}
.issue {
  width: 100%;
  display: flex;
  align-items: flex-start;
  gap: var(--sp-6);
  padding: var(--sp-4) var(--sp-6);
  border: none;
  border-radius: var(--r-code);
  background: transparent;
  text-align: left;
  font-size: var(--fs-min);
  line-height: 1.45;
  color: var(--text-secondary);
}
.issue:hover {
  background: var(--surface-hover-rail);
}
.issue[data-level="error"] {
  color: var(--danger);
}
.issue[data-level="warn"] {
  color: var(--warning);
}
.issue-text {
  flex: 1 1 auto;
  min-width: 0;
}
.ok-note {
  display: flex;
  align-items: center;
  gap: var(--sp-6);
  margin: 0;
  font-size: var(--fs-min);
  color: var(--success);
}

/* ---- 窄窗口：palette 收窄，属性面板下移 ---- */
@media (max-width: 1280px) {
  .inspector {
    width: 272px;
  }
  .palette {
    width: 196px;
  }
}
@media (max-width: 1100px) {
  .inspector {
    width: 264px;
  }
  .palette {
    width: 184px;
  }
  .head-actions .saved {
    display: none;
  }
}
@media (max-width: 900px) {
  .wf-page {
    overflow: auto;
  }
  .wf-head {
    flex-wrap: wrap;
    padding: var(--sp-12) var(--sp-16);
  }
  .wf-body {
    flex-direction: column;
  }
  .palette {
    width: auto;
    border-right: none;
    border-bottom: 1px solid var(--border-subtle);
  }
  .palette-list {
    flex-direction: row;
    overflow-x: auto;
    padding: 0 var(--sp-12) var(--sp-8);
  }
  .agent {
    flex: none;
  }
  .palette-hint {
    display: none;
  }
  /* 纵向堆叠时 stage 必须固定高度，否则被 flex 压缩成一条 */
  .stage {
    flex: none;
    height: 440px;
    min-height: 440px;
  }
  .inspector {
    width: auto;
    border-left: none;
    border-top: 1px solid var(--border-subtle);
  }
}
</style>
