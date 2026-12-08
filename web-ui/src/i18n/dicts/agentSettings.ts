/** Agent 契约设置页文案。mode key、agent 名、stage 名、demos/ 样例正文与 API 路径都是后端原始值，不翻译。 */
const dict = {
  // ---- 页头 ----
  "agentSettings.subtitle": {
    zh: "12 个 agent 契约列表：每个 agent 两份可编辑格式（输入 / 输出），点格式弹出层编辑 · GET/PUT /api/agents/contracts",
    en: "Contracts for 12 agents: two editable formats per agent (input / output). Click a format to edit it in a dialog · GET/PUT /api/agents/contracts",
  },
  "agentSettings.storageTitle": { zh: "配置世代表 config_revisions", en: "Config revision table config_revisions" },
  "agentSettings.wireHint": {
    zh: "编辑框是完整 MQ 报文（两段式）：agent 区是业务字段示范数据；orchestrator 区是编排层注入/回显的示范值，试投时会被换成真实信封",
    en: "The editor holds a full MQ message (two-section): the agent zone demos business fields; the orchestrator zone demos what the orchestrator injects/echoes — it is swapped for a real envelope on trial sends",
  },
  "agentSettings.savedWithAdvisory": {
    zh: "已保存（v{version}），但 {n} 处与契约字段表有出入——保存门只硬拦两段式与 orchestrator.task_id，运行时仍按 stage-contracts.json 检测",
    en: "Saved (v{version}) with {n} advisory deviations from the contract field table — the save gate only hard-requires the two-section shape and orchestrator.task_id; runtime still enforces stage-contracts.json",
  },
  "agentSettings.notConnectedTitle": { zh: "未连上 orchestrator", en: "Not connected to the orchestrator" },
  "agentSettings.connectedWritable": { zh: "已连后端 · 可写", en: "Backend connected · writable" },
  "agentSettings.connectedNoDb": { zh: "已连后端 · 未连库", en: "Backend connected · no database" },
  "agentSettings.localMode": { zh: "本机模式", en: "Local mode" },
  "agentSettings.modesToFix": { zh: "{n} 个模式待修", en: "{n} modes need fixing" },
  "agentSettings.allValid": { zh: "全部合法", en: "All valid" },
  "agentSettings.validateAll": { zh: "全部校验", en: "Validate all" },
  "agentSettings.resetAll": { zh: "恢复全部默认", en: "Restore all defaults" },

  // ---- 列表 ----
  "agentSettings.sectionAria": { zh: "Agent 契约设置", en: "Agent contract settings" },
  "agentSettings.contracts": { zh: "Agent 契约", en: "Agent contracts" },
  "agentSettings.jsonSyntaxError": { zh: "JSON 语法错误", en: "JSON syntax error" },
  "agentSettings.missingContractFields": { zh: "缺少契约字段", en: "Missing contract fields" },
  "agentSettings.dirInput": { zh: "输入格式", en: "Input format" },
  "agentSettings.dirOutput": { zh: "输出格式", en: "Output format" },
  "agentSettings.inputSide": { zh: "输入格式 · 收", en: "Input format · receive" },
  "agentSettings.outputSide": { zh: "输出格式 · 发", en: "Output format · send" },
  "agentSettings.noRequiredFields": { zh: "无必填字段", en: "No required fields" },
  "agentSettings.requiredCount": { zh: "必填 {n}", en: "Required {n}" },
  "agentSettings.customized": { zh: "已定制", en: "Customized" },

  // ---- 泳道标签（lane 原始值仍是英文，这里只是展示名）----
  "agentSettings.laneEntry": { zh: "入口泳道", en: "Entry lane" },
  "agentSettings.laneShared": { zh: "共用泳道", en: "Shared lane" },
  "agentSettings.laneInternal": { zh: "内修路径", en: "In-house path" },
  "agentSettings.laneExternal": { zh: "外派路径", en: "Delegated path" },
  "agentSettings.laneOutput": { zh: "收口泳道", en: "Closing lane" },

  // ---- 弹层 ----
  "agentSettings.editContractAria": { zh: "编辑 {key} 的契约", en: "Edit the contract of {key}" },
  "agentSettings.contractLedgerVersion": { zh: "契约账本版本", en: "Contract ledger version" },
  "agentSettings.dirAria": { zh: "格式方向", en: "Format direction" },
  "agentSettings.sampleSource": { zh: "样例 demos/{src}", en: "Sample demos/{src}" },
  "agentSettings.defaultFieldsAria": { zh: "默认字段", en: "Default fields" },
  "agentSettings.defaultFieldsCount": { zh: "默认字段 {n}", en: "Default fields {n}" },
  "agentSettings.required": { zh: "必填", en: "Required" },
  "agentSettings.fieldsEmpty": {
    zh: "本机兜底样例没有字段表：连上编排层后，这里按 stage-contracts.json + nodes.json 显示默认字段。",
    en: "The local fallback samples have no field table: once the orchestrator is connected, default fields are shown here from stage-contracts.json + nodes.json.",
  },
  "agentSettings.jsonAria": { zh: "JSON 内容", en: "JSON content" },
  "agentSettings.gotoIssue": { zh: "跳到出错位置", en: "Jump to the error location" },
  "agentSettings.editorHint": {
    zh: "⌘/Ctrl + S 保存 · Tab 缩进两格 · Esc 关闭",
    en: "⌘/Ctrl + S to save · Tab indents two spaces · Esc to close",
  },
  "agentSettings.format": { zh: "格式化", en: "Format" },
  "agentSettings.restoreDefault": { zh: "恢复默认", en: "Restore default" },

  // ---- 提示与消息 ----
  "agentSettings.loadFallback": {
    zh: "未连上编排层，先用本机样例：{err}",
    en: "Not connected to the orchestrator, using local samples for now: {err}",
  },
  "agentSettings.jsonErrorFixFirst": {
    zh: "JSON 有语法错误，先修正再保存",
    en: "The JSON has a syntax error; fix it before saving",
  },
  "agentSettings.saveLocalNoDb": {
    zh: "后端没连库，改动只存在本机",
    en: "The backend has no database attached, so changes are stored on this machine only",
  },
  "agentSettings.saveLocalNoOrchestrator": {
    zh: "未连上编排层，改动只存在本机",
    en: "Not connected to the orchestrator, so changes are stored on this machine only",
  },
  "agentSettings.savedToServer": { zh: "已写入服务端 · {version} · {sha}", en: "Saved to the server · {version} · {sha}" },
  "agentSettings.validationRejected": { zh: "字段校验未通过：{err}", en: "Field validation failed: {err}" },
  "agentSettings.saveNoDb": { zh: "后端没连库，暂时存不了", en: "The backend has no database attached, saving is unavailable" },
  "agentSettings.saveFailed": { zh: "保存失败：{err}", en: "Save failed: {err}" },
  "agentSettings.jsonErrorNoFormat": {
    zh: "JSON 有语法错误，无法格式化",
    en: "The JSON has a syntax error and cannot be formatted",
  },
  "agentSettings.formatted": { zh: "已格式化为 2 空格缩进", en: "Formatted with 2-space indentation" },
  "agentSettings.restoredSample": {
    zh: "已恢复为 demos 默认样例，保存后生效",
    en: "Restored to the default demos sample; it takes effect once saved",
  },
  "agentSettings.resetAllContent": {
    zh: "将清空本机保存的所有修改（12 个模式 × 输入/输出共 24 份），确定吗？",
    en: "This clears every change saved on this machine (12 modes × input/output = 24 copies). Are you sure?",
  },
  "agentSettings.restore": { zh: "恢复", en: "Restore" },
  "agentSettings.resetAllDone": {
    zh: "已恢复全部默认样例，逐个保存后写回服务端",
    en: "All default samples restored; save them one by one to write them back to the server",
  },
  "agentSettings.validateAllPass": {
    zh: "24 份契约全部通过校验（{n} 个模式 × 2）",
    en: "All 24 contracts passed validation ({n} modes × 2)",
  },
  "agentSettings.issuesFound": {
    zh: "发现 {n} 处问题，已跳到第一处：{name}",
    en: "Found {n} problems, jumped to the first one: {name}",
  },
} satisfies Record<string, { zh: string; en: string }>;
export default dict;
