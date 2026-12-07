/** 12 个 stage.mode 的**界面展示名**（标题 / 一句话职责 / 三条职责）。
 *
 *  契约正文（字段名、类型、JSON 样例、stage/mode 原值）仍然不译 —— 那是后端
 *  stage-contracts.json 的镜像，翻译它等于伪造后端文本（docs/i18n-guide.md §4）。
 *  这里只给「人读的标签」补英文：zh 侧保存后端原文，en 模式下页面取 en 侧；
 *  后端 label/summary 改措辞时 zh 侧以接口值为准（页面只在 en 时才查这张表）。
 */
const dict = {
  "agentMeta.monitor.scan.label": { zh: "扫描监视", en: "Scan monitoring" },
  "agentMeta.monitor.scan.summary": {
    zh: "流水线入口：把 Jenkins 上的失败变成可判定的观察项，噪声先在这里压掉。",
    en: "Pipeline entry: turns Jenkins failures into reviewable observations, filtering out the noise first.",
  },
  "agentMeta.monitor.scan.d1": { zh: "实时监控 CI 失败（Jenkins 任务结果）", en: "Monitor CI failures in real time (Jenkins job results)" },
  "agentMeta.monitor.scan.d2": { zh: "收集日志、制品、测试结果与代码变更（PR / Commit）", en: "Collect logs, artifacts, test results and code changes (PR / commit)" },
  "agentMeta.monitor.scan.d3": { zh: "检测异常并按影响面排序优先级", en: "Detect anomalies and rank them by impact" },

  "agentMeta.triage.classify.label": { zh: "分诊归因", en: "Triage & attribution" },
  "agentMeta.triage.classify.summary": {
    zh: "对观察项做根因归类，给出 internal / external 走向、置信度与关键帧。",
    en: "Classifies the root cause of observations and reports the internal / external path, confidence and key frames.",
  },
  "agentMeta.triage.classify.d1": { zh: "分析失败并定位根因", en: "Analyze the failure and locate the root cause" },
  "agentMeta.triage.classify.d2": { zh: "归类为 internal（自动化/内部）或 external（产品/组件）", en: "Classify as internal (automation / in-house) or external (product / component)" },
  "agentMeta.triage.classify.d3": { zh: "收集关键证据与上下文", en: "Collect key evidence and context" },

  "agentMeta.reviewer.gate1.label": { zh: "闸门一 · 分诊复核", en: "Gate 1 · Triage review" },
  "agentMeta.reviewer.gate1.summary": {
    zh: "闸门 1：决定这条 subtask 走内部修复还是外部建单，防止误路由。",
    en: "Gate 1: decides whether this subtask takes the in-house fix or the delegated ticket path, preventing misrouting.",
  },
  "agentMeta.reviewer.gate1.d1": { zh: "校验分诊分析与根因分类是否成立", en: "Verify that the triage analysis and root-cause classification hold" },
  "agentMeta.reviewer.gate1.d2": { zh: "确认解决路径正确（internal / external）", en: "Confirm the resolution path (internal / external)" },
  "agentMeta.reviewer.gate1.d3": { zh: "检查证据完整性，防止误路由", en: "Check evidence completeness to prevent misrouting" },

  "agentMeta.remediation.fix.label": { zh: "内部修复", en: "In-house fix" },
  "agentMeta.remediation.fix.summary": {
    zh: "内部路径的修复动作：最小改动、work item 跟踪、变更与证据留痕。",
    en: "The fix action on the in-house path: minimal change, work-item tracking, and a trail of changes and evidence.",
  },
  "agentMeta.remediation.fix.d1": { zh: "修复内部脚本与配置", en: "Fix in-house scripts and configuration" },
  "agentMeta.remediation.fix.d2": { zh: "创建 Azure DevOps work item 跟踪", en: "Create an Azure DevOps work item for tracking" },
  "agentMeta.remediation.fix.d3": { zh: "记录变更与证据", en: "Record changes and evidence" },

  "agentMeta.reproduction.verify.label": { zh: "修复验证", en: "Fix verification" },
  "agentMeta.reproduction.verify.summary": {
    zh: "验证修复是否真的解决原始失败，产出用例级测试结果与证据。",
    en: "Verifies that the fix really resolves the original failure and produces case-level test results and evidence.",
  },
  "agentMeta.reproduction.verify.d1": { zh: "复现原始失败并重跑相关测试", en: "Reproduce the original failure and re-run related tests" },
  "agentMeta.reproduction.verify.d2": { zh: "验证修复是否真的解决该失败", en: "Verify that the fix really resolves that failure" },
  "agentMeta.reproduction.verify.d3": { zh: "提供测试结果与证据", en: "Provide test results and evidence" },

  "agentMeta.reviewer.gate2.label": { zh: "闸门二 · 修复复核", en: "Gate 2 · Fix review" },
  "agentMeta.reviewer.gate2.summary": {
    zh: "闸门 2：批准修复、打回返工，或直接终止。",
    en: "Gate 2: approve the fix, send it back for rework, or terminate.",
  },
  "agentMeta.reviewer.gate2.d1": { zh: "复核修复、测试结果与证据", en: "Review the fix, test results and evidence" },
  "agentMeta.reviewer.gate2.d2": { zh: "评估回归风险", en: "Assess regression risk" },
  "agentMeta.reviewer.gate2.d3": { zh: "批准修复或打回返工", en: "Approve the fix or send it back for rework" },

  "agentMeta.reproduction.evidence.label": { zh: "复现取证", en: "Reproduction & evidence" },
  "agentMeta.reproduction.evidence.summary": {
    zh: "外部路径的复现取证：在受控环境跑出可复现结论与最小证据集。",
    en: "Evidence collection on the delegated path: produces a reproducible conclusion and a minimal evidence set in a controlled environment.",
  },
  "agentMeta.reproduction.evidence.d1": { zh: "在受控环境复现问题", en: "Reproduce the issue in a controlled environment" },
  "agentMeta.reproduction.evidence.d2": { zh: "收集最小证据集", en: "Collect a minimal evidence set" },
  "agentMeta.reproduction.evidence.d3": { zh: "确认不是内部自动化导致的问题", en: "Confirm the issue is not caused by in-house automation" },

  "agentMeta.regression.check.label": { zh: "回归判定", en: "Regression check" },
  "agentMeta.regression.check.summary": {
    zh: "回答「这是不是回归」：比对历史 run / baseline / 最近变更，决定是否进入补丁定位。",
    en: "Answers 'is this a regression?': compares historical runs / baselines / recent changes and decides whether to move on to patch identification.",
  },
  "agentMeta.regression.check.d1": { zh: "判断是否属于回归（regression）", en: "Decide whether this is a regression" },
  "agentMeta.regression.check.d2": { zh: "与历史 run、baseline、最近变更比对，必要时 bisect", en: "Compare with historical runs, baselines and recent changes; bisect when necessary" },
  "agentMeta.regression.check.d3": { zh: "记录结论与判定依据", en: "Record the conclusion and its basis" },

  "agentMeta.regression.bisect.label": { zh: "二分定位", en: "Bisect" },
  "agentMeta.regression.bisect.summary": {
    zh: "回归路径的补丁定位：收敛到具体可疑提交并关联证据。",
    en: "Patch identification on the regression path: converges on the specific suspect commit and links the evidence.",
  },
  "agentMeta.regression.bisect.d1": { zh: "识别 guilty patch（commit / PR）", en: "Identify the guilty patch (commit / PR)" },
  "agentMeta.regression.bisect.d2": { zh: "缩小变更范围，必要时 bisect", en: "Narrow the change range; bisect when necessary" },
  "agentMeta.regression.bisect.d3": { zh: "关联 patch 与证据并记录结论", en: "Link the patch to the evidence and record the conclusion" },

  "agentMeta.ticketing.create.label": { zh: "工单建单", en: "Ticketing" },
  "agentMeta.ticketing.create.summary": {
    zh: "把已确认的缺陷落成外部工单，关联证据与 guilty patch 并指派 owner。",
    en: "Files confirmed defects as external tickets, links evidence and the guilty patch, and assigns an owner.",
  },
  "agentMeta.ticketing.create.d1": { zh: "创建 JIRA / ADO 工单", en: "Create a JIRA / ADO ticket" },
  "agentMeta.ticketing.create.d2": { zh: "关联证据与 guilty patch", en: "Link evidence and the guilty patch" },
  "agentMeta.ticketing.create.d3": { zh: "查重并指派 owner", en: "Check for duplicates and assign an owner" },

  "agentMeta.reviewer.gate3.label": { zh: "闸门三 · 建单复核", en: "Gate 3 · Ticket review" },
  "agentMeta.reviewer.gate3.summary": {
    zh: "闸门 3：工单质量复核，批准后对外建单。",
    en: "Gate 3: ticket quality review; the ticket is filed externally after approval.",
  },
  "agentMeta.reviewer.gate3.d1": { zh: "复核根因、复现与证据", en: "Review the root cause, reproduction and evidence" },
  "agentMeta.reviewer.gate3.d2": { zh: "校验 owner 与优先级", en: "Validate the owner and priority" },
  "agentMeta.reviewer.gate3.d3": { zh: "批准或要求补充信息", en: "Approve or request more information" },

  "agentMeta.reporting.subtask.label": { zh: "报告收口", en: "Report closing" },
  "agentMeta.reporting.subtask.summary": {
    zh: "收口：把一条 subtask 的结论、指标与未决风险写进日报与知识库。",
    en: "Closing: writes a subtask's conclusions, metrics and open risks into the daily report and the knowledge base.",
  },
  "agentMeta.reporting.subtask.d1": { zh: "汇总已验证的结果", en: "Summarize the verified results" },
  "agentMeta.reporting.subtask.d2": { zh: "更新 CI / staging 报告并跟踪指标（失败、修复、工单、回归、解决时长）", en: "Update the CI / staging report and track metrics (failures, fixes, tickets, regressions, time to resolve)" },
  "agentMeta.reporting.subtask.d3": { zh: "标出风险与未决项，回写知识库", en: "Flag risks and open items; write them back to the knowledge base" },

  // 同一个 agent 的两套名字：本地契约镜像（data/agent-contracts.ts）叫 reporting.task，
  // 后端 /api/agents/contracts 叫 reporting.subtask；两套键都要有，缺一个就会在控制台报缺键
  "agentMeta.reporting.task.label": { zh: "报告收口", en: "Report closing" },
  "agentMeta.reporting.task.summary": {
    zh: "收口：把一条 case 的结论、指标与未决风险写进日报与知识库。",
    en: "Closing: writes a case's conclusions, metrics and open risks into the daily report and the knowledge base.",
  },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
