import type {
  AgentMetric,
  ConnState,
  DlqItem,
  FlowItem,
  StatsResponse,
  TopologyModel,
  TopologyResponse,
  TotalsResponse,
} from "./types";
import { MIRROR_TOPOLOGY, buildTopology } from "./topology";

/**
 * 数据层：现在**只依赖已存在的真接口**，WebSocket 与队列深度接口按 `docs/bigscreen-api.md`
 * 的契约先接上代码，后端就绪即生效。取不到的数据一律置 null，只有 `demo` 标记的演示值例外。
 *
 * 已实测可用：GET /api/workflows/modes（拓扑）、/api/stats、/api/counters、/api/totals、/api/dlq。
 * 未实现（实测 404）：WS /ws/bigscreen、GET /api/bus/queues（队列等待量）。
 */

const TIMEOUT_MS = 6000;

async function getJson<T>(path: string): Promise<T> {
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  try {
    const res = await fetch(path, { signal: ctrl.signal, headers: { accept: "application/json" } });
    if (!res.ok) throw new Error(`${path} → HTTP ${res.status}`);
    return (await res.json()) as T;
  } finally {
    window.clearTimeout(timer);
  }
}

/** Prometheus 文本 → Map，键形如 `ci_dispatch_total{mode="scan",stage="monitor"}` */
export function parseCounters(text: string): Map<string, number> {
  const out = new Map<string, number>();
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const m = /^([a-zA-Z_:][\w:]*)(\{[^}]*\})?\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)$/i.exec(line);
    if (!m) continue;
    out.set(`${m[1]}${m[2] ?? ""}`, Number.parseFloat(m[3]));
  }
  return out;
}

function counterOf(map: Map<string, number>, name: string, labels: Record<string, string>): number | null {
  const labelText = Object.entries(labels)
    .map(([k, v]) => `${k}="${v}"`)
    .join(",");
  const direct = map.get(`${name}{${labelText}}`);
  if (direct !== undefined) return direct;
  const orderSwapped = map.get(
    `${name}{${Object.entries(labels)
      .map(([k, v]) => `${k}="${v}"`)
      .reverse()
      .join(",")}}`,
  );
  return orderSwapped ?? null;
}

export interface PollResult {
  agents: AgentMetric[];
  flow: FlowItem[];
  totals: TotalsResponse | null;
  dlq: DlqItem[];
  throughput: { t: number; dispatchPerMin: number; resultPerMin: number };
  countersSource: "live" | "none";
  error: string;
}

/** 队列深度（等待处理数据量）：后端未实现时返回 null，由演示值补位 */
export async function fetchQueueDepths(): Promise<Map<string, { messages: number; unacked: number; consumers: number }> | null> {
  try {
    const data = await getJson<{ items?: { queue: string; messages: number; unacked?: number; consumers?: number }[] }>(
      "/api/bus/queues",
    );
    const out = new Map<string, { messages: number; unacked: number; consumers: number }>();
    for (const item of data.items ?? []) {
      out.set(item.queue, { messages: item.messages, unacked: item.unacked ?? 0, consumers: item.consumers ?? 0 });
    }
    return out;
  } catch {
    return null;
  }
}

export class LiveFeed {
  private prevCounters: Map<string, number> | null = null;
  private prevAt = 0;
  private demoWalk = new Map<string, number>();
  private errors: string[] = [];

  /** 演示补位开关：只影响后端未实现的项（队列深度 / 空闲时的流转动画） */
  demoEnabled = true;

  async loadTopology(): Promise<TopologyModel> {
    try {
      const dto = await getJson<TopologyResponse>("/api/workflows/modes");
      if (!dto?.default_flow?.nodes?.length) throw new Error("响应里没有 default_flow.nodes");
      return buildTopology(dto, "live");
    } catch (err) {
      this.note(`拓扑接口不可用：${message(err)}（改用本机镜像）`);
      return buildTopology(MIRROR_TOPOLOGY, "mirror");
    }
  }

  async poll(topo: TopologyModel): Promise<PollResult> {
    const now = Date.now();
    const dtMin = this.prevAt > 0 ? Math.max(0.2, (now - this.prevAt) / 60000) : 0;

    const [countersText, stats, totals, dlq, depths] = await Promise.all([
      fetch("/api/counters")
        .then((r) => (r.ok ? r.text() : Promise.reject(new Error(`/api/counters → HTTP ${r.status}`))))
        .catch((err: unknown) => {
          this.note(message(err));
          return "";
        }),
      getJson<StatsResponse>("/api/stats").catch((err: unknown) => {
        this.note(message(err));
        return null;
      }),
      getJson<TotalsResponse>("/api/totals").catch((err: unknown) => {
        this.note(message(err));
        return null;
      }),
      getJson<{ items: DlqItem[] }>("/api/dlq").catch((err: unknown) => {
        this.note(message(err));
        return null;
      }),
      fetchQueueDepths(),
    ]);

    const counters = parseCounters(countersText);
    const flow: FlowItem[] = [];
    let dispatchTotalDelta = 0;
    let resultTotalDelta = 0;

    const stageOf = (modeKey: string) => modeKey.split(".")[0];
    const stageStats = new Map<string, { done: number; late: number; blocked: number; avgMs: number | null }>();
    for (const row of stats?.stages ?? []) {
      const cur = stageStats.get(row.stage) ?? { done: 0, late: 0, blocked: 0, avgMs: null };
      if (row.status === "done") cur.done += row.n;
      else if (row.status === "late") cur.late += row.n;
      else if (row.status === "blocked") cur.blocked += row.n;
      if (row.status === "done") cur.avgMs = row.avg_ms;
      stageStats.set(row.stage, cur);
    }

    const agents: AgentMetric[] = topo.nodes.map((node) => {
      const stage = stageOf(node.modeKey);
      const key = { mode: node.mode, stage };
      const dispatch = counterOf(counters, "ci_dispatch_total", key);
      const prevDispatch = this.prevCounters ? counterOf(this.prevCounters, "ci_dispatch_total", key) : null;
      const delta = dispatch !== null && prevDispatch !== null && dtMin > 0 ? Math.max(0, dispatch - prevDispatch) : 0;
      dispatchTotalDelta += delta;

      const ok = counterOf(counters, "ci_results_inbound_total", { stage, status: "ok" }) ?? 0;
      const prevOk = this.prevCounters ? (counterOf(this.prevCounters, "ci_results_inbound_total", { stage, status: "ok" }) ?? 0) : 0;
      const resultDelta = this.prevCounters && dtMin > 0 ? Math.max(0, ok - prevOk) : 0;
      resultTotalDelta += resultDelta;

      const dlqTotal = counterOf(counters, "ci_dlq_total", { stage }) ?? 0;
      const s = stats ? stageStats.get(stage) : undefined;

      const queueName = `q.agent.${stage}`;
      const live = depths?.get(queueName);
      const metric: AgentMetric = {
        modeKey: node.modeKey,
        agent: node.agent,
        mode: node.mode,
        label: node.label,
        order: node.order,
        lane: node.lane,
        dispatchTotal: dispatch,
        ratePerMin: delta > 0 ? delta / dtMin : prevDispatch !== null && this.prevCounters ? 0 : null,
        avgMs: s ? s.avgMs : null,
        doneN: s ? s.done : null,
        lateN: s ? s.late : null,
        blockedN: s ? s.blocked : null,
        dlqTotal,
        queueDepth: live ? live.messages : null,
        unacked: live ? live.unacked : null,
        consumers: live ? live.consumers : null,
        depthSource: live ? "live" : this.demoEnabled ? "demo" : "none",
      };

      if (delta > 0) {
        const preds = topo.predecessors[node.modeKey] ?? [];
        // 只有一个前驱时才敢说「从谁过来」；多个前驱时只说「编排层下发」，不编造归因
        const from = preds.length === 1 ? preds[0] : "编排层";
        flow.push({
          ts: now,
          edgeId: topo.edges.find((e) => e.to === node.modeKey && (preds.length === 1 ? e.from === preds[0] : true))?.id ?? "",
          fromMode: from,
          toMode: node.modeKey,
          kind: "command",
          count: Math.round(delta),
          latencyMs: s ? s.avgMs : null,
          caseId: null,
          demo: false,
        });
      }
      if (resultDelta > 0) {
        flow.push({
          ts: now,
          edgeId: "",
          fromMode: node.modeKey,
          toMode: "编排层",
          kind: "result",
          count: Math.round(resultDelta),
          latencyMs: s ? s.avgMs : null,
          caseId: null,
          demo: false,
        });
      }
      const prevDlq = this.prevCounters ? (counterOf(this.prevCounters, "ci_dlq_total", { stage }) ?? 0) : 0;
      const dlqDelta = this.prevCounters && dtMin > 0 ? Math.max(0, dlqTotal - prevDlq) : 0;
      if (dlqDelta > 0) {
        flow.push({
          ts: now,
          edgeId: "",
          fromMode: node.modeKey,
          toMode: "q.dlq",
          kind: "event",
          count: Math.round(dlqDelta),
          latencyMs: null,
          caseId: null,
          demo: false,
        });
      }

      if (!live && this.demoEnabled) {
        metric.queueDepth = this.demoDepth(node.modeKey, delta);
        metric.unacked = Math.min(metric.queueDepth, Math.round(metric.queueDepth * 0.25));
        metric.consumers = metric.consumers ?? 1;
      }
      return metric;
    });

    if (this.demoEnabled && flow.length === 0) {
      flow.push(...this.demoFlow(topo, now));
    }

    this.prevCounters = counters;
    this.prevAt = now;

    return {
      agents,
      flow: flow.sort((a, b) => b.ts - a.ts),
      totals,
      dlq: dlq?.items ?? [],
      throughput: { t: now, dispatchPerMin: dispatchTotalDelta / Math.max(0.2, dtMin), resultPerMin: resultTotalDelta / Math.max(0.2, dtMin) },
      countersSource: counters.size > 0 ? "live" : "none",
      error: this.errors.slice(-1)[0] ?? "",
    };
  }

  private demoDepth(modeKey: string, recentDelta: number): number {
    const base = this.demoWalk.get(modeKey) ?? 6;
    const drift = (Math.random() - 0.45) * 4 + recentDelta * 1.6;
    const next = Math.max(0, Math.min(48, base + drift));
    this.demoWalk.set(modeKey, next);
    return Math.round(next);
  }

  private demoFlow(topo: TopologyModel, now: number): FlowItem[] {
    if (topo.edges.length === 0) return [];
    const edge = topo.edges[Math.floor(Math.random() * topo.edges.length)];
    return [
      {
        ts: now,
        edgeId: edge.id,
        fromMode: edge.from,
        toMode: edge.to,
        kind: "command",
        count: 1,
        latencyMs: null,
        caseId: null,
        demo: true,
      },
    ];
  }

  note(text: string) {
    this.errors.push(text);
    if (this.errors.length > 12) this.errors.shift();
  }

  lastError(): string {
    return this.errors.slice(-1)[0] ?? "";
  }
}

function message(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/**
 * WS 帧用 snake_case（与现有 HTTP 接口一致），这里归一化成前端内部形状，
 * 后端两种写法都能接上，不用前端跟着改。
 */
function num(raw: Record<string, unknown>, ...keys: string[]): number | null {
  for (const k of keys) {
    const v = raw[k];
    if (typeof v === "number" && Number.isFinite(v)) return v;
  }
  return null;
}

function str(raw: Record<string, unknown>, ...keys: string[]): string {
  for (const k of keys) {
    const v = raw[k];
    if (typeof v === "string") return v;
  }
  return "";
}

export function normalizeAgentItem(raw: unknown): AgentMetric | null {
  if (typeof raw !== "object" || raw === null) return null;
  const r = raw as Record<string, unknown>;
  const modeKey = str(r, "mode_key", "modeKey");
  if (!modeKey) return null;
  return {
    modeKey,
    agent: str(r, "agent") || modeKey.split(".")[0],
    mode: str(r, "mode") || (modeKey.split(".")[1] ?? ""),
    label: str(r, "label") || modeKey,
    order: str(r, "order"),
    lane: str(r, "lane"),
    dispatchTotal: num(r, "dispatch_total", "dispatchTotal"),
    ratePerMin: num(r, "rate_per_min", "ratePerMin"),
    avgMs: num(r, "avg_ms", "avgMs"),
    doneN: num(r, "done_n", "doneN") ?? 0,
    lateN: num(r, "late_n", "lateN") ?? 0,
    blockedN: num(r, "blocked_n", "blockedN") ?? 0,
    dlqTotal: num(r, "dlq_total", "dlqTotal") ?? 0,
    queueDepth: num(r, "queue_depth", "queueDepth"),
    unacked: num(r, "unacked"),
    consumers: num(r, "consumers"),
    depthSource: "live",
  };
}

export function normalizeFlowItem(raw: unknown): FlowItem | null {
  if (typeof raw !== "object" || raw === null) return null;
  const r = raw as Record<string, unknown>;
  const toMode = str(r, "to_mode", "toMode");
  const fromMode = str(r, "from_mode", "fromMode");
  if (!toMode || !fromMode) return null;
  const kindRaw = str(r, "kind") || "command";
  const kind: FlowItem["kind"] = kindRaw === "result" || kindRaw === "event" ? kindRaw : "command";
  return {
    ts: num(r, "ts") ?? Date.now(),
    edgeId: str(r, "edge_id", "edgeId"),
    fromMode,
    toMode,
    kind,
    count: num(r, "count") ?? 1,
    latencyMs: num(r, "latency_ms", "latencyMs"),
    caseId: (typeof r.case_id === "string" ? r.case_id : typeof r.caseId === "string" ? r.caseId : null),
    demo: false,
  };
}

/**
 * 实时通道（后端未实现，按 docs/bigscreen-api.md §2 的协议先接上）。
 * 连不上就退回轮询，并把状态如实标成 down / poll。
 */
export function connectLiveChannel(
  handlers: {
    onFlow: (items: FlowItem[]) => void;
    onAgents: (items: AgentMetric[]) => void;
    onState: (state: ConnState, detail: string) => void;
  },
): () => void {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const url = `${proto}//${location.host}/ws/bigscreen`;
  let ws: WebSocket | null = null;
  let closed = false;
  let retry: number | null = null;

  const open = () => {
    if (closed) return;
    handlers.onState("connecting", url);
    try {
      ws = new WebSocket(url);
    } catch (err) {
      handlers.onState("down", message(err));
      scheduleRetry();
      return;
    }
    ws.onopen = () => {
      handlers.onState("live", url);
      ws?.send(JSON.stringify({ type: "subscribe", topics: ["topology", "agent_metrics", "flow", "dlq"], interval_ms: 2000 }));
    };
    ws.onmessage = (ev) => {
      let msg: { type?: string; items?: unknown; agents?: unknown };
      try {
        msg = JSON.parse(String(ev.data)) as { type?: string; items?: unknown };
      } catch {
        return;
      }
      if (msg.type === "flow" && Array.isArray(msg.items)) {
        handlers.onFlow(msg.items.map(normalizeFlowItem).filter((x): x is FlowItem => x !== null));
      }
      if ((msg.type === "agent_metrics" || msg.type === "snapshot") && Array.isArray(msg.agents)) {
        const list = msg.agents.map(normalizeAgentItem).filter((x): x is AgentMetric => x !== null);
        if (list.length > 0) handlers.onAgents(list);
      }
      if (msg.type === "ping") ws?.send(JSON.stringify({ type: "pong" }));
    };
    ws.onerror = () => handlers.onState("down", `${url} 握手失败（接口未实现或 broker 侧未就绪）`);
    ws.onclose = () => {
      handlers.onState("down", `${url} 已关闭`);
      scheduleRetry();
    };
  };

  const scheduleRetry = () => {
    if (closed || retry !== null) return;
    retry = window.setTimeout(() => {
      retry = null;
      open();
    }, 8000);
  };

  open();
  return () => {
    closed = true;
    if (retry !== null) window.clearTimeout(retry);
    try {
      ws?.close();
    } catch {
      /* 已经关了 */
    }
  };
}
