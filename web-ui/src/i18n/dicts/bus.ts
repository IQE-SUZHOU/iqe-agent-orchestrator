/** Event Bus 页与队列配置弹层文案。
 *  不翻译：队列名 / 交换机 / 绑定键 / vhost / mode_key / stage 名 / broker 账号 /
 *  applied、identity_source 等后端原始值，以及 GET /api/... 这类接口路径。 */
const dict = {
  "bus.subtitle": {
    zh: "Agent 队列列表：每个 agent 进程一对队列（收命令 / 回结果），点队列弹出层配置",
    en: "Agent queue list: one queue pair per agent process (inbound commands / outbound results) — click a queue to configure it",
  },
  "bus.loadingTopology": { zh: "读取拓扑中…", en: "Reading topology…" },
  "bus.topologyFailed": {
    zh: "GET /api/bus/topology → HTTP {status}：{msg}",
    en: "GET /api/bus/topology → HTTP {status}: {msg}",
  },
  "bus.queuesFailed": { zh: "GET /api/bus/queues → HTTP {status}", en: "GET /api/bus/queues → HTTP {status}" },
  "bus.requestFailed": { zh: "{code}：{msg}", en: "{code}: {msg}" },
  "bus.apiNotWired": { zh: "接口未接入", en: "API not wired" },

  // 概览条
  "bus.modeProcesses": { zh: "mode 进程", en: "mode processes" },
  "bus.envelopeTtl": { zh: "信封 TTL（只读）", en: "Envelope TTL (read-only)" },
  "bus.missingOnBroker": { zh: "broker 上缺失", en: "Missing on broker" },
  "bus.localDrafts": { zh: "本机草稿", en: "Local drafts" },
  "bus.hasDraft": { zh: "有未下发的草稿", en: "Has an undispatched draft" },
  "bus.draftModeCount": { zh: "{n} 个 mode", en: "{n} modes" },
  "bus.clearDrafts": { zh: "清空", en: "Clear" },
  "bus.accountLabel": { zh: "账号", en: "Account" },

  // broker 自证横幅
  "bus.nodeUnknown": { zh: "节点名未知", en: "unknown node name" },
  "bus.byClusterName": { zh: "（按集群名识别）", en: "(identified by cluster name)" },
  "bus.brokerWarn": {
    zh: "⚠ 管理口与 AMQP 不同主机",
    en: "⚠ Management port is on a different host than AMQP",
  },
  "bus.queueCountLine": {
    zh: "队列 {expected}/{expectTotal} 该有 · 共 {total} 条",
    en: "{expected}/{expectTotal} queues expected · {total} total",
  },
  "bus.queuesTotal": { zh: "共 {n} 条", en: "{n} queues total" },
  "bus.missingLabel": { zh: "缺失：", en: "Missing: " },
  "bus.staleCount": { zh: "遗留 {n} 条", en: "{n} leftover" },
  "bus.staleHint": {
    zh: "（旧进程残留，跑 tools/migrate_bus_to_modes.py --apply 清）",
    en: "(left over from old processes — run tools/migrate_bus_to_modes.py --apply to clean up)",
  },
  "bus.bannerUnavailable": {
    zh: "（自证横幅不可用，列表仍来自 topology）",
    en: "(self-check banner unavailable; the list still comes from topology)",
  },

  // 列表
  "bus.agentQueues": { zh: "Agent 队列", en: "Agent queues" },
  "bus.modeCount": { zh: "{n} 个 mode", en: "{n} modes" },
  "bus.stateConsuming": { zh: "在消费", en: "consuming" },
  "bus.stateQueueMissing": { zh: "队列缺失", en: "queue missing" },
  "bus.stateNoConsumer": { zh: "无消费者", en: "no consumers" },
  "bus.queueTtlInline": { zh: "队列TTL", en: "Queue TTL" },
  "bus.prefetchInline": { zh: "预取", en: "Prefetch" },
  "bus.cmdQueueIn": { zh: "命令队列 · 收", en: "Command queue · in" },
  "bus.replyQueueOut": { zh: "回程队列 · 发", en: "Reply queue · out" },
  "bus.backlog": { zh: "积压", en: "Backlog" },
  "bus.consumersLabel": { zh: "消费者", en: "Consumers" },
  "bus.notExist": { zh: "不存在", en: "missing" },

  // 交换机与共享队列
  "bus.exchangesTitle": { zh: "交换机与共享队列（只读）", en: "Exchanges & shared queues (read-only)" },
  "bus.colExchange": { zh: "交换机", en: "Exchange" },
  "bus.colType": { zh: "类型", en: "Type" },
  "bus.colWriters": { zh: "谁能写", en: "Who can publish" },
  "bus.colConsumers": { zh: "谁在消费", en: "Who consumes" },
  "bus.colSharedQueue": { zh: "共享队列", en: "Shared queue" },
  "bus.colBoundTo": { zh: "绑到", en: "Bound to" },
  "bus.colBindingKey": { zh: "绑定键", en: "Binding key" },
  "bus.colMaxLength": { zh: "长度上限", en: "Max length" },
  "bus.unlimited": { zh: "不限", en: "unlimited" },

  // 改动台账
  "bus.changesLedger": { zh: "改动台账", en: "Change ledger" },
  "bus.changesUnavailable": {
    zh: "台账不可用（GET /api/bus/changes 没读到）。",
    en: "Ledger unavailable (GET /api/bus/changes could not be read).",
  },
  "bus.noChangesYet": { zh: "还没有下发过任何改动。", en: "No change has been dispatched yet." },
  "bus.colTime": { zh: "时间", en: "Time" },
  "bus.colObject": { zh: "对象", en: "Target" },
  "bus.colFields": { zh: "字段", en: "Fields" },
  "bus.colApplied": { zh: "生效方式", en: "Applied via" },
  "bus.colNote": { zh: "备注", en: "Note" },
  "bus.noTopology": { zh: "读不到拓扑", en: "Cannot read the topology" },
  "bus.noTopologyHint": {
    zh: "检查 orchestrator 与 RabbitMQ 管理口是否在运行。",
    en: "Check that the orchestrator and the RabbitMQ management port are running.",
  },

  // ── 队列配置弹层 ──
  "bus.dialogAria": { zh: "配置 {mode} 的队列", en: "Configure queues for {mode}" },
  "bus.cmdQueue": { zh: "命令队列", en: "Command queue" },
  "bus.replyQueue": { zh: "回程队列", en: "Reply queue" },
  "bus.dirToAgent": { zh: "编排层 → agent", en: "Orchestrator → agent" },
  "bus.dirFromAgent": { zh: "agent → 编排层", en: "agent → Orchestrator" },
  "bus.queueMissing": { zh: "队列不存在", en: "Queue does not exist" },
  "bus.peekCollapse": { zh: "收起最近消息", en: "Hide recent messages" },
  "bus.peekExpand": { zh: "查看最近消息", en: "View recent messages" },
  "bus.peekSwitchHint": { zh: "点击左/右侧卡片切换队列", en: "Click the left/right card to switch queue" },
  "bus.sameSourceA": { zh: "两条队列的 TTL 与死信指向", en: "The TTL and dead-letter targets of both queues are " },
  "bus.sameSourceBold": { zh: "同源", en: "shared" },
  "bus.sameSourceB": {
    zh: "：在这里改一处，命令与回程两条队列一起重建生效。",
    en: " — change one place here and both the command and reply queues are rebuilt together.",
  },
  "bus.recentMessages": { zh: "最近消息（{name}）", en: "Recent messages ({name})" },
  "bus.peekSourceLine": {
    zh: "来源 {src}，编排层内存缓冲，非 broker 现值",
    en: "Source {src} — orchestrator in-memory buffer, not the live broker value",
  },
  "bus.peekLoading": { zh: "读取中…", en: "Reading…" },
  "bus.peekEmpty": {
    zh: "环形缓冲里没有这个队列的消息（agent 还没跑过或进程重启过）。",
    en: "The ring buffer holds no messages for this queue (the agent has not run yet, or the process restarted).",
  },
  "bus.colStatus": { zh: "状态", en: "Status" },
  "bus.colSubtask": { zh: "子任务", en: "Subtask" },
  "bus.colRoutingKey": { zh: "路由键", en: "Routing key" },
  "bus.kindCommand": { zh: "命令", en: "command" },
  "bus.kindResult": { zh: "结果", en: "result" },

  "bus.frozenTitle": {
    zh: "拓扑合同（拆分后冻结，改这里请走配置文件）",
    en: "Topology contract (frozen after the split — change it in config files)",
  },
  "bus.frozenCmdQueue": { zh: "命令队列名", en: "Command queue name" },
  "bus.frozenReplyQueue": { zh: "回程队列名", en: "Reply queue name" },
  "bus.frozenCmdExchange": { zh: "命令交换机 / 键", en: "Command exchange / key" },
  "bus.frozenReplyExchange": { zh: "回程交换机 / 键", en: "Reply exchange / key" },
  "bus.frozenAccount": { zh: "broker 账号", en: "broker account" },

  "bus.runParams": { zh: "运行参数", en: "Runtime parameters" },
  "bus.fieldPrefetch": { zh: "预取（并发度）", en: "Prefetch (concurrency)" },
  "bus.hintPrefetch": {
    zh: "channel.set_qos：同时处理几条。改后要重启该 agent。",
    en: "channel.set_qos: how many messages to handle at once. Restart the agent after changing it.",
  },
  "bus.fieldTtl": { zh: "队列消息 TTL（毫秒）", en: "Queue message TTL (ms)" },
  "bus.hintTtl": {
    zh: "当前 {value}；熬过这个时长进死信。它与信封 TTL 是两回事，后者在消息体里、页面改不动。",
    en: "Currently {value}; messages older than that go to the dead-letter queue. This is not the envelope TTL, which lives in the message body and cannot be edited here.",
  },
  "bus.fieldDlqExchange": { zh: "死信交换机", en: "Dead-letter exchange" },
  "bus.hintDlqExchange": {
    zh: "队列声明时引用，必须已存在。",
    en: "Referenced when the queue is declared; it must already exist.",
  },
  "bus.fieldDlqKey": { zh: "死信路由键", en: "Dead-letter routing key" },
  "bus.hintDlqKey": {
    zh: "q.dlq 绑的是 ci.dlq.#，换前缀等于死信没人收。",
    en: "q.dlq is bound to ci.dlq.# — changing the prefix leaves dead letters uncollected.",
  },
  "bus.fieldNote": { zh: "改动备注", en: "Change note" },
  "bus.notePlaceholder": { zh: "为什么改（写进配置台账）", en: "Why the change (written into the config ledger)" },
  "bus.hintNote": { zh: "留空则自动生成一条。", en: "Leave empty to generate one automatically." },

  "bus.errPrefetchRange": { zh: "预取得是 1 ~ 256 的整数", en: "prefetch must be an integer from 1 to 256" },
  "bus.errTtlRange": {
    zh: "队列 TTL 得是 1 秒 ~ 7 天之间的整数毫秒",
    en: "queue TTL must be an integer number of milliseconds between 1 s and 7 days",
  },
  "bus.errDlqExchangeEmpty": { zh: "死信交换机不能为空", en: "the dead-letter exchange cannot be empty" },
  "bus.errDlqKeyEmpty": { zh: "死信路由键不能为空", en: "the dead-letter routing key cannot be empty" },
  "bus.serverRejected": {
    zh: "服务端拒绝 {path}：{msg}",
    en: "Rejected by the server — {path}: {msg}",
  },
  "bus.dispatched": { zh: "已下发 {mode}：{fields}", en: "Dispatched {mode}: {fields}" },
  "bus.noFieldChange": { zh: "无字段变化", en: "no field changes" },
  "bus.restartRequired": {
    zh: "重启该 agent 进程后新参数才被用上。",
    en: "Restart the agent process before the new parameters take effect.",
  },
  "bus.recreateRequired": {
    zh: "改了队列声明参数：要先删旧队列（setup_broker 重建）才落到 broker。",
    en: "Queue declaration parameters changed: delete the old queue first (setup_broker rebuilds it) for the broker to pick them up.",
  },
  "bus.brokerError": { zh: "broker：{msg}", en: "broker: {msg}" },
  "bus.footDraft": { zh: "草稿未下发：{fields}", en: "Draft not dispatched: {fields}" },
  "bus.footClean": { zh: "表单与现值一致", en: "Form matches the current values" },
  "bus.resetToLive": { zh: "恢复现值", en: "Reset to current" },
  "bus.dispatching": { zh: "下发中…", en: "Dispatching…" },
  "bus.dispatch": { zh: "下发改动", en: "Dispatch changes" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
