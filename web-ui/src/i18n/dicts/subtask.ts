/** 子任务详情页文案。
 *  不翻译：stage 名、mode code、status / signal / verdict 等后端原始值，
 *  以及 plan_id、YAML sha256 这类字段名（本来就是英文标识）。 */
const dict = {
  "subtask.tabOverview": { zh: "概览", en: "Overview" },
  "subtask.tabSteps": { zh: "步骤", en: "Steps" },
  "subtask.tabFindings": { zh: "证据与结论", en: "Evidence & findings" },
  "subtask.tabOutput": { zh: "产物", en: "Outputs" },

  // 重放对话框
  "subtask.replayTitle": { zh: "重放这个子任务？", en: "Replay this subtask?" },
  "subtask.replayContent": {
    zh: "会重新投递 {id} 的首个阶段命令（attempt 递增，历史保留）。",
    en: "This redelivers the first stage command of {id} (attempt increments, history is kept).",
  },
  "subtask.replayConfirm": { zh: "重放", en: "Replay" },
  "subtask.replayDone": { zh: "已重放，稍后刷新看新记录", en: "Replayed — refresh shortly to see the new record" },
  "subtask.replayRejected": { zh: "重放被拒绝", en: "Replay was rejected" },
  "subtask.replayFailed": { zh: "重放失败：{msg}", en: "Replay failed: {msg}" },
  "subtask.replayAria": { zh: "重放这个子任务", en: "Replay this subtask" },
  "subtask.downloadYamlAria": { zh: "下载计划 YAML", en: "Download plan YAML" },
  "subtask.backToList": { zh: "任务列表", en: "Task list" },

  // 概览
  "subtask.progressTitle": { zh: "这个子任务现在到哪一步", en: "Where this subtask stands" },
  "subtask.legacyNoTask": { zh: "（legacy：无 task 关联）", en: "(legacy: no task link)" },
  "subtask.kTaskPipeline": { zh: "所属 Task / pipeline", en: "Owning task / pipeline" },
  "subtask.kWorkflow": { zh: "命中 Workflow", en: "Matched workflow" },
  "subtask.workflowNone": { zh: "（未命中注册表）", en: "(not in the registry)" },
  "subtask.kScenario": { zh: "场景提示", en: "Scenario hint" },
  "subtask.kSourceJobBuild": { zh: "来源 / job / build", en: "Source / job / build" },
  "subtask.kSignature": { zh: "签名", en: "Signature" },
  "subtask.kBlocked": { zh: "blocked 原因", en: "Blocked reason" },
  "subtask.kCreatedUpdated": { zh: "创建 / 更新", en: "Created / updated" },

  // 计划
  "subtask.planTitle": { zh: "用的哪份计划", en: "Which plan was used" },
  "subtask.kSource": { zh: "来源", en: "Source" },
  "subtask.kModelValidator": { zh: "模型 / 校验器", en: "Model / validator" },
  "subtask.kRationale": { zh: "理由", en: "Rationale" },
  "subtask.planYaml": { zh: "计划 YAML（封存副本）", en: "Plan YAML (archived copy)" },
  "subtask.noPlanTitle": { zh: "这个子任务没有封存计划", en: "This subtask has no archived plan" },
  "subtask.noPlanHint": {
    zh: "没有计划说明它还没进入编排，或计划来源被拒绝。",
    en: "No plan means it has not reached the orchestrator yet, or its plan source was rejected.",
  },

  // 步骤
  "subtask.traceTitle": { zh: "执行轨迹（{n} 次 stage 运行）", en: "Execution trace ({n} stage runs)" },
  "subtask.colKeyOutput": { zh: "关键输出", en: "Key output" },
  "subtask.noTrace": { zh: "还没有 stage 运行记录", en: "No stage runs yet" },

  // 证据与结论
  "subtask.evidenceTitle": { zh: "证据（{n} 条）", en: "Evidence ({n})" },
  "subtask.noEvidence": { zh: "没有落库证据", en: "No evidence stored" },
  "subtask.reviewsTitle": { zh: "门禁结论（{n} 次）", en: "Gate verdicts ({n})" },
  "subtask.round": { zh: "第 {n} 轮", en: "round {n}" },
  "subtask.noReviews": { zh: "没有走到门禁", en: "No gate was reached" },
  "subtask.findingsTitle": { zh: "修复 / 复现 / 回归", en: "Remediation / repro / regression" },
  "subtask.verifyLabel": { zh: "复现验证 · {mode}", en: "Reproduction check · {mode}" },
  "subtask.reproducible": { zh: "可复现={v}", en: "reproducible={v}" },
  "subtask.fixVerified": { zh: "修复已验证={v}", en: "fix verified={v}" },
  "subtask.remediationLabel": { zh: "修复 · {type}", en: "Remediation · {type}" },
  "subtask.riskValue": { zh: "风险={v}", en: "risk={v}" },
  "subtask.fixed": { zh: "已修复", en: "fixed" },
  "subtask.unconfirmed": { zh: "未确认", en: "unconfirmed" },
  "subtask.regressionLabel": { zh: "回归判定 · {mode}", en: "Regression verdict · {mode}" },
  "subtask.isRegression": { zh: "是回归", en: "is a regression" },
  "subtask.notRegression": { zh: "非回归", en: "not a regression" },
  "subtask.commitUnknown": { zh: "未定位", en: "not located" },
  "subtask.noFindings": { zh: "还没有修复或回归记录", en: "No remediation or regression records yet" },

  // 产物
  "subtask.ticketsTitle": { zh: "工单（{n} 张）", en: "Tickets ({n})" },
  "subtask.ticketNone": { zh: "（未建单）", en: "(no ticket filed)" },
  "subtask.noTickets": { zh: "没有生成工单", en: "No tickets created" },
  "subtask.kbTitle": { zh: "写回知识库（{n} 条）", en: "Knowledge base write-back ({n})" },
  "subtask.noKb": { zh: "这个子任务没有写回知识库", en: "This subtask wrote nothing back to the knowledge base" },

  // 404
  "subtask.notFound": { zh: "找不到子任务 {id}", en: "Subtask {id} not found" },
  "subtask.notFoundHint": {
    zh: "它可能还没被编排接住，或者 id 拼错了。",
    en: "It may not have been picked up by the orchestrator yet, or the id is misspelled.",
  },
  "subtask.goTasks": { zh: "去任务列表看看", en: "Open the task list" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
