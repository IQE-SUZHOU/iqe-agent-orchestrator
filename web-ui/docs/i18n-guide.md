# 界面文案 i18n 规范（中文 / English 切换）

分支 `feature/jsd_webenglish`。目标：设置弹层「常规 → 语言」切换后，**全站界面文案**跟着换。
本文件是给所有改动的统一口径，新增页面照此办。

## 1. 机制（没有引入任何新依赖）

- 内核：[`../src/i18n/index.ts`](../src/i18n/index.ts) —— `lang` / `t()` / `setLang()` / `naiveLocale()`。
- 词典：[`../src/i18n/dicts/<命名空间>.ts`](../src/i18n/dicts/)，每个文件 `export default` 一张表，
  内核用 `import.meta.glob("./dicts/*.ts", { eager: true })` 自动收集。**新增页面只加一个文件，不用改内核。**
- 偏好存在 `localStorage` 的 `iqe.ui.lang`；默认 **中文**（故意不跟随浏览器语言：同一次部署在不同机器上
  要长一样，否则截图、自检、对账全都会漂）。切换时会同时设 `<html lang>` 并派发 `iqe:lang` 事件。
- URL 上加 `?lang=zh` / `?lang=en` 可临时覆盖（优先级高于存档），自检与截图用它保证可复现。

## 2. 词典文件怎么写

```ts
// src/i18n/dicts/scans.ts
const dict = {
  "scans.title": { zh: "巡检", en: "Inspections" },
  "scans.everyUnit": { zh: "每 {unit}一轮", en: "every {unit}" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
```

- **一个键同时写 zh 与 en**：结构上就不可能出现「只翻译了一半」。
- 键前缀 = 文件命名空间（`scans.` / `tasks.` / `bus.`）；共用短文案才用 `common.`（见 `dicts/common.ts`）。
- 占位符用 `{name}`，调用侧 `t("scans.everyUnit", { unit: "6 小时" })`。
- **中文那句照原样搬过去，不要顺手改措辞**：既有页面文案是反复对过账的，改措辞等于改行为。
- 一个键只在一张表里出现。重复定义会被内核登记进 `i18nConflicts`，`npm run i18n-check` 直接失败。

## 3. 页面里怎么调用

```ts
import { t } from "../i18n"; // components/ui/ 下用 ../../i18n
```

- 模板里直接 `{{ t("scans.title") }}`；`:label` / `:desc` / `:aria-label` / `:title` / `placeholder` 都要走 `t()`。
- `message.success(...)`、`dialog.warning({ title: …, content: … })` 里的文案同样走 `t()`。

**最容易踩的坑（必须避开）**：

1. **模块顶层求值**——`const LABELS = ["全部", "只看失败"]` 或 `{ label: t("x") }` 写在 `<script>` 顶层，
   只在加载时求值一次，切语言不会变。改法：把键存进常量（`{ key: "tasks.filterAll" }`），
   在模板里 `t(item.key)`；或者用 `computed(() => …t()…)`。
2. **`computed` 外求值**——函数外拼接好的字符串同理。让 `t()` 出现在 `computed` 或函数体内，
   语言切换才会重算。
3. 数字/时间格式（`fmtTime`、`fmtNum`）保持原样，它们是数值不是文案；只有 `刚刚` 这类词走词典。

## 4. 什么**不**翻译

- 后端与队列的原始值：状态码（`closed` / `blocked` / `running`）、stage 名（`monitor` / `triage`）、
  环境变量名（`JENKINS_URL`）、接口路径（`/api/tasks`）、JSON 字段名。翻译它们等于伪造数据。
- 后端契约正文（`src/data/agent-contracts.ts`、`src/data/workflow.ts` 里来自 `stage-contracts.json` 的描述）：
  那是后端文本的镜像，界面可以给它加英文的分区标题与说明，但**不要把契约正文翻成另一种说法**。
- 代码注释保持中文（仓库既有约定）。
- **匹配用的数据**（例：聊天快捷入口的 `kw: ["任务", "case"]` —— 用户用中文输入也得命中）。
  这类行在行尾标 `// i18n-allow`，`i18n-check` 会放行；旁边必须有注释说明它为什么是数据。

## 5. 自检

```bash
cd web-ui
npm run typecheck     # vue-tsc -b --force：类型检查（含词典形状）
npm run i18n-check    # 词典完整性 + 「页面里不许留硬编码中文」+ t() 用到的键都存在
npm run build
```

> ⚠️ **别单独跑 `npx vue-tsc --noEmit`**：本仓库根 `tsconfig.json` 是 `"files": []` + project references，
> 不带 `-p`/`-b` 时它一个文件都不检查，**永远 exit 0**。曾经据此以为一片绿灯，其实是空跑。
> 已把 `typecheck` 脚本改成 `vue-tsc -b --force`（用故意写错的探针验证过：能报错、exit 2）。

`i18n-check` 会拦三件事：① 词典里有键只有一种语言／zh-en 形状不对；② 同名键在两个文件里重复；
③ `src/pages/**.vue`、`src/components/**.vue` 的模板或字面量里还留着中文（注释与 `i18n-allow` 除外）；
④ 代码里 `t("…")` 引用的键在任何词典里都不存在。

## 6. 术语（全站统一，别各自发明）

| 中文 | English | 备注 |
|---|---|---|
| 编排层 | orchestrator | 不写 orchestration layer |
| 巡检 | inspection | 页面名 Inspections；`scan` 作为后端字段名保留原样 |
| 子任务 | subtask | job 级；task 是 pipeline 级，不叫「任务」混淆时写清 task |
| 草稿 | draft | 本机未下发的编辑 |
| 本机 | local / on this machine | 不用 localhost |
| 闸门 / 门禁 | gate | `gate1` 这类原值不动 |
| 死信 | dead-letter | 队列名 `ci.dlq.#` 原样 |
| 内修路径 / 外派路径 | In-house path / Delegated path | 编排泳道 |
| 收口泳道 | Closing lane | |
| 编排注入 | injected by orchestrator | |

## 7. 标点与本地化格式

- **全角标点只出现在词典的 zh 侧**，en 侧一律半角。代码里不要再硬写 `：`、`（）`、`、`。
- 名称后面接说明的连接符用 `common.colon`（zh `：` / en `: `）；HTTP 错误用 `common.httpErr`。
- 列表分隔：`join(isEn() ? ", " : "、")`（见 `utils/jsonCheck.ts`、`BusPage.vue`）。
- 括号里塞后端原值（版本号、`reason_code`）时用半角 `( )`，两种语言都不别扭。
- 时间戳走 `intlLocale()`（`zh-CN` / `en-GB`）：`new Date(x).toLocaleString(intlLocale(), { hour12: false })`。

## 8. 已知边界（有意为之，别当 bug 改）

- **一次性回执**：`message.*` 提示、Debug 发送记录、`send()` 写进 `outcome` 的文案，是**那一刻**求值的字符串，
  停在面板上切语言不会回换，下一次动作才用新语言。要即时响应得改成存键再渲染，成本不划算。
- `strategy_text`（巡检计划的人话策略）由后端算好，EN 模式下仍是中文。前端不自己拼，也不在前端翻译。
  要真正双语，需要后端加 `strategy_text_en` 或按 `Accept-Language` 返回。
- 契约正文（JSON 样例、checks、demo 输出）按 §4 不译；但 12 个 agent 的**展示名/摘要/职责**是人读的界面文案，
  走 [`../src/i18n/dicts/agentMeta.ts`](../src/i18n/dicts/agentMeta.ts)：zh 用接口原文，en 查词典，缺键退回 `name`（见 `src/data/agentText.ts`）。
  后端叫 `reporting.subtask`、本地契约镜像叫 `reporting.task`，两个 key 都要备。
- `SideNav` 的「新建会话」此前是 `New Session`，本次统一为中文「新建会话」/ 英文 "New session"。

## 9. 静态大屏 `bigscreen3d/`

静态大屏不在 SPA 里（Three.js + importmap，vite 中间件挂 `/bigscreen3d/`），所以自己带一份极简 i18n：
[`../../bigscreen3d/js/i18n.js`](../../bigscreen3d/js/i18n.js)。

- 词典是扁平表：`"键": ["中文", "English"]`，键前缀按区域分（`top` / `rail` / `side` / `drawer` / `dock` / `msg` / `scene` / `agent` 等）。
- 偏好与 SPA 共用 `localStorage["iqe.ui.lang"]`，`?lang=zh|en` 同样可覆盖；`readLang()` 优先级与 SPA 一致。
- 静态 DOM 用 `data-i18n` / `data-i18n-title` / `data-i18n-aria`，启动时 `applyStatic()` 铺一遍；动态文案在 `data.js` / `hud.js` / `sim.js` / `live.js` 里调 `t()`。
- **语言变化整页重载**：3D 贴图（招牌、面单、徽章）是启动时烘焙的 canvas 纹理，重载比逐个重绘稳；
  `watchLangReload()` 监听 `storage` 与 `iqe:lang`，URL 显式带 `?lang=` 时固定在 URL 语言、不跟随其他标签页。
- 3D 场景里的字（`scene.*`）也在同一张表里，`scene.js` 建纹理时取 `t()`。

`web-ui/scripts/i18n_audit.mjs` 只扫 `web-ui/src`，不扫这份静态页；改大屏文案请按上表加键，别在代码里写死中文。
