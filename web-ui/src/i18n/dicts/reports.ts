/** 日报页文案。报表正文本身（report_md / metrics 的键值）是后端产物，不翻译。 */
const dict = {
  "reports.title": { zh: "日报", en: "Daily report" },
  "reports.tabBody": { zh: "正文", en: "Body" },
  "reports.tabData": { zh: "数据", en: "Data" },
  "reports.prevDay": { zh: "前一天", en: "Previous day" },
  "reports.nextDay": { zh: "后一天", en: "Next day" },
  "reports.dateLabel": { zh: "日报日期", en: "Report date" },
  "reports.generating": { zh: "生成中…", en: "Generating…" },
  "reports.generateDay": { zh: "生成这一天日报", en: "Generate this day's report" },
  "reports.generatedOk": {
    zh: "已生成 {day} 的日报（{status}）",
    en: "Report for {day} generated ({status})",
  },
  "reports.generateFailed": { zh: "生成失败：{msg}", en: "Generation failed: {msg}" },
  "reports.metricCount": { zh: "{n} 条", en: "{n} items" },
  "reports.missingTitle": { zh: "没有 {day} 的日报", en: "No report for {day}" },
  "reports.missingHint": {
    zh: "日报由 reporting.daily 生成；也可以点上方按钮立刻出一版。",
    en: "Reports come from reporting.daily; you can also press the button above to produce one right away.",
  },
  "reports.generateFor": { zh: "生成 {day} 的日报", en: "Generate the report for {day}" },
  "reports.metaLine": {
    zh: "报表日 {day} · 发布 {time}",
    en: "Report day {day} · published {time}",
  },
  "reports.subtasksTitle": { zh: "这一天的子任务", en: "Subtasks for this day" },
  "reports.subtaskDesc": { zh: "查看该子任务的分诊过程", en: "View this subtask's triage history" },
  "reports.noSubtasks": { zh: "这天没有记录到子任务", en: "No subtasks were recorded for this day" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
