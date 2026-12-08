/**
 * 数据层：12 agent 拓扑镜像（抄自 GET /api/workflows/modes 实测快照）+ 世界坐标 + 场景定义。
 * 与 web-ui/bigscreen/src/topology.ts 的 MIRROR_TOPOLOGY 同源。
 *
 * 这份镜像会不会过期，不靠人记得去核对：`js/live.js` 每次启动都 GET /api/workflows/modes 比对
 * mode_key / 楼位 / 边数，不一致就把差异写进事件流并把徽章标出来。数值本身（队列深度、
 * 下发与完成计数、耗时）一律由 live 层从后端取，本文件里**没有**任何运行时数字。
 */

import { t } from "./i18n.js";

export const NODES = [
  { id: "a1",  modeKey: "monitor.scan",        agent: "monitor",      mode: "scan",     order: "1",  label: t("agent.a1.label"),       lane: "entry",    x: 40,   y: 270, dur: 1.6 },
  { id: "a2",  modeKey: "triage.classify",     agent: "triage",       mode: "classify", order: "2",  label: t("agent.a2.label"),       lane: "shared",   x: 300,  y: 270, dur: 2.2 },
  { id: "a3",  modeKey: "reviewer.gate1",      agent: "reviewer",     mode: "gate1",    order: "3",  label: t("agent.a3.label"), lane: "shared", x: 560,  y: 270, dur: 1.8 },
  { id: "a4a", modeKey: "remediation.fix",     agent: "remediation",  mode: "fix",      order: "4a", label: t("agent.a4a.label"),       lane: "internal", x: 820,  y: 60,  dur: 2.8 },
  { id: "a5a", modeKey: "reproduction.verify", agent: "reproduction", mode: "verify",   order: "5a", label: t("agent.a5a.label"),       lane: "internal", x: 1080, y: 60,  dur: 2.4 },
  { id: "a6a", modeKey: "reviewer.gate2",      agent: "reviewer",     mode: "gate2",    order: "6a", label: t("agent.a6a.label"), lane: "internal", x: 1340, y: 60,  dur: 1.8 },
  { id: "a4b", modeKey: "reproduction.evidence", agent: "reproduction", mode: "evidence", order: "4b", label: t("agent.a4b.label"),     lane: "external", x: 820,  y: 480, dur: 3.0 },
  { id: "a5b", modeKey: "regression.check",    agent: "regression",   mode: "check",    order: "5b", label: t("agent.a5b.label"),       lane: "external", x: 1080, y: 480, dur: 2.2 },
  { id: "a6c", modeKey: "regression.bisect",   agent: "regression",   mode: "bisect",   order: "6c", label: t("agent.a6c.label"),       lane: "external", x: 1340, y: 480, dur: 3.2 },
  { id: "a7b", modeKey: "ticketing.create",    agent: "ticketing",    mode: "create",   order: "7b", label: t("agent.a7b.label"),       lane: "external", x: 1600, y: 480, dur: 2.4 },
  { id: "a8b", modeKey: "reviewer.gate3",      agent: "reviewer",     mode: "gate3",    order: "8b", label: t("agent.a8b.label"), lane: "external", x: 1860, y: 480, dur: 1.8 },
  { id: "a9",  modeKey: "reporting.subtask",   agent: "reporting",    mode: "subtask",  order: "9",  label: t("agent.a9.label"),       lane: "output",   x: 2160, y: 270, dur: 2.0 },
];

/** DAG 边（13 条）+ 闸门回炉环（rework，虚线琥珀） */
export const EDGES = [
  { id: "e1",  from: "a1",  to: "a2",  tag: "" },
  { id: "e2",  from: "a2",  to: "a3",  tag: "" },
  { id: "e3",  from: "a3",  to: "a4a", tag: "decision=internal" },
  { id: "e4",  from: "a3",  to: "a4b", tag: "decision=external" },
  { id: "e5",  from: "a4a", to: "a5a", tag: "" },
  { id: "e6",  from: "a5a", to: "a6a", tag: "" },
  { id: "e7",  from: "a6a", to: "a9",  tag: "verdict=approve" },
  { id: "e8",  from: "a4b", to: "a5b", tag: "" },
  { id: "e9",  from: "a5b", to: "a6c", tag: "is_regression=true" },
  { id: "e10", from: "a5b", to: "a7b", tag: t("edge.notReg") },
  { id: "e11", from: "a6c", to: "a7b", tag: "" },
  { id: "e12", from: "a7b", to: "a8b", tag: "" },
  { id: "e13", from: "a8b", to: "a9",  tag: "verdict=approve" },
  { id: "rw1", from: "a6a", to: "a4a", tag: t("edge.rework"), rework: true },
  { id: "rw2", from: "a8b", to: "a7b", tag: t("edge.rework"), rework: true },
];

/** 世界坐标：x 线性映射，三行 y → z（internal 北 / 主街 / external 南） */
export const WORLD = {
  xScale: 0.052,
  xCenter: 1100,
  rowZ: { internal: -26, shared: 0, external: 26, entry: 0, output: 0 },
  laneZ: { north: -13, south: 13 }, // 跨行走的马路干道
};

export function worldPos(node) {
  const z = WORLD.rowZ[node.lane] ?? 0;
  return { x: (node.x - WORLD.xCenter) * WORLD.xScale, z };
}

/** 场景：决定 gate1 分叉 / 回归判定 / 闸门结论 / 是否毒消息 */
export const SCENARIOS = {
  external: { name: t("scen.external"), color: 0xff4fd8, path: "external", regression: true,  gateFail: 0.10, weight: 34 },
  internal: { name: t("scen.internal"), color: 0x7dff5e, path: "internal", regression: false, gateFail: 0.16, weight: 26 },
  known:    { name: t("scen.known"), color: 0xffb347, path: "external", regression: false, gateFail: 0.05, weight: 20, duplicate: true },
  infra:    { name: t("scen.infra"), color: 0x8f7bff, path: "internal", regression: false, gateFail: 0.30, weight: 14 },
  poison:   { name: t("scen.poison"),   color: 0xff3b5c, path: "dlq",      regression: false, gateFail: 0,    weight: 0 },
};

export function pickScenario(forced) {
  if (forced && forced !== "mixed") return forced;
  const pool = Object.entries(SCENARIOS).filter(([k]) => k !== "poison");
  const total = pool.reduce((s, [, v]) => s + v.weight, 0);
  let r = Math.random() * total;
  for (const [k, v] of pool) { r -= v.weight; if (r <= 0) return k; }
  return "external";
}

/** 队列名口径与生产 MQ 一致（common/data/bus-queues.json，docs/architecture/12）：
 * 拆分后**一个 mode 一条收队列 + 一条回程队列**——q.agent.<stage>.<mode> / q.reply.<stage>.<mode>，
 * gate1/gate2/gate3 各自独立，不再共用 q.agent.reviewer（那是拆分前的旧口径，broker 上若还挂着
 * 就是遗留队列，/api/bus/queues 会把它们标成 expected=false 并给出原因）。
 *
 * 这里只是**兜底拼法**：live 层优先用后端 snapshot.agents[] 直接给的 queue / reply_queue 现值，
 * 配置改了名字前端跟着动，不用回来改这份镜像。 */
export const queueIn = (n) => `q.agent.${n.modeKey}`;
export const queueOut = (n) => `q.reply.${n.modeKey}`;

export const STATUS_TEXT = { idle: t("st.idle"), processing: t("st.processing"), blocked: t("st.waiting"), error: t("st.error") };

/** 每件消息的文案素材（真实口径） */
export const CASE_SIGNALS = [
  t("sig.kernelFail"), t("sig.gfxFail"), t("sig.resumeOops"),
  t("sig.toolchain"), t("sig.bootTimeout"), t("sig.vmFault"),
];
export const CASE_JOBS = ["os-staging-test", "os-nightly-full", "ci-image-build", "kernel-mode-suite"];

/* ============================================================
   路径几何：收发室门口 → 马路干道 → 目标收件室（纯数学，不依赖 three）
   ============================================================ */
export const BY_ID = Object.fromEntries(NODES.map((n) => [n.id, n]));
export const DLQ_POS = { x: -47, z: 24 };
const FRONT = 7;
const frontDir = (n) => (n.lane === "external" ? -1 : 1);

/** 办公室门口两个收发室的落点：收件在左、发件在右 */
export function ports(n) {
  const p = worldPos(n);
  const fz = p.z + FRONT * frontDir(n);
  return { in: { x: p.x - 3.4, y: 0, z: fz }, out: { x: p.x + 3.4, y: 0, z: fz }, center: p, frontZ: fz };
}

function arcPoints(p0, p2, height, seg = 26) {
  const mid = { x: (p0.x + p2.x) / 2, y: height, z: (p0.z + p2.z) / 2 };
  const pts = [];
  for (let i = 0; i <= seg; i++) {
    const t = i / seg, u = 1 - t;
    pts.push({
      x: u * u * p0.x + 2 * u * t * mid.x + t * t * p2.x,
      y: u * u * (p0.y || 0) + 2 * u * t * mid.y + t * t * (p2.y || 0),
      z: u * u * p0.z + 2 * u * t * mid.z + t * t * p2.z,
    });
  }
  return pts;
}

/** DAG 边的马路折线；rework 回炉走高架弧 */
export function edgePoints(e) {
  const a = BY_ID[e.from], b = BY_ID[e.to];
  const pa = ports(a).out, pb = ports(b).in;
  if (e.rework) return arcPoints(pa, pb, 9);
  const laneZ = b.lane === "internal" ? WORLD.laneZ.north : WORLD.laneZ.south;
  return [pa, { x: pa.x, y: 0, z: laneZ }, { x: pb.x, y: 0, z: laneZ }, pb];
}

/** 死信投递：从办公室发件室高架弧到死信回收井 */
export function dlqPoints(fromId) {
  return arcPoints(ports(BY_ID[fromId]).out, { ...DLQ_POS, y: 0 }, 11);
}

/** 折线 → 可采样路径（累计长度 + 插值） */
export function makePath(pts) {
  const cum = [0];
  let len = 0;
  for (let i = 1; i < pts.length; i++) {
    const dx = pts[i].x - pts[i - 1].x, dy = (pts[i].y || 0) - (pts[i - 1].y || 0), dz = pts[i].z - pts[i - 1].z;
    len += Math.hypot(dx, dy, dz);
    cum.push(len);
  }
  return { pts, cum, len };
}

export function samplePath(path, d) {
  const { pts, cum, len } = path;
  const dd = Math.max(0, Math.min(d, len));
  let i = 1;
  while (i < cum.length - 1 && cum[i] < dd) i++;
  const seg = cum[i] - cum[i - 1] || 1;
  const t = (dd - cum[i - 1]) / seg;
  const a = pts[i - 1], b = pts[i];
  return {
    x: a.x + (b.x - a.x) * t,
    y: (a.y || 0) + ((b.y || 0) - (a.y || 0)) * t,
    z: a.z + (b.z - a.z) * t,
    dx: b.x - a.x, dz: b.z - a.z,
  };
}

/** 预编译全部路径（sim 用长度，scene 用折线） */
export const PATHS = Object.fromEntries(EDGES.map((e) => [e.id, makePath(edgePoints(e))]));
export const WALK_SPEED = 7.5; // 世界单位 / 秒
