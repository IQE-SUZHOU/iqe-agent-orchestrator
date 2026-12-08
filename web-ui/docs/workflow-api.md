# Workflow 编排 — 接口与联调记录

页面：`/ui/workflows`（`src/pages/WorkflowPage.vue`）

状态：**已联调**。palette 与默认流程来自后端，草稿写 `config_revisions`
（`kind=workflow_drafts`）；orchestrator 没起来时退回 `src/data/workflow.ts` 的离线模板，
草稿落 localStorage（页头会标明是「已存服务端」还是「草稿已存本机」）。

接口正文见 `code/docs/api/README.md`（`since v1.1.0`）。

## 1. 接口

| # | 方法 | 路径 | 用途 | 状态 |
|---|---|---|---|---|
| 1 | GET | `/api/workflows/modes` | 12 个 mode 的输出端口 / 建议分支 + 内置默认流程 | 已实现 |
| 2 | GET | `/api/workflows/drafts/{key}` | 读草稿（`default` 是内置只读流程） | 已实现 |
| 3 | PUT | `/api/workflows/drafts/{key}` | 保存草稿，服务端复核环 / 引用 / 分支 | 已实现（422 / 403 / 503） |
| 4 | POST | `/api/workflows/validate` | 独立校验端点 | 未实现（服务端校验合进 PUT） |
| 5 | POST | `/api/workflows/publish` | 发布为可执行 workflow | 未实现（页面只有「导出」下载 JSON） |
| 6 | POST | `/api/workflows/{key}/run` | 按草稿试跑 | 未实现（页面暂无入口） |

前端草稿 key 固定为 `draft`；`default` 是内置流程，PUT 会被 403 拒绝。

## 2. 默认编排（图片流程）

1 Monitor → 2 Triage → 3 闸门 1 分叉：

| 分支 | 条件 | 去向 |
|---|---|---|
| internal | `decision == internal` | 4a 修复 → 5a 复核 → 6a 闸门 2 |
| external | `decision == external` | 4b 复现 → 5b 回归检查 |
| 兜底 | 其它（含 `decision == none`） | **不连线**，人工介入 |

- 5b：`is_regression == true` → 6c 二分；兜底 → 7b 建单（**跳过 6c**）。
- 6c → 7b → 8b 闸门 3（`verdict == approve` → 9；未批准不连线）。
- 6a 闸门 2（`verdict == approve` → 9；rework 不在 DAG 里画环）。

共 12 节点 13 边；节点 id（`a1`、`a3`、`a4a`…）与坐标和后端 `default_flow()` 一致，
`src/data/workflow.ts` 的 `TEMPLATE` 是断网兜底，改一处要同时改另一处。

## 3. 数据形状

```jsonc
{
  "key": "draft", "title": "默认编排：12 agent · 两分支三闸门",
  "version": 1, "source": "db", "saved_at": "2026-11-30T08:12:00+00:00",
  "nodes": [{
    "id": "a3", "mode": "reviewer.gate1",     // 注意是 mode，不是 modeKey
    "x": 560, "y": 270,
    "branches": [
      {"id": "ba3i", "field": "decision", "op": "==", "value": "internal", "fallback": false},
      {"id": "ba3f", "field": "", "op": "exists", "value": "", "fallback": true}
    ]
  }],
  "edges": [{"id": "e3", "from": "a3", "branch": "ba3i", "to": "a4a"}]
}
```

前端内部仍用 `modeKey`，`sanitizeNodes()` 同时认 `mode` 与 `modeKey`，读进来统一成 `modeKey`。

## 4. 页面怎么用

1. 进入页面：`GET /api/workflows/modes`（palette + 默认流程）→ `GET /api/workflows/drafts/draft`
   （存过就用它）→ localStorage → `TEMPLATE`。
2. 自动保存只写 localStorage（拖动就 PUT 会把服务端刷爆）；「保存草稿」或 `⌘/Ctrl+S` 才 PUT。
3. 校验：前端 `issues` 实时提示环 / 不可达 / 上游未提供 / 重复分支；服务端 PUT 时**重算**，
   422 把第一条错误显示出来——不信任前端结论。
4. 分支下拉的建议值优先用 `branch_hints`（后端按契约过滤过），断网才用 `BRANCH_HINT`。
