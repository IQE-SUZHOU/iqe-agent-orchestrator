/**
 * HUD：左侧 12 办公室收发队列、右侧 KPI + 事件流、办公室详情抽屉、顶栏指标。
 * 只读 sim 快照，不持有业务状态。
 */
import { NODES, BY_ID, STATUS_TEXT, queueIn, queueOut } from "./data.js";
import { t } from "./i18n.js";

const EV_TAG = {
  spawn: t("ev.spawn"), deliver: t("ev.deliver"), process: t("ev.process"), gate: t("ev.gate"),
  warn: t("ev.warn"), dlq: t("ev.dlq"), done: t("ev.done"), reset: t("ev.reset"),
  dispatch: t("ev.dispatch"), result: t("ev.result"), source: t("ev.source"), error: t("ev.error"),
};
const EV_CLASS = {
  spawn: "spawn", deliver: "deliver", process: "process", gate: "gate",
  warn: "warn", dlq: "dlq", done: "gate",
  dispatch: "deliver", result: "deliver", error: "warn",
};
const $ = (id) => document.getElementById(id);
const hhmmss = (d) => d.toTimeString().slice(0, 8);
// 后端给 null 的字段一律显示「—」，不补 0：补 0 会把「读不到」演成「真的是 0」
const fmt = (v) => (v == null ? "—" : v);

export class Hud {
  constructor(onSelect) {
    this.onSelect = onSelect;
    this.selected = null;
    this.rows = new Map();
    this.evCount = 0;
    const list = $("agent-list");
    for (const n of NODES) {
      const row = document.createElement("div");
      row.className = "agent-row";
      row.dataset.id = n.id;
      row.innerHTML = `
        <div class="ar-top">
          <span class="ar-order">${n.order}</span>
          <span class="ar-name">${n.label}</span>
          <span class="ar-status"></span>
        </div>
        <div class="ar-bars">
          <div class="ar-bar in"><i></i></div>
          <div class="ar-bar out"><i></i></div>
          <span class="ar-num">0 / 0</span>
        </div>
        <div class="ar-sub">${n.agent}.${n.mode} · ${t("rail.processed")} <b class="ar-done">0</b></div>`;
      row.addEventListener("click", () => this.onSelect(n.id));
      list.appendChild(row);
      this.rows.set(n.id, {
        row,
        status: row.querySelector(".ar-status"),
        inBar: row.querySelector(".ar-bar.in i"),
        outBar: row.querySelector(".ar-bar.out i"),
        num: row.querySelector(".ar-num"),
        done: row.querySelector(".ar-done"),
      });
    }
    $("btn-drawer-close").addEventListener("click", () => this.closeDrawer());
  }

  setSelected(id) {
    this.selected = id;
    for (const [nid, r] of this.rows) r.row.classList.toggle("selected", nid === id);
  }

  log(ev) {
    if (ev.type === "reset") {
      $("event-log").innerHTML = "";
      $("drawer-events").innerHTML = "";
      return;
    }
    if (!EV_TAG[ev.type]) return; // arrive / dlq-arrive 等场景内部事件不进日志
    const tag = EV_TAG[ev.type] || ev.type;
    const cls = EV_CLASS[ev.type] || "";
    const html = `<time>${hhmmss(ev.wall)}</time><b>${tag}</b>${ev.text}`;
    const div = document.createElement("div");
    div.className = `ev ${cls}`;
    div.innerHTML = html;
    const log = $("event-log");
    log.prepend(div);
    while (log.children.length > 60) log.lastChild.remove();
    if (this.selected && ev.node === this.selected) {
      const dl = $("drawer-events");
      const d2 = div.cloneNode(true);
      dl.prepend(d2);
      while (dl.children.length > 24) dl.lastChild.remove();
    }
  }

  openDrawer(id) {
    const n = BY_ID[id];
    this.setSelected(id);
    $("drawer-title").textContent = `${n.order} · ${n.label}`;
    $("drawer-sub").textContent = `${n.agent}.${n.mode} · ${n.modeKey}`;
    // 队列名优先用后端现值（snapshot.agents[].queue / reply_queue），拼出来的只兜底：
    // 拆分后一个 mode 一条收队列 + 一条回程队列，名字变了也不该回来改这份镜像
    const bs0 = this.sim?.brokerOf?.(id);
    $("drawer-qin").textContent = bs0?.queue || queueIn(n);
    $("drawer-qout").textContent = bs0?.replyQueue || queueOut(n);
    $("drawer-mode").textContent = n.mode;
    this.paintIds(id);
    this.paintBroker(id);
    $("drawer-events").innerHTML = "";
    const st = this.sim?.nodes[id];
    if (st) for (const ev of [...st.recentEvents].reverse()) {
      const div = document.createElement("div");
      div.className = `ev ${EV_CLASS[ev.type] || ""}`;
      div.innerHTML = `<time>${hhmmss(ev.wall)}</time><b>${EV_TAG[ev.type] || ev.type}</b>${ev.text}`;
      $("drawer-events").prepend(div);
    }
    $("drawer").classList.remove("hidden");
  }

  /** 抽屉里的 broker 真值：队列名 + ready / unacked / consumers，共用队列必须说明白 */
  paintBroker(id) {
    const n = BY_ID[id];
    const code = $("drawer-broker");
    const note = $("drawer-broker-note");
    if (!code || !note) return;
    const b = this.sim?.brokerOf?.(id);
    if (!b || b.depth == null) {
      code.textContent = `${b?.queue || queueIn(n)} · ready ${fmt(b?.depth)} · unacked ${fmt(b?.unacked)} · consumers ${fmt(b?.consumers)}`;
      note.textContent = t("drawer.brokerUnreadable");
      return;
    }
    code.textContent =
      `${b.queue} · ready ${fmt(b.depth)} · unacked ${fmt(b.unacked)} · consumers ${fmt(b.consumers)}` +
      `\n${t("drawer.replyLine", { queue: b.replyQueue, ready: fmt(b.replyDepth), consumers: fmt(b.replyConsumers) })}`;
    // 拆分后一 mode 两条队列，本来就该独占；仍报「共用」只可能是后端把多个 mode 指到了同一条
    note.textContent = b.shared
      ? t("drawer.brokerShared", { modes: b.shared.join(" / ") })
      : t("drawer.brokerExclusive");
  }

  /** 在办归属：只有一级 task（taskid 三段式）。第三段是 `_0`（单 job）或 16 位随机（多 job）；
   *  「批次」取 dispatch_task_id（前两段）。legacy 形状（ULID）没有批次段，如实写 legacy。 */
  paintIds(id) {
    const st = this.sim?.nodes?.[id];
    const row = $("drawer-task-row");
    const batch = $("drawer-batch");
    if (!row || !batch) return;
    const sid = st?.taskId ?? null;
    row.textContent = sid ? t("drawer.task", { id: sid }) : t("drawer.idle");
    row.title = sid || "";
    const d = st?.dispatchId ?? null;
    batch.textContent = d ? t("drawer.batchTail", { tail: d.slice(-16) }) : t("drawer.batch");
    batch.title = d ? `dispatch_task_id ${d}` : t("drawer.legacyId");
  }

  /** 数据源徽章四态：实时接口 / 本机镜像 / 接口异常 / 演示模拟 */
  setSource(state) {
    const badge = $("src-badge");
    badge.textContent = state.badge;
    badge.className = `src-badge ${state.source === "live" ? "live" : "warn"}`;
    badge.title = state.detail || "";
    const note = $("src-note");
    if (note) { note.textContent = state.note || ""; note.title = state.detail || ""; }
    const label = $("kpi-cases-k");
    // 口径换过：这一格现在是 tasks 表的行数（一次 task 会拆出多个子任务），
    // 叫「案件」是把重构前的名字留在屏幕上，会让人拿它当 task 数看
    if (label) label.textContent = t(state.realCounts ? "side.subtaskTotal" : "side.activeSubtasks");
  }

  closeDrawer() {
    $("drawer").classList.add("hidden");
    this.setSelected(null);
  }

  update(sim, fps) {
    this.sim = sim;
    const live = !!sim.isLive; // 真值与模拟值的显示口径不同，不能混着标

    const flight = sim.flight;
    $("tm-flight").textContent = flight;
    $("tm-flight").title = t(live ? "tip.flightLive" : "tip.flightSim");
    $("tm-done").textContent = live ? fmt(sim.stats.done) : sim.stats.done;
    $("tm-done").title = t(live ? "tip.doneLive" : "tip.doneSim");
    $("tm-dlq").textContent = live ? fmt(sim.stats.dlq) : sim.stats.dlq;
    $("tm-dlq").title = t(live ? "tip.dlqLive" : "tip.dlqSim");
    $("tm-fps").textContent = fps;
    $("clock").textContent = hhmmss(new Date());

    $("kpi-rate").textContent = live ? fmt(sim.ratePerMin) : sim.ratePerMin;
    $("kpi-rate").title = t(live ? "tip.rateLive" : "tip.rateSim");
    const lat = sim.avgLatency;
    $("kpi-latency").textContent = lat == null ? "--" : `${lat.toFixed(1)}s`;
    $("kpi-latency").title = t(live ? "tip.latencyLive" : "tip.latencySim");
    // 任务数：旧后端没 totals.tasks → 显示「—」，不补 0（0 等于「一条任务都没有」）
    const tasks = live ? sim.totalTasks : null;
    $("kpi-tasks").textContent = live ? (tasks == null ? "—" : fmt(tasks)) : "—";
    $("kpi-tasks").title = t(live ? "tip.tasksLive" : "tip.tasksSim");
    $("kpi-cases").textContent = live ? fmt(sim.activeCases) : sim.activeCases;
    $("kpi-cases").title = t(live ? "tip.casesLive" : "tip.casesSim");

    this._canvas(sim);

    // 仪表条的分母跟着真实量程走：后端累计值很大，固定 /24 会让所有条常年顶满
    const depths = NODES.map((n) => { const d = live ? sim.nodes[n.id].depth : sim.nodes[n.id].inQueue.length; return d == null ? 0 : d; });
    const outs = NODES.map((n) => sim.nodes[n.id].outCount || 0);
    const maxDepth = Math.max(8, ...depths);
    const maxOut = Math.max(24, ...outs);

    for (const n of NODES) {
      const st = sim.nodes[n.id];
      const r = this.rows.get(n.id);
      const depth = live ? st.depth : st.inQueue.length;
      r.status.className = `ar-status ${st.status === "idle" ? "" : st.status}`;
      r.inBar.style.width = `${Math.min(100, ((depth ?? 0) / maxDepth) * 100)}%`;
      r.outBar.style.width = `${Math.min(100, ((st.outCount ?? 0) / maxOut) * 100)}%`;
      r.num.textContent = depth == null ? "— / —" : `${depth} / ${fmt(st.outCount)}`;
      r.num.title = live
        ? t("tip.numLive", {
            queue: st.queue || queueIn(n), ready: fmt(depth), unacked: fmt(st.unacked), consumers: fmt(st.consumers),
            reply: fmt(st.replyDepth), dispatch: fmt(st.dispatchTotal), done: fmt(st.doneN), late: fmt(st.lateN), blocked: fmt(st.blockedN),
          })
        : t("tip.numSim");
      r.done.textContent = live ? fmt(st.processed) : st.processed;
    }

    if (this.selected && !$("drawer").classList.contains("hidden")) {
      const st = sim.nodes[this.selected];
      const depth = live ? st.depth : st.inQueue.length;
      $("drawer-in-depth").textContent = depth == null
        ? t("drawer.waitingUnknown")
        : t(live ? "drawer.waitingLive" : "drawer.waiting", { n: depth });
      $("drawer-out-depth").textContent = t("drawer.sent", { n: fmt(st.outCount) });
      $("drawer-processed").textContent = live ? fmt(st.processed) : st.processed;
      this.paintIds(this.selected);
      // 后端 progress 恒 null（裁决 D6）：画面上的进度条是推算的，抽屉里必须说出来
      const estimated = live && st.status === "processing" && st.progressReal == null;
      $("drawer-status").textContent = `${STATUS_TEXT[st.status] || st.status}${estimated ? t("drawer.progressNoTruth") : ""}`;
      this.paintBroker(this.selected);
    }
  }

  /**
   * 画布联动（doc 03）：生效发布版本的 DAG 缩略 + 每节点近 24h 流转徽标。
   * sim.workflow = snapshot.workflow（null = 没有生效画布，面板隐藏，不硬造）。
   * update() 每帧都调：内容签名没变就不重建 SVG。
   */
  _canvas(sim) {
    const panel = $("canvas-panel");
    const wf = sim.workflow;
    if (!wf || !Array.isArray(wf.nodes) || !wf.nodes.length) {
      panel.classList.add("hidden");
      this._canvasSig = "";
      return;
    }
    const sig = JSON.stringify([
      wf.version, wf.sha, wf.takeover, wf.running_tasks,
      wf.nodes.map((n) => [n.id, n.done24, n.blocked24, n.late24, n.inflight]),
      wf.edges.map((e) => [e.from, e.to, e.kind]),
    ]);
    if (sig === this._canvasSig) return;
    this._canvasSig = sig;

    panel.classList.remove("hidden");
    const stamp = wf.takeover === false ? t("canvas.off", { v: wf.version }) : t("canvas.watermark", { v: wf.version });
    $("canvas-watermark").textContent = `${stamp} · ${t("canvas.running", { n: wf.running_tasks ?? 0 })}`;

    const svg = $("canvas-map");
    const NS = "http://www.w3.org/2000/svg";
    svg.replaceChildren();
    const W = 150;
    const H = 46;
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    const byId = new Map();
    for (const n of wf.nodes) {
      const x = Number(n.x) || 0;
      const y = Number(n.y) || 0;
      byId.set(String(n.id), { ...n, x, y });
      minX = Math.min(minX, x);
      minY = Math.min(minY, y);
      maxX = Math.max(maxX, x + W);
      maxY = Math.max(maxY, y + H);
    }
    if (!Number.isFinite(minX)) return;
    svg.setAttribute("viewBox", `${minX - 24} ${minY - 20} ${maxX - minX + 48} ${maxY - minY + 40}`);

    const cy = (n) => n.y + H / 2;
    // 先画线再画节点：节点盖住线头，缩略图才干净
    for (const e of wf.edges || []) {
      const a = byId.get(String(e.from));
      const b = byId.get(String(e.to));
      if (!a || !b) continue;
      const line = document.createElementNS(NS, "line");
      line.setAttribute("x1", a.x + W);
      line.setAttribute("y1", cy(a));
      line.setAttribute("x2", b.x);
      line.setAttribute("y2", cy(b));
      line.setAttribute("class", `ce ${e.kind === "jump" ? "jump" : "fwd"}`);
      svg.appendChild(line);
    }
    for (const n of byId.values()) {
      const state = n.blocked24 > 0 ? "blocked" : n.inflight > 0 ? "run" : n.done24 > 0 ? "done" : "idle";
      const g = document.createElementNS(NS, "g");
      g.setAttribute("class", `cn ${state}`);
      const title = document.createElementNS(NS, "title");
      title.textContent = `${n.mode} · done ${n.done24} · blocked ${n.blocked24} · run ${n.inflight} · avg ${fmt(n.avg_ms)}ms`;
      g.appendChild(title);
      const rect = document.createElementNS(NS, "rect");
      rect.setAttribute("x", n.x);
      rect.setAttribute("y", n.y);
      rect.setAttribute("width", W);
      rect.setAttribute("height", H);
      rect.setAttribute("rx", 8);
      g.appendChild(rect);
      const label = document.createElementNS(NS, "text");
      label.setAttribute("x", n.x + 8);
      label.setAttribute("y", n.y + 19);
      label.setAttribute("class", "cn-label");
      label.textContent = String(n.mode || n.id).split(".").slice(-1)[0];
      g.appendChild(label);
      const badges = document.createElementNS(NS, "text");
      badges.setAttribute("x", n.x + 8);
      badges.setAttribute("y", n.y + 37);
      badges.setAttribute("class", "cn-badges");
      badges.textContent = [
        n.done24 ? `✓${n.done24}` : "",
        n.blocked24 ? `✕${n.blocked24}` : "",
        n.inflight ? `▶${n.inflight}` : "",
      ].filter(Boolean).join("  ") || "·";
      g.appendChild(badges);
      svg.appendChild(g);
    }
  }
}
