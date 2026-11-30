# Workflow 编排 — 缺失接口清单

页面：`/ui/workflows`（`src/pages/WorkflowPage.vue`）
状态：**界面已完成，后端接口未实现**。画布草稿只写 `localStorage["iqe.workflow.draft"]`，
节点参数来自 `src/data/agent-contracts.ts`（与「Agent 设置」同一份模拟契约），
分支条件取各模式的输出字段，不参与实际执行。

## 1. 需要的接口

| # | 方法 | 路径 | 用途 | 现状 |
| - | --- | --- | --- | --- |
| 1 | GET | `/api/workflows/modes` | 12 个 agent 的模式清单 + input/output 参数（左侧 palette、分支下拉的数据源） | 未实现，用本地契约兜底 |
| 2 | GET | `/api/workflows/drafts/{key}` | 读取草稿（页面进入时加载） | 未实现，localStorage 兜底 |
| 3 | PUT | `/api/workflows/drafts/{key}` | 保存草稿（防抖 500ms，⌘/Ctrl+S 立即保存） | 未实现，localStorage 兜底 |
| 4 | POST | `/api/workflows/validate` | 服务端校验：环、分支互斥、参数可达性（与前端规则一致，见 §3） | 未实现，仅前端校验 |
| 5 | POST | `/api/workflows/publish` | 把草稿发布为可执行 workflow（写入 `/api/workflows` 注册表，即 `/plans` 页数据源） | 未实现，仅「导出」下载 JSON |
| 6 | POST | `/api/workflows/{key}/run` | 按草稿试跑（可选，页面上尚无入口） | 未实现 |

`key` 为草稿标识，前端默认用 `draft`（`exportJson()` 的 `key` 字段）。

## 2. 数据形状

与「导出」按钮产出的 JSON 一致（`workflow-draft.json`）：

```jsonc
{
  "key": "draft",
  "nodes": [
    {
      "id": "n3",
      "mode": "reviewer.gate1",          // = agent-contracts 的 key
      "agent": "reviewer",
      "x": 600, "y": 230,                 // 画布坐标（8px 网格）
      "branches": [
        { "id": "b3a", "field": "decision", "op": "==", "value": "internal", "fallback": false },
        { "id": "b3b", "field": "", "op": "exists", "value": "", "fallback": true }
      ]
    }
  ],
  "edges": [ { "from": "n3", "branch": "b3a", "to": "n4" } ]
}
```

- `op` ∈ `==` `!=` `>` `<` `contains` `exists`；`exists` 忽略 `value`。
- 每个 `branch` 是节点上的一个**输出端口**，一条边从端口出发指向下游节点；`fallback: true` 是「默认分支」（不比较参数，兜住其他情况）。
- 上游 → 下游的字段传递目前按**字段名**隐式匹配，没有显式 `input_map`（见 §4 第 4 条）。

## 3. 校验规则（前端已实现，服务端需一致）

| 级别 | 规则 |
| --- | --- |
| error | 有向图存在环（Tarjan 强连通分量，含自环） |
| error | 同一节点的同一分支被多条边占用（连接时即拦截并替换） |
| warn | 多个入度为 0 的起点 |
| warn | 从起点不可达的孤立节点 |
| warn | 节点必填输入没有任何上游输出提供（仅当该字段属于「任一 agent 都能产出」的集合；`build`/`job`/`source`/`signal` 这类编排层注入字段不计） |

环与重复分支阻止「自动布局」，其余只提示。

## 4. 待确认

1. 草稿是单人单档，还是要按用户/租户隔离？若要隔离，路径加 `owner`。
2. 分支 `value` 现在统一是字符串；服务端是否按契约把 `"true"`/`"3"` 还原成 bool/number 再比较？
3. 一个分支只允许一条边（多路需要显式拆成并行节点）。若产品需要「一对多」，连接逻辑与校验都要改。
4. 字段映射是否要显式化：当前下游输入靠字段名匹配上游输出，若允许改名/常量注入，需要给 `nodes[]` 加 `input_map`（`{ "case_id": "$.upstream.case_id" }` 之类）。
5. 发布后的 workflow 是否允许同一节点出现多次（复用 agent）？当前节点 id 唯一、可按模式重复添加，发布时需确认执行器的实例化方式。

## 5. 前端需要配合改动的位置

- `src/data/agent-contracts.ts` — 当 `GET /api/workflows/modes` 可用后，作为失败兜底。
- `src/pages/WorkflowPage.vue` — `load()` / `save()` 换成 GET/PUT 草稿；`issues` 的计算结果与 `POST /validate` 合并展示；「发布」按钮接 `/publish`。
- `src/api/client.ts` — 新增 `workflowModes()` / `loadWorkflowDraft()` / `saveWorkflowDraft()` / `validateWorkflow()` / `publishWorkflow()`。
- `src/utils/dag.ts` — 环检测/拓扑序/分层布局为纯函数，服务端可用同一套规则（语言不同但语义照抄 §3）。
