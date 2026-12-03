/** 任务台账页文案。status / signal / plan_source / workflow_key 等是后端原始值，不翻译。 */
const dict = {
  "tasks.subtitle": {
    zh: "巡检任务台账：pipeline 级 task，点开看 job 级 subtask",
    en: "Inspection task ledger: pipeline-level tasks, click one for its job-level subtasks",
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
  "tasks.subtaskFilterPlaceholder": {
    zh: "按 subtaskid 或 job 过滤",
    en: "Filter by subtaskid or job",
  },
  "tasks.subtaskFilterAria": {
    zh: "按 subtaskid 或 job 过滤",
    en: "Filter by subtaskid or job",
  },
  "tasks.subtaskCount": { zh: "子任务 {done}/{n}", en: "subtasks {done}/{n}" },
  "tasks.groupAria": { zh: "{group}筛选", en: "{group} filter" },
  "tasks.noTasks": { zh: "还没有巡检任务", en: "No inspection tasks yet" },
  "tasks.noTasksHint": {
    zh: "去巡检页建一条巡检计划（到点自动下发），或直接「手动跑一轮」——每个 pipeline 会拆出一个 task。",
    en: "Create an inspection plan on the Inspections page (dispatched automatically when due), or just use “Run one round now” — each pipeline yields one task.",
  },
  "tasks.clearFilter": { zh: "清除过滤", en: "Clear filter" },
  "tasks.clearChipFilters": { zh: "清除筛选", en: "Clear filters" },
  "tasks.subtasksOf": { zh: "子任务 · {pipeline}", en: "Subtasks · {pipeline}" },
  "tasks.noMatch": { zh: "没有匹配的子任务", en: "No subtasks match" },
  "tasks.noSubtasksYet": { zh: "这条 task 下还没有子任务", en: "This task has no subtasks yet" },
  "tasks.noSubtasksHint": {
    zh: "放宽筛选条件，或回到巡检页再跑一轮。",
    en: "Relax the filters, or go back to the Inspections page and run another round.",
  },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
