/**
 * live.js 的离线契约自测：把后端会发的帧形状喂进解析层，检查「有没有按契约解读」。
 *
 * 它证明什么：flow / agent_metrics / node_status / dlq / snapshot 各类帧的解析、映射、去重、
 * 以及「后端没给真值的字段不许编造」这几条规矩。
 * 它不证明什么：环境里到底有没有数据 —— 那要在浏览器里看 #src-badge 是不是「实时接口」，
 * 判据是 GET /api/bigscreen/snapshot 与 WS /ws/bigscreen 的真回话。
 *
 * 帧形状取自后端 bigscreen_hub.py / bigscreen.py 与
 * bigscreen-bg-worktree/docs/architecture/11-3D大屏后端接口实现与差异裁决.md §5.4。
 * 跑法： make bs3d-live   （或 node bigscreen3d/tests/live_frames.test.mjs）
 */

let wsInstance = null;
class FakeWS {
  constructor(url) {
    this.url = url;
    this.readyState = 1;
    this.sent = [];
    setTimeout(() => this.onopen?.(), 0);
    wsInstance = this;
  }
  send(s) { this.sent.push(JSON.parse(s)); }
  close() { this.readyState = 3; }
}
globalThis.WebSocket = FakeWS;
globalThis.location = { protocol: "http:", host: "127.0.0.1:5173" };

/* 与 data.js 镜像一致的拓扑：12 mode / 13 边（GET /api/workflows/modes 的实测形状） */
const MODES = {
  default_flow: {
    nodes: [
      ["a1", "monitor.scan", 40, 270], ["a2", "triage.classify", 300, 270], ["a3", "reviewer.gate1", 560, 270],
      ["a4a", "remediation.fix", 820, 60], ["a5a", "reproduction.verify", 1080, 60], ["a6a", "reviewer.gate2", 1340, 60],
      ["a4b", "reproduction.evidence", 820, 480], ["a5b", "regression.check", 1080, 480], ["a6c", "regression.bisect", 1340, 480],
      ["a7b", "ticketing.create", 1600, 480], ["a8b", "reviewer.gate3", 1860, 480], ["a9", "reporting.subtask", 2160, 270],
    ].map(([id, mode, x, y]) => ({ id, mode, x, y })),
    edges: Array.from({ length: 13 }, (_, i) => ({ id: `e${i + 1}` })),
  },
};
const SNAPSHOT = {
  type: "snapshot", topology_version: "2026.11.30.031104", broker_reachable: true,
  totals: { cases: 1238, stage_runs: 6528, plans: 1201, evidence: 12084, dlq: 57 },
  e2e_avg_ms: 2458, e2e_n: 1143, agents: [],
};

let modesPayload = MODES;
globalThis.fetch = async (url) => ({
  ok: true, status: 200,
  json: async () => (url.includes("/api/workflows/modes") ? modesPayload
    : url.includes("/api/bus/queues") ? { queues: [] } : SNAPSHOT),
});

const { Live } = await import("../js/live.js");

const events = [];
const live = new Live((ev) => events.push(ev));
live.start();
await new Promise((r) => setTimeout(r, 40));
const dlqFromSnapshot = live.stats.dlq; // 只吃 snapshot.totals.dlq 的那一刻
const topoFromMirror = live.topoDiff.length; // 本机镜像与后端拓扑此刻应当一致

const push = (frame) => wsInstance.onmessage({ data: JSON.stringify(frame) });

push({ type: "subscribed", topics: ["flow", "agent_metrics"], server_cycles: { flow_ms: 1000, agent_metrics_ms: 2000, ping_ms: 15000 } });
push({ type: "agent_metrics", agents: [
  { mode_key: "monitor.scan", label: "扫描监视", queue_depth: 4, unacked: 0, consumers: 0, dispatch_total: 137, done_n: 647, blocked_n: 26, late_n: 1, avg_ms: 2400, rate_per_min: 1.2, status: "idle", progress: null },
  { mode_key: "triage.classify", queue_depth: 1, unacked: 2, consumers: 0, dispatch_total: 241, done_n: 1337, avg_ms: 900, rate_per_min: 0.6, status: "idle", progress: null },
  { mode_key: "reviewer.gate2", queue_depth: 0, dispatch_total: 27, done_n: 1368, status: "idle", progress: null },
  { mode_key: "reporting.subtask", queue_depth: 0, dispatch_total: 94, done_n: 1083, status: "idle", progress: null },
  { mode_key: "mode.backend_has_but_we_do_not_draw", queue_depth: 9, status: "idle", progress: null },
] });
push({ type: "node_status", items: [{ mode_key: "monitor.scan", status: "processing", case_id: "CASE-9001", started_at: Date.now() - 800, progress: null }] });
push({ type: "flow", items: [
  { ts: 1, edge_id: "", from_mode: "orchestrator", to_mode: "monitor.scan", kind: "command", case_id: "CASE-9001", latency_ms: 30010, scenario_hint: "new_signal", outcome: null },
  { ts: 2, edge_id: "e2", from_mode: "monitor.scan", to_mode: "triage.classify", kind: "command", case_id: "CASE-9001", latency_ms: 120, scenario_hint: "warming", outcome: null },
  { ts: 2, edge_id: "e2", from_mode: "monitor.scan", to_mode: "triage.classify", kind: "command", case_id: "CASE-9001", latency_ms: 120, scenario_hint: "warming", outcome: null }, // 同 ts 重发：必须去重
  { ts: 3, edge_id: "rw1", from_mode: "reviewer.gate2", to_mode: "remediation.fix", kind: "command", case_id: "CASE-9002", latency_ms: 40, scenario_hint: "gate_rework", outcome: null },
  { ts: 4, edge_id: "", from_mode: "monitor.scan", to_mode: "mode.nobody_draws", kind: "command", case_id: "CASE-9003", latency_ms: null, scenario_hint: null, outcome: null },
  { ts: 5, edge_id: "", from_mode: "triage.classify", to_mode: "orchestrator", kind: "result", case_id: "CASE-9001", latency_ms: 880, scenario_hint: null, outcome: "ok" },
  { ts: 6, edge_id: "", from_mode: "reproduction.verify", to_mode: "orchestrator", kind: "result", case_id: "CASE-9004", latency_ms: 900, scenario_hint: "aborted_infra", outcome: "blocked" },
  { ts: 7, edge_id: "", from_mode: "regression.check", to_mode: "orchestrator", kind: "result", case_id: "CASE-9005", latency_ms: 700, scenario_hint: null, outcome: "dlq" },
  { ts: 8, edge_id: "", from_mode: "reviewer.gate1", to_mode: "q.dlq", kind: "event", case_id: "CASE-9006", latency_ms: 10, scenario_hint: null, outcome: "dlq" },
] });
push({ type: "dlq", items: [{ case_id: "CASE-9006", mode_key: "reviewer.gate1", stage: "reviewer.gate1", reason: "schema 不认", total: 58 }] });
push({ type: "error", code: "bad_frame", detail: "缺 type" });

live.tick(6.5); // 让驿使真的跑完：看送达事件、收件室脉冲、落井脉冲

/* 用例一：实时层不许造案件。控制台的注入入口在实时模式下是灰的，键盘也得挡 */
live.inject();
live.injectPoison();
const injectedCourier = live.couriers.length;

/* 用例二：reset 只清本机动画与事件流，后端的累计计数不动 */
live.reset();
const dlqAfterReset = live.stats.dlq;

/* 用例三：后端拓扑与本机镜像不一致时必须说出来，不能默默按旧的画 */
modesPayload = {
  default_flow: {
    ...MODES.default_flow,
    nodes: [...MODES.default_flow.nodes.map((n) => (n.id === "a2" ? { ...n, x: 999 } : n)),
            { id: "a10", mode: "cleanup.sweep", x: 2400, y: 270 }],
  },
};
await live._checkTopology();

/* 用例四：帧超时不许继续装「实时接口」 */
live.lastFrameAt = Date.now() - 9000;
await new Promise((r) => setTimeout(r, 1300));

const lines = events.map((e) => `[${e.type}] ${e.text ?? ""}`);
const has = (pred) => lines.some((l) => pred(l));

const checks = [
  ["本机镜像与后端拓扑一致时不报差异", topoFromMirror === 0],
  ["snapshot.totals.dlq 直接进顶栏（57，不是 0）", dlqFromSnapshot === 57],
  ["顶栏「已投递」= Σ dispatch_total（137+241+27+94）", live.stats.done === 499],
  ["顶栏「案件总数」= totals.cases", live.activeCases === 1238],
  ["「平均端到端」= e2e_avg_ms/1000", Math.abs(live.avgLatency - 2.458) < 1e-9],
  ["后端 progress 恒 null → 不编造真值", live.nodes.a2.progressReal === null],
  ["处理中且无真值 → 画面用推算值，且标着无真值", live.nodes.a1.status === "processing" && live.nodes.a1.progress > 0 && live.nodes.a1.progressReal === null],
  ["首跳 from_mode=orchestrator → 有入口驿使（几何是本机约定）", has((l) => l.includes("编排层驿站 → 扫描监视"))],
  ["上一跳是 agent → 走马路几何", has((l) => l.includes("扫描监视 → 分诊归因"))],
  ["闸门回炉边 → 事件标「回炉」", has((l) => l.startsWith("[warn]") && l.includes("闸门二 · 修复复核 → 内部修复"))],
  ["同 ts 的 flow 帧只算一次", lines.filter((l) => l.includes("扫描监视 → 分诊归因")).length === 1],
  ["收件方对不上 12 个 mode → 不画驿使、只留痕", has((l) => l.includes("收件方不认识"))],
  ["result 帧按 OUTCOME_TO_NODE 改状态灯（blocked / error）", live.nodes.a5a.status === "blocked" && live.nodes.a5b.status === "error"],
  ["死信 event 帧走高架弧、落井时打脉冲", events.some((e) => e.type === "dlq-arrive") && has((l) => l.includes("落入死信回收井"))],
  ["dlq 帧的 total 覆盖本地计数", live.stats.dlq === 58],
  ["error 帧进事件流（不静默）", has((l) => l.includes("bad_frame"))],
  ["subscribed 帧带上后端推送周期", live.cycles.flowMs === 1000 && live.cycles.pingMs === 15000],
  ["实时层拒绝注入案件（不再造数据、不加驿使）", has((l) => l.includes("不注入案件")) && has((l) => l.includes("不造毒消息")) && injectedCourier === 0],
  ["后端改了楼位 + 多了 mode → 说出来（2 处）", live.topoDiff.length === 2 && has((l) => l.includes("拓扑与后端有"))],
  ["没帧了 → 转「本机镜像」而不是继续装实时接口", live.source === "mirror"],
  ["reset 只清本机动画与事件流，后端累计计数不动", has((l) => l.includes("后端累计计数不受影响")) && live.couriers.length === 0 && dlqAfterReset === 58],
];

console.log("── 解析出的办公室（depth / 已发 / 已处理 / 状态）──");
for (const id of ["a1", "a2", "a3", "a5a", "a5b"]) {
  const s = live.nodes[id];
  console.log(`  ${id.padEnd(4)} status=${s.status.padEnd(10)} depth=${String(s.depth).padEnd(5)} unacked=${String(s.unacked).padEnd(5)} 已发=${String(s.outCount).padEnd(5)} 已处理=${String(s.processed).padEnd(5)} progressReal=${s.progressReal}`);
}
console.log("\n── 事件流 ──");
for (const l of lines) console.log("  " + l);
console.log(`\n驿使剩余 ${live.couriers.length} 个：${live.couriers.map((c) => c.kind).join(",") || "无"}`);
console.log(`数据源：${live.source} · 徽章「${live.sourceState.badge}」`);
console.log("\n── 断言 ──");
let bad = 0;
for (const [name, ok] of checks) {
  if (!ok) bad++;
  console.log(`${ok ? "✓" : "✗"} ${name}`);
}
console.log(bad ? `\n${bad} 条不通过` : `\n全部通过（${checks.length} 条）`);
live.stop();
process.exit(bad ? 1 : 0);
