# Agent 契约设置 — 接口与联调记录

页面：`/ui/agents`（`src/pages/AgentSettingsPage.vue`）

状态：**已联调**（12 个 agent 按职能给出默认输入 / 输出字段）。后端
`orchestrator/src/iqe_orchestrator/agents_catalog.py` 把三处真源合起来，不手写字段：

| 来源 | 提供什么 |
|---|---|
| `common/data/schemas/stage-contracts.json` | 字段名、类型、必填、枚举、是否可空（与执行期 `_check_output` 同口径） |
| `common/data/schemas/nodes.json` 的 `input.fields` | 输入字段从哪来（`state` / `observation` / `latest_output` / `db_evidence_count` / `const`） |
| `agents_catalog.AGENT_SPECS` | 图上编号（1、2、3、4a…9）、英文职能名、三条职责、泳道、图标 |

接口正文见 `code/docs/api/README.md`（`since v1.1.0`）。

## 1. 接口

| # | 方法 | 路径 | 用途 | 状态 |
|---|---|---|---|---|
| 1 | GET | `/api/agents/contracts` | 12 个 agent 的默认字段 + 包内 mode_samples 样例 + 已定制内容 | 已实现 |
| 2 | PUT | `/api/agents/contracts/{mode_key}/{direction}` | 保存某 mode 某方向 | 已实现（422 只拦两段式结构与 orchestrator.task_id / 503 没连库；业务偏离 advisory 随 200 回显） |
| 3 | POST | `/api/agents/contracts/validate` | 只校验不落库，口径与 PUT 一致 | 已实现（响应 `{ok, errors, advisory_warnings}`） |
| 4 | POST | `/api/agents/contracts/export` | 导出全部契约 | 未实现（页面导出走前端下载） |

`direction` ∈ `input` | `output`。

## 2. 响应形状

```jsonc
{
  "version": "v1.1.0", "count": 12, "config_kind": "agent_contracts",
  "storage": "config_revisions",            // none = 没连库，页面只读
  "items": [{
    "order": "3", "key": "reviewer.gate1", "mode_key": "reviewer.gate1",
    "agent": "reviewer", "mode": "gate1",
    "name": "Reviewer Agent", "label": "闸门一 · 分诊复核",
    "role": "Quality Gate 1 Approve Path", "icon": "shield-check", "lane": "shared",
    "summary": "…", "duties": ["…", "…", "…"], "source": "03-gate1",
    "input": { /* 当前生效内容：已定制优先，否则包内样例（agent 区业务字段，扁平） */ },
    "output": { /* … */ },
    "sample_input": { /* 包内 mode_samples 原文，截断到可阅读长度 */ },
    "sample_output": { /* … */ },
    "custom_input": null, "custom_output": null,   // null = 没定制过
    "required_input": ["task_id", "path", "signal"],
    "required_output": ["gate", "verdict", "decision"],
    "fields": {
      "input":  [{"name":"task_id","type":"string","required":true,"nullable":false,
                  "source":"state","source_label":"编排层状态"}],
      "output": [{"name":"decision","type":"string","required":true,"nullable":false,
                  "source":"agent","source_label":"本 agent 产出",
                  "enum":["internal","external","none"]}]
    },
    "contract": {"version":"2026.11.29.101500","digest":"9f2c1a7b03de","level":"compatible"},
    "source_kind": "default", "updated_at": null
  }]
}
```

- `storage = none` 时仍返回 12 项默认值，只是 PUT 会 503。
- `fields[].source`：`scheduler` 只有 `monitor.scan`（入参由 ScanRunner 直接构造）；`unused` 表示
  `nodes.json` 没声明该字段（本流程不下发）；`agent` 是输出侧。
- `contract` 是该 mode 的契约账本版本 + 指纹，与 `make contract-version` 盖戳用的是同一份账本。

## 2.1 样例数据口径（完整 MQ 报文 · 两段式）

- `sample_input` / `sample_output` 本身就是**完整 MQ 报文**（两段式 `{orchestrator, agent}`）——
  页面上所见即线上真实形状；「恢复默认 + 保存」写回的 custom 也是两段式。
  外壳的运行时来源见 `docs/architecture/02-消息总线与消息契约.md` §4.1（`make_command` 注入 / agent 回显）。
- input 样例的 `orchestrator` 区只带 `task_id`（示范值；`run_id / step_id / attempt` 是运行时注入的上下文）；
  output 样例的 `orchestrator` 区带回显三件套：`task_id + produced_by + duration_ms`。
- **试投时前端会换 task_id**（`mockGen.prepareWireInput`）：`orchestrator.task_id` 与「没被手改过」的业务
  `task_id` 一起换成本次投递的新信封 id——样例里的值只是示范，原样投出去会因 task 不一致被 agent 硬拒收进
  DLQ（那是演练通道，不是试投该有的下场）。手改过的业务 `task_id` 会被保留（见末条 reporting）。
- **validate / PUT 保存门（放宽版）**：硬校验只有两条——**必须两段式**（`orchestrator` 与 `agent`
  两区都存在且为对象）+ **`orchestrator.task_id` 非空字符串**；不过即 422。其余全部降为 advisory：
  `agent` 区的缺必填/类型/枚举/未知字段（路径带 `$.agent.` 前缀）、`orchestrator` 区上下文键
  （`run_id / step_id / attempt / scenario_hint / produced_by / duration_ms`）的未知键与类型偏差——
  **保存照样成功**，200 响应回显 `advisory_warnings: [{path, message}]`。
  放宽的理由：这份定制内容不进执行路径（agent 出参校验、路由、画布字段白名单都读
  `stage-contracts.json`）。库里旧扁平 custom 仍可读、页面仍兼容显示，只是再保存要转成两段式。
  运行时的检测逻辑（mock-send 预检、agent 出入参硬校验）不受影响、口径不变。
- 样例里的链路 id 按当前架构：`task_id` 三段式、`scan_id` 裸 ULID、`obs_id` = `obs-<scan_id>-<build>`。
- 钉子测试：`tests/contract/test_mode_samples.py`（12 mode × 4 关：样例本身即合法 wire / agent 区 advisory
  零告警 / output 的 agent 区过硬契约 / 回显区完整且与 input 同链）。改契约字段或改样例，两边必须一起绿。
- 注意 `reporting.subtask`：它按 **agent 区的 `task_id`**（优先于信封）去 `tasks` 表取真实任务出结案报告——
  试投这条要把编辑框里 agent 区的 `task_id` 改成台账里真实存在的任务 id（手改的值前端不会覆盖），
  否则得到 `blocked（tasks 表里没有 …）`，这是设计行为不是 bug。

## 3. 页面怎么用

1. 进入页面 `GET` 一次 → 12 项按图上编号替换本地样例，左栏显示编号 + 中文名 + mode 键。
2. 右侧头部显示英文职能名、泳道、契约版本与三条职责；tabs 下方「默认字段」条给
   `字段名 / 类型 / 必填 *`，`title` 说明来源（编排层状态、监视项、上游产物…）。
3. 保存 = `PUT` 当前方向：422 只来自两条硬杠（缺两段式结构 / 缺 `orchestrator.task_id`），弹出错误并跳到出错位置；业务偏离保存成功、黄条提示 advisory 条数；503 提示没连库并降级本机。
4. 「恢复默认」回到 `sample_input` / `sample_output`（包内样例原文），**保存后**才写回服务端，
   避免手滑一键覆盖。

## 4. 与旧版文档的差异（已解决）

- mode 键四处自造别名改后端真名：`triage.route→triage.classify`、`remediation.propose→remediation.fix`、
  `ticketing.file→ticketing.create`、`reporting.daily→reporting.case`。
- 契约按**模式**落 12 份（不是每 agent 一份）：`reporting.daily` 是日报模式的真实键，
  但不属于这 12 个 agent，所以不在这里显示。
- 保存即生效（写 `config_revisions` 的 published 世代），没有独立发布动作；发布/回滚留给后续 admin 接口。
- 允许改字段类型，但服务端以 `stage-contracts.json` 为准：未知字段、类型不符、枚举越界、必填缺失一律 422。
  （此条已被**放宽保存门**批次取代：这些偏离不再 422，降为 advisory 随保存成功回显，见 §2.1；
  运行时的契约检测——agent 出入参、路由、画布——口径不变。）
