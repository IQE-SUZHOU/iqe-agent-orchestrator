/** 工具函数里的界面文案（utils/busDrafts.ts、jsonCheck.ts、mockGen.ts）。
 *  这些字符串不在 .vue 里，容易漏；切到 English 时它们也必须跟着换。
 *
 *  注意：mockGen 生成的**样例值**（「本机模拟数据」等）是要发给 agent 的载荷内容，
 *  不是界面文案，所以不翻译；这里只放校验提示与格式化后缀。 */
const dict = {
  // ---- 时长格式化（Event Bus 表单摘要） ----
  "util.durUnlimited": { zh: "不限", en: "unlimited" },
  "util.durMs": { zh: "{n} 毫秒", en: "{n} ms" },
  "util.durSeconds": { zh: "{n} 秒", en: "{n} s" },
  "util.durMinutes": { zh: "{n} 分钟", en: "{n} min" },
  "util.durHours": { zh: "{n} 小时", en: "{n} h" },

  // ---- JSON 体检（编辑请求体时的即时提示） ----
  "util.jsonUnclosed": { zh: "JSON 未闭合（缺少 } 或 ]）", en: "JSON not closed (missing } or ])" },
  "util.jsonUnterminatedString": {
    zh: "字符串缺少结束引号",
    en: "String is missing its closing quote",
  },
  "util.jsonBadPropertyName": {
    zh: "此处应为属性名或 }（属性名要双引号，或此处多了逗号）",
    en: "Expected a property name or } (property names need double quotes, or there is a trailing comma)",
  },
  "util.jsonMissingCommaValue": {
    zh: "属性值后缺少逗号或 }",
    en: "Missing a comma or } after a property value",
  },
  "util.jsonMissingCommaArray": {
    zh: "数组元素后缺少逗号或 ]",
    en: "Missing a comma or ] after an array element",
  },
  "util.jsonTrailingChars": { zh: "JSON 结束后还有多余字符", en: "Extra characters after the end of the JSON" },
  "util.jsonBadToken": { zh: "出现非法字符 {tok}", en: "Unexpected character {tok}" },
  "util.jsonEmpty": { zh: "内容为空", en: "Content is empty" },
  "util.jsonPosition": { zh: "第 {line} 行第 {column} 列 · ", en: "line {line}, column {column} · " },
  "util.jsonTopLevelMustBeObject": {
    zh: "顶层必须是对象，当前是{type}",
    en: "The top level must be an object, currently it is {type}",
  },
  "util.jsonMissingContractFields": {
    zh: "语法合法，但缺少契约字段：{fields}",
    en: "Syntax is valid but contract fields are missing: {fields}",
  },
  "util.jsonIncompleteWire": {
    zh: "两段式不完整：带 orchestrator/agent 区时，agent 区必须是 JSON 对象",
    en: "Incomplete two-section shape: when orchestrator/agent keys are present, the agent zone must be a JSON object",
  },
  "util.jsonOk": {
    zh: "JSON 合法 · {n} 个业务字段",
    en: "Valid JSON · {n} business fields",
  },
  // typeName 的返回值拼进上面的句子里
  "util.typeArray": { zh: "数组", en: "an array" },
  "util.typeNumber": { zh: "数字", en: "a number" },
  "util.typeString": { zh: "字符串", en: "a string" },

  // ---- 模拟载荷表单的校验提示 ----
  "util.mockRequiredMissing": { zh: "必填字段没给", en: "Required field not provided" },
  "util.mockNullNotAllowed": { zh: "该字段不允许为 null", en: "This field does not allow null" },
  "util.mockWrongType": { zh: "类型应为 {type}", en: "Expected type {type}" },
  "util.mockEnumOnly": { zh: "只能是 {values}", en: "Must be one of {values}" },
  "util.mockFixedByBackend": {
    zh: "该字段由后端固定为 {value}",
    en: "This field is fixed by the backend to {value}",
  },
  "util.mockUnknownField": {
    zh: "契约里没有这个字段（agent 可能拒绝）",
    en: "Not in the contract (the agent may reject it)",
  },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
