# Agent 契约设置 — 缺失接口清单

页面：`/ui/agents`（`src/pages/AgentSettingsPage.vue`）
状态：**界面已完成，后端接口未实现**。当前契约内容来自 `src/data/agent-contracts.ts`（模拟数据，
取自仓库 `demos/<stage>/input.json`、`output.json`，字符串截断 200 字符、数组保留前 4 项），
编辑结果只写 `localStorage["iqe.agent.contracts"]`，刷新后仍在，但**不跨设备、不参与编排**。

## 1. 需要的接口

| # | 方法 | 路径 | 用途 | 现状 |
| - | --- | --- | --- | --- |
| 1 | GET | `/api/agents/contracts` | 拉取 12 个模式的 input/output 契约与必填字段 | 未实现 |
| 2 | PUT | `/api/agents/contracts/{mode_key}/{direction}` | 保存单个模式的 input 或 output 契约 | 未实现 |
| 3 | POST | `/api/agents/contracts/validate` | 用 `stage-contracts.json` 做服务端 schema 校验（比前端只看必填字段严格） | 未实现 |
| 4 | GET | `/api/agents/contracts/export` | 导出全部契约为一个 JSON 文件（对应「打开配置文件」类动作） | 未实现 |

`mode_key` 取阶段模式键，如 `reviewer.gate1`、`reproduction.evidence`、`regression.bisect`；
`direction` 取 `input` | `output`。

## 2. 建议的响应形状

```jsonc
// GET /api/agents/contracts
{
  "items": [
    {
      "mode_key": "reviewer.gate1",
      "agent": "reviewer",
      "mode": "gate1",
      "label": "闸门一 · 分诊复核",
      "input": { /* 样例或当前生效的契约 */ },
      "output": { /* … */ },
      "required_input": ["case_id", "path", "signal"],
      "required_output": ["case_id", "gate", "verdict", "decision"],
      "updated_at": "2026-11-27T10:12:00Z",
      "source": "default"          // default | custom
    }
  ]
}
```

```jsonc
// PUT /api/agents/contracts/{mode_key}/{direction}
// body: { "content": { /* 任意 JSON 对象 */ } }
// 200 : { "ok": true, "mode_key": "…", "direction": "input", "updated_at": "…" }
// 422 : { "ok": false, "errors": [{ "path": "$.case_id", "message": "required" }] }
```

## 3. 前端需要配合改动的位置

- `src/data/agent-contracts.ts` — 改为接口失败时的兜底样例（保留 `input` / `output` / `requiredInput` / `requiredOutput` 字段名即可）。
- `src/pages/AgentSettingsPage.vue` — `readStore()` / `persist()` 换成 GET / PUT；`save()` 的提示语去掉「后端接口未接入」。
- `src/api/client.ts` — 新增 `agentContracts()` / `saveAgentContract()` / `validateAgentContract()` 三个方法。
- 校验：前端 `src/utils/jsonCheck.ts` 只做语法 + 顶层必填字段；服务端接 `stage-contracts.json` 后可把 `POST /validate` 的结果并到状态条（同一行展示）。

## 4. 待确认

1. 契约是「每模式一份」还是「每 agent 一份（多模式共用）」——当前按模式键 12 份落地，与 `demos/` 目录一致。
2. 保存即生效还是需要发布动作？若需要，PUT 之外还要 `POST /api/agents/contracts/publish`。
3. 是否允许改字段类型（不只是补字段）？允许的话服务端必须以 `stage-contracts.json` 为准做拒绝，否则编排会跑出非法输出。
