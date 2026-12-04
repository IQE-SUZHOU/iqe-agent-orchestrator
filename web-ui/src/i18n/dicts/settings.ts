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
    zh: "VITE_CHAT_BACKEND=http 时走 orchestrator 的 /api/chat，否则用本地演练适配器",
    en: "Uses the orchestrator's /api/chat when VITE_CHAT_BACKEND=http, otherwise the local rehearsal adapter",
  },
  "settings.chatChannelValue": { zh: "未接入（本地演练）", en: "Not connected (local rehearsal)" },
  "settings.defaultModelLabel": { zh: "默认模型", en: "Default model" },
  "settings.defaultModelDesc": {
    zh: "模型名与凭据由后端环境变量决定，前端不保存密钥",
    en: "Model name and credentials come from backend environment variables; the front end stores no secrets",
  },
  "settings.defaultModelValue": { zh: "未接入", en: "Not connected" },
  "settings.contextLabel": { zh: "上下文", en: "Context" },
  "settings.contextDesc": {
    zh: "会话只留在浏览器内存里，刷新即清空",
    en: "Sessions live in browser memory only and are cleared on refresh",
  },
  "settings.contextValue": { zh: "本地会话", en: "Local session" },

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
  "settings.about.version": { zh: "版本 Version", en: "Version" },
  "settings.about.buildNumber": { zh: "构建号 Build Number", en: "Build number" },
  "settings.about.buildNumberNone": {
    zh: "没有构建号（本机源码运行，没打过镜像）",
    en: "no build number (running from source, no image built)",
  },
  "settings.about.buildTag": { zh: "镜像 tag", en: "Image tag" },
  "settings.about.gitSha": { zh: "代码版本", en: "Git revision" },
  "settings.about.builtAt": { zh: "构建时间", en: "Built at" },
  "settings.about.buildOrigin": { zh: "指纹来源", en: "Fingerprint origin" },
  "settings.about.buildOriginImage": { zh: "镜像内指纹", en: "image fingerprint" },
  "settings.about.buildOriginEnv": { zh: "环境变量指认", en: "set by environment" },
  "settings.about.buildOriginSource": { zh: "本机源码", en: "local source tree" },
  "settings.about.buildOriginUnknown": { zh: "未知", en: "unknown" },
  "settings.about.image": { zh: "镜像", en: "Image" },
  "settings.about.buildBroken": { zh: "构建指纹", en: "Build fingerprint" },
  "settings.about.buildBrokenValue": {
    zh: "指纹文件读坏了（不是没读到）——查 /etc/iqe/build_info.json",
    en: "fingerprint file is unreadable (not missing) — check /etc/iqe/build_info.json",
  },
  "settings.about.buildHowToUse": { zh: "构建号怎么用", en: "How to use the build number" },
  // 值必须是「一个双引号字符串」：i18n 自检（scripts/i18n_audit.mjs 的 entryRe）
  // 不认 zh: "…" + "…" 这种拼接，会把这条算成"写坏了的条目"。
  "settings.about.buildHowToUseDesc": { zh: "构建号就是那次构建的镜像 tag 去掉 v<版本>- 之后那一段：tag = v<版本>-<构建号>。在 Harbor 按 tag 搜它，或跑 tools/find_image_by_build.py --build-number <构建号>，就能拿到镜像与 digest；版本由仓库根 VERSION 文件手动维护。", en: "The build number is exactly the image tag with the v<version>- prefix removed: tag = v<version>-<build number>. Search that tag in Harbor, or run tools/find_image_by_build.py --build-number <build number>, to get the image and its digest; the version is maintained by hand in the repo-root VERSION file." },

  // ---- 关于：静态事实 ----
  "settings.about.frontendStack": { zh: "前端栈", en: "Front-end stack" },
  "settings.about.frontendStackValue": {
    zh: "Vue 3 + Naive UI + Vite（TS strict）",
    en: "Vue 3 + Naive UI + Vite (TS strict)",
  },
  "settings.about.hosting": { zh: "托管方式", en: "Hosting" },
  "settings.about.hostingValue": {
    zh: "orchestrator 在 /ui/* 托管 dist，根路径 / 302 到 /ui/",
    en: "The orchestrator serves dist at /ui/*; root path / issues a 302 to /ui/",
  },
  "settings.about.designSpec": { zh: "设计规范", en: "Design specification" },
  "settings.about.designSpecValue": {
    zh: "架构设计 / Web界面布局与色调规划-聊天页-功能页-侧栏.md",
    en: "架构设计 / Web界面布局与色调规划-聊天页-功能页-侧栏.md",
  },
  "settings.about.implPlan": { zh: "本期实施计划", en: "Current implementation plan" },
  "settings.about.implPlanValue": { zh: "web-ui/REDESIGN-PLAN.md", en: "web-ui/REDESIGN-PLAN.md" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
