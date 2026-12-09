/** 检查点与暂停页（review-pauses）：断点链 + 待裁决收件箱。一个键两句话。 */
const dict = {
  "checkpoints.title": { zh: "检查点与暂停", en: "Checkpoints & pauses" },
  "checkpoints.subtitle": {
    zh: "在任务链上预设断点，流程跑到断点处暂停，等人工裁决后继续",
    en: "Set breakpoints on the task chain; the run pauses there until a human decides",
  },
  "checkpoints.hint": {
    zh: "断点是一次性的：按「任务 + 步骤」登记，流程到达该步才暂停（不是点了立刻停），暂停的瞬间断点自动拆除；重试/回环再经过同一步不会停，想再停就再点一次圆圈。",
    en: "Breakpoints are one-shot: registered per task+step, the run pauses on arrival (not immediately), and the breakpoint is consumed the moment it fires. Re-entering the same step (retry/loop) will not pause again — set another one to do so.",
  },
  "checkpoints.taskLabel": { zh: "选择任务", en: "Select task" },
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
  "checkpoints.sectionPauses": { zh: "待人工裁决", en: "Awaiting decision" },
  "checkpoints.tabWaiting": { zh: "待裁决", en: "Waiting" },
  "checkpoints.tabAll": { zh: "全部", en: "All" },
  "checkpoints.emptyPauses": { zh: "暂无暂停记录", en: "No pause records" },
  "checkpoints.pauseDesc": {
    zh: "{mode} · 第 {attempt} 次尝试 · {time}",
    en: "{mode} · attempt {attempt} · {time}",
  },
  "checkpoints.outputLabel": { zh: "暂停时的 agent 输出", en: "Agent output at pause" },
  "checkpoints.overrideLabel": {
    zh: "覆盖输出 JSON（仅改判需要，须通过该 mode 的契约校验）",
    en: "Override output JSON (override only; must pass the mode contract)",
  },
  "checkpoints.actorLabel": { zh: "裁决人", en: "Reviewer" },
  "checkpoints.reasonLabel": { zh: "理由（可选）", en: "Reason (optional)" },
  "checkpoints.confirmBtn": { zh: "确认按原输出继续", en: "Confirm & continue" },
  "checkpoints.overrideBtn": { zh: "改判：用覆盖输出继续", en: "Override & continue" },
  "checkpoints.dialogTitle": { zh: "投递人工决定", en: "Send decision" },
  "checkpoints.dialogBody": {
    zh: "将对 {pause} 投递 {action} 决定，任务从该步继续跑。",
    en: "Send a {action} decision for {pause}; the task resumes from this step.",
  },
  "checkpoints.dialogOk": { zh: "确认投递", en: "Send" },
  "checkpoints.dialogCancel": { zh: "取消", en: "Cancel" },
  "checkpoints.resumeOk": { zh: "决定已投递，任务恢复中", en: "Decision sent; task resuming" },
  "checkpoints.jsonBad": {
    zh: "覆盖输出不是合法的 JSON 对象",
    en: "Override output is not a valid JSON object",
  },
  "checkpoints.decidedLine": {
    zh: "已裁决 {action} · {actor} · {time}",
    en: "Decided {action} · {actor} · {time}",
  },
  "checkpoints.autoRefresh": { zh: "自动刷新", en: "Auto refresh" },
  "checkpoints.refresh": { zh: "刷新", en: "Refresh" },
  "checkpoints.loadFailed": { zh: "加载失败：{msg}", en: "Load failed: {msg}" },
  "checkpoints.stateWaiting": { zh: "等待审核", en: "Waiting review" },
  "checkpoints.stateResuming": { zh: "恢复中", en: "Resuming" },
  "checkpoints.stateDone": { zh: "已裁决", en: "Decided" },
  "checkpoints.actorMissing": { zh: "请先填裁决人", en: "Fill in the reviewer first" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
