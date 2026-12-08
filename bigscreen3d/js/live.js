/**
 * 实时层：连本机后端的真接口（同源 `/api/*` + `WS /ws/bigscreen`），把真数据喂给同一套 HUD 与 3D 场景。
 *
 * 对外形状刻意与 `sim.js` 的 `Sim` 一致（`nodes` / `couriers` / `stats` / `flight` / `ratePerMin`
 * / `avgLatency` / `tick` / `reset`），所以 `scene.js` 与 `hud.js` 不需要为「真数据」另写一套渲染。
 *
 * 数据源四态（`onSource` 回调 → HUD 顶栏徽章），口径与后端裁决文档 §7 一致：
 *   live    实时接口 —— WS 连着且帧新鲜（< 6s）
 *   mirror  本机镜像 —— 接口断了，屏上保留最后一次真值（明确标出「多久前」）
 *   error   接口异常 —— 连不上且没有可用缓存，屏上不补 0
 *   （`sim` 演示模拟由 main.js 决定何时启用，徽章写「演示模拟」，本模块不会自己切到模拟）
 *
 * 不许装成真数据的三条硬规矩：
 *   1. 后端给 null 的字段（如 `progress`，见裁决 D6）不编造，只在抽屉里标「无真值」；
 *   2. 本层不生成任何案件：`inject` / `injectPoison` / `spawnRate` 在这里是**禁用**的；
 *   3. 驿使的**几何**（走哪条马路、走多快）是本机的装饰，**事件本身**（哪件 case 从谁到谁）来自后端 flow 帧。
 */

import {
  NODES, BY_ID, EDGES, PATHS, SCENARIOS, WORLD, queueIn, ports, dlqPoints, makePath, WALK_SPEED,
} from "./data.js";
import { isEn, t } from "./i18n.js";

const ORCH = "orchestrator"; // 保留字：result 帧的落点不是 agent
const DLQ_NODE = "q.dlq";    // 保留字：死信井（与后端常量同名）
// taskid 三段式（真源 orchestrator/src/iqe_orchestrator/common/ids.py）：
//   下发触发 id = task_<32位时间戳>_<16位随机>（不在 tasks 表占行）
//   单 job 的 task = 触发 id + "_0"；多 job 的 task = 触发 id + "_<另一个 16 位随机>"
const DISPATCH_ID_RE = /^task_[0-9]{32}_[0-9a-f]{16}$/;
const isDispatchId = (v) => typeof v === "string" && DISPATCH_ID_RE.test(v);

const API = {
  snapshot: "/api/bigscreen/snapshot",
  queues: "/api/bus/queues",
  modes: "/api/workflows/modes",
};

const FRESH_MS = 6000;      // 超过这个时长没收到帧 → 转「本机镜像」
const RECONNECT_MS = 8000;  // WS 断开后的重连间隔
const POLL_MS = 5000;       // WS 没开时，轮询快照的间隔
const COURIER_TTL_MS = 30000; // 驿使飞太久没落地（丢帧/时钟不同步）就收掉，别挂死

const MODE_TO_ID = Object.fromEntries(NODES.map((n) => [n.modeKey, n.id]));

/* 后端的首跳 from_mode 恒为 "orchestrator"（上一跳没有 mode 时），而 3D 里没有「编排层」这栋楼。
   所以入口驿使从街尾西侧画面外进来 —— 几何是本机的约定，事件本身（哪件 case 落到哪个收件室）来自后端 flow 帧。 */
const ORCH_ENTRY = { x: -74, z: 0 };

function entryPath(toId) {
  const n = BY_ID[toId];
  const p = ports(n).in;
  const laneZ = n.lane === "internal" ? WORLD.laneZ.north : WORLD.laneZ.south;
  return makePath([ORCH_ENTRY, { x: ORCH_ENTRY.x, y: 0, z: laneZ }, { x: p.x, y: 0, z: laneZ }, p]);
}

/** 驿使回巢：从发件室走到马路口就退场。编排层不是一栋楼，硬给它画个终点反而是编故事 */
function returnPath(fromId) {
  const n = BY_ID[fromId];
  const p = ports(n).out;
  const laneZ = n.lane === "internal" ? WORLD.laneZ.north : WORLD.laneZ.south;
  return makePath([p, { x: p.x, y: 0, z: laneZ }]);
}

/** 按 (from_mode → to_mode) 找几何路径；后端 edge_id 只做兜底 */
const EDGE_BY_MODE = new Map();
for (const e of EDGES) {
  const a = BY_ID[e.from], b = BY_ID[e.to];
  if (a && b) EDGE_BY_MODE.set(`${a.modeKey}→${b.modeKey}`, e);
}

/** flow 里的 outcome → 办公室状态灯（与后端 OUTCOME_TO_NODE 同名同值） */
const OUTCOME_TO_NODE = { ok: "idle", blocked: "blocked", retryable: "idle", expired: "error", dlq: "error" };

/** scenario_hint → 场景 key（照后端裁决文档 §7 给的映射表，不自创） */
function scenarioOf(hint, fromMode, outcome) {
  if (outcome === "dlq") return "poison";
  const h = String(hint ?? "").toLowerCase();
  if (/duplicate|known|noise|warming|insufficient/.test(h)) return "known";
  if (/infra|aborted|blocked_no_machine/.test(h)) return "infra";
  if (fromMode === "reviewer.gate1" && /internal/.test(h)) return "internal";
  return "external";
}

const nowMs = () => Date.now();
const num = (v, fallback = 0) => (typeof v === "number" && Number.isFinite(v) ? v : fallback);

export class Live {
  /**
   * @param emit (event) => void  与 Sim 同一个出口：HUD 日志 / 场景脉冲 / 音效
   */
  constructor(emit) {
    this.emit = emit;
    this.running = true;      // 只影响驿使动画，不影响数据接收
    this.speed = 1;           // 只影响驿使动画速度
    this.spawnRate = 0;       // 实时层不造案件：滑块写进来也不生效（main.js 会禁用滑块）
    this.scenarioMode = "live";
    this.onSource = null;     // (state) => void，state = {source, note, detail}
    this.isLive = true;       // HUD 靠它区分「真值」与「模拟值」，两者不能混着显示

    this.nodes = Object.fromEntries(NODES.map((n) => [n.id, {
      id: n.id,
      inQueue: [],            // 实时层不假装排队：等待量看 depth
      outCount: 0, processed: 0,
      status: "idle", progress: 0, progressReal: null, current: null, recentEvents: [],
      depth: null, unacked: null, consumers: null,
      // 后端给的队列现值名（拆分后一 mode 两条）：抽屉与左栏优先读这里，不再本地拼字符串
      queue: null, replyQueue: null, replyDepth: null, replyConsumers: null,
      dispatchTotal: null, doneN: null, lateN: null, blockedN: null, dlqTotal: null,
      avgMs: null, ratePerMin: null, startedAt: null, lastDecision: null,
      backendLabel: null, taskId: null, dispatchId: null,
    }]));
    this.couriers = [];
    this.stats = { done: 0, dlq: 0, rejected: 0, spawned: 0, latencies: [], deliveries: [] };

    this.source = "connecting";
    this.lastFrameAt = 0;
    this.lastError = "";
    this.everConnected = false;
    this.topologyVersion = "";
    this.topoDiff = [];           // 本机镜像与后端拓扑不一致的地方（要如实报出来）
    this.totals = null;           // snapshot.totals（真实累计）
    this.e2e = null;              // {avg_ms, n}
    this.workflow = null;         // snapshot.workflow：生效画布版本 + 节点流转（null=没有）
    // identity = snapshot.broker / GET /api/bus/queues 的 broker：这台机器读的是哪个 broker
    this.broker = { reachable: null, vhost: "", collectedAt: 0, identity: null };
    this.cycles = { flowMs: 1000, agentMetricsMs: 2000, pingMs: 15000 };
    this.agentCount = { got: 0, want: NODES.length };

    this._ws = null;
    this._seenFlow = new Set();
    this._seenProcess = new Set();
    this._courierSeq = 0;
    this._pollTimer = null;
    this._retryTimer = null;
    this._freshTimer = null;
    this._started = false;
  }

  /* ---------- 生命周期 ---------- */

  start() {
    if (this._started) return;
    this._started = true;
    this._checkTopology();
    this._pollSnapshot();
    this._openWs();
    this._freshTimer = setInterval(() => {
      if (this.source === "live" && nowMs() - this.lastFrameAt > FRESH_MS) {
        this._setSource("mirror", t("msg.staleFrame", { sec: ((nowMs() - this.lastFrameAt) / 1000).toFixed(0) }), t("msg.frameTimeout"));
      }
    }, 1000);
  }

  stop() {
    if (this._pollTimer) clearInterval(this._pollTimer);
    if (this._retryTimer) clearTimeout(this._retryTimer);
    if (this._freshTimer) clearInterval(this._freshTimer);
    try { this._ws?.close(); } catch { /* 已经断了 */ }
  }

  get connected() { return !!this._ws && this._ws.readyState === 1; }

  _openWs() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    let ws;
    try {
      // 同源：dev 由 vite 的 /ws 代理（ws:true）转发到 :8080，生产由同一个 orchestrator 直接接
      ws = new WebSocket(`${proto}//${location.host}${"/ws/bigscreen"}`);
    } catch (err) {
      this.lastError = String(err?.message ?? err);
      this._retry();
      return;
    }
    this._ws = ws;

    ws.onopen = () => {
      this.everConnected = true;
      this._send({ type: "subscribe", topics: ["topology", "agent_metrics", "flow", "node_status", "dlq"], interval_ms: 1000 });
      this._setSource("live", t("msg.wsConnected"), "");
      if (this._pollTimer) { clearInterval(this._pollTimer); this._pollTimer = null; }
    };
    ws.onmessage = (e) => {
      let frame;
      try { frame = JSON.parse(e.data); } catch { return; }
      this.lastFrameAt = nowMs();
      this._frame(frame);
      if (frame.type === "ping") this._send({ type: "pong" });
    };
    ws.onclose = () => {
      this._ws = null;
      if (this.source === "live") {
        this._setSource("mirror", t("msg.wsLost", { sec: ((nowMs() - this.lastFrameAt) / 1000).toFixed(0) }), t("msg.reconnecting"));
      }
      this._retry();
    };
    ws.onerror = () => {
      this.lastError = t("msg.wsFail");
      if (!this.everConnected) this._setSource("error", t("msg.apiDown"), t("msg.demoNoLive"));
    };
  }

  _retry() {
    if (this._retryTimer) clearTimeout(this._retryTimer);
    this._retryTimer = setTimeout(() => this._openWs(), RECONNECT_MS);
    if (!this._pollTimer) this._pollTimer = setInterval(() => this._pollSnapshot(), POLL_MS);
  }

  _send(obj) {
    if (!this.connected) return;
    try { this._ws.send(JSON.stringify(obj)); } catch { /* 发送失败由 onclose 兜底 */ }
  }

  /* ---------- 轮询兜底（WS 不通时仍然有真值） ---------- */

  async _pollSnapshot() {
    try {
      const r = await fetch(API.snapshot, { headers: { accept: "application/json" } });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      this.lastFrameAt = nowMs();
      this._snapshot(d);
      if (!this.connected) {
        this._setSource("mirror", t("msg.polling", { sec: POLL_MS / 1000 }), t("msg.wsNotConnected"));
      }
    } catch (err) {
      this.lastError = t("msg.snapshotFail", { err: err?.message ?? err });
      if (!this.everConnected) this._setSource("error", t("msg.apiUnreadable"), this.lastError);
    }
  }

  async _checkTopology() {
    // data.js 是后端拓扑的镜像；不一致必须说出来，不能默默按旧的画
    try {
      const r = await fetch(API.modes, { headers: { accept: "application/json" } });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      const nodes = d?.default_flow?.nodes ?? [];
      const flowEdges = d?.default_flow?.edges ?? [];
      const remote = new Map(nodes.map((n) => [n.mode, n]));
      const diff = [];
      for (const n of NODES) {
        const m = remote.get(n.modeKey);
        if (!m) { diff.push(t("msg.topoMissing", { mode: n.modeKey })); continue; }
        if (m.x !== n.x || m.y !== n.y) diff.push(t("msg.topoPos", { mode: n.modeKey, bx: m.x, by: m.y, lx: n.x, ly: n.y }));
      }
      for (const m of remote.keys()) if (!MODE_TO_ID[m]) diff.push(t("msg.topoExtra", { mode: m }));
      if (flowEdges.length && flowEdges.length !== EDGES.filter((e) => !e.rework).length) {
        diff.push(t("msg.topoEdges", { remote: flowEdges.length, local: EDGES.filter((e) => !e.rework).length }));
      }
      this.topoDiff = diff;
      if (diff.length) {
        this.pushEvent("source", "a1", t("msg.topoDiffEvent", { n: diff.length, first: diff[0] }), null);
        this._setSource(this.source, t("msg.topoDiffSource", { n: diff.length }), diff.slice(0, 3).join(isEn() ? "; " : "；"));
      }
    } catch (err) {
      this.lastError = t("msg.modesFail", { err: err?.message ?? err });
    }
  }

  /* ---------- 帧分发 ---------- */

  _frame(f) {
    switch (f.type) {
      case "snapshot": this._snapshot(f); break;
      case "agent_metrics": this._agents(f.agents); break;
      case "node_status": this._nodeStatus(f.items); break;
      case "flow": this._flow(f.items); break;
      case "dlq": this._dlq(f.items); break;
      case "subscribed":
        this.cycles = {
          flowMs: num(f.server_cycles?.flow_ms, 1000),
          agentMetricsMs: num(f.server_cycles?.agent_metrics_ms, 2000),
          pingMs: num(f.server_cycles?.ping_ms, 15000),
        };
        break;
      case "topology": break; // 拓扑用 GET /api/workflows/modes 校验，这里不重复消费
      case "error":
        this.lastError = `${f.code ?? "error"}: ${f.detail ?? ""}`;
        this.pushEvent("error", "a1", t("msg.backendRejected", { err: this.lastError }), null);
        break;
      default: break;
    }
  }

  _snapshot(s) {
    if (s.topology_version) this.topologyVersion = String(s.topology_version);
    if (s.broker_reachable != null) this.broker.reachable = !!s.broker_reachable;
    if (s.broker) this.broker.identity = s.broker;
    if (s.totals) {
      this.totals = s.totals;
      // 顶栏「死信」直接吃后端累计真值；「已投递」用 dispatch_total 之和（见 _agents），
      // 不吃 stage_runs——那是「执行记录数」，和「投递」不是一回事
      this.stats.dlq = num(s.totals.dlq, this.stats.dlq);
    }
    if (s.e2e_avg_ms != null) this.e2e = { avgMs: s.e2e_avg_ms, n: num(s.e2e_n, 0) };
    // 键恒在（后端恒发），null = 没有生效画布；旧后端没带这个键时保持原值不硬造
    if ("workflow" in s) this.workflow = s.workflow ?? null;
    if (Array.isArray(s.agents)) this._agents(s.agents);
  }

  _agents(agents) {
    if (!Array.isArray(agents)) return;
    this.agentCount.got = 0;
    let dispatchSum = 0;
    for (const a of agents) {
      const id = MODE_TO_ID[a.mode_key];
      if (!id) continue; // 后端有、本机没画的 mode：_checkTopology 已经报了
      const st = this.nodes[id];
      this.agentCount.got++;
      st.backendLabel = a.label ?? st.backendLabel;
      st.depth = a.queue_depth ?? null;
      st.unacked = a.unacked ?? null;
      st.consumers = a.consumers ?? null;
      st.queue = a.queue ?? st.queue;
      st.replyQueue = a.reply_queue ?? st.replyQueue;
      st.replyDepth = a.reply_depth ?? null;
      st.replyConsumers = a.reply_consumers ?? null;
      st.dispatchTotal = a.dispatch_total ?? null;
      st.doneN = a.done_n ?? null;
      st.lateN = a.late_n ?? null;
      st.blockedN = a.blocked_n ?? null;
      st.dlqTotal = a.dlq_total ?? null;
      st.avgMs = a.avg_ms ?? null;
      st.ratePerMin = a.rate_per_min ?? null;
      st.outCount = st.dispatchTotal ?? st.outCount;
      st.processed = st.doneN ?? st.processed;
      if (typeof st.dispatchTotal === "number") dispatchSum += st.dispatchTotal;
      if (st.status !== "processing") {
        st.status = a.status ?? "idle";
        st.progress = 0;
        st.progressReal = null;
      }
    }
    if (this.agentCount.got) this.stats.done = dispatchSum; // 「已投递」= 12 个 mode 的真实下发累计
  }

  _nodeStatus(items) {
    if (!Array.isArray(items)) return;
    for (const it of items) {
      const id = MODE_TO_ID[it.mode_key];
      if (!id) continue;
      const st = this.nodes[id];
      st.status = it.status ?? "idle";
      st.startedAt = it.started_at ?? null;
      // 容错读旧键：v2 帧里 task_id 就是这一行任务本身，dispatch_task_id 是它的下发批次；
      // 线上可能同时跑着没重启的旧进程（旧帧只有 task_id=父任务），所以旧键也照收。
      st.taskId = it.task_id ?? it.case_id ?? st.taskId;
      st.dispatchId = it.dispatch_task_id ?? (isDispatchId(it.task_id) ? it.task_id : st.dispatchId);
      st.lastDecision = it.last_decision ?? st.lastDecision;
      st.progressReal = it.progress ?? null; // 后端恒 null（裁决 D6）：不编造
      st.progress = this._estimateProgress(st);
      const sid = it.task_id ?? it.case_id ?? null;
      if (st.status === "processing" && sid && !this._seenProcess.has(`${it.mode_key}|${sid}`)) {
        this._seenProcess.add(`${it.mode_key}|${sid}`);
        if (this._seenProcess.size > 2000) this._seenProcess.clear();
        const tk = st.dispatchId;
        this.pushEvent("process", id, tk
          ? t("msg.processingBatch", { name: BY_ID[id].label, id: sid, tail: tk.slice(-16) })
          : t("msg.processingLegacy", { name: BY_ID[id].label, id: sid }), sid);
      }
    }
  }

  /** 后端不给 progress：这里只给「画面用的估计」，抽屉里明确写「无真值」 */
  _estimateProgress(st) {
    if (st.progressReal != null) return Math.max(0, Math.min(1, st.progressReal));
    if (st.status !== "processing") return 0;
    const avg = num(st.avgMs, 0);
    if (!st.startedAt || avg <= 0) return 0.08; // 有处理中但没有耗时素材：给个最小的可见值
    const elapsed = nowMs() - Number(st.startedAt);
    return Math.max(0.05, Math.min(0.95, elapsed / avg));
  }

  _flow(items) {
    if (!Array.isArray(items)) return;
    for (const it of items) {
      const sid = it.task_id ?? it.case_id ?? null;
      const key = `${it.ts}|${sid}|${it.kind}|${it.from_mode}|${it.to_mode}`;
      if (this._seenFlow.has(key)) continue;
      this._seenFlow.add(key);
      if (this._seenFlow.size > 3000) this._seenFlow.clear();

      const fromId = MODE_TO_ID[it.from_mode];
      const kind = it.kind ?? "command";
      const outcome = it.outcome ?? null;
      const scenario = scenarioOf(it.scenario_hint, it.from_mode, outcome);
      const latency = typeof it.latency_ms === "number" ? it.latency_ms : null;
      const caseId = sid ?? t("msg.noTaskId");

      if (kind === "command") {
        const toId = MODE_TO_ID[it.to_mode];
        if (!toId) {
          // 收件方都对不上 12 个 mode，就没法在街上画它：只留日志，不编位置
          this.pushEvent("dispatch", fromId ?? "a1", t("msg.dispatchUnknown", { id: caseId, from: it.from_mode, to: it.to_mode || "?" }), caseId);
          continue;
        }
        const fromOrch = it.from_mode === ORCH || !fromId;
        const edge = fromOrch ? null : (EDGE_BY_MODE.get(`${it.from_mode}→${it.to_mode}`) ?? EDGES.find((e) => e.id === it.edge_id));
        const path = edge ? PATHS[edge.id] : entryPath(toId);
        const tail = latency != null ? t("msg.hopLatency", { ms: Math.round(latency) }) : "";
        this._spawnCourier(path, { id: caseId, scenario }, edge?.rework ? "rework" : "normal", toId);
        const where = fromOrch ? t("msg.orchStation") : BY_ID[fromId].label;
        this.pushEvent(edge?.rework ? "warn" : "dispatch", toId,
          t("msg.dispatchLine", { id: caseId, from: where, to: BY_ID[toId].label, tag: edge?.tag ? ` · ${edge.tag}` : "", tail }), caseId);
        continue;
      }

      if (kind === "result") {
        // 驿使回巢：几何是本机的，事件是真的；to_mode="orchestrator" 没有边可画，只落状态与日志
        const light = OUTCOME_TO_NODE[outcome ?? "ok"] ?? "idle";
        if (fromId) {
          const st = this.nodes[fromId];
          st.status = light;
          st.lastDecision = outcome ?? st.lastDecision;
        }
        const label = outcome === "blocked" ? t("msg.replyBlocked") : outcome === "expired" ? t("msg.replyExpired") : outcome === "dlq" ? t("msg.replyDlq") : t("msg.replyOk");
        if (fromId && outcome !== "dlq") this._spawnCourier(returnPath(fromId), { id: caseId, scenario }, "return", null);
        this.pushEvent(fromId === "a9" ? "done" : "result", fromId ?? "a1",
          t("msg.replyLine", {
            id: caseId, name: BY_ID[fromId]?.label ?? it.from_mode, label,
            lat: latency != null ? ` · ${Math.round(latency)}ms` : "",
          }), caseId);
        continue;
      }

      if (kind === "event") {
        // 死信投递：驿使走高架弧进井
        if (fromId) {
          this._spawnCourier(makePath(dlqPoints(fromId)), { id: caseId, scenario: "poison" }, "dlq", "dlq");
        }
      }
    }
  }

  _dlq(items) {
    if (!Array.isArray(items)) return;
    for (const it of items) {
      const fromId = MODE_TO_ID[it.mode_key ?? ""] ?? NODES.find((n) => n.agent === it.stage)?.id ?? "a1";
      const sid = it.task_id ?? it.case_id ?? "?";
      this.pushEvent("dlq", fromId, t("msg.dlqEvent", { id: sid, stage: it.stage ?? "?", reason: it.reason ?? t("msg.reasonUnknown") }), sid);
      this.stats.dlq = num(it.total, this.stats.dlq + 1);
    }
  }

  _spawnCourier(path, msg, kind, target) {
    this.couriers.push({
      id: `L-${++this._courierSeq}`,
      path, dist: 0, msg, kind, target, bornAt: nowMs(),
    });
  }

  /* ---------- 与 Sim 同形的读取口 ---------- */

  get flight() { return this.couriers.length; }

  /** 顶栏「子任务总数」：数据源是 tasks 表；cases 是同值别名（旧 wire 键），留着兜底 */
  get activeCases() {
    return this.totals ? num(this.totals.tasks ?? this.totals.cases) : 0;
  }

  /** 顶栏「任务数」：一次扫描按 pipeline 拆出的 task 条数（tasks 表）。旧后端没这个键 → null，
   *  显示成「—」而不是 0：0 在屏幕上等于「一条任务都没有」，是假消息。 */
  get totalTasks() {
    if (!this.totals || this.totals.tasks == null) return null;
    return num(this.totals.tasks);
  }

  get ratePerMin() {
    let sum = 0, any = false;
    for (const n of NODES) {
      const v = this.nodes[n.id].ratePerMin;
      if (typeof v === "number") { sum += v; any = true; }
    }
    return any ? Math.round(sum * 10) / 10 : 0;
  }

  /** 平均端到端：后端 e2e_avg_ms（真实、含样本数），没有真值就返回 null 让 HUD 显示「--」 */
  get avgLatency() {
    if (!this.e2e || !this.e2e.avg_ms && !this.e2e.avgMs) return null;
    return (this.e2e.avgMs ?? this.e2e.avg_ms) / 1000;
  }

  get sourceState() {
    const age = this.lastFrameAt ? Math.round((nowMs() - this.lastFrameAt) / 1000) : null;
    const srcText = {
      live: t("src.live"), mirror: t("src.mirror"), error: t("src.error"), connecting: t("src.connecting"),
    }[this.source] ?? this.source;
    const real = this.source === "live" || this.source === "mirror";
    return {
      source: this.source,
      badge: srcText,
      realCounts: real,
      note: age == null ? "" : t("msg.age", { sec: age }),
      detail: [
        this.lastError || "",
        this.topoDiff.length ? t("msg.topoDiffDetail", { n: this.topoDiff.length, list: this.topoDiff.join(isEn() ? "; " : "；") }) : "",
        `agent ${this.agentCount.got}/${this.agentCount.want}`,
        this.totals
          ? t("msg.totals", { tasks: this.totals.tasks ?? "—", subs: this.totals.tasks ?? this.totals.cases, dlq: this.totals.dlq })
          : t("msg.noTotals"),
        t("msg.topologyVersion", { v: this.topologyVersion || t("msg.topologyUnknown") }),
        this._brokerLine(),
      ].filter(Boolean).join("\n"),
    };
  }

  _setSource(source, note, detail) {
    this.source = source;
    this.onSource?.({ ...this.sourceState, note: note ?? this.sourceState.note, detail: detail || this.sourceState.detail });
  }

  /* ---------- 主循环里被调（与 Sim.tick 同位） ---------- */

  tick(dt) {
    if (!this.running) return;
    const step = dt * this.speed;
    const speed = WALK_SPEED;
    for (let i = this.couriers.length - 1; i >= 0; i--) {
      const c = this.couriers[i];
      c.dist += step * speed;
      const stale = nowMs() - c.bornAt > COURIER_TTL_MS;
      if (c.dist >= c.path.len || stale) {
        this.couriers.splice(i, 1);
        if (stale) continue; // 超时收掉：不给收件室打脉冲，免得把「没落地」演成「送到了」
        if (c.kind === "dlq") {
          this.emit({ type: "dlq-arrive", node: "dlq", caseId: c.msg.id });
          this.pushEvent("dlq", "a1", t("msg.dlqWell", { id: c.msg.id }), c.msg.id);
        } else if (c.kind === "return") {
          // 回巢驿使走到马路口就退场：不给收件室打脉冲，那会演成「送到了别的办公室」
        } else {
          const target = this.nodes[c.target];
          if (target) target.inQueue.push(c.msg);
          this.pushEvent("deliver", c.target, t("msg.deliverReal", { id: c.msg.id }), c.msg.id);
          this.emit({ type: "arrive", node: c.target, caseId: c.msg.id, scenario: c.msg.scenario });
        }
      }
    }
  }

  /** 只清本机动画与事件流；后端的累计计数不受影响（这一点必须写进日志，别让人以为清的是系统） */
  reset() {
    this.couriers = [];
    this._seenFlow.clear();
    this._seenProcess.clear();
    for (const n of NODES) { const st = this.nodes[n.id]; st.recentEvents = []; st.inQueue = []; }
    this.emit({ type: "reset" });
    this.pushEvent("source", "a1", t("msg.resetDone"), null);
  }

  pushEvent(type, nodeId, text, caseId) {
    const ev = { type, node: nodeId, text, caseId, t: nowMs(), wall: new Date() };
    const st = this.nodes[nodeId];
    if (st) {
      st.recentEvents.unshift(ev);
      if (st.recentEvents.length > 24) st.recentEvents.pop();
    }
    this.emit(ev);
  }

  /* ---------- 控制台的注入入口：实时层一律拒绝 ---------- */

  inject() {
    this.pushEvent("error", "a1", t("msg.noInjectLive"), null);
    return null;
  }

  injectPoison() {
    this.pushEvent("error", "a1", t("msg.noPoisonLive"), null);
    return null;
  }

  /** 「读的是哪个 broker」：两台大屏数字不同，先比这一行（节点名是硬身份，IP 可能是 port-forward） */
  _brokerLine() {
    if (this.broker.reachable == null) return t("msg.brokerUnknown");
    if (!this.broker.reachable) return t("msg.brokerUnreachable");
    const id = this.broker.identity || {};
    const c = id.counts || {};
    const bits = [id.node || id.mgmt_url || t("msg.brokerIdentityUnknown")];
    // 账号只有 management 标签时读不到 /api/nodes，后端会退到 cluster_name 顶节点名 —— 这句得让人看见
    if (id.identity_source === "cluster_name") bits.push(t("msg.brokerCluster"));
    if (id.same_host_as_amqp === false) bits.push(t("msg.brokerHostWarn"));
    if (c.total != null) bits.push(t("msg.brokerQueues", { expected: c.expected ?? "?", total: c.expected_total ?? "?", n: c.total }));
    if (c.unexpected?.length) bits.push(t("msg.brokerStale", { n: c.unexpected.length }));
    if (c.consistency && c.consistency !== "ok") bits.push(t("msg.brokerConsistency", { value: c.consistency }));
    return bits.join(" · ");
  }

  /** HUD 抽屉要用的真实队列信息 */
  brokerOf(nodeId) {
    const st = this.nodes[nodeId];
    if (!st) return null;
    // 队列名以后端现值为准（拆分后一 mode 一条），拼出来的只在后端没给时兜底
    const q = st.queue || queueIn(BY_ID[nodeId]);
    const shared = NODES.filter((n) => (this.nodes[n.id].queue || queueIn(n)) === q).map((n) => n.modeKey);
    return {
      queue: q,
      replyQueue: st.replyQueue || queueOut(BY_ID[nodeId]),
      depth: st.depth,
      unacked: st.unacked,
      consumers: st.consumers,
      replyDepth: st.replyDepth,
      replyConsumers: st.replyConsumers,
      shared: shared.length > 1 ? shared : null,
    };
  }
}
