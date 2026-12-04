/**
 * HUD：左侧 12 办公室收发队列、右侧 KPI + 事件流、办公室详情抽屉、顶栏指标。
 * 只读 sim 快照，不持有业务状态。
 */
import { NODES, BY_ID, STATUS_TEXT, queueIn, queueOut } from "./data.js";

const EV_TAG = {
  spawn: "注入", deliver: "送达", process: "处理", gate: "闸门",
  warn: "回炉", dlq: "死信", done: "归档", reset: "重置",
  dispatch: "交件", result: "回传", source: "数据源", error: "接口",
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
        <div class="ar-sub">${n.agent}.${n.mode} · 已处理 <b class="ar-done">0</b></div>`;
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
      note.textContent = "读不到 broker 真值（不是 0）";
      return;
    }
    code.textContent =
      `${b.queue} · ready ${fmt(b.depth)} · unacked ${fmt(b.unacked)} · consumers ${fmt(b.consumers)}` +
      `\n回程 ${b.replyQueue} · ready ${fmt(b.replyDepth)} · consumers ${fmt(b.replyConsumers)}`;
    // 拆分后一 mode 两条队列，本来就该独占；仍报「共用」只可能是后端把多个 mode 指到了同一条
    note.textContent = b.shared
      ? `后端把 ${b.shared.join(" / ")} 指到同一条队列（bus-queues.json 要核对）`
      : "该 mode 独占此队列（q.agent.<stage>.<mode> / q.reply.<stage>.<mode>）";
  }

  /** 在办归属：只有一级 task（taskid 三段式）。第三段是 `_0`（单 job）或 16 位随机（多 job）；
   *  「批次」取 dispatch_task_id（前两段）。legacy 形状（ULID）没有批次段，如实写 legacy。 */
  paintIds(id) {
    const st = this.sim?.nodes?.[id];
    const row = $("drawer-task-row");
    const batch = $("drawer-batch");
    if (!row || !batch) return;
    const sid = st?.taskId ?? null;
    row.textContent = `任务 ${sid || "--（当前空闲）"}`;
    row.title = sid || "";
    const d = st?.dispatchId ?? null;
    batch.textContent = d ? `批次 …${d.slice(-16)}` : "批次 legacy";
    batch.title = d ? `dispatch_task_id ${d}` : "旧形状 id：没有下发批次段";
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
    if (label) label.textContent = state.realCounts ? "子任务总数" : "活跃子任务";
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
    $("tm-flight").title = live
      ? "本机正在渲染的驿使数：每一条都由后端 flow 帧触发（马路几何是本机的）"
      : "模拟引擎的在途驿使数（不是真数据）";
    $("tm-done").textContent = live ? fmt(sim.stats.done) : sim.stats.done;
    $("tm-done").title = live ? "Σ 12 个 mode 的 dispatch_total（后端真值，累计）" : "模拟引擎累计投递（不是真数据）";
    $("tm-dlq").textContent = live ? fmt(sim.stats.dlq) : sim.stats.dlq;
    $("tm-dlq").title = live ? "GET /api/bigscreen/snapshot → totals.dlq（后端真值，累计）" : "模拟引擎死信计数（不是真数据）";
    $("tm-fps").textContent = fps;
    $("clock").textContent = hhmmss(new Date());

    $("kpi-rate").textContent = live ? fmt(sim.ratePerMin) : sim.ratePerMin;
    $("kpi-rate").title = live
      ? "Σ agent_metrics.rate_per_min（后端 60 秒窗口真值；空闲时就是 0）"
      : "模拟引擎最近 60 秒的投递数";
    const lat = sim.avgLatency;
    $("kpi-latency").textContent = lat == null ? "--" : `${lat.toFixed(1)}s`;
    $("kpi-latency").title = live ? "后端 e2e_avg_ms（含样本数），null 时显示 --，不补 0" : "模拟引擎的端到端均值";
    // 任务数：旧后端没 totals.tasks → 显示「—」，不补 0（0 等于「一条任务都没有」）
    const tasks = live ? sim.totalTasks : null;
    $("kpi-tasks").textContent = live ? (tasks == null ? "—" : fmt(tasks)) : "—";
    $("kpi-tasks").title = live
      ? "GET /api/bigscreen/snapshot → totals.tasks（扫描按 pipeline 拆出的任务条数）"
      : "模拟引擎没有任务概念";
    $("kpi-cases").textContent = live ? fmt(sim.activeCases) : sim.activeCases;
    $("kpi-cases").title = live
      ? "GET /api/bigscreen/snapshot → totals.tasks（旧键 totals.cases 同值）：累计子任务数，不是「正在办」的数量"
      : "模拟引擎里未收口的子任务数";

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
        ? `${st.queue || queueIn(n)} · ready ${fmt(depth)} · unacked ${fmt(st.unacked)} · consumers ${fmt(st.consumers)} · 回程 ${fmt(st.replyDepth)} · 下发 ${fmt(st.dispatchTotal)} · 完成 ${fmt(st.doneN)} · 迟到 ${fmt(st.lateN)} · 阻塞 ${fmt(st.blockedN)}`
        : "模拟收发室（不是真数据）";
      r.done.textContent = live ? fmt(st.processed) : st.processed;
    }

    if (this.selected && !$("drawer").classList.contains("hidden")) {
      const st = sim.nodes[this.selected];
      const depth = live ? st.depth : st.inQueue.length;
      $("drawer-in-depth").textContent = depth == null ? "等待量读不到" : `${depth} 件等待${live ? "（broker 真值）" : ""}`;
      $("drawer-out-depth").textContent = `${fmt(st.outCount)} 件已发`;
      $("drawer-processed").textContent = live ? fmt(st.processed) : st.processed;
      this.paintIds(this.selected);
      // 后端 progress 恒 null（裁决 D6）：画面上的进度条是推算的，抽屉里必须说出来
      const estimated = live && st.status === "processing" && st.progressReal == null;
      $("drawer-status").textContent = `${STATUS_TEXT[st.status] || st.status}${estimated ? " · 进度无真值" : ""}`;
      this.paintBroker(this.selected);
    }
  }
}
