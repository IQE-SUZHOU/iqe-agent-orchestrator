import { AGENT_CONTRACTS, type AgentContract } from "./agent-contracts";

/**
 * Workflow 编排的数据模型（前端草稿）。
 *
 * - 节点 = 12 个阶段模式之一（modeKey 对齐 agent-contracts 的 key）
 * - 节点的每个「分支」对应一个输出端口，条件是**该模式的输出参数**（如 `verdict == approve`）
 * - 连线 (edge) 挂在某个分支上，因此分支天然决定 DAG 的走向
 *
 * 几何常量与 components/workflow/FlowNode.vue 的 CSS 必须一致：
 * 端口坐标与 SVG 连线都按这里的值计算，改一处要同时改另一处。
 */

export const NODE_W = 216;
export const NODE_HEAD = 46;
export const NODE_META = 32;
export const BRANCH_H = 26;
export const NODE_PAD = 8;

export const nodeHeight = (branches: number) =>
  NODE_HEAD + NODE_META + branches * BRANCH_H + NODE_PAD;

export type BranchOp = "==" | "!=" | ">" | "<" | "contains" | "exists";

export const BRANCH_OPS: { value: BranchOp; label: string }[] = [
  { value: "==", label: "=" },
  { value: "!=", label: "≠" },
  { value: ">", label: ">" },
  { value: "<", label: "<" },
  { value: "contains", label: "包含" },
  { value: "exists", label: "存在" },
];

export interface FlowBranch {
  id: string;
  /** 判定的输出参数名；fallback 分支不用 */
  field: string;
  op: BranchOp;
  /** 比较值（exists 时忽略） */
  value: string;
  /** 兜底分支：不比较参数，剩余情况都走这里 */
  fallback?: boolean;
}

export interface FlowNode {
  id: string;
  /** 阶段模式键，如 reviewer.gate1 */
  modeKey: string;
  x: number;
  y: number;
  branches: FlowBranch[];
}

export interface FlowEdge {
  id: string;
  from: string;
  /** 源节点的分支 id（一个分支只允许一条出线） */
  branch: string;
  to: string;
}

export const MODE_MAP: Record<string, AgentContract> = Object.fromEntries(
  AGENT_CONTRACTS.map((a) => [a.key, a]),
);

export interface BranchHint {
  field: string;
  op: BranchOp;
  value: string;
}

/**
 * 每个模式最有意义的分支参数（取自该模式真实契约的输出字段）。
 *
 * 这里是**离线兜底**：连上后端后以 ``GET /api/workflows/modes`` 的 ``branch_hints`` 为准
 * （后端会按契约过滤掉不存在的字段），本表只保证 orchestrator 没起来时下拉仍可用。
 */
export const BRANCH_HINT: Record<string, BranchHint> = {
  "triage.classify": { field: "path", op: "==", value: "internal" },
  "reviewer.gate1": { field: "decision", op: "==", value: "internal" },
  "reviewer.gate2": { field: "verdict", op: "==", value: "approve" },
  "reviewer.gate3": { field: "verdict", op: "==", value: "approve" },
  "remediation.fix": { field: "fixed", op: "==", value: "true" },
  "reproduction.evidence": { field: "reproducible", op: "==", value: "yes" },
  "reproduction.verify": { field: "fix_verified", op: "==", value: "true" },
  "regression.check": { field: "is_regression", op: "==", value: "true" },
  "regression.bisect": { field: "bisected", op: "==", value: "true" },
  "ticketing.create": { field: "ticket_status", op: "==", value: "created" },
};

let seq = 0;
export function uid(prefix: string): string {
  seq += 1;
  return `${prefix}${Date.now().toString(36).slice(-4)}${seq.toString(36)}`;
}

export function branchLabel(b: FlowBranch): string {
  if (b.fallback) return "默认";
  if (b.op === "exists") return `${b.field} 存在`;
  return `${b.field} ${b.op === "==" ? "=" : b.op} ${b.value || "?"}`;
}

export function fallbackBranch(id = uid("b")): FlowBranch {
  return { id, field: "", op: "exists", value: "", fallback: true };
}

export function createNode(modeKey: string, x: number, y: number): FlowNode {
  return { id: uid("n"), modeKey, x, y, branches: [fallbackBranch()] };
}

/**
 * 首次进入时的默认编排（离线兜底）：与后端 ``GET /api/workflows/drafts/default`` 同构。
 *
 * 1 Monitor → 2 Triage → 3 闸门1 ─internal→ 4a 修复 → 5a 复核 → 6a 闸门2 → 9 报告
 *                                └external→ 4b 复现 → 5b 回归？─Y→ 6c 二分 → 7b 建单 → 8b 闸门3 → 9
 *                                                     └N────────────→ 7b
 * ``decision=none`` 与闸门 2/3 未批准不连线：那里是人工介入，留空端口比硬接线更准确。
 */
const fb = (id: string): FlowBranch => ({ id, field: "", op: "exists", value: "", fallback: true });
const br = (id: string, field: string, value: string): FlowBranch => ({ id, field, op: "==", value });

export const TEMPLATE: { nodes: FlowNode[]; edges: FlowEdge[] } = {
  nodes: [
    { id: "a1", modeKey: "monitor.scan", x: 40, y: 270, branches: [fb("ba1")] },
    { id: "a2", modeKey: "triage.classify", x: 300, y: 270, branches: [fb("ba2")] },
    {
      id: "a3",
      modeKey: "reviewer.gate1",
      x: 560,
      y: 270,
      branches: [br("ba3i", "decision", "internal"), br("ba3e", "decision", "external"), fb("ba3f")],
    },
    { id: "a4a", modeKey: "remediation.fix", x: 820, y: 60, branches: [fb("ba4a")] },
    { id: "a5a", modeKey: "reproduction.verify", x: 1080, y: 60, branches: [fb("ba5a")] },
    {
      id: "a6a",
      modeKey: "reviewer.gate2",
      x: 1340,
      y: 60,
      branches: [br("ba6a", "verdict", "approve"), fb("ba6f")],
    },
    { id: "a4b", modeKey: "reproduction.evidence", x: 820, y: 480, branches: [fb("ba4b")] },
    {
      id: "a5b",
      modeKey: "regression.check",
      x: 1080,
      y: 480,
      branches: [br("ba5y", "is_regression", "true"), fb("ba5n")],
    },
    { id: "a6c", modeKey: "regression.bisect", x: 1340, y: 480, branches: [fb("ba6c")] },
    { id: "a7b", modeKey: "ticketing.create", x: 1600, y: 480, branches: [fb("ba7b")] },
    {
      id: "a8b",
      modeKey: "reviewer.gate3",
      x: 1860,
      y: 480,
      branches: [br("ba8b", "verdict", "approve"), fb("ba8f")],
    },
    { id: "a9", modeKey: "reporting.subtask", x: 2160, y: 270, branches: [fb("ba9")] },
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
};
