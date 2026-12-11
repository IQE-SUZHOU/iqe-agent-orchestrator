/** 检查点与暂停页（review-pauses）：断点链 + 待复核收件箱。一个键两句话。 */
const dict = {
  "checkpoints.title": { zh: "检查点与暂停", en: "Checkpoints & pauses" },
  "checkpoints.subtitle": {
    zh: "在任务链上预设断点，流程跑到断点处暂停，等人工复核后继续",
    en: "Set breakpoints on the task chain; the run pauses there until a human decides",
  },
  "checkpoints.hint": {
    zh: "断点是一次性的：按「任务 + 步骤」登记在步骤的入边上（点击两步之间的横线），流程到达该步才暂停（不是点了立刻停），暂停的瞬间断点自动拆除；重试/回环再经过同一步不会停，想再停就再点一次横线。",
    en: "Breakpoints are one-shot: registered per task+step on the step's incoming edge (click the line between two steps), the run pauses on arrival (not immediately), and the breakpoint is consumed the moment it fires. Re-entering the same step (retry/loop) will not pause again — set another one to do so.",
  },
  "checkpoints.taskLabel": { zh: "选择任务", en: "Select task" },
  // 任务筛选 combobox（方案 A）：触发钮占位、下拉顶部搜索框、空态、快捷键提示
  "checkpoints.taskChoose": { zh: "点击选择任务", en: "Click to select a task" },
  "checkpoints.taskFilterPh": {
    zh: "粘贴 / 输入片段筛选（id / 工作流 / 状态）",
    en: "Paste or type to filter (id / workflow / status)",
  },
  "checkpoints.taskNoMatch": {
    zh: "无匹配任务 — 换个片段试试",
    en: "No matching task — try another fragment",
  },
  "checkpoints.taskHint": {
    zh: "↑↓ 高亮 · Enter 选中 · Esc 清词 / 关闭",
    en: "↑↓ highlight · Enter select · Esc clear / close",
  },
  // 任务下拉「暂停×N」徽标：n = 该任务台账行数（waiting+done，counts 端点聚合）
  "checkpoints.taskLedgerBadge": { zh: "暂停×{n}", en: "pauses ×{n}" },
  "checkpoints.taskNone": { zh: "暂无任务，先触发一次巡检", en: "No tasks yet — trigger a scan first" },
  "checkpoints.chainTitle": { zh: "任务链与断点", en: "Task chain & breakpoints" },
  "checkpoints.chainEmpty": {
    zh: "该任务还没有计划链数据（未被编排接住或 progress 为空）",
    en: "No plan chain for this task yet (not picked up, or progress is empty)",
  },
  "checkpoints.bpSet": { zh: "已设断点", en: "breakpoint set" },
  "checkpoints.bpNone": { zh: "无断点", en: "no breakpoint" },
  "checkpoints.bpAdded": { zh: "断点已设：{step}", en: "Breakpoint set: {step}" },
  "checkpoints.bpRemoved": { zh: "断点已拆：{step}", en: "Breakpoint removed: {step}" },
  "checkpoints.waitingBadge": { zh: "等待审核", en: "Needs review" },
  "checkpoints.sectionPauses": { zh: "待人工复核", en: "Awaiting review" },
  "checkpoints.tabWaiting": { zh: "待复核", en: "Waiting" },
  "checkpoints.tabAll": { zh: "全部", en: "All" },
  "checkpoints.emptyPauses": { zh: "暂无暂停记录", en: "No pause records" },
  "checkpoints.emptyPausesTask": {
    zh: "该任务暂无暂停记录",
    en: "No pauses recorded for this task",
  },
  "checkpoints.histTip": {
    zh: "在 {step} 前曾暂停 ×{n} · 最近 {time} · {action}",
    en: "Paused ×{n} before {step} · last {time} · {action}",
  },
  "checkpoints.pauseDesc": {
    zh: "{mode} · 第 {attempt} 次尝试 · 暂停 {time}",
    en: "{mode} · attempt {attempt} · paused {time}",
  },
  "checkpoints.pauseDescDecided": {
    zh: "{mode} · 第 {attempt} 次尝试 · 暂停 {pausedAt} · 复核 {decidedAt}",
    en: "{mode} · attempt {attempt} · paused {pausedAt} · decided {decidedAt}",
  },
  "checkpoints.actionConfirm": { zh: "确认放行", en: "confirmed" },
  "checkpoints.actionOverride": { zh: "改判放行", en: "overridden" },
  "checkpoints.actionReject": { zh: "废弃任务", en: "rejected" },
  "checkpoints.outputLabel": { zh: "暂停时的 agent 输出", en: "Agent output at pause" },
  "checkpoints.overrideLabel": {
    zh: "覆盖输出 JSON（仅改判需要，须通过该 mode 的契约校验）",
    en: "Override output JSON (override only; must pass the mode contract)",
  },
  "checkpoints.actorLabel": { zh: "复核人", en: "Reviewer" },
  "checkpoints.reasonLabel": { zh: "理由（可选）", en: "Reason (optional)" },
  "checkpoints.confirmBtn": { zh: "确认按原输出继续", en: "Confirm & continue" },
  "checkpoints.overrideBtn": { zh: "改判：用覆盖输出继续", en: "Override & continue" },
  "checkpoints.rejectBtn": { zh: "废弃任务", en: "Reject task" },
  "checkpoints.dialogTitle": { zh: "投递人工决定", en: "Send decision" },
  "checkpoints.dialogBody": {
    zh: "将对 {pause} 投递 {action} 决定，任务从该步继续跑。",
    en: "Send a {action} decision for {pause}; the task resumes from this step.",
  },
  "checkpoints.rejectDialogTitle": { zh: "废弃这个任务？", en: "Reject this task?" },
  "checkpoints.rejectDialogBody": {
    zh: "废弃后任务直接进终态「已阻断」，不再写业务产物、不再往下跑；此操作不可撤销（可人工重放开新代次）。将对 {pause} 投递 reject。",
    en: "Rejecting sends the task to a terminal blocked state: no business writes, no further routing. This cannot be undone (a manual replay starts a new generation). Sends reject for {pause}.",
  },
  "checkpoints.metricsLine": {
    zh: "当前等待 {n} 项 · 最老等待 {age}",
    en: "{n} waiting · oldest {age}",
  },
  "checkpoints.noWait": { zh: "无", en: "none" },
  "checkpoints.dialogOk": { zh: "确认投递", en: "Send" },
  "checkpoints.dialogCancel": { zh: "取消", en: "Cancel" },
  "checkpoints.resumeOk": { zh: "决定已投递，任务恢复中", en: "Decision sent; task resuming" },
  "checkpoints.jsonBad": {
    zh: "覆盖输出不是合法的 JSON 对象",
    en: "Override output is not a valid JSON object",
  },
  "checkpoints.decidedLine": {
    zh: "已复核 {action} · {actor} · {time}",
    en: "Reviewed {action} · {actor} · {time}",
  },
  "checkpoints.autoRefresh": { zh: "自动刷新", en: "Auto refresh" },
  "checkpoints.autoRefreshTip": {
    zh: "开：每 3 秒自动刷新任务链与待审清单，并自动跟随最新 / 待审中的任务\n关：停止自动刷新，选中任务固定不变，切页签 / 选任务时才重新加载",
    en: "On: refresh the chain and inbox every 3s and auto-follow the latest / waiting task\nOff: manual refresh only; your selected task stays put until you switch tab or task",
  },
  "checkpoints.refresh": { zh: "刷新", en: "Refresh" },
  "checkpoints.loadFailed": { zh: "加载失败：{msg}", en: "Load failed: {msg}" },
  "checkpoints.stateWaiting": { zh: "等待审核", en: "Waiting review" },
  "checkpoints.stateResuming": { zh: "恢复中", en: "Resuming" },
  "checkpoints.stateDone": { zh: "已复核", en: "Reviewed" },
  "checkpoints.actorMissing": { zh: "请先填复核人", en: "Fill in the reviewer first" },
  "checkpoints.linkBpAdd": { zh: "在 {step} 前设断点", en: "Set breakpoint before {step}" },
  "checkpoints.linkBpRemove": { zh: "拆掉 {step} 前的断点", en: "Remove breakpoint before {step}" },
  "checkpoints.linkDone": { zh: "已完成，不可设断点", en: "Step completed; breakpoints disabled" },
  "checkpoints.linkWaiting": {
    zh: "「{step}」派发前暂停，等待人工审核",
    en: "Paused before {step}; awaiting human review",
  },
  "checkpoints.tourTitle": { zh: "怎么在链上设断点？", en: "How to set a breakpoint?" },
  "checkpoints.tourBody": {
    zh: "点两步之间的横线，可让流程在这一步派发前暂停一次；线中点圆钮转虚线章表示已设断点，引擎命中即自动拆除——命中后线上转实色橙章、下方挂「等待审核」，复核后任务从这一步继续。",
    en: "Click the line between two steps to pause the run once before that step dispatches; a dashed badge marks a set breakpoint, consumed the moment it fires — the line then shows a solid orange seal with a \"Needs review\" pill until a human decides.",
  },
  "checkpoints.tourOk": { zh: "知道了", en: "Got it" },
  /* review-pauses API 的错误码 → 本页文案（后端 detail 只回 code，文案在这里按语言出） */
  "checkpoints.err.reviewNotReady": {
    zh: "评审暂停未就绪（编排层正在启动）",
    en: "Review pauses not ready yet (the orchestrator is still starting)",
  },
  "checkpoints.err.taskNotAdvancing": {
    zh: "task 处于 {status}，不再自动推进，不设断点",
    en: "Task is {status}; it no longer auto-advances, so no breakpoints",
  },
  "checkpoints.err.invalidResume": {
    zh: "action 须为 confirm/override/reject 且 actor 非空",
    en: "action must be confirm/override/reject and actor must not be empty",
  },
  "checkpoints.err.rejectNoOutput": {
    zh: "reject 不得携带 output",
    en: "reject must not carry output",
  },
  "checkpoints.err.overrideNeedsOutput": {
    zh: "override 必须携带 output",
    en: "override must carry output",
  },
  "checkpoints.err.decisionImmutable": {
    zh: "decision 已落库不可变，仅允许同 decision 重试",
    en: "The decision is immutable once recorded; only the same decision can be retried",
  },
  "checkpoints.err.taskNotWaiting": {
    zh: "task 非 waiting_review，不投递决定",
    en: "Task is not waiting_review; decision not delivered",
  },
  "checkpoints.err.pauseNotWaiting": {
    zh: "pause 非 waiting（{status}）或并发未获胜",
    en: "Pause is not waiting ({status}) or a concurrent request won the claim",
  },
  /* 效能三口径内联 KPI（GET /api/review-pauses/stats，doc 16 §5.3）：续在副标题句尾，
     hover 浮出口径；null 指标整枚隐藏（命中率全新库 / 时延无样本 / 恢复未扫描） */
  "checkpoints.kpiHit": { zh: "断点命中率", en: "Hit rate" },
  "checkpoints.kpiLatency": { zh: "人工响应时延 · 中位", en: "Median response" },
  "checkpoints.kpiRecovery": { zh: "恢复成功率", en: "Recovery" },
  "checkpoints.kpiHitTip": {
    zh: "命中率 = 命中拆除的岗 ÷ 总设岗数（≤100%）\n命中 {hits} / 设岗 {placed}（仅 API 一次性断点）",
    en: "Hit rate = fired breakpoints ÷ breakpoints placed (≤100%)\n{hits} fired / {placed} placed (API one-shot breakpoints only)",
  },
  "checkpoints.kpiLatencyTip": {
    zh: "时延 = 复核落账 − 暂停创建（不含 replay 作废行）\nP50 {p50} · P90 {p90} · 样本 {samples}",
    en: "Latency = decided − created (replay-discarded rows excluded)\nP50 {p50} · P90 {p90} · {samples} samples",
  },
  "checkpoints.kpiRecoveryTip": {
    zh: "恢复 = 启动扫描自动续跑成功比（每次启动扫描落库持久累计）\nresumed {resumed} / scanned {scanned}",
    en: "Recovery = auto-resumed share of startup scans (persisted per scan, cumulative)\nresumed {resumed} / scanned {scanned}",
  },
  "checkpoints.kpiNA": { zh: "暂无", en: "n/a" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
