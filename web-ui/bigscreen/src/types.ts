/**
 * 大屏数据类型。上游形状对齐现有真接口（已实测可用）：
 *   GET /api/workflows/modes  → 拓扑（12 节点 / 13 边）
 *   GET /api/stats            → stages[].{stage,status,n,avg_ms}
 *   GET /api/counters         → Prometheus 文本
 *   GET /api/totals           → {cases,stage_runs,plans,evidence,dlq}
 *   GET /api/dlq              → items[].{stage,case_id,reason,created_at}
 * 待补接口（WebSocket 与队列深度）见 web-ui/docs/bigscreen-api.md。
 */

export interface FlowBranchDto {
  id: string;
  field: string;
  op: string;
  value: string;
  fallback: boolean;
}

export interface FlowNodeDto {
  id: string;
  mode: string;
  x: number;
  y: number;
  branches: FlowBranchDto[];
}

export interface FlowEdgeDto {
  id: string;
  from: string;
  branch: string;
  to: string;
}

export interface ModeDto {
  mode_key: string;
  agent: string;
  mode: string;
  name: string;
  label: string;
  role: string;
  order: string;
  icon: string;
  lane: string;
  summary: string;
}

export interface TopologyResponse {
  version: string;
  count: number;
  items: ModeDto[];
  default_flow: {
    key: string;
    title: string;
    version: number;
    nodes: FlowNodeDto[];
    edges: FlowEdgeDto[];
    notes: string[];
  };
}

export interface StageStatDto {
  stage: string;
  status: string;
  n: number;
  avg_ms: number;
}

export interface StatsResponse {
  stages: StageStatDto[];
  cases: { status: string; signal: string; plan_source: string; n: number }[];
}

export interface TotalsResponse {
  cases: number;
  stage_runs: number;
  plans: number;
  evidence: number;
  dlq: number;
}

export interface DlqItem {
  id: number;
  stage: string;
  case_id: string | null;
  reason: string;
  created_at: string;
}

/** 3D 拓扑用的节点（由 default_flow 换算，不自己编拓扑） */
export interface MeshNode {
  id: string;
  modeKey: string;
  agent: string;
  mode: string;
  label: string;
  order: string;
  lane: string;
  summary: string;
  x: number;
  y: number;
  z: number;
}

export interface MeshEdge {
  id: string;
  from: string;
  to: string;
  /** 分支条件文案，例如 decision==internal */
  tag: string;
}

export interface TopologyModel {
  nodes: MeshNode[];
  edges: MeshEdge[];
  /** 边 id → 该边的上游/下游 mode_key，用于把计数器增量映射成数据流 */
  edgeModes: Record<string, { fromMode: string; toMode: string }>;
  modeToNode: Record<string, string>;
  /** 每个 mode_key 的前驱 mode_key 列表（空 = 流水线入口）。多个前驱时前端不做归因分配 */
  predecessors: Record<string, string[]>;
  version: string;
  title: string;
  /** 拓扑来源：live = 接口取到；mirror = 本机镜像兜底（接口不可用时） */
  source: "live" | "mirror";
  notes: string[];
}

/**
 * 单个 agent（12 个模式之一）的负载读数。
 * 队列深度类字段后端未实现，取不到时为 null，前端不猜数。
 */
export interface AgentMetric {
  modeKey: string;
  agent: string;
  mode: string;
  label: string;
  order: string;
  lane: string;
  dispatchTotal: number | null;
  /** 由两次轮询的计数器差算出 */
  ratePerMin: number | null;
  avgMs: number | null;
  /** null = 数据源不可用（显示「—」），与「真的 0 条」是两回事 */
  doneN: number | null;
  lateN: number | null;
  blockedN: number | null;
  dlqTotal: number;
  /** 待补：队列里等待处理的消息数（GET /api/bus/queues 未实现） */
  queueDepth: number | null;
  unacked: number | null;
  consumers: number | null;
  /** queueDepth 是演示值还是真值 */
  depthSource: "live" | "demo" | "none";
}

export interface FlowItem {
  ts: number;
  /** 边的 id */
  edgeId: string;
  fromMode: string;
  toMode: string;
  kind: "command" | "result" | "event";
  /** 一次轮询窗口内观测到的条数（WebSocket 落地后换成逐条事件） */
  count: number;
  latencyMs: number | null;
  caseId: string | null;
  /** 演示数据必须标明 */
  demo: boolean;
}

export type ConnState = "connecting" | "live" | "poll" | "down";

export interface Frame {
  /** 拓扑版本（后端 mode registry 版本） */
  topologyVersion: string;
  totals: TotalsResponse | null;
  agents: AgentMetric[];
  flow: FlowItem[];
  dlq: DlqItem[];
  /** 每分钟吞吐采样（最新在后） */
  throughput: { t: number; dispatchPerMin: number; resultPerMin: number }[];
  wsState: ConnState;
  pollState: ConnState;
  lastError: string;
  lastSyncAt: number;
  /** 各 agent 计数器的来源标记 */
  countersSource: "live" | "none";
}
