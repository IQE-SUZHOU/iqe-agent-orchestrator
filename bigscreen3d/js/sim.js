/**
 * 模拟引擎：案件沿 12 办公室 DAG 流转。
 * 每个办公室：收件队列 → 处理（dur 秒）→ 发件 → 驿使沿马路投递到下一站收件队列。
 * 语义与生产 demo 对齐：闸门 rework 回炉 / reject 死信、毒消息 nack → ci.dlx → q.dlq。
 */
import {
  NODES, BY_ID, EDGES, PATHS, SCENARIOS, pickScenario,
  makePath, dlqPoints, WALK_SPEED, CASE_SIGNALS, CASE_JOBS,
} from "./data.js";

let UID = 0;
const uid = (p) => `${p}${(++UID).toString(36).padStart(4, "0")}`;
const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];

export class Sim {
  constructor(emit) {
    this.emit = emit;                 // (event) => void，HUD / 音效 / 场景脉冲共用
    this.speed = 1;
    this.spawnRate = 4;               // 件 / 分钟（模拟时间）
    this.scenarioMode = "mixed";
    this.running = true;
    this.reset();
  }

  reset() {
    this.clock = 0;
    this.spawnAcc = 0;
    this.nodes = Object.fromEntries(NODES.map((n) => [n.id, {
      id: n.id, inQueue: [], outCount: 0, processed: 0,
      status: "idle", progress: 0, current: null, recentEvents: [],
      taskId: null, dispatchId: null,
    }]));
    this.couriers = [];               // {id, path, dist, msg, kind: normal|dlq, target}
    this.cases = new Map();
    this.stats = { done: 0, dlq: 0, rejected: 0, spawned: 0, latencies: [], deliveries: [] };
    this.emit({ type: "reset" });
  }

  get flight() { return this.couriers.length; }
  get activeCases() { return this.cases.size; }
  get ratePerMin() {
    const cutoff = this.clock - 60;
    return this.stats.deliveries.filter((t) => t >= cutoff).length;
  }
  get avgLatency() {
    const l = this.stats.latencies;
    if (!l.length) return null;
    return l.reduce((s, v) => s + v, 0) / l.length;
  }

  /** 注入一件新案件（从 monitor 收件室进入） */
  inject(forcedScenario) {
    const scen = pickScenario(forcedScenario || this.scenarioMode);
    const caseId = uid("C-");
    const msg = {
      id: uid("M-"), caseId, scenario: scen, hop: 0, reworks: 0,
      signal: pick(CASE_SIGNALS), job: pick(CASE_JOBS), born: this.clock,
    };
    this.cases.set(caseId, msg);
    this.stats.spawned++;
    this.nodes.a1.inQueue.push(msg);
    this.pushEvent("spawn", "a1", `注入案件 ${caseId} · ${SCENARIOS[scen].name} · ${msg.signal}`, caseId);
    return msg;
  }

  /** 毒消息：信封非法，monitor 校验失败 → nack → 死信 */
  injectPoison() {
    const caseId = uid("X-");
    const msg = {
      id: uid("M-"), caseId, scenario: "poison", hop: 0, reworks: 0,
      signal: "envelope 缺 msg_type / stage 非法", job: "unknown-producer", born: this.clock,
    };
    this.nodes.a1.inQueue.push(msg);
    this.stats.spawned++;
    this.pushEvent("dlq", "a1", `毒消息 ${caseId} 入站 · 信封校验即将失败`, caseId);
    return msg;
  }

  pushEvent(type, nodeId, text, caseId) {
    const ev = { type, node: nodeId, text, caseId, t: this.clock, wall: new Date() };
    const st = this.nodes[nodeId];
    if (st) {
      st.recentEvents.unshift(ev);
      if (st.recentEvents.length > 24) st.recentEvents.pop();
    }
    this.emit(ev);
  }

  /** 处理完成后决定下一跳（可能多条，但本 DAG 每步单发） */
  nextHop(nodeId, msg) {
    const scen = SCENARIOS[msg.scenario];
    switch (nodeId) {
      case "a1":
        if (msg.scenario === "poison") return { dlq: true, reason: "信封非法 → nack(requeue=false)" };
        return { edge: "e1" };
      case "a2": return { edge: "e2" };
      case "a3": {
        const internal = scen.path === "internal";
        this.pushEvent("gate", nodeId, `闸门一 ${msg.caseId} · decision=${internal ? "internal" : "external"}`, msg.caseId);
        return { edge: internal ? "e3" : "e4" };
      }
      case "a4a": return { edge: "e5" };
      case "a5a": return { edge: "e6" };
      case "a6a": return this.gateVerdict(nodeId, msg, "闸门二", "rw1", "e7");
      case "a4b": return { edge: "e8" };
      case "a5b": {
        const reg = scen.regression;
        this.pushEvent("gate", nodeId, `回归判定 ${msg.caseId} · is_regression=${reg}`, msg.caseId);
        return { edge: reg ? "e9" : "e10" };
      }
      case "a6c": return { edge: "e11" };
      case "a7b": {
        if (scen.duplicate) this.pushEvent("warn", nodeId, `工单去重 ${msg.caseId} · linked_duplicate（已知问题库命中）`, msg.caseId);
        return { edge: "e12" };
      }
      case "a8b": return this.gateVerdict(nodeId, msg, "闸门三", "rw2", "e13");
      case "a9": return { done: true };
      default: return { done: true };
    }
  }

  gateVerdict(nodeId, msg, name, reworkEdge, approveEdge) {
    const scen = SCENARIOS[msg.scenario];
    const fail = Math.random() < scen.gateFail;
    if (!fail) {
      this.pushEvent("gate", nodeId, `${name} ${msg.caseId} · verdict=approve`, msg.caseId);
      return { edge: approveEdge };
    }
    if (msg.reworks < 1) {
      msg.reworks++;
      this.pushEvent("warn", nodeId, `${name} ${msg.caseId} · verdict=rework → 回炉重办（第 ${msg.reworks} 次）`, msg.caseId);
      return { edge: reworkEdge, rework: true };
    }
    this.pushEvent("dlq", nodeId, `${name} ${msg.caseId} · verdict=reject → 拒收归档`, msg.caseId);
    return { dlq: true, reason: "二次复核仍不通过 → reject" };
  }

  /** 发件：生成驿使沿路径投递 */
  dispatch(fromId, hop, msg) {
    if (hop.dlq) {
      const path = makePath(dlqPoints(fromId));
      this.couriers.push({ id: uid("K-"), path, dist: 0, msg, kind: "dlq", target: "dlq" });
      this.pushEvent("dlq", fromId, `${msg.caseId} 交死信驿使 · ${hop.reason}`, msg.caseId);
      return;
    }
    if (hop.done) {
      this.stats.done++;
      this.stats.latencies.push(this.clock - msg.born);
      if (this.stats.latencies.length > 40) this.stats.latencies.shift();
      this.cases.delete(msg.caseId);
      this.pushEvent("done", fromId, `案件 ${msg.caseId} 收口归档 · 端到端 ${(this.clock - msg.born).toFixed(1)}s`, msg.caseId);
      return;
    }
    const edge = EDGES.find((e) => e.id === hop.edge);
    const path = PATHS[hop.edge];
    this.couriers.push({ id: uid("K-"), path, dist: 0, msg, kind: hop.rework ? "rework" : "normal", target: edge.to });
    this.stats.deliveries.push(this.clock);
    if (this.stats.deliveries.length > 200) this.stats.deliveries.shift();
  }

  tick(dt) {
    if (!this.running) return;
    const step = dt * this.speed;
    this.clock += step;

    // 自动注入
    if (this.spawnRate > 0) {
      this.spawnAcc += step;
      const interval = 60 / this.spawnRate;
      while (this.spawnAcc >= interval) {
        this.spawnAcc -= interval;
        this.inject();
      }
    }

    // 办公室处理
    for (const n of NODES) {
      const st = this.nodes[n.id];
      if (st.status === "processing" && st.current) {
        st.progress += step / n.dur;
        if (st.progress >= 1) {
          const msg = st.current;
          st.current = null;
          st.taskId = null; st.dispatchId = null;
          st.progress = 0;
          st.status = "idle";
          st.processed++;
          st.outCount++;
          const hop = this.nextHop(n.id, msg);
          this.dispatch(n.id, hop, msg);
        }
      }
      if (st.status === "idle" && st.inQueue.length) {
        st.current = st.inQueue.shift();
        st.taskId = st.current.caseId;   // 演示模式：id 是本机造的，不是真 taskid
        st.dispatchId = null;
        st.status = "processing";
        st.progress = 0;
        this.pushEvent("process", n.id, `${n.label} 开始处理 ${st.current.caseId}`, st.current.caseId);
      }
    }

    // 驿使投递
    for (let i = this.couriers.length - 1; i >= 0; i--) {
      const c = this.couriers[i];
      c.dist += step * WALK_SPEED;
      if (c.dist >= c.path.len) {
        this.couriers.splice(i, 1);
        if (c.kind === "dlq") {
          this.stats.dlq++;
          this.cases.delete(c.msg.caseId);
          this.pushEvent("dlq", "a1", `${c.msg.caseId} 落入死信回收井 q.dlq`, c.msg.caseId);
          this.emit({ type: "dlq-arrive", node: "dlq", caseId: c.msg.caseId });
        } else {
          const target = this.nodes[c.target];
          target.inQueue.push(c.msg);
          c.msg.hop++;
          this.pushEvent("deliver", c.target, `${c.msg.caseId} 送达收件室 · 第 ${c.msg.hop} 跳`, c.msg.caseId);
          this.emit({ type: "arrive", node: c.target, caseId: c.msg.caseId, scenario: c.msg.scenario });
        }
      }
    }
  }
}