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
| 1 | GET | `/api/agents/contracts` | 12 个 agent 的默认字段 + demos 样例 + 已定制内容 | 已实现 |
| 2 | PUT | `/api/agents/contracts/{mode_key}/{direction}` | 保存某 mode 某方向 | 已实现（422 字段级 / 503 没连库） |
| 3 | POST | `/api/agents/contracts/validate` | 只校验不落库，口径与 PUT 一致 | 已实现 |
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
    "input": { /* 当前生效内容：已定制优先，否则 demos 样例 */ },
    "output": { /* … */ },
    "sample_input": { /* demos 原文，截断到可阅读长度 */ },
    "sample_output": { /* … */ },
    "custom_input": null, "custom_output": null,   // null = 没定制过
    "required_input": ["case_id", "path", "signal"],
    "required_output": ["case_id", "gate", "verdict", "decision"],
    "fields": {
      "input":  [{"name":"case_id","type":"string","required":true,"nullable":false,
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
- `contract` 是该 mode 的契约账本版本 + 指纹，和 `stage-contracts.json` 里 `modes_detail` 用的是同一份账本。

## 3. 页面怎么用

1. 进入页面 `GET` 一次 → 12 项按图上编号替换本地样例，左栏显示编号 + 中文名 + mode 键。
2. 右侧头部显示英文职能名、泳道、契约版本与三条职责；tabs 下方「默认字段」条给
   `字段名 / 类型 / 必填 *`，`title` 说明来源（编排层状态、监视项、上游产物…）。
3. 保存 = `PUT` 当前方向：422 弹出第一条字段级错误并跳到出错位置；503 提示没连库并降级本机。
4. 「恢复默认」回到 `sample_input` / `sample_output`（demos 原文），**保存后**才写回服务端，
   避免手滑一键覆盖。

## 4. 与旧版文档的差异（已解决）

- mode 键四处自造别名改后端真名：`triage.route→triage.classify`、`remediation.propose→remediation.fix`、
  `ticketing.file→ticketing.create`、`reporting.daily→reporting.case`。
- 契约按**模式**落 12 份（不是每 agent 一份）：`reporting.daily` 是日报模式的真实键，
  但不属于这 12 个 agent，所以不在这里显示。
- 保存即生效（写 `config_revisions` 的 published 世代），没有独立发布动作；发布/回滚留给后续 admin 接口。
- 允许改字段类型，但服务端以 `stage-contracts.json` 为准：未知字段、类型不符、枚举越界、必填缺失一律 422。
