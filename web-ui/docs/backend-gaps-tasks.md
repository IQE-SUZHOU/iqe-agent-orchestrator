# 任务阶段视图：缺失的后端能力（前端已绕过）

> 记录日期：2026-12-03。背景：`/ui/tasks` 台账要按 taskid 时间倒序，每条 task 展示 workflow
> 阶段（完成 / 进行中 / 未执行 / 受阻），点进去看每个阶段的**输入 / 处理过程 / 输出**；
> task 还没开始、流程不确定时按**默认流程**占位，等具体计划下发后再换成真实链条。
>
> 本轮**只改前端**，后端一行没动。下面这些是前端做不到、只能用近似值或额外请求糊上的地方，
> 按「补上后能换来什么」排序。所有数字都是 2026-12-03 在本机 `:8080`（经 vite `:5199` 代理）实测。

## 0. 前端现在的绕法（先看这个，再决定要不要补接口）

| 需求 | 前端绕法 | 代价 |
| --- | --- | --- |
| task 的阶段与状态 | 从该 task 下各 subtask 的 `progress.plan_steps` + `step_status` + `attempts` 聚合 | 每条 task 一次 `GET /api/tasks/{id}`（N+1），靠 `IntersectionObserver` 只拉可见行、并发限 3 |
| 流程未知时的默认链条 | `GET /api/workflows/modes` 的 `default_flow`（`key="default"`）节点序；退路是 `modes.order`，再退路是 `/api/workflows` 的 `mode_rules` 键序 | 一次性请求，可接受 |
| 每个阶段的输入 | 上一步的 `output`；没有就退回 subtask 的 `payload`，并在界面上写明「后端 trace 不带逐阶段入参」 | 显示的是近似值，已明确标注，不冒充后端记录 |
| task 用的哪条流程 | 聚合各 subtask 的 `workflow_key`，多于一条时写「实际流程 · N 条计划」 | task 级说不出唯一流程 |
| 排序 | 前端按 `task_id` 里的数字段时间戳倒序排 | 后端返回顺序目前是好的，但契约没写，前端不敢依赖 |

---

## 1. `GET /api/tasks` 缺 task 级阶段摘要 — **P0**

**现状**：`items[]` 只有 `task_id / scan_id / pipeline / pipeline_url / source / status /
counts / error / created_at / updated_at / subtask_count / subtask_closed`，没有任何
workflow / stage / progress 信息。要画一条阶段轨，必须再打一次 `GET /api/tasks/{id}`。

**实测**（本机 2026-12-03）：`GET /api/tasks?limit=200` 返回 200 条，其中 110 条有子任务；
单条 task 的 detail（20 个子任务）= **65,524 B ≈ 3.3 KB/子任务**，一页 100 条台账若全部
hydrate ≈ **数 MB**，所以现在只能"可见才拉 + 并发 3 + 缓存 150 条 + 按 `updated_at|subtask_count`
判版本"。这套缓存逻辑是纯前端兜底，语义上它应该是一次查询。

**建议（任一即可，第一条最省）**：

```
GET /api/tasks?limit=100&with_stages=1
→ items[].stages: [
    { "stage": "triage", "state": "done",    "subtasks": 20, "done": 20, "attempts": 21 },
    { "stage": "reporting", "state": "running", "subtasks": 20, "done": 12, "attempts": 13 }
  ]
```

或批量端点 `GET /api/tasks/stages?ids=a,b,c`（≤100 个 id，返回同上形状）。

**状态语义**（前端已按此实现，后端若直接给请保持一致，优先级 `failed > done > running > pending`）：
`done` = 覆盖到这一步的子任务全部完成；`failed` = 有子任务在这一步 `failed/blocked/error/timeout`
（界面显示「受阻」）；`running` = 有子任务正卡在这一步，**或这一步已有运行记录但还没全部收口**；
`pending` = 这一步一次都没跑过——**「还没轮到」不能显示成「在跑」**，所以 `attempts=0 且 done=0`
一律算未执行。实测一条 20 子任务的 task（`s1_observe_only` + `s2_full` 混跑）：
`triage[done 20/20] reporting[running 19/20] reviewer[running 0/1] remediation[pending] reproduction[pending] …`。

## 2. trace 里没有逐阶段 `input` — **P0**

**现状**：`GET /api/subtasks/{id}/detail` 的 `trace[]`（`stage_runs`）字段是
`id / subtask_id / run_id / scan_id / step_id / stage / mode / attempt / status /
idempotency_key / latency_ms / error / output / started_at / finished_at`——**只有 output**。
实测某条 trace 的 5 行里 `'input' in row == False`。`GET /api/bus/queues/{q}/peek` 也只有
摘要 `{ts, subtask_id, task_id, mode, routing_key, kind}`，同样没 payload。

**影响**：「每个阶段的输入」这一栏拿不到真值。前端现在的做法：显示**上一步的 output**
（在链路语义上它就是本步输入），没有就显示 **subtask 的 `payload`**，两者都标了来源，
并固定一句说明「后端 trace 不带逐阶段入参」。

**建议**：`stage_runs` 增 `input`（小对象）或 `input_ref`（指向已有的 evidence blob，前端已有
`/api/evidence/{id}` 一类的读取路径就直接复用）。同时建议 peek 支持 `?include=payload`，
调试页（`/ui/debug`）也要看入参。**这是唯一一个前端无法自造的部分**。

## 3. `GET /api/subtasks` 的 `task_id` 过滤参数被忽略 — **P1（算 bug）**

```
GET /api/subtasks?task_id=task_20261203101541784899941784910521_27391f5c7aa86f1d&limit=100
→ 200，count=100，items 里出现 5 个不同的 task_id
```

参数没生效但返回 200，比返回 400 危险：调用方会以为自己筛过了。前端已放弃这个参数，改用
`GET /api/tasks/{id}`。建议：要么实现 `task_id` / `task_ids=`（批量，配合 §1），要么明确 400。

顺带：`GET /api/subtasks?limit=200` = **676,857 B**（无压缩，响应无 `content-encoding`）。
列表接口带完整 `progress` 是可以的（子任务详情页要用），但请开 gzip/brotli（uvicorn 侧
`GZipMiddleware` 即可），以及支持 `?fields=summary` 只回台账要的字段。

## 4. task 级没有 `workflow_key` — **P1**

`workflow_key` 只在 `subtasks.workflow_key` 与 `subtasks.progress.workflow_key` 上。
一条 task 拆出多个子任务、命中不同流程时，task 上说不清"走的是哪条"。前端只能聚合去重后显示
「实际流程 · N 条计划」。建议 `GET /api/tasks` 的 item 带 `workflow_key`（主流程）或
`workflow_keys[]`；这条和 §1 是同一个端点，一起加最省事。

## 5. `/api/workflows` 列表不标默认流程 — **P2**

`items[]` 有 `key / title / enabled / priority / match / steps / source / version / updated_at`，
没有 `is_default` / `default_key`，前端只能靠"key 是不是等于 `default`"这种字面量猜。
**已有可用兜底**：`GET /api/workflows/modes` 的返回体里带 `default_flow`（`key="default"`、
12 个节点、`nodes[].mode` + `edges`），前端默认流程占位优先用它，所以这条不阻塞——
但 `/api/workflows` 列表里加个 `default_key: "default"` 只是一行，能省掉前端的字面量约定。

## 6. `task_id` 内嵌时间戳请写进契约 — **P2**

实测格式 `task_<32 位数字>_<16 位 hex>`，数字段以 `YYYYMMDDHHMMSS` 开头，因此
**字典序 == 时间序**，前端据此排序（`sortTasksByTimeDesc`，同时用 `created_at`、`task_id`
兜底）。这个性质现在是隐式的。建议在 `docs/api/` 里写明：位数、时区（UTC？）、是否单调，
并明确 `GET /api/tasks` 的默认排序就是 `task_id DESC`；否则前端只能一直自带排序。

---

## 补上之后前端会怎么改

- §1 落地 → 删掉 `IntersectionObserver` 按需 hydrate、并发队列、`bundles` 缓存与版本戳，
  阶段轨直接读 `row.stages`（`web-ui/src/pages/TasksPage.vue` 里约 90 行绕法可以整块删掉）。
- §2 落地 → `StageDetail.vue` 的「输入」栏换成真值，去掉那句近似说明和上一步推断。
- §4/§5 落地 → 去掉「实际流程 · N 条计划」的聚合与 `key === "default"` 字面量。

相关前端实现：
[`src/utils/stageChain.ts`](../src/utils/stageChain.ts)（聚合与默认流程推导，纯逻辑）、
[`src/components/tasks/StageRail.vue`](../src/components/tasks/StageRail.vue)、
[`src/components/tasks/StageDetail.vue`](../src/components/tasks/StageDetail.vue)。
