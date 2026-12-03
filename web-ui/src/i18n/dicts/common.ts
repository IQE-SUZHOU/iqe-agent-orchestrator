/** 跨页共用的短文案：按钮、开关态、时间单位、通用兜底。
 *  页面自己独有的文案请放进 `dicts/<页面>.ts`，不要往这里塞。
 *
 *  注意：状态值（closed / blocked / running …）与 stage 名（monitor / triage …）
 *  是后端与队列的原始值，不是界面文案 —— 这里不翻译它们。 */
const dict = {
  "common.na": { zh: "-", en: "-" },
  // 名称后面接说明时的连接符：中文全角，英文半角加空格
  "common.colon": { zh: "：", en: ": " },
  // 接口错误统一口径：api path / HTTP 状态码保持原样，只有连接符本地化
  "common.httpErr": { zh: "HTTP {status}：{msg}", en: "HTTP {status}: {msg}" },
  "common.justNow": { zh: "刚刚", en: "just now" },
  "common.on": { zh: "开", en: "on" },
  "common.off": { zh: "关", en: "off" },
  "common.disabled": { zh: "已停用", en: "disabled" },
  "common.notConfigured": { zh: "未接入", en: "not connected" },
  "common.secondPhase": { zh: "第二期", en: "phase 2" },
  "common.currentNow": { zh: "当前", en: "current" },

  "common.save": { zh: "保存", en: "Save" },
  "common.cancel": { zh: "取消", en: "Cancel" },
  "common.close": { zh: "关闭", en: "Close" },
  "common.delete": { zh: "删除", en: "Delete" },
  "common.edit": { zh: "编辑", en: "Edit" },
  "common.create": { zh: "新建", en: "Create" },
  "common.retry": { zh: "重试", en: "Retry" },
  "common.notSaved": { zh: "未保存", en: "Unsaved" },
  "common.refresh": { zh: "刷新", en: "Refresh" },
  "common.autoRefresh": { zh: "自动刷新", en: "Auto refresh" },
  // 顶部指标名（工作台与任务台账共用）
  "common.statSubtasks": { zh: "子任务", en: "Subtasks" },
  "common.statStageRuns": { zh: "Stage 执行", en: "Stage runs" },
  "common.statEvidence": { zh: "证据", en: "Evidence" },
  // 通用字段名 / 表头（任务台账、子任务详情、trace 表共用）
  "common.status": { zh: "状态", en: "Status" },
  "common.signal": { zh: "信号", en: "Signal" },
  "common.planSource": { zh: "计划来源", en: "Plan source" },
  "common.duration": { zh: "耗时", en: "Duration" },
  "common.gate": { zh: "门禁", en: "Gate" },
  "common.open": { zh: "打开", en: "Open" },
  "common.openPath": { zh: "打开 {path}", en: "Open {path}" },
  "common.loading": { zh: "加载中…", en: "Loading…" },
  "common.saving": { zh: "保存中…", en: "Saving…" },
  "common.all": { zh: "全部", en: "All" },
  "common.none": { zh: "无", en: "none" },
  "common.unknown": { zh: "未知", en: "unknown" },
  "common.yes": { zh: "是", en: "yes" },
  "common.no": { zh: "否", en: "no" },

  "common.unitSecond": { zh: "秒", en: "s" },
  "common.unitMinute": { zh: "分钟", en: "min" },
  "common.unitHour": { zh: "小时", en: "h" },
  "common.unitDay": { zh: "天", en: "d" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
