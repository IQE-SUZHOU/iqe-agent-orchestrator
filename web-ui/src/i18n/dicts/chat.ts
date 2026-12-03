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
  "chat.subtaskHint": {
    zh: "当前会话绑定了子任务 `{id}`，可直接查看 [子任务详情](/subtasks/{id})。",
    en: "This session is bound to subtask `{id}` — see the [subtask detail](/subtasks/{id}).",
  },
  "chat.draftIntro": {
    zh: "我在这个控制台里可以帮你做这些事（都只读，不会改动数据）：",
    en: "Inside this console I can help with the following (all read-only, nothing is modified):",
  },
  "chat.draftPoint1": {
    zh: "1. 按子任务汇总分诊进展——状态、信号、计划来源与步骤链。",
    en: "1. Summarize triage progress per subtask — status, signals, plan source and step chain.",
  },
  "chat.draftPoint2": {
    zh: "2. 解释编排计划：Workflow 注册表命中了哪条规则、步骤如何串。",
    en: "2. Explain orchestration plans: which Workflow registry rule matched and how the steps chain.",
  },
  "chat.draftPoint3": {
    zh: "3. 找出异常线索：DLQ 条目、`blocked` 的子任务、超时与重试。",
    en: "3. Surface anomaly clues: DLQ entries, `blocked` subtasks, timeouts and retries.",
  },
  "chat.draftPoint4": {
    zh: "4. 给出下一步动作建议：重放某个子任务、触发一轮扫描、查看某天日报。",
    en: "4. Suggest next actions: replay a subtask, trigger a scan round, read a day's report.",
  },
  "chat.draftOutro": {
    zh: "接入后端后（`POST /api/chat`，SSE 流式），这里会换成真实模型回答，并把结论落到具体子任务 / 计划上。",
    en: "Once the backend is connected (`POST /api/chat`, SSE streaming) this becomes real model output, tied to concrete subtasks / plans.",
  },

  "chat.netError": { zh: "网络错误：{msg}", en: "Network error: {msg}" },  "chat.httpError": {
    zh: "HTTP {status}（/api/chat 是否已实现？）",
    en: "HTTP {status} (is /api/chat implemented?)",
  },
  "chat.parseError": { zh: "无法解析事件：{payload}", en: "Cannot parse event: {payload}" },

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
  "chat.channelLive": { zh: "聊天通道：/api/chat", en: "Chat channel: /api/chat" },
  "chat.channelOffline": {
    zh: "聊天通道：{label}（未接入后端）",
    en: "Chat channel: {label} (backend not connected)",
  },
  "chat.enterToSend": { zh: "Enter 发送", en: "Enter to send" },
  "chat.shiftEnter": { zh: "Shift+Enter 换行", en: "Shift+Enter for newline" },
  "chat.emptyTitle": {
    zh: "问我关于子任务、编排计划或异常线索的事",
    en: "Ask me about subtasks, orchestration plans or anomaly leads",
  },
  "chat.tryThis": { zh: "试试这个提问", en: "Try this question" },
  "chat.sampleQuestion": {
    zh: "最近哪些子任务被 blocked？",
    en: "Which subtasks were blocked recently?",
  },
  "chat.streaming": { zh: "正在生成…", en: "Generating…" },
  "chat.traceTitle": {
    zh: "会话轨迹需要后端 /api/chat",
    en: "Session trace requires the backend /api/chat",
  },
  "chat.traceHint": {
    zh: "预留契约已定义（web-ui/docs/chat-contract.md）：每条命令、每次重放都会在这里按时间线还原。",
    en: "The contract is already defined (web-ui/docs/chat-contract.md): every command and every replay will be laid out here on a timeline.",
  },
  "chat.placeholder": {
    zh: "描述要排查的问题，或粘贴异常线索…",
    en: "Describe the problem to investigate, or paste an anomaly lead…",
  },
  "chat.inputAria": { zh: "输入消息", en: "Message input" },
  "chat.contextLocal": { zh: "上下文：本地会话", en: "Context: local session" },
  "chat.modelLine": { zh: "模型：{model}", en: "Model: {model}" },
  "chat.modelServer": { zh: "服务端配置", en: "server-side config" },
  "chat.modelLocal": { zh: "本地模拟", en: "local simulation" },
  "chat.sendAria": { zh: "发送", en: "Send" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
