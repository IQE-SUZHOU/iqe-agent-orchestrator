/** 巡检页（ScansPage）文案。一个键两句话，缺一种语言写不出来。
 *  状态码 / stage 名 / 策略代码 / 环境变量名（JENKINS_URL、SCHEDULER_ENABLED、
 *  INSPECTION_TICK_S）/ mock-jenkins 等后端原始值不在这里，不翻译。 */
const dict = {
  /* ── 页头 ── */
  "scans.title": { zh: "巡检", en: "Inspections" },
  "scans.subtitle": {
    zh: "选 pipeline、定策略；到点把 JSON 任务下发给 Monitor",
    en: "Pick pipelines, set a policy; when due, JSON tasks are dispatched to Monitor",
  },
  "scans.tickHint": {
    zh: "编排层每 {n} 秒查一次有没有计划到点（INSPECTION_TICK_S）",
    en: "The orchestrator checks for due plans every {n} seconds (INSPECTION_TICK_S)",
  },
  "scans.collapseForm": { zh: "收起表单", en: "Collapse form" },
  "scans.newPlan": { zh: "新建巡检计划", en: "New inspection plan" },
  "scans.editPlan": { zh: "编辑巡检计划", en: "Edit inspection plan" },

  /* ── 数据源状态行 ── */
  "scans.runDone": { zh: "{name}：{status} · {counts}", en: "{name}: {status} · {counts}" },
  "scans.runWatching": {
    zh: "{name}：这一轮复查完了，job 还在跑（{counts}），下一轮已按策略排上",
    en: "{name}: recheck round done, job still running ({counts}); next round scheduled",
  },
  "scans.runFailed": {
    zh: "{name}：{status} · {code} {detail}",
    en: "{name}: {status} · {code} {detail}",
  },
  "scans.jenkinsReading": { zh: "读取 Jenkins 状态中…", en: "Reading Jenkins status…" },
  "scans.jenkinsConnected": {
    zh: "Jenkins 已连上 · {jobs} 条 pipeline 可读 · {server}",
    en: "Jenkins connected · {jobs} pipelines readable · {server}",
  },
  "scans.jenkinsNotConfigured": {
    zh: "Jenkins 未配置（JENKINS_URL 为空）：计划照样能建，但到点那一轮 Monitor 会明确回 blocked，不会拿夹具冒充真值",
    en: "Jenkins not configured (JENKINS_URL is empty): plans can still be created, but the due round will report blocked — fixtures are never passed off as real data",
  },
  "scans.jenkinsUnreachable": {
    zh: "Jenkins 连不上：{code}",
    en: "Jenkins unreachable: {code}",
  },
  "scans.schedulerOff": {
    zh: "调度器没开（SCHEDULER_ENABLED=false）：计划会存下来，但到点不会自动下发，只能手动「立即跑一轮」。",
    en: "Scheduler is off (SCHEDULER_ENABLED=false): plans are saved but won't dispatch automatically; use \"Run now\" manually.",
  },

  /* ── 策略与间隔选项（常量存键，模板里 t()） ── */
  "scans.strategyOnce": { zh: "跑一次", en: "Run once" },
  "scans.strategyAt": { zh: "指定时刻", en: "At a specific time" },
  "scans.strategyInterval": { zh: "固定间隔", en: "Fixed interval" },
  "scans.strategyDaily": { zh: "每天", en: "Daily" },
  "scans.strategyCron": { zh: "cron", en: "cron" },
  "scans.interval5m": { zh: "5 分钟", en: "5 min" },
  "scans.interval15m": { zh: "15 分钟", en: "15 min" },
  "scans.interval1h": { zh: "1 小时", en: "1 hour" },
  "scans.interval6h": { zh: "6 小时", en: "6 hours" },
  "scans.interval24h": { zh: "24 小时", en: "24 hours" },

  /* ── 表单：计划名 / Jenkins 环境 ── */
  "scans.name": { zh: "计划名", en: "Plan name" },
  "scans.namePlaceholder": { zh: "例如：SUT 每日巡检", en: "e.g. SUT daily inspection" },
  "scans.jenkinsEnv": { zh: "Jenkins 环境", en: "Jenkins environment" },
  "scans.envNotSpecified": {
    zh: "不指定（用编排层 JENKINS_URL 环境变量 / 或手填地址）",
    en: "Not specified (use the orchestrator's JENKINS_URL env var, or enter an address manually)",
  },
  "scans.tokenMissing": { zh: "（未配 token）", en: " (no token)" },
  "scans.testing": { zh: "测试中…", en: "Testing…" },
  "scans.testConnection": { zh: "测试连接", en: "Test connection" },
  "scans.newEnv": { zh: "新建环境", en: "New environment" },
  "scans.envTestOk": { zh: "连通 · 读到 {n} 条 pipeline", en: "Connected · {n} pipelines readable" },
  "scans.envTestFail": { zh: "连不上", en: "Unreachable" },
  "scans.newEnvNamePlaceholder": {
    zh: "环境名（如：内网 Jenkins）",
    en: "Environment name (e.g. internal Jenkins)",
  },
  "scans.newEnvUrlPlaceholder": {
    zh: "地址 http:\/\/host:port（勿含账号密码）",
    en: "Address http:\/\/host:port (no credentials)",
  },
  "scans.newEnvUserPlaceholder": { zh: "user（Jenkins 用户名）", en: "user (Jenkins username)" },
  "scans.newEnvTokenPlaceholder": {
    zh: "token（API Token / 密码）",
    en: "token (API Token / password)",
  },
  "scans.tokenNote": {
    zh: "token 存库、永不回显；编辑留空即保留原值。",
    en: "The token is stored in the database and never shown again; leave it blank when editing to keep the current value.",
  },
  "scans.envCreating": { zh: "创建中…", en: "Creating…" },
  "scans.createAndSelect": { zh: "创建并选中", en: "Create and select" },

  /* ── 表单：pipeline 选择 ── */
  "scans.fieldPipelines": { zh: "② 巡检哪些 pipeline", en: "② Pipelines to inspect" },
  "scans.inThisEnv": { zh: "（该环境下）", en: " (in this environment)" },
  "scans.searchPipelinePlaceholder": {
    zh: "搜索 pipeline 名（从 Jenkins 读来的）",
    en: "Search pipeline names (read from Jenkins)",
  },
  "scans.searchPipelineShortPlaceholder": { zh: "搜索 pipeline 名", en: "Search pipeline names" },
  "scans.noMatch": { zh: "没有匹配的，换个关键词", en: "No matches, try another keyword" },
  "scans.pipelinesLoadFailed": {
    zh: "读不到 pipeline 列表：{err}",
    en: "Can't load the pipeline list: {err}",
  },
  "scans.pipelinesFetchFailed": {
    zh: "拉取不了 pipeline 列表：{err}",
    en: "Can't fetch the pipeline list: {err}",
  },
  "scans.jenkinsNotConfiguredShort": { zh: "未配置 Jenkins", en: "Jenkins not configured" },
  "scans.pipelinesLoading": { zh: "读取 pipeline 列表…", en: "Loading pipeline list…" },
  "scans.fullnameHint": {
    zh: "—— 也可以直接写全名（Jenkins 上的路径，例如 CI_Infra/deploy-linux-os）",
    en: "— or enter the full name directly (the path on Jenkins, e.g. CI_Infra/deploy-linux-os)",
  },
  "scans.pickEnvOrManual": {
    zh: "—— 选个环境，或直接在下面手填 URL",
    en: "— pick an environment, or enter URLs manually below",
  },
  "scans.remove": { zh: "移除", en: "Remove" },
  "scans.manualPipelinePlaceholder": {
    zh: "或手填完整 URL / 全名，逗号分隔",
    en: "Or enter full URLs / names, comma-separated",
  },
  "scans.pipelineMaxNote": {
    zh: "最多 20 条。选了环境写路径名即可（下发时自动带该环境凭据）；不选环境可手填完整 URL。",
    en: "Up to 20 entries. With an environment selected, path names are enough (its credentials are attached on dispatch); without one, enter full URLs.",
  },
  "scans.dispatchAddresses": { zh: "③ 下发地址", en: "③ Dispatch addresses" },
  "scans.unresolvedShort": {
    zh: "拼不出地址：选个环境，或改成完整 URL",
    en: "No address: pick an environment or enter a full URL",
  },
  "scans.unresolvedUrl": {
    zh: "拼不出下发地址（url 必填）：{name}",
    en: "Cannot resolve dispatch URL (required): {name}",
  },
  "scans.badBuildToken": {
    zh: "「{name}」的构建号「{token}」不合法：只能是正整数或 auto",
    en: "Build \"{token}\" on \"{name}\" is invalid: only a positive integer or auto",
  },
  "scans.urlRequired": {
    zh: "地址必须是完整的 http(s) 地址",
    en: "The address must be a full http(s) URL",
  },
  "scans.triagerUrl": { zh: "Jenkins 任务地址", en: "Jenkins job URL" },
  "scans.triagerUrlPlaceholder": {
    zh: "例：http://172.31.0.3:30080/job/Orchestrator_debugging/job/trigger/",
    en: "e.g. http://172.31.0.3:30080/job/Orchestrator_debugging/job/trigger/",
  },
  "scans.triagerBuildPlaceholder": {
    zh: "构建号（可下拉选或直接输入，auto=最新）",
    en: "Build no. (pick or type; auto = latest)",
  },
  "scans.triagerNeedBuild": {
    zh: "triager 计划必须填构建号（正整数或 auto）",
    en: "A triager plan needs a build number (positive integer or auto)",
  },
  "scans.buildsRefresh": { zh: "刷新构建号", en: "Refresh builds" },
  "scans.buildsLoading": { zh: "获取中…", en: "Loading…" },
  "scans.buildsOk": {
    zh: "已拉取 {n} 个构建号（倒序），已默认填最新一个",
    en: "Fetched {n} builds (newest first); latest filled in by default",
  },
  "scans.buildsEmpty": {
    zh: "这个地址没拉到任何构建号，可直接手填",
    en: "No builds fetched from this address; type one in directly",
  },
  "scans.buildsErr": { zh: "拉取构建号失败，可直接手填", en: "Failed to fetch builds; type one in directly" },
  "scans.buildsPickAria": { zh: "选择构建号", en: "Pick a build number" },
  "scans.buildsStatusRunning": { zh: "正在运行", en: "running" },
  "scans.planKind": { zh: "类型", en: "Type" },
  "scans.kindClassic": { zh: "传统巡检", en: "Classic scan" },
  "scans.kindTriager": { zh: "triager（盯构建）", en: "triager (watch build)" },
  "scans.kindClassicNote": {
    zh: "按回看窗口扫描各地址的新构建，可同时盯多条地址。",
    en: "Scans each address for new builds in the lookback window; multiple entries allowed.",
  },
  "scans.kindTriagerNote": {
    zh: "盯一个构建直到跑完（building=false 自动停计划）；一个计划只能填 1 条地址 + 构建号（数字或 auto）。",
    en: "Watches one build until it finishes (plan auto-stops when building=false); exactly 1 address plus its build number (a number or auto).",
  },

  /* ── 表单：策略参数 ── */
  "scans.strategy": { zh: "策略", en: "Policy" },
  "scans.interval": { zh: "间隔", en: "Interval" },
  "scans.intervalNote": { zh: "秒（30 秒起，30 天内）", en: "seconds (min 30, max 30 days)" },
  "scans.atTime": { zh: "时刻", en: "Time" },
  "scans.byBrowser": { zh: "浏览器", en: "browser" },
  "scans.judgeDaily": { zh: "按 {tz} 时刻判定", en: "Judged by {tz} time" },
  "scans.judgeOnce": {
    zh: "按 {tz} 时刻判定；跑完就不再自动跑",
    en: "Judged by {tz} time; won't run automatically again after it runs",
  },
  "scans.judgeCron": {
    zh: "五段，按 {tz} 判定；周日写 0 或 7。例：30 9 * * 1-5",
    en: "Five fields, judged by {tz}; Sunday is 0 or 7. Example: 30 9 * * 1-5",
  },
  "scans.cronFieldsPlaceholder": { zh: "分 时 日 月 周", en: "minute hour day month weekday" },
  "scans.onceNote": {
    zh: "「跑一次」没有额外参数：保存后点「立即跑一轮」，跑完这条就不会再自动跑。",
    en: "\"Run once\" takes no extra parameters: after saving, click \"Run now\"; once done, the plan won't run automatically.",
  },
  "scans.lookback": { zh: "回看窗口", en: "Lookback window" },
  "scans.lookbackNote": {
    zh: "只处理这个窗口内的构建（最多 168h）",
    en: "Only builds within this window are processed (max 168h)",
  },
  "scans.autoInspect": { zh: "自动巡检", en: "Automatic inspection" },
  "scans.stateEnabled": { zh: "启用", en: "Enabled" },
  "scans.stateDisabled": { zh: "停用", en: "Disabled" },
  "scans.actionEnable": { zh: "启用", en: "Enable" },
  "scans.actionDisable": { zh: "停用", en: "Disable" },
  "scans.toggleNote": {
    zh: "停用只是不再自动下发，计划与台账都留着",
    en: "Disabling only stops automatic dispatch; the plan and its ledger are kept",
  },
  "scans.saveChanges": { zh: "保存修改", en: "Save changes" },
  "scans.savePlan": { zh: "保存计划", en: "Save plan" },

  /* ── 计划列表 ── */
  "scans.plansSection": { zh: "巡检计划", en: "Inspection plans" },
  "scans.plansEmptyTitle": { zh: "还没有巡检计划", en: "No inspection plans yet" },
  "scans.plansEmptyHint": {
    zh: "建一条：选几条 pipeline，定个策略（跑一次 / 指定时刻 / 固定间隔 / 每天 / cron），到点编排层就把 JSON 任务发到 Monitor 的队列。",
    en: "Create one: pick a few pipelines, choose a policy (run once / at a specific time / fixed interval / daily / cron); when due, the orchestrator sends JSON tasks to Monitor's queue.",
  },
  "scans.dispatching": { zh: "下发中…", en: "Dispatching…" },
  "scans.runNow": { zh: "立即跑一轮", en: "Run now" },
  "scans.runNowNote": {
    zh: "「立即跑一轮」是人工补一轮，不会把计划自己的下次时刻挪走；按点跑的是策略。",
    en: "\"Run now\" adds an extra manual round; it won't move the plan's own next run time — the schedule is what runs on time.",
  },

  /* ── 执行台账 / 扫描台账 ── */
  "scans.recentExecs": { zh: "最近执行", en: "Recent executions" },
  "scans.execsEmptyTitle": { zh: "还没有巡检执行记录", en: "No inspection executions yet" },
  "scans.execsEmptyHint": {
    zh: "计划到点或被手动跑一轮以后，这里会出现台账。",
    en: "The ledger fills in once a plan runs on schedule or is run manually.",
  },
  "scans.execLedgerNote": {
    zh: "每条 pipeline 的名字与数量都记在台账里（计划后来被改也不影响这轮的历史）； scan_id 对应扫描台账那一轮。",
    en: "Every pipeline's name and count are recorded in the ledger (changing the plan later does not affect this run's history); scan_id matches the round in the scan ledger.",
  },
  "scans.scanLedger": { zh: "扫描台账", en: "Scan ledger" },
  "scans.scansEmptyTitle": { zh: "还没有扫描记录", en: "No scans yet" },
  "scans.scansEmptyHint": {
    zh: "巡检计划跑一轮，或下面手动跑一轮，都会留下记录。",
    en: "A plan round or a manual run below both leave records here.",
  },
  "scans.collapse": { zh: "收起", en: "Collapse" },
  "scans.breakdown": { zh: "拆分", en: "Breakdown" },
  "scans.breakdownLoading": { zh: "读取 task 拆分…", en: "Loading task breakdown…" },
  "scans.taskProgress": { zh: "走完 {pct}%", en: "{pct}% done" },
  "scans.taskSplitNote": {
    zh: "一轮巡检先下发 monitor（一条下发 id），回来的每个 jenkins job 各成一条 task；明细在「任务」页看。",
    en: "A scan round dispatches monitor once (one dispatch id); each Jenkins job that comes back becomes its own task — open the Tasks page for details.",
  },
  "scans.noTaskNote": {
    zh: "这一轮没有拆出 task（可能被 blocked 在数据源检查）。",
    en: "This round produced no tasks (it may have been blocked at the data-source check).",
  },

  /* ── 一次性巡检 ── */
  "scans.oneOffTitle": { zh: "一次性巡检（不建计划）", en: "One-off inspection (no plan)" },
  "scans.oneOffNote": {
    zh: "每条地址下发一个扫描进 Monitor 队列，读的是 Jenkins 真值。url 必须有：选环境（自动拼地址并在下发时带上该环境凭据），或直接填完整 URL。",
    en: "Each address dispatches one scan onto the Monitor queue, reading real Jenkins data. A URL is required: pick an environment (the address is composed and its credentials attached on dispatch), or enter a full URL.",
  },
  "scans.pullFromJenkins": { zh: "从 Jenkins 拉取", en: "Pull from Jenkins" },
  "scans.manualUrlsLabel": { zh: "手填 pipeline URL", en: "Manual pipeline URLs" },
  "scans.manualUrlsPlaceholder": {
    zh: "每行一条：完整 Jenkins pipeline URL（名字也可以，但需先选环境拼出地址）",
    en: "One per line: a full Jenkins pipeline URL (names also work once an environment is picked)",
  },
  "scans.inspecting": { zh: "巡检中…", en: "Inspecting…" },
  "scans.manualRun": { zh: "手动跑一轮", en: "Run manually" },

  /* ── 计划摘要（planDesc / planEnvText / pipelineSummary） ── */
  "scans.globalConfig": { zh: "全局配置", en: "global config" },
  "scans.sumEnv": { zh: "环境 {env}", en: "Env {env}" },
  "scans.sumNoPipelines": { zh: "没选 pipeline", en: "No pipelines selected" },
  "scans.sumLookback": { zh: "回看 {lookback}", en: "Lookback {lookback}" },
  "scans.sumNext": { zh: "下次 {time}", en: "Next {time}" },
  "scans.sumNoAutoRun": { zh: "不会自动再跑", en: "No further auto runs" },
  "scans.sumRuns": { zh: "已跑 {n} 轮", en: "{n} runs" },
  "scans.sumLastRun": { zh: "上一轮 {code}", en: "Last run {code}" },
  "scans.moreCount": { zh: " 等 {n} 条", en: " and {n} more" },

  /* ── 执行摘要（execDesc） ── */
  "scans.execManual": { zh: "人工触发", en: "Manual trigger" },
  "scans.execScheduled": { zh: "按策略到点", en: "On schedule" },
  "scans.execPipelineCount": { zh: "{n} 条 pipeline", en: "{n} pipelines" },
  "scans.execWatched": { zh: "盯构建复查", en: "Watch recheck" },
  "scans.watchTargetAuto": { zh: "最新构建", en: "latest build" },
  "scans.sumWatchRunning": { zh: "盯 {target} · 第 {round} 轮", en: "Watching {target} · round {round}" },
  "scans.sumWatchPending": { zh: "待首轮（盯 {target}）", en: "Awaiting first round (watching {target})" },
  "scans.sumWatchStopped": { zh: "盯 {target} 已结束/已停", en: "Watching {target} finished/stopped" },

  /* ── 台账计数标签（COUNT_LABELS） ── */
  "scans.countTasks": { zh: "task", en: "task" },
  "scans.countObserved": { zh: "观察", en: "Observed" },
  "scans.countPromoted": { zh: "立案", en: "Filed" },
  "scans.countSuppressed": { zh: "抑制", en: "Suppressed" },
  "scans.tasksCreated": { zh: "建任务", en: "Tasks created" },
  "scans.countErrorsPromoted": { zh: "错误立案", en: "Errors filed" },
  "scans.countObservedOnly": { zh: "仅观察", en: "Observed only" },
  "scans.countRound": { zh: "轮次", en: "Round" },
  "scans.countBuild": { zh: "构建", en: "Build" },
  "scans.countBuildResolved": { zh: "定号", en: "Resolved build" },
  "scans.countBuilding": { zh: "进行中", en: "Building" },
  "scans.countResult": { zh: "结果", en: "Result" },
  "scans.countYes": { zh: "是", en: "yes" },
  "scans.countNo": { zh: "否", en: "no" },

  /* ── 提示消息（message / confirm） ── */
  "scans.envCreatedMsg": {
    zh: "环境「{name}」已建 · token {state}",
    en: "Environment \"{name}\" created · token {state}",
  },
  "scans.tokenSaved": { zh: "已存", en: "saved" },
  "scans.tokenNotConfigured": { zh: "未配", en: "not configured" },
  "scans.planUpdatedMsg": {
    zh: "计划「{name}」已更新 · {strategy}",
    en: "Plan \"{name}\" updated · {strategy}",
  },
  "scans.planCreatedMsg": {
    zh: "计划「{name}」已建 · {strategy}",
    en: "Plan \"{name}\" created · {strategy}",
  },
  "scans.planEnabledMsg": { zh: "「{name}」已启用", en: "\"{name}\" enabled" },
  "scans.planDisabledMsg": { zh: "「{name}」已停用", en: "\"{name}\" disabled" },
  "scans.deleteConfirm": {
    zh: "删除巡检计划「{name}」？执行台账会留下。",
    en: "Delete inspection plan \"{name}\"? The execution ledger will be kept.",
  },
  "scans.deletedMsg": { zh: "已删除「{name}」", en: "Deleted \"{name}\"" },
  "scans.scanRoundMsg": {
    zh: "一轮扫描 {scanId} · {status} · {counts}",
    en: "Scan round {scanId} · {status} · {counts}",
  },
  "scans.scanEmptyWarning": {
    zh: "扫描 {scanId} 完成 · {counts}：Lookback（{lookback}）窗口内没有观测到任何构建，本轮不会建新任务。把 Lookback 调大到 7d，或确认该 pipeline 近期有新的失败构建。",
    en: "Scan {scanId} finished · {counts}: no build observed within the lookback window ({lookback}), no task created. Raise the lookback to 7d, or confirm the pipeline has a recent failed build.",
  },
  "scans.scanSplit": {
    zh: " · 拆出 {tasks} 条任务",
    en: " · split into {tasks} tasks",
  },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
