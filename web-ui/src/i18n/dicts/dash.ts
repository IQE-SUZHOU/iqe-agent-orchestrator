/** 工作台页文案。status / signal / change_type / kind 等是后端原始值，不翻译。 */
const dict = {
  "dash.subtitle": {
    zh: "编排运行概览：上半页便签看系统状态，下半页看分布明细",
    en: "Overview of the orchestration run: status notes on top, distributions below",
  },
  "dash.hint": {
    zh: "数据来自 /api/totals、/api/stats、/api/tasks、/api/inspections 与大屏快照 /api/bigscreen/snapshot",
    en: "Data comes from /api/totals, /api/stats, /api/tasks, /api/inspections and the big-screen snapshot /api/bigscreen/snapshot",
  },
  "dash.autoNote": { zh: "自动刷新 5s", en: "Auto refresh 5s" },
  "dash.autoLabel": { zh: "自动刷新工作台（每 5 秒）", en: "Auto-refresh the workbench (every 5 s)" },
  "dash.refreshAria": { zh: "刷新工作台数据", en: "Refresh workbench data" },
  "dash.loadFailed": { zh: "读取失败：{msg}", en: "Read failed: {msg}" },
  "dash.loadFailedHint": {
    zh: "已保留上一次读取结果，可稍后重试。",
    en: "The previous result is kept; try again later.",
  },
  /* 上半页便签墙 */
  "dash.wall": { zh: "系统状态便签", en: "System status notes" },
  "dash.wallHint": {
    zh: "一张便签说一处状态，能跳的点了就进对应页面 · 快照采集于 {at}",
    en: "One note per part of the system; clickable notes open the matching page · snapshot collected at {at}",
  },

  "dash.noteLatest": { zh: "最新任务进展", en: "Latest task progress" },
  "dash.noteLatestHint": {
    zh: "台账里时间最新的一条任务，阶段轨来自它的任务",
    en: "The newest task in the ledger; the stage rail comes from its tasks",
  },
  "dash.latestSteps": { zh: "这条任务走完 {pct}%", en: "{pct}% of this task done" },
  "dash.latestNoSteps": { zh: "这条任务还没有计划步骤", en: "No planned steps for this task yet" },
  "dash.latestNone": { zh: "台账里还没有任务", en: "No tasks in the ledger yet" },
  "dash.footTasks": {
    zh: "数据源 GET /api/tasks（按 taskid 时间取最新几条）",
    en: "Source: GET /api/tasks (newest few by taskid time)",
  },

  "dash.noteAgents": { zh: "Agent 状态", en: "Agent status" },
  "dash.noteAgentsHint": {
    zh: "12 个 agent 的状态灯、消费者与队列积压",
    en: "Status lights, consumers and queue backlog for the 12 agents",
  },
  "dash.agentSummary": {
    zh: "共 {total} 个 · 在线 {online} · 处理中 {busy} · 异常 {stuck}",
    en: "{total} total · {online} online · {busy} processing · {stuck} stuck",
  },
  "dash.agentBrokerDown": {
    zh: "RabbitMQ 管理口不可达：consumers 与积压读不到，下面的「-」不是 0",
    en: "RabbitMQ management is unreachable: consumers and backlog are unknown, the “-” below is not 0",
  },
  "dash.agentConsumers": { zh: "消费者", en: "Consumers" },
  "dash.agentDepthLabel": { zh: "指令队列", en: "Command queue" },
  "dash.agentUnackedLabel": { zh: "未 ack", en: "Unacked" },
  "dash.agentReplyDepthLabel": { zh: "回程队列", en: "Reply queue" },
  "dash.agentDepth": { zh: "指令队列积压 {n} 条", en: "{n} messages queued on the command queue" },
  "dash.agentReplyDepth": { zh: "回程队列积压 {n} 条", en: "{n} messages queued on the reply queue" },
  "dash.agentOn": { zh: "在处理", en: "Working on" },
  "dash.agentLegend": {
    zh: "左：状态灯与 mode · 右：消费者数；实线徽标＝指令队列积压，虚线徽标＝回程队列积压",
    en: "Left: status light and mode · Right: consumer count; solid badge = command-queue backlog, dashed badge = reply-queue backlog",
  },
  "dash.noAgents": { zh: "暂无 agent 读数", en: "No agent readings yet" },
  "dash.footSnapshot": {
    zh: "数据源 GET /api/bigscreen/snapshot · consumers/积压为 RabbitMQ 现值",
    en: "Source: GET /api/bigscreen/snapshot · consumers and backlog are live RabbitMQ values",
  },

  "dash.noteSpeed": { zh: "Agent 处理速度", en: "Agent processing speed" },
  "dash.noteSpeedHint": {
    zh: "单步平均耗时（条内进度条按最慢的一条归一化）与已完成数",
    en: "Average per-step latency (bars normalized to the slowest one) and completed counts",
  },
  "dash.e2eAvg": {
    zh: "全链路平均 {ms}（已收口任务 {n} 个）",
    en: "End-to-end average {ms} across {n} closed tasks",
  },
  "dash.e2eUnknown": { zh: "全链路平均暂无数据", en: "No end-to-end average yet" },
  "dash.colStage": { zh: "mode", en: "mode" },
  "dash.colAvgBar": { zh: "平均耗时（最长 {max}）", en: "Avg latency (max {max})" },
  "dash.colAvg": { zh: "平均", en: "Avg" },
  "dash.colDone": { zh: "完成", en: "Done" },
  "dash.speedAvgLabel": { zh: "平均耗时", en: "Avg latency" },
  "dash.speedDone": { zh: "完成 {n}", en: "{n} done" },
  "dash.speedRate": { zh: "近 60 秒派发 {n}", en: "{n} dispatched in the last 60 s" },
  "dash.noSpeed": { zh: "暂无耗时统计", en: "No latency statistics yet" },
  "dash.footSpeed": {
    zh: "数据源 snapshot.avg_ms/done_n：stage_runs 按 stage 聚合，同 stage 的多个 mode 共用一份；late/blocked 为原始状态计数",
    en: "Source: snapshot avg_ms/done_n aggregated from stage_runs per stage; modes of one stage share the same figures; late/blocked are raw status counts",
  },

  "dash.noteTotals": { zh: "台账总量", en: "Ledger totals" },
  "dash.noteTotalsHint": { zh: "PG 台账里的持久计数", en: "Persistent counts from the ledger" },
  "dash.totalTasks": { zh: "任务", en: "Tasks" },
  "dash.noTotals": { zh: "暂无总量", en: "No totals yet" },
  "dash.footTotals": {
    zh: "数据源 GET /api/totals，兜底大屏快照 totals",
    en: "Source: GET /api/totals, falling back to the big-screen snapshot totals",
  },

  "dash.noteSchedule": { zh: "巡检调度", en: "Inspection scheduler" },
  "dash.noteScheduleHint": {
    zh: "谁在什么时候把任务推给 Monitor",
    en: "Who pushes work to Monitor, and when",
  },
  "dash.schedOn": { zh: "调度器已开启", en: "Scheduler enabled" },
  "dash.schedOff": { zh: "调度器已停用", en: "Scheduler disabled" },
  "dash.schedCount": { zh: "启用计划 {done}/{total}", en: "Enabled plans {done}/{total}" },
  "dash.schedTick": { zh: "每 {n} 秒轮一次", en: "ticked every {n} s" },
  "dash.schedNext": { zh: "下次触发", en: "Next run" },
  "dash.schedLast": { zh: "上次触发", en: "Last run" },
  "dash.noSchedule": { zh: "暂无巡检计划", en: "No inspection plans yet" },
  "dash.footInspections": { zh: "数据源 GET /api/inspections", en: "Source: GET /api/inspections" },

  /* 需要注意 */
  "dash.attention": { zh: "需要注意", en: "Needs attention" },
  "dash.attentionHint": {
    zh: "点一行直接去对应的处理页面",
    en: "Pick a row to jump to the page that handles it",
  },
  "dash.noAttention": { zh: "没有需要注意的异常", en: "Nothing needs attention" },
  "dash.noAttentionHint": {
    zh: "DLQ、blocked 任务、队列积压与降级计划都为 0。",
    en: "DLQ, blocked tasks, queue backlog and degraded plans are all 0.",
  },
  "dash.footAttention": {
    zh: "汇总自 totals/stats/snapshot，只列有数值的一项",
    en: "Aggregated from totals/stats/snapshot; only items with a non-zero value are listed",
  },
  "dash.canvasFlow": { zh: "编排画布（生效版本）", en: "Orchestration canvas (active version)" },
  "dash.canvasFlowRunning": { zh: "在途任务 {n}", en: "running tasks {n}" },
  "dash.canvasFlowOff": { zh: "接管未开", en: "takeover off" },
  "dash.taskDist": { zh: "任务分布", en: "Task distribution" },
  "dash.noTaskDist": { zh: "暂无任务分布", en: "No task distribution yet" },
  "dash.ticketsReviews": { zh: "工单与评审", en: "Tickets and reviews" },
  "dash.noTickets": { zh: "暂无工单与评审记录", en: "No ticket or review records yet" },
  "dash.fixRegressions": { zh: "修复与回归", en: "Fixes and regressions" },
  "dash.noFix": { zh: "暂无修复与回归记录", en: "No fix or regression records yet" },
  "dash.kbPlans": { zh: "知识与计划", en: "Knowledge and plans" },
  "dash.noKb": { zh: "暂无知识与计划统计", en: "No knowledge or plan statistics yet" },
  "dash.recentScans": { zh: "最近扫描", en: "Recent scans" },
  "dash.noScans": { zh: "暂无扫描记录", en: "No scan records yet" },

  "dash.attentionDlq": { zh: "DLQ 待处理 {n} 条", en: "{n} items waiting in the DLQ" },
  "dash.attentionDlqDesc": {
    zh: "死信队列有消息未收口 · 到运行状态页看失败原因",
    en: "Messages in the dead-letter queue are unresolved · see failure reasons on the Runtime page",
  },
  "dash.attentionBlocked": { zh: "{n} 个任务处于 blocked", en: "{n} tasks are blocked" },
  "dash.attentionBlockedDesc": {
    zh: "编排被阻断 · 到任务台账按 blocked 筛选定位",
    en: "Orchestration is blocked · filter the task ledger by blocked to locate them",
  },
  "dash.attentionDegraded": { zh: "{n} 个计划为 degraded", en: "{n} plans are degraded" },
  "dash.attentionDegradedDesc": {
    zh: "计划走了降级路径 · 到 Workflow 编排页核对步骤链",
    en: "Plans took a degraded path · check the step chain on the Workflow page",
  },
  "dash.attentionBroker": {
    zh: "RabbitMQ 管理口不可达",
    en: "RabbitMQ management endpoint is unreachable",
  },
  "dash.attentionBrokerDesc": {
    zh: "队列与消费者读数缺失 · 到总线页看 broker 状态",
    en: "Queue and consumer readings are missing · check the broker on the Bus page",
  },
  "dash.attentionReply": {
    zh: "回程队列还有 {n} 条没被编排层收走",
    en: "{n} reply messages have not been consumed by the orchestrator",
  },
  "dash.attentionReplyDesc": {
    zh: "agent 已回话但结果还没进台账 · 到总线页看回程链路",
    en: "Agents replied but the result has not reached the ledger · check the reply path on the Bus page",
  },
  "dash.attentionCmd": {
    zh: "指令队列积压 {n} 条",
    en: "{n} commands are backed up on agent command queues",
  },
  "dash.attentionCmdDesc": {
    zh: "命令排在队列里等消费者 · 到总线页核对消费者是否在线",
    en: "Commands are waiting for a consumer · verify consumers are online on the Bus page",
  },
  "dash.attentionSched": { zh: "{n} 个巡检计划上次执行失败", en: "{n} inspection plans failed their last run" },
  "dash.attentionSchedDesc": {
    zh: "巡检没按时把任务推进来 · 到巡检页看错误码与下次触发",
    en: "Inspections did not feed work on time · see the error code and next run on the Inspections page",
  },

  /* 分布表每行前缀：后面跟的都是后端原始值 */
  "dash.rowTicket": { zh: "工单 {status}", en: "Ticket {status}" },
  "dash.rowReview": { zh: "评审 {gate} · {verdict}", en: "Review {gate} · {verdict}" },
  "dash.rowFix": { zh: "修复 {type}", en: "Fix {type}" },
  "dash.rowRegression": {
    zh: "回归 {mode} · 是否回归：{flag}",
    en: "Regression {mode} · regressed: {flag}",
  },
  "dash.rowKnowledge": { zh: "知识 {kind}", en: "Knowledge {kind}" },
  "dash.rowPlan": { zh: "计划 {source}", en: "Plan {source}" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
