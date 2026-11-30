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

/** 每个模式最有意义的分支参数（取自该模式真实契约的输出字段）。 */
export const BRANCH_HINT: Record<string, { field: string; op: BranchOp; value: string }> = {
  "triage.route": { field: "path", op: "==", value: "internal" },
  "reviewer.gate1": { field: "decision", op: "==", value: "internal" },
  "reviewer.gate2": { field: "verdict", op: "==", value: "approve" },
  "reviewer.gate3": { field: "verdict", op: "==", value: "approve" },
  "remediation.propose": { field: "fixed", op: "==", value: "true" },
  "reproduction.evidence": { field: "reproducible", op: "==", value: "true" },
  "reproduction.verify": { field: "fix_verified", op: "==", value: "true" },
  "regression.check": { field: "is_regression", op: "==", value: "true" },
  "regression.bisect": { field: "bisected", op: "==", value: "true" },
  "ticketing.file": { field: "ticket_status", op: "==", value: "created" },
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

/** 首次进入时的示例：monitor → triage → gate1 按 decision 分 internal / external。 */
export const TEMPLATE: { nodes: FlowNode[]; edges: FlowEdge[] } = {
  nodes: [
    { id: "n1", modeKey: "monitor.scan", x: 80, y: 250, branches: [{ id: "b1", field: "", op: "exists", value: "", fallback: true }] },
    { id: "n2", modeKey: "triage.route", x: 340, y: 250, branches: [{ id: "b2", field: "", op: "exists", value: "", fallback: true }] },
    {
      id: "n3",
      modeKey: "reviewer.gate1",
      x: 600,
      y: 230,
      branches: [
        { id: "b3a", field: "decision", op: "==", value: "internal" },
        { id: "b3b", field: "", op: "exists", value: "", fallback: true },
      ],
    },
    {
      id: "n4",
      modeKey: "remediation.propose",
      x: 880,
      y: 90,
      branches: [
        { id: "b4a", field: "fixed", op: "==", value: "true" },
        { id: "b4b", field: "", op: "exists", value: "", fallback: true },
      ],
    },
    {
      id: "n5",
      modeKey: "reproduction.evidence",
      x: 880,
      y: 340,
      branches: [
        { id: "b5a", field: "reproducible", op: "==", value: "true" },
        { id: "b5b", field: "", op: "exists", value: "", fallback: true },
      ],
    },
    {
      id: "n6",
      modeKey: "reviewer.gate2",
      x: 1160,
      y: 200,
      branches: [
        { id: "b6a", field: "verdict", op: "==", value: "approve" },
        { id: "b6b", field: "", op: "exists", value: "", fallback: true },
      ],
    },
  ],
  edges: [
    { id: "e1", from: "n1", branch: "b1", to: "n2" },
    { id: "e2", from: "n2", branch: "b2", to: "n3" },
    { id: "e3", from: "n3", branch: "b3a", to: "n4" },
    { id: "e4", from: "n3", branch: "b3b", to: "n5" },
    { id: "e5", from: "n4", branch: "b4a", to: "n6" },
    { id: "e6", from: "n5", branch: "b5a", to: "n6" },
  ],
};
