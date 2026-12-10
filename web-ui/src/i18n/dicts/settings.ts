/**
 * 设置弹层文案（SettingsDialog.vue）。
 * 注意：接口路径、环境变量名（VITE_CHAT_BACKEND / JENKINS_URL …）、
 * 配置键名（plan_mode / repro_enabled …）都是后端契约，不翻译；
 * 只翻译围绕它们的说明文字。
 */
const dict = {
  // ---- 分区导航 ----
  "settings.section.general": { zh: "常规", en: "General" },
  "settings.section.runtime": { zh: "编排运行态", en: "Orchestration runtime" },
  "settings.section.models": { zh: "模型", en: "Models" },
  "settings.section.endpoints": { zh: "接口入口", en: "Endpoints" },
  "settings.section.bigscreen": { zh: "大屏", en: "Big screen" },
  "settings.section.about": { zh: "关于", en: "About" },

  // ---- 头部 ----
  "settings.dialogAria": { zh: "设置", en: "Settings" },
  "settings.openConfig": { zh: "打开配置文件", en: "Open configuration file" },
  "settings.close": { zh: "关闭设置", en: "Close settings" },
  "settings.sectionsAria": { zh: "设置分区", en: "Settings sections" },
  "settings.openBigscreen": {
    zh: "新标签打开大屏：{href}",
    en: "Open big screen in a new tab: {href}",
  },

  // ---- 常规：左侧栏 ----
  "settings.sidebarLabel": { zh: "展开左侧栏", en: "Expand side bar" },
  "settings.sidebarDesc": {
    zh: "窗口宽度 ≥1024 展开到 390，更窄的窗口强制折叠为图标轨",
    en: "Expands to 390 when the window is ≥1024 wide; narrower windows force the icon rail",
  },

  // ---- 常规：语言（本期新增） ----
  "settings.languageLabel": { zh: "语言", en: "Language" },
  "settings.langZhNote": {
    zh: "界面与提示都用中文（默认）",
    en: "Show the whole interface in Chinese (default)",
  },
  "settings.langEnNote": {
    zh: "界面与提示都用英文",
    en: "Show the whole interface in English",
  },
  "settings.languageDesc": {
    zh: "界面显示语言，切换后立即生效并记住选择；状态码、阶段名等后端返回值保持原样",
    en: "Interface language. Applies immediately and is remembered; backend values such as status codes and stage names stay verbatim",
  },

  // ---- 常规：外观 ----
  "settings.appearanceLabel": { zh: "外观", en: "Appearance" },
  "settings.appearanceDesc": {
    zh: "深色与「跟随系统」在第二期接入，当前固定浅色",
    en: "Dark and Follow system land in phase 2; light is fixed for now",
  },
  "settings.appearanceLight": { zh: "浅色", en: "Light" },
  "settings.appearanceDark": { zh: "深色", en: "Dark" },
  "settings.appearanceSystem": { zh: "跟随系统", en: "Follow system" },
  "settings.currentAppearance": { zh: "当前外观", en: "Current appearance" },
  "settings.phase2Title": { zh: "第二期接入", en: "Coming in phase 2" },
  "settings.phase2Tag": { zh: "第二期", en: "Phase 2" },

  // ---- 常规：主题实现 ----
  "settings.themeImplLabel": { zh: "主题实现方式", en: "Theme implementation" },
  "settings.themeImplDesc": {
    zh: "只覆盖 CSS 变量（--surface / --text / --border），组件结构不变",
    en: "Overrides CSS variables only (--surface / --text / --border); component structure unchanged",
  },
  "settings.themeImplValue": { zh: "变量级", en: "Variable level" },

  // ---- 编排运行态 ----
  "settings.runtimeDesc": {
    zh: "编排进程的存活与就绪探针（/readyz）",
    en: "Liveness and readiness probes of the orchestrator process (/readyz)",
  },
  "settings.row.plan_mode": {
    zh: "sealed=只用注册表 / llm=允许模型出计划",
    en: "sealed = registry only / llm = let the model produce plans",
  },
  "settings.row.scan_seconds_off": { zh: "已停用", en: "Disabled" },
  "settings.row.scan_seconds_note": {
    zh: "旧的「全局定时扫描」间隔；0 表示停用，巡检改由计划驱动（巡检页）。>0 时那条扫描走演示夹具，不是 Jenkins 真值",
    en: "Legacy global scan interval; 0 means disabled — inspections are plan-driven now (Inspections page). When >0 that scan uses demo fixtures, not real Jenkins data",
  },
  "settings.row.inspection_note": {
    zh: "巡检计划到期检查间隔：到点后最多晚这么久下发，具体时刻仍由计划策略决定",
    en: "Inspection plan due-check interval: dispatch may lag this long past due; exact timing still follows the plan policy",
  },
  "settings.row.jenkins_note": {
    zh: "是否配了 JENKINS_URL。没配的话巡检到点会明确 blocked，不会拿夹具冒充真值（能不能连上见巡检页）",
    en: "Whether JENKINS_URL is configured. Without it an inspection clearly reports blocked instead of passing fixtures off as real data (reachability is on the Inspections page)",
  },
  "settings.row.repro_enabled": { zh: "是否允许复现阶段", en: "Whether the reproduce stage is allowed" },
  "settings.row.ticket_autocreate": { zh: "是否自动建工单", en: "Whether tickets are created automatically" },
  "settings.row.started_at": { zh: "编排进程启动时间", en: "Orchestrator process start time" },
  "settings.row.workflows": { zh: "已加载的 Workflow 数", en: "Number of loaded Workflows" },

  // ---- 模型 ----
  "settings.chatChannelLabel": { zh: "聊天通道", en: "Chat channel" },
  "settings.chatChannelDesc": {
    zh: "缺省走 orchestrator 的 POST /api/chat；VITE_CHAT_BACKEND=mock 才是本地演练。状态来自聊天页那次探测",
    en: "Defaults to the orchestrator's POST /api/chat; only VITE_CHAT_BACKEND=mock gives local rehearsal. State comes from the chat page probe",
  },
  // 这三条读的是聊天页探测的结果（探测只在聊天页挂载时跑一次）：没探过就说没探过，不许写成"未启用"
  "settings.chatChannelOn": { zh: "已启用：{model}", en: "Enabled: {model}" },
  "settings.chatChannelOff": { zh: "未启用：{reason}", en: "Disabled: {reason}" },
  "settings.chatChannelProbing": { zh: "未探测（打开聊天页时会探一次）", en: "Not probed (the chat page probes once on open)" },
  "settings.contextLabel": { zh: "上下文", en: "Context" },
  "settings.contextDesc": {
    zh: "会话只留在浏览器内存里，刷新即清空",
    en: "Sessions live in browser memory only and are cleared on refresh",
  },
  "settings.contextValue": { zh: "本地会话", en: "Local session" },

  // ---- 模型：模型配置（服务端可配多份 LLM，其中一份为默认；每次保存整份下发）----
  "settings.models.intro": {
    zh: "可以配置多份 LLM 端点，其中一份为默认。增删改只改本地草稿，点「发布」时把当前所有模型的完整列表一次性下发给编排层与所有 Agent，用哪份由各自决定。",
    en: "Configure multiple LLM endpoints with one default. Edits stay in a local draft; Publish pushes the complete list of every configured model to the orchestrator and all agents at once. Which entry to use is up to each consumer.",
  },
  "settings.models.dirty": { zh: "有未发布的更改", en: "Unpublished changes" },
  "settings.models.discard": { zh: "放弃更改", en: "Discard" },
  "settings.models.publishNow": { zh: "发布", en: "Publish" },
  "settings.models.staged": {
    zh: "已加入列表，点「发布」后下发。",
    en: "Added to the list; press Publish to push it.",
  },
  "settings.models.countHint": {
    zh: "共 {n} 份，当前默认：{name}",
    en: "{n} configured, default: {name}",
  },
  "settings.models.legacyName": { zh: "默认配置", en: "Default configuration" },
  "settings.models.activeBadge": { zh: "当前默认", en: "Default" },
  "settings.models.activate": { zh: "设为默认", en: "Set as default" },
  "settings.models.edit": { zh: "编辑", en: "Edit" },
  "settings.models.delete": { zh: "删除", en: "Delete" },
  "settings.models.addModel": { zh: "添加模型", en: "Add model" },
  "settings.models.keepOne": {
    zh: "至少要保留一份模型配置。",
    en: "At least one model must remain.",
  },
  "settings.models.enabled": { zh: "启用", en: "Enabled" },
  "settings.models.disabled": { zh: "停用", en: "Disabled" },
  "settings.models.summaryEmpty": { zh: "未设置端点", en: "No endpoint set" },
  "settings.models.loading": { zh: "正在读取模型配置…", en: "Loading model configuration…" },
  "settings.models.loadFailed": { zh: "读取模型配置失败：{msg}", en: "Failed to load model configuration: {msg}" },
  "settings.models.publishedTag": { zh: "已发布 {version}", en: "Published {version}" },
  "settings.models.notPublishedTag": { zh: "未发布", en: "Not published" },
  "settings.models.degradedTag": { zh: "装载退化", en: "Degraded" },
  "settings.models.notPublishedHint": {
    zh: "还没有发布过模型配置；Agent 目前各自使用自己的环境变量。先添加一份并发布。",
    en: "No model configuration has been published yet; agents currently use their own environment variables. Add one and publish first.",
  },
  "settings.models.saved": { zh: "已发布新配置：{version}", en: "Published a new revision: {version}" },
  "settings.models.saveNoop": { zh: "内容无变化，未发布新版本", en: "No change; no new revision was published" },
  "settings.models.saveFailed": { zh: "发布失败：{msg}", en: "Publish failed: {msg}" },
  "settings.models.probeNow": { zh: "测试连通性", en: "Test connectivity" },
  "settings.models.probing": { zh: "测试中…", en: "Testing…" },
  "settings.models.probeHint": {
    zh: "探的是当前草稿（含还没发布的改动）：先核对上游到底服务哪些模型名，再真跑一小口。只读，不会多发布一个版本。",
    en: "Probes the current draft (including unpublished edits): first checks which model names the upstream actually serves, then runs one tiny completion. Read-only — it never publishes a revision.",
  },
  "settings.models.probeSummary": {
    zh: "探了 {n} 份：{ok} 可用 / {warn} 要留意 / {fail} 不行",
    en: "Probed {n}: {ok} usable / {warn} to watch / {fail} broken",
  },
  "settings.models.probeLevelOk": { zh: "可用", en: "Usable" },
  "settings.models.probeLevelWarn": { zh: "要留意", en: "To watch" },
  "settings.models.probeLevelFail": { zh: "不行", en: "Broken" },
  "settings.models.probeDocError": {
    zh: "这份草稿现在发布不了：{msg}",
    en: "This draft cannot be published as-is: {msg}",
  },
  "settings.models.probeAllOk": { zh: "{n} 份都通了", en: "All {n} entries answered" },
  "settings.models.probeHasFail": {
    zh: "{n} 份不行——先看下面的原因再发布",
    en: "{n} entry(ies) broken — read the reasons below before publishing",
  },
  "settings.models.probeHasWarn": {
    zh: "{n} 份要留意（不一定是坏了，看下面的原因）",
    en: "{n} entry(ies) need a look (not necessarily broken — see the reasons)",
  },
  "settings.models.probeFailed": { zh: "探测没跑成：{msg}", en: "The probe itself failed: {msg}" },
  "settings.models.deleteTitle": { zh: "删除模型", en: "Delete model" },
  "settings.models.deleteBody": {
    zh: "确定删除「{name}」？删除会先落在本地草稿上，点「发布」后才整份下发给所有 Agent；删的是当前默认时会自动切到另一份。",
    en: "Delete {name}? The removal stays in the local draft until you press Publish, which pushes the whole list; if it was the default, another entry becomes the default.",
  },
  "settings.models.deleteOk": { zh: "删除", en: "Delete" },
  "settings.models.deleteCancel": { zh: "取消", en: "Cancel" },
  "settings.models.nameHint": {
    zh: "仅用于区分，可用中文，最多 {max} 字符。",
    en: "Used for display only, up to {max} characters.",
  },
  "settings.models.namePlaceholder": { zh: "例如：本地 Qwen", en: "e.g. Local Qwen" },
  "settings.models.fieldEnabled": { zh: "启用", en: "Enabled" },
  "settings.models.fieldEnabledHint": {
    zh: "停用后所有 Agent 都回落到各自的环境变量配置。",
    en: "When disabled, every agent falls back to its own environment configuration.",
  },
  "settings.models.fieldProvider": { zh: "协议", en: "Protocol" },
  "settings.models.fieldBaseUrl": { zh: "端点地址 Base URL", en: "Endpoint base URL" },
  "settings.models.fieldBaseUrlHint": {
    zh: "OpenAI 兼容端点根，例如 http://172.31.0.3:30081/v1。",
    en: "OpenAI-compatible endpoint root, e.g. http://172.31.0.3:30081/v1.",
  },
  "settings.models.fieldModel": { zh: "模型名", en: "Model" },
  "settings.models.fieldApiKey": { zh: "API Key", en: "API key" },
  "settings.models.fieldApiKeyHint": {
    zh: "只保存在内网编排层；页面与发布历史里一律打码为 ***。",
    en: "Stored only in the internal orchestrator; masked as *** in the UI and publish history.",
  },
  "settings.models.fieldApiKeyKeep": {
    zh: "留空表示保持现有密钥（显示为 ***）。",
    en: "Leave blank to keep the current key (shown as ***).",
  },
  "settings.models.fieldTemperature": { zh: "温度 temperature", en: "Temperature" },
  "settings.models.fieldMaxTokens": { zh: "最大 token 数", en: "Max tokens" },
  "settings.models.fieldTimeout": { zh: "超时（秒）", en: "Timeout (s)" },
  "settings.models.validation.nameTooLong": {
    zh: "名称最多 {max} 字符。",
    en: "Name must be at most {max} characters.",
  },
  "settings.models.validation.nameDuplicate": {
    zh: "已经有一份叫「{name}」的模型了。",
    en: "A model named {name} already exists.",
  },
  "settings.models.validation.baseUrl": {
    zh: "端点地址必须以 http:// 或 https:// 开头。",
    en: "Base URL must start with http:// or https://.",
  },
  "settings.models.idLabel": { zh: "模型 ID", en: "Model ID" },
  "settings.models.idHint": {
    zh: "唯一标识：下发配置里用它当键名，也是卡片标题。可用中文，最多 {max} 字符。",
    en: "Unique identifier used as the key in the pushed configuration and as the card title, up to {max} characters.",
  },
  "settings.models.presetLabel": { zh: "快速模板", en: "Quick templates" },
  "settings.models.preset.openai": { zh: "OpenAI 兼容", en: "OpenAI-compatible" },
  "settings.models.preset.openaiName": { zh: "OpenAI 兼容网关", en: "OpenAI-compatible gateway" },
  "settings.models.preset.ollama": { zh: "Ollama 本地", en: "Local Ollama" },
  "settings.models.preset.ollamaName": { zh: "本地 Ollama", en: "Local Ollama" },
  "settings.models.preset.mock": { zh: "Mock 端点", en: "Mock endpoint" },
  "settings.models.preset.mockName": { zh: "Mock 端点", en: "Mock endpoint" },
  "settings.models.keyStored": { zh: "已配置密钥；输入新值可替换。", en: "A key is stored; enter a new value to replace it." },
  "settings.models.keyMissing": { zh: "未配置密钥", en: "No API key" },
  "settings.models.keyOptional": { zh: "端点无需鉴权时可留空。", en: "Leave blank when the endpoint needs no key." },
  "settings.models.advanced": { zh: "模型选项", en: "Model options" },
  "settings.models.advancedHint": { zh: "温度、输出上限与超时；不改也能用。", en: "Temperature, output cap and timeout; defaults work fine." },
  "settings.models.createHint": {
    zh: "填好模型 ID、Base URL 与模型名后即可创建。",
    en: "Fill in the model ID, base URL and model to create it.",
  },
  "settings.models.create": { zh: "加入列表", en: "Add to list" },
  "settings.models.savePublish": { zh: "保存修改", en: "Save changes" },
  "settings.models.editCancel": { zh: "取消编辑", en: "Cancel edit" },
  "settings.models.formAdd": { zh: "添加模型", en: "Add model" },
  "settings.models.formEdit": { zh: "编辑模型：{name}", en: "Edit model: {name}" },
  "settings.models.publish": { zh: "发布配置", en: "Publish" },
  "settings.models.publishing": { zh: "发布中…", en: "Publishing…" },
  "settings.models.cancel": { zh: "取消", en: "Cancel" },
  "settings.models.close": { zh: "关闭", en: "Close" },
  "settings.models.noteLabel": { zh: "变更说明（可选）", en: "Change note (optional)" },
  "settings.models.notePlaceholder": { zh: "例如：切换到本地 Qwen 端点", en: "e.g. switch to the local Qwen endpoint" },
  "settings.models.gatewayLine": { zh: "模型网关：现在挂在 {version}，默认「{active}」；{client} 正在用它（走「{model}」，{seen}）", en: "Model gateway: serving {version}, default “{active}”; {client} is using it (via “{model}”, {seen})" },
  "settings.models.gatewayNoConsumer": { zh: "模型网关：现在挂在 {version}，默认「{active}」；还没有消费方经过", en: "Model gateway: serving {version}, default “{active}”; no consumer has come through yet" },
  "settings.models.gatewayUnpublished": { zh: "模型网关：还没发布过任何一代配置——DSH 那一跳会直接 503", en: "Model gateway: no generation published yet — the DSH hop would answer 503" },

  // ---- 接口入口 ----
  "settings.link.tasks": {
    zh: "任务台账（job 级唯一 taskid；status / signal / plan_source / scan_id / dispatch_task_id / limit 过滤）",
    en: "Task ledger (job-level unique taskid; status / signal / plan_source / scan_id / dispatch_task_id / limit filters)",
  },
  "settings.link.dispatches": {
    zh: "下发批次台账（一次 monitor 触发派生了哪些 task）",
    en: "Dispatch ledger (which tasks one monitor dispatch produced)",
  },
  "settings.link.trigger": {
    zh: "拿 taskid 第 2 段（16 位下发随机）反查整批",
    en: "Look up a whole batch from the 16-hex dispatch segment of a taskid",
  },
  "settings.link.taskDetail": {
    zh: "单个任务的聚合详情（前端详情页用的就是它）",
    en: "Aggregated detail of one task (what the front-end detail page uses)",
  },
  "settings.link.pipelines": {
    zh: "从 Jenkins 拉 pipeline 清单（未配置时回 configured=false）",
    en: "Pull the pipeline list from Jenkins (returns configured=false when unset)",
  },
  "settings.link.stats": {
    zh: "按维度分组的计数（tasks / stages / tickets / reviews / …）",
    en: "Counts grouped by dimension (tasks / stages / tickets / reviews / …)",
  },
  "settings.link.totals": { zh: "总量指标（工作台顶部数字）", en: "Totals (numbers at the top of the dashboard)" },
  "settings.link.plans": { zh: "已封存计划", en: "Sealed plans" },
  "settings.link.workflows": { zh: "Workflow 注册表 + 模式权威 + 路径矩阵", en: "Workflow registry + mode authority + path matrix" },
  "settings.link.scans": { zh: "扫描台账", en: "Scan ledger" },
  "settings.link.dlq": { zh: "死信队列", en: "Dead letter queue" },
  "settings.link.config": { zh: "只读配置快照", en: "Read-only configuration snapshot" },
  "settings.link.counters": { zh: "进程计数器（Prometheus 文本）", en: "Process counters (Prometheus text)" },
  "settings.link.dailyReport": { zh: "某天日报正文（?day=YYYY-MM-DD）", en: "Daily report body for a day (?day=YYYY-MM-DD)" },
  "settings.link.openapi": { zh: "接口全量 schema", en: "Full API schema" },
  "settings.link.swagger": { zh: "Swagger UI", en: "Swagger UI" },
  "settings.link.metrics": { zh: "监控指标", en: "Metrics" },

  // ---- 关于：构建指纹（值来自 GET /api/config 的 build 段）----
  "settings.about.version": { zh: "版本", en: "Version" },
  "settings.about.buildNumber": { zh: "构建号", en: "Build Number" },
  "settings.about.buildNumberNone": {
    zh: "没有构建号（本机源码运行，没打过镜像）",
    en: "no build number (running from source, no image built)",
  },
  "settings.about.buildTag": { zh: "镜像", en: "docker image tag" },
  "settings.about.gitSha": { zh: "代码版本", en: "Git revision" },
  "settings.about.builtAt": { zh: "构建时间", en: "Built at" },
  "settings.about.buildOrigin": { zh: "指纹来源", en: "Fingerprint origin" },
  "settings.about.buildOriginImage": { zh: "镜像内指纹", en: "image fingerprint" },
  "settings.about.buildOriginEnv": { zh: "环境变量指认", en: "set by environment" },
  "settings.about.buildOriginSource": { zh: "本机源码", en: "local source tree" },
  "settings.about.buildOriginUnknown": { zh: "未知", en: "unknown" },
  // 词典里的值必须是「一个双引号字符串」：i18n 自检（scripts/i18n_audit.mjs 的 entryRe）
  // 不认 zh: "…" + "…" 这种拼接，会被算成「写坏了的条目」。
  "settings.about.buildBroken": { zh: "构建指纹", en: "Build fingerprint" },
  "settings.about.buildBrokenValue": {
    zh: "指纹文件读坏了（不是没读到）——查 /etc/iqe/build_info.json",
    en: "fingerprint file is unreadable (not missing) — check /etc/iqe/build_info.json",
  },
  // ---- 关于：静态事实 ----
  "settings.about.frontendStack": { zh: "前端栈", en: "Front-end stack" },
  "settings.about.frontendStackValue": {
    zh: "Vue 3 + Naive UI + Vite（TS strict）",
    en: "Vue 3 + Naive UI + Vite (TS strict)",
  },
  "settings.about.designSpec": { zh: "设计规范", en: "Design specification" },
  "settings.about.designSpecValue": {
    zh: "架构设计 / Web界面布局与色调规划-聊天页-功能页-侧栏.md",
    en: "架构设计 / Web界面布局与色调规划-聊天页-功能页-侧栏.md",
  },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
