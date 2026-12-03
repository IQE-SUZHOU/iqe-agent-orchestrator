/** 计划页文案。stage 名、mode 名、workflow key、path_matrix 正文都是后端原始值，不翻译。 */
const dict = {
  "plans.title": { zh: "计划", en: "Plans" },
  "plans.subtitle": {
    zh: "Workflow 注册表（规则命中）与已封存计划（实际执行过的编排）",
    en: "Workflow registry (rule matches) and sealed plans (orchestrations that actually ran)",
  },
  "plans.hint": {
    zh: "数据来自 GET /api/workflows 与 /api/plans",
    en: "Data comes from GET /api/workflows and /api/plans",
  },
  "plans.autoRefreshLabel": { zh: "自动刷新计划列表", en: "Auto-refresh the plan list" },
  "plans.registry": { zh: "Workflow 注册表", en: "Workflow registry" },
  "plans.registryEmpty": {
    zh: "注册表里没有启用的 Workflow",
    en: "No enabled workflow in the registry",
  },
  "plans.registryDirLabel": { zh: "注册目录", en: "Registry directory" },
  "plans.registryDirHint": {
    zh: "注册目录：{dir}",
    en: "Registry directory: {dir}",
  },
  "plans.sealed": { zh: "已封存计划", en: "Sealed plans" },
  "plans.steps": { zh: "{n} 步", en: "{n} steps" },
  "plans.plansEmpty": { zh: "还没有封存过计划", en: "No plan has been sealed yet" },
  "plans.modeAuthority": {
    zh: "模式权威（stage → 合法 mode）",
    en: "Mode authority (stage → allowed modes)",
  },
  "plans.matrix": {
    zh: "路径矩阵 path_matrix（计划校验依据）",
    en: "Path matrix path_matrix (what plans are validated against)",
  },
  "plans.unserializable": { zh: "（无法序列化）", en: "(cannot be serialized)" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
