/**
 * 大屏（静态页，不在 SPA 里）的界面语言。
 *
 * 与 web-ui 共用同一个偏好：`localStorage["iqe.ui.lang"]`（默认中文），
 * URL 上加 `?lang=zh|en` 可临时覆盖（截图/自检要可复现，优先级高于存档）。
 * SPA 的 setLang() 会写这个键；大屏监听 `storage` 事件，发现变了就整页重载——
 * 3D 场景的招牌/面单是启动时烘焙的 canvas 纹理，重载比逐个重绘稳。
 *
 * 文案一条一行：`[中文, English]`。键前缀按区域分（top/rail/side/drawer/dock/msg/scene/agent）。
 */
const STORAGE_KEY = "iqe.ui.lang";

const dict = {
  // ---- 顶栏 ----
  "top.title": ["CI 消息流转 · 星际驿站", "CI message flow · Star Station"],
  "top.subtitle": ["12 AGENT · 一收一发 · 实时投递可视化", "12 AGENTS · one in, one out · live delivery visualization"],
  "top.inFlight": ["在途", "In flight"],
  "top.delivered": ["已投递", "Delivered"],
  "top.dlq": ["死信", "Dead letters"],
  "top.sound": ["声音开关", "Sound"],
  "top.fullscreen": ["全屏", "Fullscreen"],

  // ---- 数据源徽章 ----
  "src.sim": ["模拟引擎", "Simulation"],
  "src.simDetail": ["后端尚未接上：屏上数字来自 sim.js，不是真数据", "Backend not connected yet: the numbers on screen come from sim.js, not real data"],
  "src.simConnecting": ["演示模拟（正在接后端…）", "Simulation (connecting…)"],
  "src.simOffline": ["演示模拟（后端未接入）", "Simulation (backend not connected)"],
  "src.live": ["实时接口", "Live API"],
  "src.mirror": ["本机镜像", "Local mirror"],
  "src.error": ["接口异常", "API error"],
  "src.connecting": ["正在连接口", "Connecting"],

  // ---- 左侧办公室 ----
  "rail.title": ["办公室 · 收发队列", "Offices · in/out queues"],
  "rail.legendIn": ["收件 q.agent.*", "Inbox q.agent.*"],
  "rail.legendOut": ["发件 ci.result.*", "Outbox ci.result.*"],
  "rail.collapse": ["收起", "Collapse"],
  "rail.expand": ["展开", "Expand"],
  "rail.processed": ["已处理", "processed"],

  // ---- 右侧 KPI / 事件流 ----
  "side.title": ["流转事件", "Flow events"],

  // ---- 画布联动（发布版本 DAG 缩略） ----
  "canvas.title": ["编排画布", "Orchestration canvas"],
  "canvas.watermark": ["v{v} · 生效", "v{v} · active"],
  "canvas.watermarkSha": ["v{v} · {sha}", "v{v} · {sha}"],
  "canvas.off": ["v{v} 已发布 · 接管关闭", "v{v} published · takeover off"],
  "canvas.running": ["在途任务 {n}", "running tasks {n}"],
  "canvas.legendDone": ["近24h 有完成", "done in 24h"],
  "canvas.legendRun": ["正在执行", "in flight"],
  "canvas.legendBlocked": ["近24h 有卡点", "blocked in 24h"],
  "canvas.legendIdle": ["无流转", "idle"],
  "side.rateUnit": ["件 / 分钟", "msgs / min"],
  "side.avgLatency": ["平均端到端", "Avg end-to-end"],
  "side.tasks": ["任务数", "Tasks"],
  "side.activeSubtasks": ["活跃子任务", "Active subtasks"],
  "side.subtaskTotal": ["子任务总数", "Total subtasks"],

  // ---- 办公室详情抽屉 ----
  "drawer.title": ["办公室", "Office"],
  "drawer.inRoom": ["收件室", "Inbox"],
  "drawer.outRoom": ["发件室", "Outbox"],
  "drawer.broker": ["Broker 真值", "Broker truth"],
  "drawer.notWired": ["未接入", "Not connected"],
  "drawer.brokerNote": ["后端没给 broker 数据时这里不会编数", "No numbers are invented when the backend gives no broker data"],
  "drawer.ownership": ["在办归属", "Ownership"],
  "drawer.task": ["任务 {id}", "Task {id}"],
  "drawer.idle": ["--（当前空闲）", "-- (idle)"],
  "drawer.batch": ["批次 legacy", "Batch legacy"],
  "drawer.inDepthZero": ["0 件等待", "0 waiting"],
  "drawer.outDepthZero": ["0 件已发", "0 sent"],
  "drawer.taskZero": ["任务 --", "Task --"],
  "drawer.batchTail": ["批次 …{tail}", "Batch …{tail}"],
  "drawer.statsProcessed": ["已处理", "Processed"],
  "drawer.statsStatus": ["状态", "Status"],
  "drawer.recent": ["最近动态", "Recent activity"],
  "drawer.waiting": ["{n} 件等待", "{n} waiting"],
  "drawer.waitingLive": ["{n} 件等待（broker 真值）", "{n} waiting (broker truth)"],
  "drawer.waitingUnknown": ["等待量读不到", "Waiting count unreadable"],
  "drawer.sent": ["{n} 件已发", "{n} sent"],
  "drawer.progressNoTruth": [" · 进度无真值", " · no real progress value"],
  "drawer.brokerUnreadable": ["读不到 broker 真值（不是 0）", "Broker truth unreadable (not 0)"],
  "drawer.brokerShared": ["后端把 {modes} 指到同一条队列（bus-queues.json 要核对）", "The backend points {modes} at the same queue (check bus-queues.json)"],
  "drawer.brokerExclusive": ["该 mode 独占此队列（q.agent.<stage>.<mode> / q.reply.<stage>.<mode>）", "This mode owns the queue (q.agent.<stage>.<mode> / q.reply.<stage>.<mode>)"],
  "drawer.replyLine": ["回程 {queue} · ready {ready} · consumers {consumers}", "Reply {queue} · ready {ready} · consumers {consumers}"],
  "drawer.legacyId": ["旧形状 id：没有下发批次段", "Legacy id shape: no batch segment"],

  // ---- 底部控制台 ----
  "dock.pause": ["⏸ 暂停", "⏸ Pause"],
  "dock.resume": ["▶ 继续", "▶ Resume"],
  "dock.inject": ["✚ 注入案件", "✚ Inject case"],
  "dock.poison": ["☠ 毒消息", "☠ Poison message"],
  "dock.speed": ["速度", "Speed"],
  "dock.spawnRate": ["注入率", "Injection rate"],
  "dock.bloom": ["泛光", "Bloom"],
  "dock.scenario": ["场景", "Scenario"],
  "dock.camera": ["视角", "Camera"],
  "dock.quality": ["画质", "Quality"],
  "dock.labels": ["门牌", "Labels"],
  "dock.roads": ["路网", "Roads"],
  "dock.grid": ["地网", "Grid"],
  "dock.reset": ["↺ 重置", "↺ Reset"],
  "dock.shot": ["⬇ 截图", "⬇ Snapshot"],
  "dock.hint": ["拖拽旋转 · 滚轮缩放 · 点击办公室查看详情", "Drag to orbit · scroll to zoom · click an office for details"],
  "dock.noInject": ["不注入", "No injection"],
  "dock.perMin": ["{n} /分", "{n} /min"],
  "dock.speedAnimOnly": ["{x}×（只影响动画）", "{x}× (animation only)"],
  "dock.pauseTitleLive": ["暂停／继续驿使动画（数据仍在接收）", "Pause / resume couriers (data keeps arriving)"],
  "dock.pauseTitleSim": ["暂停／继续模拟", "Pause / resume the simulation"],
  "dock.resetTitleLive": ["只清本机动画与事件流；后端的累计计数不受影响", "Clears local animation and events only; backend totals are unaffected"],
  "dock.resetTitleSim": ["重置模拟引擎", "Reset the simulation"],
  "dock.lockTitleLive": ["实时数据源下不可用：大屏不再造案件。要真注入请走 IQE 工作台的「点我试试」或后端 POST /api/ops/inject", "Unavailable on the live source: the wall no longer fabricates cases. For real injection use IQE's 'Try it out' page or the backend POST /api/ops/inject"],

  // ---- 下拉选项 ----
  "scen.mixed": ["随机混合", "Random mix"],
  "scen.external": ["外部缺陷", "External defect"],
  "scen.internal": ["内部回归", "Internal regression"],
  "scen.known": ["已知问题", "Known issue"],
  "scen.infra": ["基础设施抖动", "Infra flakiness"],
  "cam.orbit": ["全景环绕", "Orbit"],
  "cam.top": ["俯瞰", "Top-down"],
  "cam.follow": ["跟随驿使", "Follow courier"],
  "cam.cine": ["电影漫游", "Cinematic"],
  "qual.high": ["高", "High"],
  "qual.medium": ["中", "Medium"],
  "qual.low": ["低", "Low"],

  // ---- agent 状态 / 事件标签 ----
  "st.idle": ["空闲", "Idle"],
  "st.queued": ["排队", "Queued"],
  "st.processing": ["处理中", "Processing"],
  "st.waiting": ["等待补料", "Awaiting input"],
  "st.blocked": ["阻塞", "Blocked"],
  "st.dlq": ["死信", "Dead-letter"],
  "st.done": ["完成", "Done"],
  "ev.spawn": ["注入", "Injected"],
  "ev.deliver": ["送达", "Delivered"],
  "ev.process": ["处理", "Processed"],
  "ev.gate": ["闸门", "Gate"],
  "ev.warn": ["回炉", "Rework"],
  "ev.dlq": ["死信", "DLQ"],
  "ev.done": ["归档", "Closed"],
  "ev.reset": ["重置", "Reset"],
  "ev.dispatch": ["交件", "Dispatch"],
  "ev.result": ["回传", "Result"],
  "ev.source": ["数据源", "Source"],
  "ev.error": ["接口", "API"],

  // ---- 12 个 agent 的展示名 ----
  "agent.a1.label": ["扫描监视", "Scan monitoring"],
  "agent.a2.label": ["分诊归因", "Triage & attribution"],
  "agent.a3.label": ["闸门一 · 分诊复核", "Gate 1 · Triage review"],
  "agent.a4a.label": ["内部修复", "In-house fix"],
  "agent.a5a.label": ["修复验证", "Fix verification"],
  "agent.a6a.label": ["闸门二 · 修复复核", "Gate 2 · Fix review"],
  "agent.a4b.label": ["复现取证", "Reproduction & evidence"],
  "agent.a5b.label": ["回归判定", "Regression check"],
  "agent.a6c.label": ["二分定位", "Bisect"],
  "agent.a7b.label": ["工单建单", "Ticketing"],
  "agent.a8b.label": ["闸门三 · 建单复核", "Gate 3 · Ticket review"],
  "agent.a9.label": ["报告收口", "Report closing"],

  // ---- 事件流 / 提示（sim.js + live.js）----
  "msg.spawn": ["注入案件 {id} · {scen} · {signal}", "Injected case {id} · {scen} · {signal}"],
  "msg.poisonIn": ["毒消息 {id} 入站 · 信封校验即将失败", "Poison message {id} inbound · envelope validation will fail"],
  "msg.envelopeInvalid": ["信封非法 → nack(requeue=false)", "Invalid envelope → nack(requeue=false)"],
  "msg.gate": ["{name} {id} · decision={decision}", "{name} {id} · decision={decision}"],
  "msg.gateVerdict": ["{name} {id} · verdict={verdict}", "{name} {id} · verdict={verdict}"],
  "gate.one": ["闸门一", "Gate 1"],
  "gate.two": ["闸门二", "Gate 2"],
  "gate.three": ["闸门三", "Gate 3"],
  "msg.regCheck": ["回归判定 {id} · is_regression={reg}", "Regression check {id} · is_regression={reg}"],
  "msg.dedup": ["工单去重 {id} · linked_duplicate（已知问题库命中）", "Ticket dedup {id} · linked_duplicate (known-issue match)"],
  "msg.rework": ["{name} {id} · verdict=rework → 回炉重办（第 {n} 次）", "{name} {id} · verdict=rework → sent back (round {n})"],
  "msg.reject": ["{name} {id} · verdict=reject → 拒收归档", "{name} {id} · verdict=reject → rejected"],
  "msg.rejectReason": ["二次复核仍不通过 → reject", "Still failing after the second review → reject"],
  "msg.dlqHop": ["{id} 交死信驿使 · {reason}", "{id} handed to the dead-letter courier · {reason}"],
  "msg.done": ["案件 {id} 收口归档 · 端到端 {sec}s", "Case {id} closed · end-to-end {sec}s"],
  "msg.processing": ["{name} 开始处理 {id}", "{name} starts processing {id}"],
  "msg.processingBatch": ["{name} 开始处理 {id}（批次 {tail}）", "{name} starts processing {id} (batch {tail})"],
  "msg.processingLegacy": ["{name} 开始处理 {id}（legacy 无批次段）", "{name} starts processing {id} (legacy, no batch segment)"],
  "msg.dlqWell": ["{id} 落入死信回收井 q.dlq", "{id} dropped into the dead-letter well q.dlq"],
  "msg.deliverHop": ["{id} 送达收件室 · 第 {hop} 跳", "{id} delivered to inbox · hop {hop}"],
  "msg.staleFrame": ["接口 {sec}s 没来帧", "No frame for {sec}s"],
  "msg.frameTimeout": ["帧超时", "Frame timeout"],
  "msg.reconnecting": ["重连中", "Reconnecting"],
  "msg.reasonUnknown": ["原因未给出", "reason not given"],
  "msg.deliverReal": ["{id} 送达收件室（真实投递，动画为本机回放）", "{id} delivered to inbox (real delivery, animation replayed locally)"],
  "msg.orchStation": ["编排层驿站", "Orchestrator station"],
  "msg.dispatchLine": ["{id} {from} → {to}{tag}{tail}", "{id} {from} → {to}{tag}{tail}"],
  "msg.hopLatency": [" · 上一跳 {ms}ms", " · previous hop {ms}ms"],
  "msg.topoDiffDetail": ["拓扑差异 {n} 处：{list}", "Topology differs in {n} places: {list}"],
  "msg.wsConnected": ["WebSocket 已连接", "WebSocket connected"],
  "msg.wsLost": ["WebSocket 断开 · 显示 {sec}s 前的真值", "WebSocket lost · showing the truth from {sec}s ago"],
  "msg.wsFail": ["WS /ws/bigscreen 连接失败", "WS /ws/bigscreen connection failed"],
  "msg.apiDown": ["接口连不上", "API unreachable"],
  "msg.demoNoLive": ["本页面在演示模拟下不会自动启用真数据", "Live data is not enabled automatically in simulation mode"],
  "msg.polling": ["轮询快照 · 每 {sec}s", "Polling snapshots · every {sec}s"],
  "msg.wsNotConnected": ["WS 未连接", "WS not connected"],
  "msg.snapshotFail": ["GET /api/bigscreen/snapshot 失败：{err}", "GET /api/bigscreen/snapshot failed: {err}"],
  "msg.apiUnreadable": ["接口读不到", "API unreadable"],
  "msg.topoMissing": ["后端没有 {mode}", "Backend has no {mode}"],
  "msg.topoPos": ["{mode} 楼位不同（后端 {bx},{by} / 本机 {lx},{ly}）", "{mode} position differs (backend {bx},{by} / local {lx},{ly})"],
  "msg.topoExtra": ["后端多出的 mode：{mode}", "Mode only on the backend: {mode}"],
  "msg.topoEdges": ["边数不同（后端 {remote} / 本机 {local}）", "Edge count differs (backend {remote} / local {local})"],
  "msg.topoDiffEvent": ["拓扑与后端有 {n} 处不同：{first}", "Topology differs from the backend in {n} places: {first}"],
  "msg.topoDiffSource": ["拓扑差异 {n} 处", "Topology differs in {n} places"],
  "msg.modesFail": ["GET /api/workflows/modes 失败：{err}", "GET /api/workflows/modes failed: {err}"],
  "msg.backendRejected": ["后端拒绝：{err}", "Backend rejected: {err}"],
  "msg.dispatchUnknown": ["{id} 投递 · 收件方不认识（{from}→{to}）", "{id} dispatched · unknown receiver ({from}→{to})"],
  "msg.replyOk": ["回传", "Result"],
  "msg.replyBlocked": ["等待补料", "Awaiting input"],
  "msg.replyExpired": ["超时", "Timed out"],
  "msg.replyDlq": ["拒收", "Rejected"],
  "msg.replyLine": ["{id} {name} → 编排层 · {label}{lat}", "{id} {name} → orchestrator · {label}{lat}"],
  "msg.dlqEvent": ["死信 {id} · {stage} · {reason}", "Dead letter {id} · {stage} · {reason}"],
  "msg.noTaskId": ["（无 task_id）", "(no task_id)"],
  "msg.resetDone": ["已清本机动画与事件流；后端累计计数不受影响", "Cleared local animation and events; backend totals are unaffected"],
  "msg.noInjectLive": ["实时数据源下不注入案件：注入请走 IQE 工作台的「点我试试」或后端 /api/ops/inject", "No case injection on the live source: use IQE's 'Try it out' page or the backend POST /api/ops/inject"],
  "msg.noPoisonLive": ["实时数据源下不造毒消息：真死信请让 agent 拒收一条真消息", "No poison messages on the live source: make an agent reject a real message to see a real dead letter"],
  "msg.brokerUnknown": ["broker 未知", "broker unknown"],
  "msg.brokerUnreachable": ["broker 不可达", "broker unreachable"],
  "msg.brokerIdentityUnknown": ["身份未知", "identity unknown"],
  "msg.brokerCluster": ["（按集群名识别）", " (identified by cluster name)"],
  "msg.brokerHostWarn": ["⚠ 管理口与 AMQP 不同主机", "⚠ management and AMQP are on different hosts"],
  "msg.brokerQueues": ["队列 {expected}/{total} 该有、共 {n} 条", "Queues {expected}/{total} expected, {n} in total"],
  "msg.brokerStale": ["遗留 {n} 条", "{n} stale"],
  "msg.brokerConsistency": ["口径 {value}", "consistency {value}"],
  "msg.topologyVersion": ["topology {v}", "topology {v}"],
  "msg.topologyUnknown": ["未知", "unknown"],
  "msg.totals": ["任务 {tasks} · 子任务 {subs} · dlq {dlq}", "Tasks {tasks} · subtasks {subs} · dlq {dlq}"],
  "msg.noTotals": ["无 totals", "no totals"],
  "msg.age": ["{sec}s 前", "{sec}s ago"],

  // ---- HUD 悬浮说明（顶栏指标 / KPI / 队列行）----
  "tip.flightLive": ["本机正在渲染的驿使数：每一条都由后端 flow 帧触发（马路几何是本机的）", "Couriers rendered locally: each one is triggered by a backend flow frame (road geometry is local)"],
  "tip.flightSim": ["模拟引擎的在途驿使数（不是真数据）", "In-flight couriers in the simulation (not real data)"],
  "tip.doneLive": ["Σ 12 个 mode 的 dispatch_total（后端真值，累计）", "Σ dispatch_total across the 12 modes (backend truth, cumulative)"],
  "tip.doneSim": ["模拟引擎累计投递（不是真数据）", "Cumulative deliveries in the simulation (not real data)"],
  "tip.dlqLive": ["GET /api/bigscreen/snapshot → totals.dlq（后端真值，累计）", "GET /api/bigscreen/snapshot → totals.dlq (backend truth, cumulative)"],
  "tip.dlqSim": ["模拟引擎死信计数（不是真数据）", "Dead-letter count in the simulation (not real data)"],
  "tip.rateLive": ["Σ agent_metrics.rate_per_min（后端 60 秒窗口真值；空闲时就是 0）", "Σ agent_metrics.rate_per_min (backend 60s window; 0 when idle)"],
  "tip.rateSim": ["模拟引擎最近 60 秒的投递数", "Deliveries in the last 60s in the simulation"],
  "tip.latencyLive": ["后端 e2e_avg_ms（含样本数），null 时显示 --，不补 0", "Backend e2e_avg_ms (with sample count); shows -- when null, never padded with 0"],
  "tip.latencySim": ["模拟引擎的端到端均值", "End-to-end average in the simulation"],
  "tip.tasksLive": ["GET /api/bigscreen/snapshot → totals.tasks（扫描按 pipeline 拆出的任务条数）", "GET /api/bigscreen/snapshot → totals.tasks (tasks split out by the scan pipeline)"],
  "tip.tasksSim": ["模拟引擎没有任务概念", "The simulation has no notion of tasks"],
  "tip.casesLive": ["GET /api/bigscreen/snapshot → totals.tasks（旧键 totals.cases 同值）：累计子任务数，不是「正在办」的数量", "GET /api/bigscreen/snapshot → totals.tasks (old key totals.cases is the same): cumulative subtasks, not the number in progress"],
  "tip.casesSim": ["模拟引擎里未收口的子任务数", "Open subtasks in the simulation"],
  "tip.numLive": ["{queue} · ready {ready} · unacked {unacked} · consumers {consumers} · 回程 {reply} · 下发 {dispatch} · 完成 {done} · 迟到 {late} · 阻塞 {blocked}", "{queue} · ready {ready} · unacked {unacked} · consumers {consumers} · reply {reply} · dispatched {dispatch} · done {done} · late {late} · blocked {blocked}"],
  "tip.numSim": ["模拟收发室（不是真数据）", "Simulated mailroom (not real data)"],

  // ---- 场景名补充 / 边标签 / 模拟信号 ----
  "scen.poison": ["毒消息", "Poison message"],
  "st.error": ["拒收", "Rejected"],
  "edge.notReg": ["非回归", "not a regression"],
  "edge.rework": ["rework 回炉", "rework"],
  "sig.kernelFail": ["kernel-mode-suite 失败", "kernel-mode-suite failed"],
  "sig.gfxFail": ["gfx1151 用例集 FAILURE", "gfx1151 suite FAILURE"],
  "sig.resumeOops": ["resume 后 Oops", "Oops after resume"],
  "sig.toolchain": ["toolchain 编译错误", "toolchain compile error"],
  "sig.bootTimeout": ["boot 集成测试超时", "boot integration test timed out"],
  "sig.vmFault": ["VM fault ring gfx_0", "VM fault ring gfx_0"],

  // ---- 3D 场景贴图 ----
  "scene.inSign": ["收件 IN", "IN"],
  "scene.outSign": ["发件 OUT", "OUT"],
  "scene.inStore": ["收", "IN"],
  "scene.outStore": ["发", "OUT"],
  "scene.inSub": ["IN", "INBOX"],
  "scene.outSub": ["OUT", "OUTBOX"],
  "scene.dlqWell": ["死信回收井", "DLQ"],
  "scene.station": ["星际驿站", "CI Station"],
  "scene.stationSub": ["收件 · 发件 · 24H", "IN · OUT · 24H"],
  "scene.queueArea": ["排队区", "QUEUE"],
  "scene.kiosk": ["24H 自助", "24H SELF"],
  "scene.hours": ["营业 00-24", "OPEN 00-24"],
  "scene.motto": ["使命必达", "ON TIME"],
  "scene.pcs": ["件", "pcs"],
  "scene.push": ["推", "PUSH"],

  // ---- 启动失败兜底 ----
  "fatal.title": ["三维引擎未能加载", "The 3D engine failed to load"],
  "fatal.body": ["本页通过 CDN 加载 three.js（cdn.jsdelivr.net）。请检查网络后刷新；离线环境可将 three 模块放到本地并修改 index.html 的 importmap。", "This page loads three.js from a CDN (cdn.jsdelivr.net). Check the network and reload; for offline use, host the three module locally and update the importmap in index.html."],
  "fatal.webgl": ["WebGL 初始化失败：{err}", "WebGL init failed: {err}"],
};

const idx = { zh: 0, en: 1 };

export function readLang() {
  try {
    const fromUrl = new URLSearchParams(location.search).get("lang");
    if (fromUrl === "zh" || fromUrl === "en") return fromUrl;
  } catch {
    /* 非浏览器环境（自检脚本）里没有 location */
  }
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === "zh" || saved === "en") return saved;
  } catch {
    /* localStorage 不可用就用默认值 */
  }
  return "zh";
}

export const lang = readLang();
export const isEn = () => lang === "en";

/** 取文案；`{name}` 是占位符。没收录的键原样返回（界面上直接看见键名）。 */
export function t(key, params) {
  const entry = dict[key];
  if (!entry) return key;
  const text = entry[idx[lang]];
  if (!params) return text;
  return text.replace(/\{(\w+)\}/g, (whole, name) => (name in params ? String(params[name]) : whole));
}

/** 静态 DOM：data-i18n 改文本、data-i18n-title / -aria 改属性。 */
export function applyStatic(root = document) {
  document.documentElement.lang = isEn() ? "en" : "zh-CN";
  document.title = t("top.title");
  root.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  root.querySelectorAll("[data-i18n-title]").forEach((el) => {
    el.title = t(el.dataset.i18nTitle);
  });
  root.querySelectorAll("[data-i18n-aria]").forEach((el) => {
    el.setAttribute("aria-label", t(el.dataset.i18nAria));
  });
}

/** 语言变了就整页重载：贴图在启动时烘焙，重载最稳；大屏是监看页，重载无副作用。
 *  URL 显式带 ?lang= 时以 URL 为准（截图可复现），忽略其他标签页的切换。 */
export function watchLangReload() {
  const pinned = (() => {
    try {
      return new URLSearchParams(location.search).has("lang");
    } catch {
      return false;
    }
  })();
  if (pinned) return;
  const reload = () => location.reload();
  window.addEventListener("storage", (e) => {
    if (e.key === STORAGE_KEY) reload();
  });
  window.addEventListener("iqe:lang", reload);
}
