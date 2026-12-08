/** 「点我试试」页（Agent 模拟投递）文案。
 *  agent 名、mode key、stage 名、契约 label/summary、API 路径、
 *  以及 data/agent-contracts.ts 的契约正文都是后端原始值，不翻译。 */
const dict = {
  // ---- 页头 ----
  "debug.subtitle": {
    zh: "Agent 模拟投递列表：一行一个模式，点开弹出层编数据、真投、看回执",
    en: "Agent mock delivery list: one mode per row — open the dialog to edit the payload, really send it, and read the receipt",
  },
  "debug.headerHint": {
    zh: "模式清单与字段表来自 GET /api/agents/contracts；投递走 POST /api/dev/agents/{stage}/send，会真发命令并等结果。",
    en: "The mode list and field tables come from GET /api/agents/contracts; delivery goes through POST /api/dev/agents/{stage}/send, which really sends a command and waits for the result.",
  },

  // ---- agent 分组标题（stage 原始值仍原样显示，这里只是展示名）----
  "debug.agent.monitor": { zh: "监视", en: "Monitor" },
  "debug.agent.triage": { zh: "分类", en: "Triage" },
  "debug.agent.reviewer": { zh: "评审", en: "Review" },
  "debug.agent.remediation": { zh: "修复", en: "Remediation" },
  "debug.agent.reproduction": { zh: "复现", en: "Reproduction" },
  "debug.agent.regression": { zh: "回归", en: "Regression" },
  "debug.agent.ticketing": { zh: "建单", en: "Ticketing" },
  "debug.agent.reporting": { zh: "报告", en: "Reporting" },

  // ---- 可投的模式列表 ----
  "debug.modesTitle": { zh: "可投的模式", en: "Modes you can send to" },
  "debug.notConnected": {
    zh: "未连上编排层：下面是本地兜底样例的清单，弹层仍可比对字段，发送会明确报错。",
    en: "Not connected to the orchestrator: the list below comes from the local fallback samples. The dialog can still compare fields, and sending fails with an explicit error.",
  },
  "debug.mockSendSide": { zh: "模拟投递 · 一发一回", en: "Mock send · one send, one receipt" },
  "debug.requiredList": { zh: "必填 {list}", en: "Required {list}" },
  "debug.noRequiredFields": { zh: "必填 无", en: "No required fields" },
  "debug.modesCount": { zh: "{n} 个模式", en: "{n} modes" },
  "debug.noModes": { zh: "没有可投的模式", en: "No modes available to send" },
  "debug.noModesHint": { zh: "契约接口与本地样例都空？", en: "Are both the contract endpoint and the local samples empty?" },

  // ---- 本机发送记录 ----
  "debug.historyTitle": { zh: "本机发送记录", en: "Sends from this machine" },
  "debug.historyLead": {
    zh: "存在这台机器的 localStorage 里，不是服务端台账。",
    en: "Stored in localStorage on this machine, not in the server-side ledger.",
  },
  "debug.clear": { zh: "清空", en: "Clear" },
  "debug.outcome.sent": { zh: "产出证据", en: "Evidence produced" },
  "debug.outcome.rejected": { zh: "被拒进 DLQ", en: "Rejected into the DLQ" },
  "debug.outcome.empty": { zh: "无产出", en: "No output" },
  "debug.outcome.no_endpoint": { zh: "接口未接入", en: "Endpoint not implemented" },
  "debug.outcome.failed": { zh: "失败", en: "Failed" },

  // ---- 投递弹层：编辑输入 ----
  "debug.dialogAria": { zh: "向 {key} 投递模拟数据", en: "Send mock data to {key}" },
  "debug.includeOptional": { zh: "含可选字段", en: "Include optional fields" },
  "debug.skipValidation": { zh: "跳过契约校验", en: "Skip contract validation" },
  "debug.mockInputLabel": { zh: "模拟输入（JSON）", en: "Mock input (JSON)" },
  "debug.sourceLine": { zh: "来源：{source}", en: "Source: {source}" },
  "debug.generateByContract": { zh: "按契约生成", en: "Generate from contract" },
  "debug.useSample": { zh: "用样例输入", en: "Use sample input" },
  "debug.format": { zh: "格式化", en: "Format" },
  "debug.jsonAria": { zh: "模拟输入 JSON", en: "Mock input JSON" },
  "debug.precheckOk": { zh: "本机预校验：字段齐、类型对。", en: "Local pre-check: fields complete, types match." },

  // ---- 来源标注（编辑器里的内容是哪来的）----
  "debug.sourceByContract": { zh: "本机按契约字段生成", en: "Generated locally from contract fields" },
  "debug.sourceByContractAll": {
    zh: "本机按契约字段生成（该模式无必填字段，已含可选字段）",
    en: "Generated locally from contract fields (this mode has no required fields, so optional fields are included)",
  },
  "debug.sourceBackendDefault": { zh: "后端下发的默认输入", en: "Default input delivered by the backend" },
  "debug.sourceLocalFallback": { zh: "本地兜底样例（后端未连接）", en: "Local fallback sample (backend not connected)" },
  "debug.sourceEdited": { zh: "已手工编辑（本机）", en: "Edited by hand (on this machine)" },

  // ---- 校验与提示消息 ----
  "debug.mustBeJsonObject": { zh: "输入必须是 JSON 对象", en: "The input must be a JSON object" },
  "debug.jsonSyntaxError": { zh: "JSON 语法有误：{msg}", en: "JSON syntax error: {msg}" },
  "debug.regeneratedAll": { zh: "已按全部契约字段重新生成", en: "Regenerated from all contract fields" },
  "debug.regeneratedRequired": { zh: "已按必填字段重新生成", en: "Regenerated from required fields only" },
  "debug.noSample": { zh: "这个模式没有可用的样例输入", en: "This mode has no sample input available" },
  "debug.jsonNoFormat": {
    zh: "JSON 语法有误，无法格式化",
    en: "The JSON has a syntax error and cannot be formatted",
  },
  "debug.copyFailed": { zh: "复制失败，请手动选中复制", en: "Copy failed; select the text and copy it manually" },
  "debug.softIssueWarn": {
    zh: "{n} 处与契约不符——v3 只提示，不拦截",
    en: "{n} deviations from the contract — advisory only in v3, nothing is blocked",
  },

  // ---- 发送与回执 ----
  "debug.sending": { zh: "发送中…", en: "Sending…" },
  "debug.sendTo": { zh: "发送到 {agent}", en: "Send to {agent}" },
  "debug.receiptTitle": { zh: "发送回执", en: "Send receipt" },
  "debug.kIdempotency": { zh: "task_id / 幂等键", en: "task_id / idempotency key" },
  "debug.rejectedDlq": { zh: "投出去了，但被 agent 硬拒收进 DLQ", en: "Sent, but the agent hard-rejected it into the DLQ" },
  "debug.noDlqReason": { zh: "DLQ 没给出原因", en: "The DLQ gave no reason" },
  "debug.advisoryTitle": {
    zh: "advisory：{n} 处与 hint 契约不符（已投递，agent 不拒收，建议按需补齐）",
    en: "Advisory: {n} fields deviate from the hint contract (already sent; the agent does not reject)",
  },
  "debug.wireHint": {
    zh: "输入是完整 MQ 报文（两段式）：发送时 orchestrator.task_id 自动换成本次投递的新信封 id，编辑框里的只是示范值",
    en: "Input is a full MQ message (two-section): orchestrator.task_id is swapped to a fresh envelope id on send; the value here is illustrative",
  },
  "debug.sentWithEvidence": { zh: "投出去了，agent 产出 {n} 条证据", en: "Sent; the agent produced {n} evidence rows" },
  "debug.detailIdempotency": { zh: "task {id} · 幂等键 {key}", en: "task {id} · idempotency key {key}" },
  "debug.sentNoOutput": { zh: "投出去了，但这轮没看到产出", en: "Sent, but no output was seen in this round" },
  "debug.detailFollowUp": {
    zh: "task {id} · 去任务台账搜这个 task_id 看后续",
    en: "task {id} · search this task_id in the task ledger to follow up",
  },
  "debug.endpointMissing": { zh: "接口未接入（404）", en: "Endpoint not implemented (404)" },
  "debug.detailNoEndpoint": {
    zh: "{path} 还不存在；契约见 web-ui/docs/debug-send-api.md",
    en: "{path} does not exist yet; the contract is documented in web-ui/docs/debug-send-api.md",
  },
  "debug.serverRejected": { zh: "服务端拒绝", en: "Rejected by the server" },
  "debug.sendFailed": { zh: "发送失败", en: "Send failed" },
  "debug.notSentYet": { zh: "还没投过", en: "Nothing sent yet" },
  "debug.notSentHint": { zh: "改好上面的输入，点「发送」。", en: "Fix the input above, then press Send." },

  // ---- 折叠区：请求预览 / curl / inject 演练 ----
  "debug.foldSummary": {
    zh: "请求预览 / curl · 已知会被拒的 inject 演练",
    en: "Request preview / curl · an inject drill that is known to be rejected",
  },
  "debug.copyRequest": { zh: "复制请求", en: "Copy request" },
  "debug.copiedRequest": { zh: "已复制请求", en: "Request copied" },
  "debug.copyCurl": { zh: "复制 curl", en: "Copy curl" },
  "debug.copiedCurl": { zh: "已复制 curl", en: "curl copied" },
  "debug.injectLeadA": {
    zh: "会真的往",
    en: "really sends one backend-hardcoded bad message into the",
  },
  "debug.injectLeadB": {
    zh: "的队列投一条后端写死的坏消息——适合看 DLQ 与台账路径，不适合验 agent 的正常产出（实测",
    en: "queue — good for watching the DLQ and ledger path, not for checking the agent's normal output (measured",
  },
  "debug.injectLeadC": {
    zh: "，原因是 payload.mode 要短名）。",
    en: ", because payload.mode must be the short name).",
  },
  "debug.injectBusy": { zh: "投送中…", en: "Injecting…" },
  "debug.injectOne": { zh: "投一条（已知会被拒）", en: "Send one (known to be rejected)" },
  "debug.injectDone": {
    zh: "已投 1 条（task {id}）：evidence_rows={evidence} dlq_rows={dlq}。",
    en: "Sent 1 message (task {id}): evidence_rows={evidence} dlq_rows={dlq}.",
  },
  "debug.injectRejectedExpected": {
    zh: "这条被拒是预期的——inject 的 input 由后端写死，不满足该模式的 required_input。",
    en: "This rejection is expected — the inject input is hard-coded by the backend and does not satisfy this mode's required_input.",
  },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
