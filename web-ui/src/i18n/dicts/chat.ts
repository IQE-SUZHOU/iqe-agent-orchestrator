/** 聊天页与接口层的文案（api/chat.ts、api/client.ts）。
 *  ROUTES 里的 kw 是**匹配数据**（用户输入命中它才跳转），不是界面文案，所以不翻译，
 *  只把英文同义词补进去让英文输入也能命中；label 才是文案，存键。 */
const dict = {
  "chat.adapterMock": { zh: "本地演练", en: "Local rehearsal" },
  "chat.adapterHttp": { zh: "后端 /api/chat", en: "Backend /api/chat" },
  // 会话还没发消息时的占位标题（存在 localStorage 里，见 stores/chat.ts）
  "chat.newTitle": { zh: "新会话", en: "New session" },

  "chat.draftDisclaimer": {
    zh: "（本地演练：这个回复由前端 mock 适配器生成，**未接入模型与后端 `/api/chat`**。）",
    en: "(Local rehearsal: this reply comes from the front-end mock adapter — **no model and no backend `/api/chat` is connected**.)",
  },
  "chat.routeHint": {
    zh: "你想看的应该是 **{label}** 页：[{label} 页 →]({to})",
    en: "You probably want the **{label}** page: [{label} page →]({to})",
  },
  "chat.taskHint": {
    zh: "当前会话绑定了任务 `{id}`，可直接查看 [任务详情](/tasks/{id})。",
    en: "This session is bound to task `{id}` — see the [task detail](/tasks/{id}).",
  },
  "chat.draftIntro": {
    zh: "我在这个控制台里可以帮你做这些事（都只读，不会改动数据）：",
    en: "Inside this console I can help with the following (all read-only, nothing is modified):",
  },
  "chat.draftPoint1": {
    zh: "1. 按任务汇总分诊进展——状态、信号、计划来源与步骤链。",
    en: "1. Summarize triage progress per task — status, signals, plan source and step chain.",
  },
  "chat.draftPoint2": {
    zh: "2. 解释编排计划：Workflow 注册表命中了哪条规则、步骤如何串。",
    en: "2. Explain orchestration plans: which Workflow registry rule matched and how the steps chain.",
  },
  "chat.draftPoint3": {
    zh: "3. 找出异常线索：DLQ 条目、`blocked` 的任务、超时与重试。",
    en: "3. Surface anomaly clues: DLQ entries, `blocked` tasks, timeouts and retries.",
  },
  "chat.draftPoint4": {
    zh: "4. 给出下一步动作建议：重放某个任务、触发一轮扫描、查看某天日报。",
    en: "4. Suggest next actions: replay a task, trigger a scan round, read a day's report.",
  },
  "chat.draftOutro": {
    zh: "接入后端后（`POST /api/chat`，SSE 流式），这里会换成真实模型回答，并把结论落到具体任务 / 计划上。",
    en: "Once the backend is connected (`POST /api/chat`, SSE streaming) this becomes real model output, tied to concrete tasks / plans.",
  },

  "chat.netError": { zh: "网络错误：{msg}", en: "Network error: {msg}" },
  "chat.httpError": {
    zh: "HTTP {status}（/api/chat 是否已实现？）",
    en: "HTTP {status} (is /api/chat implemented?)",
  },
  "chat.parseError": { zh: "无法解析事件：{payload}", en: "Cannot parse event: {payload}" },
  /* ---- 断流：浏览器掐了这条流，不等于助手算错了 ----
     旧文案是「流中断：{浏览器原话}」。那句原话不可操作（Firefox 是 "Error in input stream"，
     Chrome 是 network error），而且它遮住最要紧的一句：这一轮在服务端往往还在跑、写也已经落了。
     所以这里给的是「发生了什么 + 下一步该干什么」，原话另收在浏览器说那一行里给排障看。 */
  "chat.streamBroken": {
    zh: "浏览器把这一条流断了（连接中断，一个字都还没到）",
    en: "The browser cut this stream (connection interrupted; nothing arrived yet)",
  },
  "chat.streamBrokenAfterText": {
    zh: "浏览器把这一条流断了：已经收到的部分留在上面",
    en: "The browser cut this stream; what already arrived is kept above",
  },
  "chat.streamBrokenHint": {
    zh: "这一轮在服务端可能已经跑完、写也可能已经生效——先别重发「确认」。可以先取回这一轮结果，或去任务台账确认是否已生效。",
    en: "This turn may have finished server-side, and its writes may already have landed — do not re-send the confirmation. Recover this turn's result, or check the task ledger.",
  },
  "chat.browserSaid": { zh: "浏览器说：{msg}", en: "The browser said: {msg}" },
  "chat.recover": { zh: "取回这一轮结果", en: "Recover this turn's result" },
  "chat.recovering": { zh: "正在取回…", en: "Recovering…" },
  "chat.recovered": {
    zh: "已从服务端取回这一轮结果（此前那条「流中断」不是失败）",
    en: "Recovered this turn's result from the server (the earlier “stream broken” was not a failure)",
  },
  "chat.recoveredPartial": {
    zh: "已取回，但服务端那一轮也没跑完：这条结果不完整",
    en: "Recovered, but the server hadn’t finished that turn either: this result is partial",
  },
  "chat.recoverUnavailable": {
    zh: "取不回：编排层没有可用的聊天台账（不是「助手什么都没跑」）",
    en: "Cannot recover: the orchestrator has no chat ledger available (that is not “the assistant did nothing”)",
  },
  "chat.recoverEmpty": {
    zh: "取不回：台账里这一会话还没有记录",
    en: "Cannot recover: this session has no record in the ledger yet",
  },
  /* 用户主动停止：语义是「这一轮不完整」，不是故障，所以不许复用「网络错误」那套文案。 */
  "chat.aborted": {
    zh: "已停止生成（此前收到的正文保留）",
    en: "Generation stopped (the text received so far is kept)",
  },
  "chat.stopping": { zh: "正在停止…", en: "Stopping…" },
  "chat.stopAria": { zh: "停止生成", en: "Stop generating" },
  /* 槽按会话记账之后的三条文案。为什么要有：会话在服务端本来就各自一个 session，
     界面上一旦只有一个「正在发送」，切换会话就会互相牵连——那三条必须说出来。 */
  "chat.reloadBroken": {
    zh: "这一页刷新时那条流断了：正文保留，服务端那一轮往往已经跑完",
    en: "This page reloaded while that stream was open: the text is kept, and server-side the turn usually finished",
  },
  "chat.otherRunning": {
    zh: "另有 {n} 个会话正在跑（槽按会话算，这一条照发照停）",
    en: "{n} other session(s) are running (slots are per session; this one can still send and stop)",
  },
  "chat.queuedNote": {
    zh: "这一轮排了 {s} 秒才开口（前面有 {n} 轮）",
    en: "This turn waited {s}s for a slot ({n} turn(s) ahead of it)",
  },

  /* ---- 助手通道状态（运行时探测 GET /api/chat/health） ----
     「还没探测出来」与「探测出未启用」必须分开：前者不许写成已接入（静默假装成功），
     后者不许写成网络错误（假报警）。 */
  "chat.assistantProbing": { zh: "助手状态：检测中…", en: "Assistant: probing…" },
  "chat.assistantOn": { zh: "助手已启用：{model}", en: "Assistant enabled: {model}" },
  "chat.assistantOff": {
    zh: "助手未启用（退回本地演练）",
    en: "Assistant not enabled (local rehearsal)",
  },
  "chat.assistantOffReason": {
    zh: "助手未启用：{msg}（退回本地演练）",
    en: "Assistant not enabled: {msg} (local rehearsal)",
  },
  "chat.assistantMockBuild": {
    zh: "助手通道：{label}（构建时固定）",
    en: "Assistant channel: {label} (fixed at build time)",
  },
  "chat.assistantNoRoute": {
    zh: "后端没有 /api/chat/health 这个路由",
    en: "the backend has no /api/chat/health route",
  },
  "chat.assistantHttp": {
    zh: "健康检查返回 HTTP {status}",
    en: "health check returned HTTP {status}",
  },
  "chat.assistantTimeout": {
    zh: "健康检查 4 秒内没有回应",
    en: "the health check did not answer within 4 seconds",
  },

  /* ---- 聊天页界面（ChatPage.vue） ---- */
  "chat.you": { zh: "你", en: "You" },
  "chat.tabChat": { zh: "对话", en: "Conversation" },
  "chat.tabTrace": { zh: "会话轨迹", en: "Session trace" },
  "chat.statusServiceDown": { zh: "服务未连接", en: "Service not connected" },
  "chat.statusReading": { zh: "运行态读取中", en: "Reading runtime status" },
  "chat.statusChannelLive": { zh: "聊天通道已接入", en: "Chat channel connected" },
  "chat.statusReadyNoChat": {
    zh: "服务就绪 · 聊天未接入",
    en: "Service ready · chat not connected",
  },
  // 「聊天通道：/api/chat」这句已删：状态行现在说的是助手通道的三种状态（见上面那组键），
  // 页头那行由 statusChannelLive / channelOffline 承担，同一条信息不留第二份写法。
  "chat.channelOffline": {
    zh: "聊天通道：{label}（未接入后端）",
    en: "Chat channel: {label} (backend not connected)",
  },
  "chat.enterToSend": { zh: "Enter 发送", en: "Enter to send" },
  "chat.shiftEnter": { zh: "Shift+Enter 换行", en: "Shift+Enter for newline" },
  "chat.emptyTitle": {
    zh: "问我关于任务、编排计划或异常线索的事",
    en: "Ask me about tasks, orchestration plans or anomaly leads",
  },
  "chat.tryThis": { zh: "试试这个提问", en: "Try this question" },
  "chat.sampleQuestion": {
    zh: "最近哪些任务被 blocked？",
    en: "Which tasks were blocked recently?",
  },
  "chat.streaming": { zh: "正在生成…", en: "Generating…" },
  /* 服务端重开了上下文：此前的结论只在这份本地历史里，用户必须知道助手已经「不记得」它们了 */
  "chat.contextReset": {
    zh: "服务端上下文已重置（此前的结论只存在于本条会话历史里）",
    en: "Server-side context was reset (earlier conclusions only live in this session's history)",
  },
  /* 「会话轨迹」Tab：原来那句「需要后端 /api/chat」是占位期文案，接线后已换成真实时间线的空态。 */
  "chat.traceTitle": {
    zh: "这个会话还没有助手回过的轮次",
    en: "This session has no assistant turn yet",
  },
  "chat.traceHint": {
    zh: "提一个问题，这一轮的外部调用就会在这里按时间线还原（工具名与时刻）。",
    en: "Ask a question and this turn's external calls will be laid out here on a timeline (tool name and time).",
  },
  "chat.traceNoCalls": { zh: "这一轮没有外部调用", en: "No external calls in this turn" },
  "chat.traceUnnamed": { zh: "未命名调用", en: "unnamed call" },
  "chat.usageIn": { zh: "输入 {n} tokens", en: "{n} input tokens" },
  "chat.usageOut": { zh: "输出 {n} tokens", en: "{n} output tokens" },
  "chat.usageTotal": { zh: "合计 {n} tokens", en: "{n} tokens total" },
  "chat.usageElapsed": { zh: "用时 {ms} ms", en: "{ms} ms elapsed" },
  /* ---- 模型选择（Composer 右侧那枚 pill + 弹层）：数据来自 GET /api/llm/config ---- */
  "chat.modelPickerAria": { zh: "选择模型", en: "Choose model" },
  "chat.modelMenuTitle": { zh: "本次会话使用的模型", en: "Model for this session" },
  "chat.modelFollowSub": {
    zh: "跟随默认：{name}",
    en: "Follows default: {name}",
  },
  /* 别名项：不点名具体一份，跟着「设置 → 模型」里的 active 走 */
  "chat.modelDefault": { zh: "跟随已发布默认", en: "Published default" },
  "chat.modelActive": { zh: "当前默认", en: "Default" },
  "chat.modelDisabled": { zh: "已停用", en: "Disabled" },
  "chat.modelSwitchHint": {
    zh: "换模型会让助手重开这一段上下文（历史消息仍留在本页）。",
    en: "Switching models restarts the assistant's context for this conversation (history stays on this page).",
  },
  "chat.modelsLoading": { zh: "正在读取模型池…", en: "Loading the model pool…" },
  "chat.modelsLoadFailed": {
    zh: "读不到模型池：{msg}",
    en: "Cannot read the model pool: {msg}",
  },
  /* 会话点名的那一份掉出模型池（被停用 / 被删 / 换了一代配置）：pill 上打标，菜单里说清 */
  "chat.modelStaleTag": { zh: "已失效", en: "unavailable" },
  "chat.modelStaleHint": {
    zh: "「{name}」已不在模型池里（被停用或已删）。这一轮会失败——选「跟随已发布默认」或另选一份。",
    en: "{name} is no longer in the model pool (disabled or removed). This turn will fail — pick Published default, or another entry.",
  },

  /* ---- 思考块（reasoning + 工具调用）：折叠在正文上方 ----
     思考链不进正文：推理不是结论，混进正文会让用户把猜测当事实。所以它有自己的折叠块。 */
  "chat.thinkTitle": {
    zh: "思考 · 这一轮跑了 {steps} 次外部调用",
    en: "Thinking · {steps} external calls in this turn",
  },
  "chat.thinkTitleNoTools": {
    zh: "思考 · 这一轮没有外部调用",
    en: "Thinking · no external calls in this turn",
  },
  /* 安静期的进度：只有 `: ping` 的时候，界面看起来和断流一模一样——这句话就是来补这个区别的 */
  "chat.progressRunning": {
    zh: "正在跑 {tool}…已 {elapsed} 秒",
    en: "Running {tool}… {elapsed}s in",
  },
  "chat.progressThinking": {
    zh: "助手在想…已 {elapsed} 秒（思考 {thoughts} 字）",
    en: "The assistant is thinking… {elapsed}s in ({thoughts} chars of reasoning)",
  },
  "chat.progressWaiting": {
    zh: "还在等助手出声…已 {elapsed} 秒",
    en: "Still waiting for the assistant to speak… {elapsed}s in",
  },

  "chat.placeholder": {
    zh: "描述要排查的问题，或粘贴异常线索…",
    en: "Describe the problem to investigate, or paste an anomaly lead…",
  },
  "chat.inputAria": { zh: "输入消息", en: "Message input" },
  "chat.contextLocal": { zh: "上下文：本地会话", en: "Context: local session" },
  "chat.modelLine": { zh: "模型：{model}", en: "Model: {model}" },
  // chat.modelServer / chat.modelLocal 已删：唯一用到它们的「模型：…」那行被模型选择器取代，
  // 留着是两条没人认领的词条（i18n 审计只查"用了没定义"，查不出这种反向孤儿）。
  "chat.sendAria": { zh: "发送", en: "Send" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
