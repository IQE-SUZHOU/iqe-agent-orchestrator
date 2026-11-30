import type { MeshEdge, MeshNode, ModeDto, TopologyModel, TopologyResponse } from "./types";

/**
 * 拓扑**取自 workflow 编排**：`GET /api/workflows/modes` 的 `default_flow.nodes / edges`
 * （实测：12 节点 / 13 边，版本 2026.11.x）。接口不可用时才退回下面的本机镜像，
 * 且模型上标 `source: "mirror"`，页面会显示「本机镜像」，不冒充接口数据。
 *
 * 镜像内容抄自同一次实测的响应（node id / mode / 分支端口 / 边），
 * 唯一差别：后端 summary 文案没抄全，镜像用「label（role）」组合替代。
 */
export const MIRROR_TOPOLOGY: TopologyResponse = {
  version: "mirror·2026-11-30 实测快照",
  count: 12,
  items: [
    { agent: "monitor", mode: "scan", mode_key: "monitor.scan", name: "Monitor Agent", label: "扫描监视", role: "Failure Detection & Alerting", order: "1", icon: "gauge", lane: "entry", summary: "扫描监视（Failure Detection & Alerting）" },
    { agent: "triage", mode: "classify", mode_key: "triage.classify", name: "Triage Agent", label: "分诊归因", role: "Root Cause Analysis & Classification", order: "2", icon: "search", lane: "shared", summary: "分诊归因（Root Cause Analysis & Classification）" },
    { agent: "reviewer", mode: "gate1", mode_key: "reviewer.gate1", name: "Reviewer Agent (Triage Validation)", label: "闸门一 · 分诊复核", role: "Quality Gate 1 Approve Path", order: "3", icon: "check", lane: "shared", summary: "闸门一 · 分诊复核（Quality Gate 1 Approve Path）" },
    { agent: "remediation", mode: "fix", mode_key: "remediation.fix", name: "Remediation Agent", label: "内部修复", role: "Auto-Fix & Track (Azure DevOps)", order: "4a", icon: "bolt", lane: "internal", summary: "内部修复（Auto-Fix & Track）" },
    { agent: "reproduction", mode: "verify", mode_key: "reproduction.verify", name: "Reproduction & Verification Agent", label: "修复验证", role: "Verify Fix Effectiveness", order: "5a", icon: "flask", lane: "internal", summary: "修复验证（Verify Fix Effectiveness）" },
    { agent: "reviewer", mode: "gate2", mode_key: "reviewer.gate2", name: "Reviewer Agent (Fix Validation)", label: "闸门二 · 修复复核", role: "Quality Gate 2 Approve Fix", order: "6a", icon: "check", lane: "internal", summary: "闸门二 · 修复复核（Quality Gate 2 Approve Fix）" },
    { agent: "reproduction", mode: "evidence", mode_key: "reproduction.evidence", name: "Repro & Verification Agent", label: "复现取证", role: "Reproduce & Collect Evidence", order: "4b", icon: "flask", lane: "external", summary: "复现取证（Reproduce & Collect Evidence）" },
    { agent: "regression", mode: "check", mode_key: "regression.check", name: "Regression Check Agent", label: "回归判定", role: "Regression? Y / N", order: "5b", icon: "layers", lane: "external", summary: "回归判定（Regression? Y / N）" },
    { agent: "regression", mode: "bisect", mode_key: "regression.bisect", name: "Regression Agent", label: "二分定位", role: "Identify Guilty Patch", order: "6c", icon: "layers", lane: "external", summary: "二分定位（Identify Guilty Patch）" },
    { agent: "ticketing", mode: "create", mode_key: "ticketing.create", name: "Ticketing Agent", label: "工单建单", role: "File & Track Tickets", order: "7b", icon: "file", lane: "external", summary: "工单建单（File & Track Tickets）" },
    { agent: "reviewer", mode: "gate3", mode_key: "reviewer.gate3", name: "Reviewer Agent (Ticket Quality)", label: "闸门三 · 建单复核", role: "Quality Gate 3 Approve Ticket", order: "8b", icon: "check", lane: "external", summary: "闸门三 · 建单复核（Quality Gate 3 Approve Ticket）" },
    { agent: "reporting", mode: "case", mode_key: "reporting.case", name: "Reporting Agent", label: "报告收口", role: "CI Quality Reporting & Insights", order: "9", icon: "report", lane: "output", summary: "报告收口（CI Quality Reporting & Insights）" },
  ],
  default_flow: {
    key: "default",
    title: "默认编排：12 agent · 两分支三闸门",
    version: 1,
    nodes: [
      { id: "a1", mode: "monitor.scan", x: 40, y: 270, branches: [{ id: "ba1", field: "", op: "exists", value: "", fallback: false }] },
      { id: "a2", mode: "triage.classify", x: 300, y: 270, branches: [{ id: "ba2", field: "", op: "exists", value: "", fallback: false }] },
      { id: "a3", mode: "reviewer.gate1", x: 560, y: 270, branches: [{ id: "ba3i", field: "decision", op: "==", value: "internal", fallback: false }, { id: "ba3e", field: "decision", op: "==", value: "external", fallback: false }, { id: "ba3f", field: "", op: "exists", value: "", fallback: true }] },
      { id: "a4a", mode: "remediation.fix", x: 820, y: 60, branches: [{ id: "ba4a", field: "", op: "exists", value: "", fallback: false }] },
      { id: "a5a", mode: "reproduction.verify", x: 1080, y: 60, branches: [{ id: "ba5a", field: "", op: "exists", value: "", fallback: false }] },
      { id: "a6a", mode: "reviewer.gate2", x: 1340, y: 60, branches: [{ id: "ba6a", field: "verdict", op: "==", value: "approve", fallback: false }, { id: "ba6f", field: "", op: "exists", value: "", fallback: true }] },
      { id: "a4b", mode: "reproduction.evidence", x: 820, y: 480, branches: [{ id: "ba4b", field: "", op: "exists", value: "", fallback: false }] },
      { id: "a5b", mode: "regression.check", x: 1080, y: 480, branches: [{ id: "ba5y", field: "is_regression", op: "==", value: "true", fallback: false }, { id: "ba5n", field: "", op: "exists", value: "", fallback: true }] },
      { id: "a6c", mode: "regression.bisect", x: 1340, y: 480, branches: [{ id: "ba6c", field: "", op: "exists", value: "", fallback: false }] },
      { id: "a7b", mode: "ticketing.create", x: 1600, y: 480, branches: [{ id: "ba7b", field: "", op: "exists", value: "", fallback: false }] },
      { id: "a8b", mode: "reviewer.gate3", x: 1860, y: 480, branches: [{ id: "ba8b", field: "verdict", op: "==", value: "approve", fallback: false }, { id: "ba8f", field: "", op: "exists", value: "", fallback: true }] },
      { id: "a9", mode: "reporting.case", x: 2160, y: 270, branches: [{ id: "ba9", field: "", op: "exists", value: "", fallback: false }] },
    ],
    edges: [
      { id: "e1", from: "a1", branch: "ba1", to: "a2" },
      { id: "e2", from: "a2", branch: "ba2", to: "a3" },
      { id: "e3", from: "a3", branch: "ba3i", to: "a4a" },
      { id: "e4", from: "a3", branch: "ba3e", to: "a4b" },
      { id: "e5", from: "a4a", branch: "ba4a", to: "a5a" },
      { id: "e6", from: "a5a", branch: "ba5a", to: "a6a" },
      { id: "e7", from: "a6a", branch: "ba6a", to: "a9" },
      { id: "e8", from: "a4b", branch: "ba4b", to: "a5b" },
      { id: "e9", from: "a5b", branch: "ba5y", to: "a6c" },
      { id: "e10", from: "a5b", branch: "ba5n", to: "a7b" },
      { id: "e11", from: "a6c", branch: "ba6c", to: "a7b" },
      { id: "e12", from: "a7b", branch: "ba7b", to: "a8b" },
      { id: "e13", from: "a8b", branch: "ba8b", to: "a9" },
    ],
    notes: [
      "闸门 1 按 decision=internal/external 分叉；decision=none 留空端口等人工判定",
      "6a（闸门 2）只在上行：批准后直接到 9；rework 回 4a 不在 DAG 里画环",
      "5b 判为非回归时跳过 6c，直接 7b 建单；8b 批准后到 9",
    ],
  },
};

/** order 里的数字部分：1..9（4a 与 4b 同层） */
function depthOf(order: string): number {
  const n = Number.parseInt(order, 10);
  return Number.isFinite(n) ? n : 99;
}

/** 分支泳道 → 高度：内部修复支路上浮，外部取证支路下沉 */
const LANE_RANK: Record<string, number> = {
  entry: 0,
  shared: 0.25,
  internal: -1,
  external: 1,
  output: 0,
};

const RADIUS = 320;
const TURNS = 1.35;
const MAX_DEPTH = 9;

/**
 * 把编排 DAG 铺成三维「agent 环」：沿 helix 绕 1.35 圈，
 * 同层分支用高度分开（4a/4b、5a/5b…），收口 9 回到中线。
 */
export function buildTopology(dto: TopologyResponse, source: "live" | "mirror"): TopologyModel {
  const modes = new Map<string, ModeDto>();
  for (const m of dto.items) modes.set(m.mode_key, m);

  const nodes: MeshNode[] = dto.default_flow.nodes.map((n) => {
    const meta = modes.get(n.mode);
    const depth = depthOf(meta?.order ?? "9");
    const laneRank = LANE_RANK[meta?.lane ?? "shared"] ?? 0;
    const angle = ((depth - 1) / (MAX_DEPTH - 1)) * Math.PI * 2 * TURNS;
    const r = RADIUS + (laneRank === 0 ? 0 : 46);
    return {
      id: n.id,
      modeKey: n.mode,
      agent: meta?.agent ?? n.mode.split(".")[0],
      mode: meta?.mode ?? n.mode.split(".")[1] ?? "",
      label: meta?.label ?? n.mode,
      order: meta?.order ?? "",
      lane: meta?.lane ?? "",
      summary: meta?.summary ?? meta?.role ?? "",
      x: Math.cos(angle) * r,
      y: laneRank * 110,
      z: Math.sin(angle) * r,
    };
  });

  const idToMode: Record<string, string> = {};
  for (const n of nodes) idToMode[n.id] = n.modeKey;

  const edges: MeshEdge[] = [];
  const edgeModes: Record<string, { fromMode: string; toMode: string }> = {};
  const predecessors: Record<string, string[]> = {};
  for (const n of nodes) predecessors[n.modeKey] = [];

  for (const e of dto.default_flow.edges) {
    const fromMode = idToMode[e.from];
    const toMode = idToMode[e.to];
    if (!fromMode || !toMode) continue;
    const branch = dto.default_flow.nodes
      .find((n) => n.id === e.from)
      ?.branches.find((b) => b.id === e.branch);
    const tag = branch && branch.field ? `${branch.field}${branch.op}${branch.value}` : "";
    edges.push({ id: e.id, from: fromMode, to: toMode, tag });
    edgeModes[e.id] = { fromMode, toMode };
    predecessors[toMode].push(fromMode);
  }

  const modeToNode: Record<string, string> = {};
  for (const n of nodes) modeToNode[n.modeKey] = n.id;

  return {
    nodes,
    edges,
    edgeModes,
    modeToNode,
    predecessors,
    version: dto.version,
    title: dto.default_flow.title,
    source,
    notes: dto.default_flow.notes,
  };
}

/** 分支条件文案（给连线标注用） */
export function edgeTagLabel(tag: string): string {
  if (!tag) return "";
  return tag.replace("==", "=");
}
