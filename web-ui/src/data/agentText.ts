/** 契约里「人读的标签」按当前语言取词。
 *
 *  后端 `GET /api/agents/contracts`（以及本机兜底镜像 agent-contracts.ts）给的
 *  label / summary / duties 只有中文。契约正文不译，但这三样是界面标题与说明，
 *  英文模式下必须换成英文，否则页面上会留着中文（页面标题、节点名、检查项）。
 *
 *  zh 模式一律用接口原文，不查词典：后端改措辞时页面立刻跟着变，不会出现
 *  「词典里还是旧说法」。en 模式才查 `dicts/agentMeta.ts`；查不到（后端新增了
 *  mode、词典还没补）就退回原文/英文职能名，宁可看见中文也不显示键名。
 */
import { isEn, t } from "../i18n";

type TextCarrier = {
  /** AgentContract 用 key，DebugPage 的 ModeRow 用 modeKey */
  key?: string;
  modeKey?: string;
  label: string;
  summary?: string;
  duties?: string[];
  /** 后端补的英文职能名（如 "Monitor Agent"），en 缺词条时的兜底 */
  name?: string;
};

function modeKeyOf(c: TextCarrier): string {
  return c.key || c.modeKey || "";
}

/** 词典里有这个键就取，没有就退回 fallback（t() 对缺键返回键名本身） */
function textOr(key: string, fallback: string | undefined): string {
  const value = t(key);
  return value === key ? (fallback ?? "") : value;
}

export function agentLabel(c: TextCarrier): string {
  if (!isEn()) return c.label;
  return textOr(`agentMeta.${modeKeyOf(c)}.label`, c.name || c.label);
}

export function agentSummary(c: TextCarrier): string {
  if (!isEn()) return c.summary ?? "";
  return textOr(`agentMeta.${modeKeyOf(c)}.summary`, c.summary);
}

/** 职责条目与后端顺序一一对应；缺词条的那一条退回中文原文。 */
export function agentDuties(c: TextCarrier): string[] {
  const duties = c.duties ?? [];
  if (!isEn()) return duties;
  return duties.map((duty, i) => textOr(`agentMeta.${modeKeyOf(c)}.d${i + 1}`, duty));
}
