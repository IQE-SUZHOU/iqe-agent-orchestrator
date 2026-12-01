/**
 * HUD：左侧 12 办公室收发队列、右侧 KPI + 事件流、办公室详情抽屉、顶栏指标。
 * 只读 sim 快照，不持有业务状态。
 */
import { NODES, BY_ID, STATUS_TEXT, queueIn, queueOut } from "./data.js";

const EV_TAG = {
  spawn: "注入", deliver: "送达", process: "处理", gate: "闸门",
  warn: "回炉", dlq: "死信", done: "归档", reset: "重置",
};
const EV_CLASS = {
  spawn: "spawn", deliver: "deliver", process: "process", gate: "gate",
  warn: "warn", dlq: "dlq", done: "gate",
};
const $ = (id) => document.getElementById(id);
const hhmmss = (d) => d.toTimeString().slice(0, 8);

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
    $("drawer-qin").textContent = queueIn(n);
    $("drawer-qout").textContent = queueOut(n);
    $("drawer-mode").textContent = n.mode;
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

  closeDrawer() {
    $("drawer").classList.add("hidden");
    this.setSelected(null);
  }

  update(sim, fps) {
    this.sim = sim;
    $("tm-flight").textContent = sim.flight;
    $("tm-done").textContent = sim.stats.done;
    $("tm-dlq").textContent = sim.stats.dlq;
    $("tm-fps").textContent = fps;
    $("clock").textContent = hhmmss(new Date());
    $("kpi-rate").textContent = sim.ratePerMin;
    const lat = sim.avgLatency;
    $("kpi-latency").textContent = lat == null ? "--" : `${lat.toFixed(1)}s`;
    $("kpi-cases").textContent = sim.activeCases;

    for (const n of NODES) {
      const st = sim.nodes[n.id];
      const r = this.rows.get(n.id);
      const depth = st.inQueue.length;
      r.status.className = `ar-status ${st.status === "idle" ? "" : st.status}`;
      r.inBar.style.width = `${Math.min(100, (depth / 8) * 100)}%`;
      r.outBar.style.width = `${Math.min(100, (st.outCount / 24) * 100)}%`;
      r.num.textContent = `${depth} / ${st.outCount}`;
      r.done.textContent = st.processed;
    }

    if (this.selected && !$("drawer").classList.contains("hidden")) {
      const st = sim.nodes[this.selected];
      $("drawer-in-depth").textContent = `${st.inQueue.length} 件等待`;
      $("drawer-out-depth").textContent = `${st.outCount} 件已发`;
      $("drawer-processed").textContent = st.processed;
      $("drawer-status").textContent = STATUS_TEXT[st.status] || st.status;
    }
  }
}