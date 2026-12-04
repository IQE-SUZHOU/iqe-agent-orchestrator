/** 任务台账页文案。status / signal / plan_source / workflow_key 等是后端原始值，不翻译。 */
const dict = {
  "tasks.subtitle": {
    zh: "巡检任务台账：pipeline 级 task，点开看 job 级 task",
    en: "Inspection task ledger: pipeline-level tasks, click one for its job-level tasks",
  },
  "tasks.hint": { zh: "数据来自 GET /api/tasks", en: "Data comes from GET /api/tasks" },
  "tasks.autoLabel": {
    zh: "自动刷新任务台账（每 5 秒）",
    en: "Auto-refresh the task ledger (every 5 s)",
  },
  "tasks.refreshAria": { zh: "刷新任务与指标", en: "Refresh tasks and metrics" },
  "tasks.inspections": { zh: "巡检任务", en: "Inspection tasks" },
  "tasks.localSearch": { zh: "本地搜索", en: "Local search" },
  "tasks.taskFilterPlaceholder": {
    zh: "按 taskid / pipeline / scan 过滤",
    en: "Filter by taskid / pipeline / scan",
  },
  "tasks.taskFilterAria": { zh: "按 taskid 或 pipeline 过滤", en: "Filter by taskid or pipeline" },
  "tasks.batchSearchPlaceholder": {
    zh: "按 taskid 或 job 过滤",
    en: "Filter by taskid or job",
  },
  "tasks.batchSearchAria": {
    zh: "按 taskid 或 job 过滤",
    en: "Filter by taskid or job",
  },
  "tasks.groupAria": { zh: "{group}筛选", en: "{group} filter" },
  "tasks.noTasks": { zh: "还没有巡检任务", en: "No inspection tasks yet" },
  "tasks.noTasksHint": {
    zh: "去巡检页建一条巡检计划（到点自动下发），或直接「手动跑一轮」——每个 pipeline 会拆出一个 task。",
    en: "Create an inspection plan on the Inspections page (dispatched automatically when due), or just use “Run one round now” — each pipeline yields one task.",
  },
  "tasks.clearFilter": { zh: "清除过滤", en: "Clear filter" },
  "tasks.clearChipFilters": { zh: "清除筛选", en: "Clear filters" },
  "tasks.batchOf": { zh: "同一次下发的任务 · {pipeline}", en: "Tasks from this dispatch · {pipeline}" },
  "tasks.dispatchLabel": { zh: "下发 {id}", en: "dispatch {id}" },
  "tasks.legacyNoBatch": { zh: "换代前的历史 id，没有下发批次信息", en: "Legacy id from before the switch: no dispatch batch" },
  "tasks.triggerRandNote": { zh: "反查这批：/api/trigger/{rand}", en: "Look the batch up: /api/trigger/{rand}" },
  "tasks.noMatch": { zh: "没有匹配的任务", en: "No tasks match" },
  "tasks.noBatchYet": { zh: "这条 task 下还没有任务", en: "This task has no tasks yet" },
  "tasks.noBatchHint": {
    zh: "放宽筛选条件，或回到巡检页再跑一轮。",
    en: "Relax the filters, or go back to the Inspections page and run another round.",
  },
  /* ── workflow 阶段链（task 台账新增：排序 / 阶段轨 / 阶段详情） ── */
  "tasks.sortNote": {
    zh: "已按 taskid 内嵌时间倒序排列",
    en: "Sorted by the timestamp embedded in the taskid, newest first",
  },
  "tasks.stageFlowTitle": { zh: "工作流阶段", en: "Workflow stages" },
  "tasks.flowActual": { zh: "实际流程 · {key}", en: "Actual flow · {key}" },
  "tasks.flowMulti": { zh: "实际流程 · {n} 条计划", en: "Actual flow · {n} plans" },
  "tasks.flowDefault": {
    zh: "还没下发计划，先按默认流程占位",
    en: "No plan dispatched yet — placeholder built from the default flow",
  },
  "tasks.flowEmpty": { zh: "暂无阶段数据", en: "No stage data yet" },
  "tasks.flowLoading": { zh: "阶段载入中", en: "Loading stages" },
  "tasks.flowNotLoaded": { zh: "阶段未载入", en: "Stages not loaded" },
  "tasks.flowFailed": {
    zh: "阶段数据读取失败，刷新可重试",
    en: "Could not load stage data — refresh to retry",
  },
  "tasks.stageDone": { zh: "完成", en: "Done" },
  "tasks.stageRunning": { zh: "进行中", en: "In progress" },
  "tasks.stagePending": { zh: "未执行", en: "Not started" },
  "tasks.stageFailed": { zh: "受阻", en: "Blocked" },
  "tasks.stageChipAria": {
    zh: "{stage}：{state}（{done}/{total} 个任务已完成）",
    en: "{stage}: {state} ({done}/{total} tasks done)",
  },
  "tasks.stageHint": {
    zh: "点阶段看它的输入、处理过程与输出",
    en: "Click a stage to see its input, processing and output",
  },
  "tasks.stageDetailTitle": { zh: "阶段详情 · {stage}", en: "Stage detail · {stage}" },
  "tasks.stageFromTask": { zh: "取自任务 {id}", en: "From task {id}" },
  "tasks.stageSwitch": { zh: "换任务", en: "Switch task" },
  "tasks.stageNoTask": {
    zh: "还没有任务跑到这一阶段",
    en: "No task has reached this stage yet",
  },
  "tasks.stageInput": { zh: "输入", en: "Input" },
  "tasks.stageProcess": { zh: "处理过程", en: "Processing" },
  "tasks.stageOutput": { zh: "输出", en: "Output" },
  "tasks.inputPrev": {
    zh: "上一步（{stage}）的输出",
    en: "Output of the previous stage ({stage})",
  },
  "tasks.inputPayload": { zh: "任务原始入参", en: "Original task payload" },
  "tasks.inputGap": {
    zh: "后端 trace 不带逐阶段入参，这里给的是链路上最接近它的值。",
    en: "The backend trace carries no per-stage input; this is the closest value on the chain.",
  },
  "tasks.inputNone": { zh: "没有可读的入参", en: "No input available" },
  "tasks.runsN": { zh: "{n} 次运行", en: "{n} runs" },
  "tasks.noRuns": {
    zh: "本阶段还没有运行记录",
    en: "No runs recorded for this stage yet",
  },
  "tasks.attemptN": { zh: "第 {n} 次", en: "attempt {n}" },
  "tasks.outputNone": { zh: "本阶段没有输出", en: "No output for this stage" },
  "tasks.closeDetail": { zh: "收起阶段详情", en: "Hide stage detail" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
