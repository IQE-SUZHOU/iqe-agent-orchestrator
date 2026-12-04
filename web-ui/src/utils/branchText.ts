/** 分支文案的显示层译文（WorkflowPage 与 FlowNode 共用）。
 *
 *  `branchLabel()` 与 `BRANCH_OPS` 在 `src/data/workflow.ts`——那是后端契约的镜像，
 *  按约定不翻译；但「默认 / 存在 / 包含」确实是界面文案，只能在这一层补英文。
 *  **将来若给 data/workflow.ts 做了 i18n，本文件必须删掉**，否则会二次翻译。 */
import { t } from "../i18n";
import { branchLabel, type BranchOp, type FlowBranch } from "../data/workflow";

/** 分支条件的一句话描述（画布端口 title、属性面板、校验条目都用它）。 */
export function branchText(b: FlowBranch): string {
  if (b.fallback) return t("workflow.branchFallback");
  if (b.op === "exists") return `${b.field} ${t("workflow.opExists")}`;
  return branchLabel(b);
}

const OP_LABEL_KEYS: Partial<Record<BranchOp, string>> = {
  contains: "workflow.opContains",
  exists: "workflow.opExists",
};

/** 下拉里的操作符名：常量里的中文 label 来自 data，界面取文案时才换成 t()。 */
export function opLabel(op: BranchOp): string {
  const key = OP_LABEL_KEYS[op];
  return key ? t(key) : op;
}
