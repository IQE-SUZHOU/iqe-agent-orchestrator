/** 工作台页文案。status / signal / change_type / kind 等是后端原始值，不翻译。 */
const dict = {
  "dash.subtitle": {
    zh: "编排运行概览：指标、分布与需要注意的事",
    en: "Overview of the orchestration run: metrics, distributions and what needs attention",
  },
  "dash.hint": {
    zh: "数据来自 /api/totals 与 /api/stats",
    en: "Data comes from /api/totals and /api/stats",
  },
  "dash.autoNote": { zh: "自动刷新 5s", en: "Auto refresh 5s" },
  "dash.autoLabel": { zh: "自动刷新工作台（每 5 秒）", en: "Auto-refresh the workbench (every 5 s)" },
  "dash.refreshAria": { zh: "刷新工作台数据", en: "Refresh workbench data" },
  "dash.loadFailed": { zh: "读取失败：{msg}", en: "Read failed: {msg}" },
  "dash.loadFailedHint": {
    zh: "已保留上一次读取结果，可稍后重试。",
    en: "The previous result is kept; try again later.",
  },
  "dash.metrics": { zh: "指标", en: "Metrics" },
  "dash.attention": { zh: "需要注意", en: "Needs attention" },
  "dash.noAttention": { zh: "没有需要注意的异常", en: "Nothing needs attention" },
  "dash.noAttentionHint": {
    zh: "DLQ、blocked 子任务与降级计划都为 0。",
    en: "DLQ, blocked subtasks and degraded plans are all 0.",
  },
  "dash.subtaskDist": { zh: "子任务分布", en: "Subtask distribution" },
  "dash.noSubtaskDist": { zh: "暂无子任务分布", en: "No subtask distribution yet" },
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
  "dash.attentionBlocked": { zh: "{n} 个子任务处于 blocked", en: "{n} subtasks are blocked" },
  "dash.attentionBlockedDesc": {
    zh: "编排被阻断 · 到任务台账按 blocked 筛选定位",
    en: "Orchestration is blocked · filter the task ledger by blocked to locate them",
  },
  "dash.attentionDegraded": { zh: "{n} 个计划为 degraded", en: "{n} plans are degraded" },
  "dash.attentionDegradedDesc": {
    zh: "计划走了降级路径 · 到计划页核对步骤链",
    en: "Plans took a degraded path · check the step chain on the Plans page",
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
