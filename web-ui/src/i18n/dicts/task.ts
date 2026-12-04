/** 任务详情页文案。
 *  不翻译：stage 名、mode code、status / signal / verdict 等后端原始值，
 *  以及 plan_id、YAML sha256 这类字段名（本来就是英文标识）。 */
const dict = {
  "task.tabOverview": { zh: "概览", en: "Overview" },
  "task.tabSteps": { zh: "步骤", en: "Steps" },
  "task.tabFindings": { zh: "证据与结论", en: "Evidence & findings" },
  "task.tabOutput": { zh: "产物", en: "Outputs" },

  // 重放对话框
  "task.replayTitle": { zh: "重放这个任务？", en: "Replay this task?" },
  "task.replayContent": {
    zh: "会重新投递 {id} 的首个阶段命令（attempt 递增，历史保留）。",
    en: "This redelivers the first stage command of {id} (attempt increments, history is kept).",
  },
  "task.replayConfirm": { zh: "重放", en: "Replay" },
  "task.replayDone": { zh: "已重放，稍后刷新看新记录", en: "Replayed — refresh shortly to see the new record" },
  "task.replayRejected": { zh: "重放被拒绝", en: "Replay was rejected" },
  "task.replayFailed": { zh: "重放失败：{msg}", en: "Replay failed: {msg}" },
  "task.replayAria": { zh: "重放这个任务", en: "Replay this task" },
  "task.downloadYamlAria": { zh: "下载计划 YAML", en: "Download plan YAML" },
  "task.backToList": { zh: "任务列表", en: "Task list" },

  // 概览
  "task.progressTitle": { zh: "这个任务现在到哪一步", en: "Where this task stands" },
  "task.legacyNoDispatch": { zh: "换代前的历史 id：没有下发批次", en: "(legacy: no dispatch batch)" },
  "task.kPipeline": { zh: "pipeline", en: "Pipeline" },
  "task.kDispatchSeg": { zh: "下发随机段（在「任务」页搜它可以看整批）", en: "Dispatch segment (search it on the Tasks page for the whole batch)" },
  "task.kWorkflow": { zh: "命中 Workflow", en: "Matched workflow" },
  "task.workflowNone": { zh: "（未命中注册表）", en: "(not in the registry)" },
  "task.kScenario": { zh: "场景提示", en: "Scenario hint" },
  "task.kSourceJobBuild": { zh: "来源 / job / build", en: "Source / job / build" },
  "task.kSignature": { zh: "签名", en: "Signature" },
  "task.kBlocked": { zh: "blocked 原因", en: "Blocked reason" },
  "task.kCreatedUpdated": { zh: "创建 / 更新", en: "Created / updated" },

  // 计划
  "task.planTitle": { zh: "用的哪份计划", en: "Which plan was used" },
  "task.kSource": { zh: "来源", en: "Source" },
  "task.kModelValidator": { zh: "模型 / 校验器", en: "Model / validator" },
  "task.kRationale": { zh: "理由", en: "Rationale" },
  "task.planYaml": { zh: "计划 YAML（封存副本）", en: "Plan YAML (archived copy)" },
  "task.noPlanTitle": { zh: "这个任务没有封存计划", en: "This task has no archived plan" },
  "task.noPlanHint": {
    zh: "没有计划说明它还没进入编排，或计划来源被拒绝。",
    en: "No plan means it has not reached the orchestrator yet, or its plan source was rejected.",
  },

  // 步骤
  "task.traceTitle": { zh: "执行轨迹（{n} 次 stage 运行）", en: "Execution trace ({n} stage runs)" },
  "task.colKeyOutput": { zh: "关键输出", en: "Key output" },
  "task.noTrace": { zh: "还没有 stage 运行记录", en: "No stage runs yet" },

  // 证据与结论
  "task.evidenceTitle": { zh: "证据（{n} 条）", en: "Evidence ({n})" },
  "task.noEvidence": { zh: "没有落库证据", en: "No evidence stored" },
  "task.reviewsTitle": { zh: "门禁结论（{n} 次）", en: "Gate verdicts ({n})" },
  "task.round": { zh: "第 {n} 轮", en: "round {n}" },
  "task.noReviews": { zh: "没有走到门禁", en: "No gate was reached" },
  "task.findingsTitle": { zh: "修复 / 复现 / 回归", en: "Remediation / repro / regression" },
  "task.verifyLabel": { zh: "复现验证 · {mode}", en: "Reproduction check · {mode}" },
  "task.reproducible": { zh: "可复现={v}", en: "reproducible={v}" },
  "task.fixVerified": { zh: "修复已验证={v}", en: "fix verified={v}" },
  "task.remediationLabel": { zh: "修复 · {type}", en: "Remediation · {type}" },
  "task.riskValue": { zh: "风险={v}", en: "risk={v}" },
  "task.fixed": { zh: "已修复", en: "fixed" },
  "task.unconfirmed": { zh: "未确认", en: "unconfirmed" },
  "task.regressionLabel": { zh: "回归判定 · {mode}", en: "Regression verdict · {mode}" },
  "task.isRegression": { zh: "是回归", en: "is a regression" },
  "task.notRegression": { zh: "非回归", en: "not a regression" },
  "task.commitUnknown": { zh: "未定位", en: "not located" },
  "task.noFindings": { zh: "还没有修复或回归记录", en: "No remediation or regression records yet" },

  // 产物
  "task.ticketsTitle": { zh: "工单（{n} 张）", en: "Tickets ({n})" },
  "task.ticketNone": { zh: "（未建单）", en: "(no ticket filed)" },
  "task.noTickets": { zh: "没有生成工单", en: "No tickets created" },
  "task.kbTitle": { zh: "写回知识库（{n} 条）", en: "Knowledge base write-back ({n})" },
  "task.noKb": { zh: "这个任务没有写回知识库", en: "This task wrote nothing back to the knowledge base" },

  // 404
  "task.notFound": { zh: "找不到任务 {id}", en: "Task {id} not found" },
  "task.notFoundHint": {
    zh: "它可能还没被编排接住，或者 id 拼错了。",
    en: "It may not have been picked up by the orchestrator yet, or the id is misspelled.",
  },
  "task.goTasks": { zh: "去任务列表看看", en: "Open the task list" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
