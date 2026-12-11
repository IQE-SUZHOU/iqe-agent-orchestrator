import { ref } from "vue";
import type { LlmProfile } from "../api/types";

/** 「模型」面板的草稿：增删改只改这里，点「发布」才把当前整份列表下发。
 *
 *  放模块级是为了扛住设置弹层里切分区（切到「接口入口」再切回来草稿还在）；
 *  发布成功或「放弃更改」时清空，重新从已发布那一代播种。 */
export interface ModelsDraft {
  models: Record<string, LlmProfile>;
  active: string;
  note: string;
}

export const modelsDraft = ref<ModelsDraft | null>(null);
