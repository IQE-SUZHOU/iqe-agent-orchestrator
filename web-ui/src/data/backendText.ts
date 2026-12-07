/** 后端拼好的展示句的英文改写（`src/data/` 是后端文本镜像区，界面词典不重复收录这些片段）。
 *
 *  目前只有 Event Bus 页头的来源句：`bus_api.py` 把
 *  `rabbitmq-mgmt:实时（{base} vhost={vhost}）；配置源：{source_label}` 整句返回，
 *  source_label 又有「仓库默认值 / 配置文件 / …（覆盖文件 … 还没写过）」三种形态。
 *  zh 模式直接用原文；en 模式只替换固定片段，URL、vhost 与文件路径原样保留——
 *  它们是指标不是文案，翻译等于伪造现场。
 */
import { isEn } from "../i18n";

export function localizeSource(text: string): string {
  if (!isEn()) return text;
  return text
    .replace(/；配置源：仓库默认值\s*/g, "; config source: repo defaults ")
    .replace(/；配置源：配置文件\s*/g, "; config source: config file ")
    .replace(/；配置源：/g, "; config source: ")
    .replace(/实时（/g, "live (")
    .replace(/（覆盖文件\s*([^）]+?)\s*还没写过）/g, "(override file $1 not written yet)")
    .replace(/）/g, ")");
}
