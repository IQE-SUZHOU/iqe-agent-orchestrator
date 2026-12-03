/** 运行状态页文案。stage / mode / step_id / idempotency_key 这些字段名与状态值是后端原始值，不翻译。 */
const dict = {
  "ops.subtitle": {
    zh: "Stage 执行分布、死信队列、探活与进程计数器",
    en: "Stage run distribution, dead-letter queue, health probes and process counters",
  },
  "ops.hint": {
    zh: "数据来自 /api/stats、/api/dlq、/api/counters、/healthz、/readyz",
    en: "Data comes from /api/stats, /api/dlq, /api/counters, /healthz and /readyz",
  },
  "ops.autoRefreshLabel": { zh: "自动刷新运行状态", en: "Auto-refresh runtime status" },
  "ops.stageExecutions": { zh: "Stage 执行", en: "Stage runs" },
  "ops.stageValue": { zh: "{n} 次 · 平均 {avg} ms", en: "{n} runs · avg {avg} ms" },
  "ops.noStageRuns": { zh: "还没有 stage_runs 记录", en: "No stage_runs records yet" },
  "ops.dlq": { zh: "死信队列 DLQ", en: "Dead-letter queue DLQ" },
  "ops.dlqEmpty": { zh: "DLQ 为空", en: "DLQ is empty" },
  "ops.dlqEmptyHint": {
    zh: "说明总线命令都被正常消费；注入演练的 bad_command 会往这里写一条。",
    en: "Every bus command was consumed normally; the bad_command injection drill writes one entry here.",
  },
  "ops.probes": { zh: "探活", en: "Health probes" },
  "ops.counters": { zh: "进程计数器", en: "Process counters" },
  "ops.noData": { zh: "（无数据）", en: "(no data)" },
  "ops.injectSummary": {
    zh: "故障注入演练（POST /api/ops/inject）",
    en: "Fault injection drill (POST /api/ops/inject)",
  },
  // 警告句里嵌了 <strong>，拆三段，英文各自带好自己的空格
  "ops.injectWarnA": { zh: "这会", en: "This " },
  "ops.injectWarnBold": { zh: "真的往总线发命令", en: "really sends commands onto the bus" },
  "ops.injectWarnB": {
    zh: "，用来验证幂等去重与 DLQ 落库；请先确认当前环境可以接收测试子任务。",
    en: " — it verifies idempotent de-duplication and DLQ persistence; first make sure this environment can accept test subtasks.",
  },
  "ops.injectGroupAria": { zh: "注入类型", en: "Injection type" },
  "ops.kindDuplicate": { zh: "重复命令（幂等）", en: "Duplicate command (idempotency)" },
  "ops.kindDuplicateNote": {
    zh: "同 idempotency_key 连发多次，只应落一份证据",
    en: "Publish several times with the same idempotency_key — only one piece of evidence should land",
  },
  "ops.kindBad": { zh: "非法 mode（进 DLQ）", en: "Invalid mode (into DLQ)" },
  "ops.kindBadNote": {
    zh: "发一个不存在的 mode，应进死信队列；幂等键必须没被消费过",
    en: "Send a mode that does not exist — it should go to the dead-letter queue; the idempotency key must not have been consumed",
  },
  "ops.injectNotInDlq": {
    zh: "已发布但没进 DLQ：幂等键 {key} 已被消费过，换 subtask_id / step / attempt 再试",
    en: "Published but not in the DLQ: idempotency key {key} was already consumed — change subtask_id / step / attempt and try again",
  },
  "ops.injectOk": { zh: "注入完成：{id}", en: "Injection complete: {id}" },
  "ops.injectFailed": { zh: "注入失败：{msg}", en: "Injection failed: {msg}" },
  "ops.subtaskIdLabel": {
    zh: "subtask_id（留空自动生成）",
    en: "subtask_id (leave blank to auto-generate)",
  },
  "ops.injecting": { zh: "注入中…", en: "Injecting…" },
  "ops.injectNow": { zh: "执行注入", en: "Run injection" },
  "ops.publishedLabel": { zh: "已发命令", en: "Commands published" },
  "ops.timesUnit": { zh: "{n} 次", en: "{n} times" },
  "ops.evidenceLabel": { zh: "落库证据", en: "Evidence rows" },
  "ops.dlqRowsLabel": { zh: "进入 DLQ", en: "Into DLQ" },
  "ops.rowsUnit": { zh: "{n} 行", en: "{n} rows" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
