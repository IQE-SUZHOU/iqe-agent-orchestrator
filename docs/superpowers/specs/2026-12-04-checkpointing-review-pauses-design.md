# C2 设计：Checkpointing + Review Pauses

## 1. 背景与现状

当前系统已经使用 `AsyncPostgresSaver` 保存 LangGraph checkpoint，并使用
`task_id#gen` 作为 `thread_id`。P0.5 起 subtask 概念已取消，任务标识统一为三段式
`task_id`（基线 `6be4a30`，见 `common/ids.py`）。现有实现还有三个缺口：

- `_run(..., resume)` 的 `resume` 参数没有实际恢复逻辑，调用图时仍传入初始 state。
- 没有启动恢复扫描；进程重启后，未完成 task 只能人工 replay。
- `_step` 在 Agent 成功后直接校验、落库、发布事件并进入路由，没有人工暂停点。

现有 replay 用新 `gen` 从起点重跑，会重执行已完成步骤，不能替代崩溃续跑。

## 2. 目标与非目标

**目标**：同一 `gen` 从最近 checkpoint 恢复，不重跑已完成步骤；12 个 mode 均可配置人工确认或覆盖；
重启和并发请求不能造成重复业务落库或重复路由；默认关闭且保持现有消息契约和路由兼容。

**非目标**：不做 UI、权限、多副本、新队列、事务 outbox 或 subagent 内部续跑；不保证外部副作用
exactly-once；不改变 `next / jump / end` 和 reviewer gate 的含义。

## 3. 术语与语义

| 术语 | 本文含义 |
|---|---|
| task | 编排层管理的一条执行任务，三段式 `task_id`，占 tasks 表一行。 |
| 下发 id | monitor 下发携带的触发 id（`task_<ts32>_<rand16>`），不占 tasks 行；派生 task 由它反查。 |
| gen | task 的执行代次；首次执行为 1，replay 后增加。 |
| attempt | 某一步的执行尝试号；重试或回炉后使用新的 attempt。 |
| cursor | 当前计划步骤位置；允许按现有 `jump` 规则后退，并非永远单调增加。 |
| checkpoint | LangGraph 在图节点边界保存的状态快照，不是 subagent 内部快照。 |
| resume | 使用同一 `task_id#gen`，从已有 checkpoint 继续。 |
| replay | 使用新 `gen` 和新 state 人工重跑，不是 resume。 |
| at-least-once | 至少执行或投递一次，故障时可能重复，需要幂等去重。 |
| exactly-once | 恰好一次；本文不对 Agent 外部副作用作此承诺。 |
| review pause | Agent 成功返回后、编排层产生业务结果前的人工复核暂停。 |
| reviewer gate | Reviewer Agent 自动给出的业务判定，不等同于人工 review pause。 |
| worker | 当前推进某个 `task_id#gen` 的编排执行任务；同一时刻最多一个。 |

## 4. 核心保证

- 已写入 checkpoint 的完成步骤不因重启而重跑；在飞步骤可能按原 attempt 和幂等键重投。
- 命令是 **at-least-once**；Agent 必须返回缓存结果，业务写入必须按步骤幂等键防止重复记录。
- review API 不修改 cursor 或路由；所有路由仍由现有 `advance` 计算。
- 不承诺外部副作用 exactly-once；review pause 不能撤销 Agent 已执行的操作。

## 5. Checkpointing 设计

### 5.1 能保存什么

LangGraph checkpoint 位于图节点边界，不能保存在 Agent 内部某个 LLM 或工具调用之间。
若进程在 `_step` 等待 Agent 时崩溃，恢复点仍是该步骤开始前的状态；恢复后重入当前步骤，而不是从 Agent 内部继续。

### 5.2 启动恢复流程

新增全局配置 `resume_on_start`，默认 `false`，灰度验证后再开启。开启后：

1. 扫描非终态 task，排除已有终态和 `recovery_failed` 的记录。
2. 读取其 `gen`，构造原来的 `thread_id=task_id#gen`。
3. 检查 graph、state、nodes 版本及钉住的 nodes 快照是否仍可使用。
4. 检查该 thread 是否存在可恢复的 checkpoint；没有则不从头执行。
5. 通过统一 worker 注册入口，确保同一 `task_id#gen` 最多启动一个 worker。
6. 使用相同 thread 和空输入调用图，从 checkpoint 恢复，而不是重新提交初始 state。

`waiting_review` 也属于非终态：恢复后只能继续等待人工决定，不能推进下游。

实现注记（D2 实证）：`_finalize` 只发事件不落库，任务终态落库在 `_run` 的 `ainvoke` 返回之后；
恢复入口若绕过 `_run` 直接调图，必须自行补终态落库（D2 脚本即如此），A3 实现时建议复用
`_run(resume=True)`。原生路径 `ainvoke(None, 同 thread_id)` 已经 D2 真库验证：
已完成步骤零重跑、台账不翻倍（进度文档 §13）。

实现状态（A3 最小实现，2026-12-07，本地未 commit）：`TaskEngine.resume_incomplete()` 已按上述
六步落地并复用 `_run(resume=True)`（终态落库不绕过）；`workers` 字典按 `task#gen` 保证单 worker；
无 checkpoint / nodes_version 不匹配 → `recovery_failed`；开关 `RESUME_ON_START` 默认 false（R0）。
与规格的一处偏差：`waiting_external` 也被排除在扫描外（设计内等待而非中断，重启不应重发外部工单）；
`waiting_review` 尚未实现（A4 未动工），实现后须按本节要求纳入扫描但只继续等待。

### 5.3 在飞步骤去重

若崩溃发生在命令已投递、step checkpoint 尚未形成时，恢复会使用原 attempt 重入。
Agent 对同一幂等键的处理必须是：

- 已完成：重发缓存 result，然后再 ack，不再次执行 Agent 逻辑。
- 仍在执行：沿用原执行，不重复启动；完成后正常返回 result。
- 无记录：按新命令执行。

当前“发现重复 key 后只 ack、不重发 result”的路径需要补齐，否则编排层会永久等待。

实证（D2 真库演示，2026-12-07）：失败步骤节点内部的 attempt 计数不会写入 checkpoint，
续跑按原 attempt、原幂等键重入（演示中 verify 仍为 `task:v1:1`），与上述假设一致；
真 MQ 下这一发会命中 A1 缓存重发，两层叠加才是完整恢复语义。

现状核实（B3，必修）：结果正文并非完全无缓存——幂等层 2 `has_result` 查编排层的
`stage_runs`（done 行带 output），但该行只在编排层收到回执后才写。C2 要救的崩溃窗口
（Agent 已发 result、编排层落库前崩溃）里 stage_runs 没有 done 行；Agent 自己的
`msg_dedup` 只存 `(dedup_key, stage)`，无结果正文。两条去重路径现均只 ack。
不补齐则 C2/P6/P7 无法通过，因此是 A1 的必修项，不是可选优化。

A1 改动清单（增量，不改 envelope 与 queue）：

1. Agent 迁移 `002_result_cache.sql`：`msg_dedup` 增加可空 `result jsonb` 列，存完整 result envelope。
2. `db.py`：新增 `remember_result` / `cached_result` / `stage_output_by_key`；执行完成后先落 result 再 publish、ack。
3. `runtime.py` 两条只-ack 路径改为：查到缓存 result → 用 `_publish` 重发再 ack；
   层 2 命中但本地无缓存（迁移前旧数据）→ 用 stage_runs.output 经 `make_result` 重建后重发。
4. claim 命中、无缓存、且本进程无该 key 在飞执行（Agent 自身执行中崩溃）：允许同键重执行并覆盖缓存
   （at-least-once，业务幂等吸收重复）。此为实现侧取舍，非用户决策。

状态：A1 已在本地 sub_feature 分支完成最小实现与闭环测试（未 commit）：7 条新测试先红（5 failed）后绿（7/7），
全量 `make test` 560 passed（553 基线 + 7）零回归；合入仍需先走完 §16 对齐，证据见进度文档。

### 5.4 版本与恢复失败

自动恢复不允许在 nodes 快照缺失时回退到当前版本，否则可能按另一套语义继续执行。
checkpoint 不存在或无法读取、graph/state/nodes 版本不兼容、nodes 快照缺失或恢复异常时，
统一标记 `recovery_failed(reason)`，不自动反复恢复。

`recovery_failed` 是恢复失败，不是业务 `blocked`。操作人员检查后可使用现有 replay，
以新 `gen` 重跑；终态 task 不参与启动恢复。

### 5.5 示例

步骤 A 已完成并写入 checkpoint，步骤 B 已投递命令时进程崩溃：

1. 重启后仍从步骤 B 恢复，不重新规划，也不重跑 A。
2. B 使用原 attempt 和幂等键重投。
3. Agent 返回 B 的缓存结果，编排层继续校验、落库和路由。

## 6. Review Pause 设计

### 6.1 覆盖范围与触发条件

覆盖 `monitor.scan`、`triage.classify`、`reviewer.gate1/2/3`、`remediation.fix`、
`reproduction.evidence/verify`、`regression.check/bisect`、`ticketing.create`、
`reporting.subtask`，通过现有 `nodes.json` 的 `dispatch.review_pause` 按 mode 配置，默认 `false`。

只有 Agent 返回 `ok`，且 output schema 和契约钉版检查都通过后，才可能暂停。
`retryable`、`timeout`、失败输出和契约漂移仍走现有重试或 blocked 路径，不进入人工复核。

### 6.2 正常流程

1. `_step` 在 dispatch 前先查询当前步骤是否已有暂停记录，避免恢复时重复调用 Agent。
2. Agent 成功返回后，若该 mode 开启暂停，则保存原输出和恢复上下文，状态置为 `waiting`，
   随后经 waiting 出口结束本轮图执行并释放并发名额（存进度下班）。
3. task 业务状态显示为 `waiting_review`；此时不落业务产物、不发布步骤成功事件、不推进路由。
4. 人工通过列表 API 查看原输出，提交 `confirm` 或 `override`。
5. API 校验请求并以条件更新将 `waiting` 改为 `resuming`，同时保存不可变 decision。
6. decision 持久化后，经统一 worker 注册入口按需启动同一 gen 的 worker（原 worker 已在暂停时退出）。
7. worker 使用 decision 中的最终输出继续，不重新 dispatch，也不允许再次修改 decision。
8. 业务写入完成后将暂停记录置为 `done`，再让图继续；后续 verb 和路由按现有规则计算。

B2 决议（存进度下班，已拍板）：`_run` 全程持有 Semaphore（MAX_INFLIGHT_TASKS=4），原地等人工
会让 4 个暂停任务冻结整个编排层；且 `_finalize` 把非终态 status 强制收敛为 closed，
terminated→finalize 是固定边，内核没有“暂停≠终止”的出口。MVP 选择给内核加 waiting 出口：
暂停时绕过 finalize 结束本轮图执行，task 保持 `waiting_review`；resume 时用保存的 state
重新 invoke（plan_pinned 保证不重新规划）。不选“原地等待但释放信号量”：等待现场随重启丢失，
语义全靠恢复兜底。该内核改动属于 A4 范围，MVP 先记录决议。

Monitor 的特殊点：暂停发生在 scan 流程的 `scan{i}` 步骤，observation 尚未提升为 task 行；
记录的 `task_id` 存下发 id，`gen` 固定 1。`resume_context` 保存 scan_id、run_id、下发条目与
pipeline 上下文，确认或覆盖后才继续提升分析并创建 task。
背景：scan 流程是纯内存汇总，不走图、无 checkpoint，启动恢复接不回 scan。因此 Monitor 暂停
仅在进程生命周期内有效：暂停期间进程重启，该 scan 标 `recovery_failed`，等下一轮定时巡检重扫（重扫无副作用）。

### 6.3 暂停状态机

| 状态 | 含义 | 人工 resume | 进程重启后的行为 |
|---|---|---|---|
| `waiting` | 尚无人工决定，Agent 原输出已保存。 | 允许。 | 继续等待，不重新 dispatch。 |
| `resuming` | decision 已保存，worker 可以消费。 | 返回 409。 | 使用同一 decision 幂等恢复。 |
| `done` | 本次业务写入已完成，图可能尚未写下一 checkpoint。 | 返回 409。 | 可幂等重入收尾，但不能改 decision 或重跑 Agent。 |

`done` 只表示暂停记录对应的业务处理完成，不代表后续 checkpoint 一定已落盘。
因此，即使记录已是 `done`，节点重入仍必须能使用保存的 decision 安全完成图状态提交。

### 6.4 并发与崩溃规则

- 暂停记录唯一键为 `(task_id, gen, step_id, attempt)`，防止同一步生成多份暂停。
- resume 使用 `WHERE status='waiting'` 条件更新，只有一个并发请求能进入 `resuming`；decision 写入后不可变。
- 业务落库后、checkpoint 前崩溃时，可按原 decision 重入；重复写入由业务幂等键吸收。
- 启动扫描与 API 唤醒必须经过同一 worker 注册入口，避免两个 worker 同时推进同一 gen。

### 6.5 持久化数据

`review_pauses` 是人工复核和恢复记录，不改变 Agent command/result envelope。

| 字段组 | 内容与用途 |
|---|---|
| 身份 | `pause_id / task_id / gen / step_id / attempt / mode`；monitor 记录的 task_id 为下发 id。 |
| 原结果 | `agent_output` 保存 Agent 原输出，确认和覆盖都不得改写它。 |
| 恢复上下文 | `resume_context` 保存 thread、cursor、nodes_version 及 Monitor 所需上下文。 |
| 状态 | `status / created_at` 表示等待、恢复或完成状态及开始等待时间。 |
| 人工决定 | `decision` 保存 `action / final_output / actor / reason / decided_at`。 |

`actor` 只是调用方提交的审计标签，不代表经过认证的身份；无权限系统是 MVP 已接受的风险。

## 7. API 语义

### 7.1 查询待复核项

`GET /api/review-pauses?status=waiting`

返回暂停 ID、任务标识、step/mode、Agent 原输出、状态和等待时长，供人工选择复核项。

### 7.2 提交人工决定

`POST /api/review-pauses/{pause_id}/resume`

确认原输出：`{"action":"confirm", "actor":"reviewer-a", "reason":"evidence checked"}`。

覆盖输出：`{"action":"override", "output":{"verdict":"rework"}, "actor":"reviewer-a", "reason":"evidence incomplete"}`。

`output` 必须通过该 mode 原有 output schema。成功接受返回 `202` 和 `status=resuming`，
表示决定已持久化，不表示后续步骤已执行完成；执行进度仍通过现有 task API 查询。

| 情况 | 响应 | 状态变化 |
|---|---|---|
| 请求合法且当前为 `waiting` | `202` | 原子改为 `resuming`，保存 decision。 |
| pause_id 不存在 | `404` | 无。 |
| action、actor 或 override output 不合法 | `422` | 保持 `waiting`。 |
| 当前为 `resuming/done`，或并发请求未获胜 | `409` | 不覆盖原 decision。 |

人工不能直接提交 verb、cursor 或目标步骤。比如 reviewer 原输出本将走 `approve`，
人工改成合法的 `rework` 输出后，仍由现有 `on.rework` 决定 next、jump 或 end。

### 7.3 MVP 使用方式与现有前端影响

MVP 不做新 UI，人工通过 curl / 脚本调用上述两个 API。以下影响必须记录在案：

- **发现机制**：进入暂停不发业务事件、无通知推送；人工靠轮询列表 API 或 §12 指标发现等待项。
- **现有 web-ui 兼容**：`waiting_review` 是新业务状态，现有前端状态词表（`utils/format.ts`）与
  TasksPage 筛选器都不认识它；最低要求是未知状态原样展示不报错，不要求新增筛选或操作页。
- **override 成本**：需人工手写符合该 mode output schema 的 JSON，无表单和 schema 提示；
  422 返回的校验错误是唯一纠错线索。
- **replay ≠ resume**：现有 TaskDetailPage 的 replay 是新 gen 从头重跑，resume 是同 gen 续跑；
  操作说明必须区分，`waiting_review` 状态下误点 replay 会放弃已保存的 Agent 输出。
  且 replay 以新 attempt 重执行全部步骤（新幂等键，A1 缓存不吸收），业务记录会重复——
  A2 业务幂等是 replay 路径安全的前提（代码核实：`replay_task` 以历史最大 attempt 递增播种）。

## 8. 幂等与一致性要求

- Agent 命令去重键沿用现有格式 `<task_id 或 run_id>:<step_id>:<attempt>`；重启不得仅因重入而增加 attempt。
- 每个业务 writer 使用 `(task_id, gen, step_id, attempt)` 或等价确定性键执行唯一约束或 upsert（存在则更新，不存在则插入）。
- 回炉产生新 attempt 时允许生成新业务记录；它属于新一次执行，不是重复重入。
- 对外事件可能因崩溃重入而重复，本 MVP 不承诺事件 exactly-once。
- 数据库条件更新解决人工请求竞争；单 worker 约束解决图执行竞争，两者缺一不可。

## 9. 方案取舍

| 方案 | 优点 | 不选为 MVP 的原因 |
|---|---|---|
| LangGraph 原生 `interrupt` | 图内暂停语义标准；`ainvoke` 遇 interrupt 直接返回（不经 finalize），信号量自然释放，B2 的 waiting 出口是现成的；`Command(resume=值)` 与 confirm/override 语义对口。 | 恢复时节点从头重执行，`_step` 内 interrupt 之前的 dispatch 会重发命令：要么拆 `_step` 为 dispatch/persist 两节点（内核手术，撞车面大），要么靠 A1 缓存吸收重投；且仍缺跨任务列表/审计索引与并发 409 语义，review_pauses 表照建。 |
| 持久化暂停记录 + checkpoint（本方案） | 不拆分现有五节点内核，支持跨任务查询、覆盖输出和审计。 | 需要额外实现 worker 唤醒、状态机、waiting 出口（A4）和业务幂等；§6.2 步骤 1 的暂停记录守卫本质是手工模拟 interrupt 的重入守卫，两条路都逃不开重入问题。 |
| 只保留 replay | 实现最少。 | 会重跑已完成步骤，不能满足崩溃续跑。 |

两方案的对等比较：A1（Agent 结果缓存）、A2（业务幂等）、启动扫描、列表/审计 API 的工作量
**完全相同**；差异只在暂停状态放哪——原生方案省 A4 但要拆节点，本方案不拆节点但自研
waiting 出口与唤醒。MVP 选后者是为降低与 develop 的撞车面（§16），不是原生能力不足。

### 9.1 原生 vs 自研边界（哪些直接用、哪些自己写）

本设计不自研 checkpoint。底座已是原生 `AsyncPostgresSaver`（`graph.compile(checkpointer=saver)`，
本仓库 `langgraph==1.2.24`），逐项边界如下：

| 能力 | 来源 | 说明 |
|---|---|---|
| checkpoint 存储、节点边界快照 | **原生** `AsyncPostgresSaver` | 已在用，零自研。 |
| 同 gen 续跑调用 | **原生** `ainvoke(None, 同 thread_id)` | §5.2 的「空输入调用图」就是此用法，不是自研恢复引擎。 |
| checkpoint 存在性/可读性检查 | **原生** `saver.aget_tuple` / `graph.aget_state` | §5.2 步骤 4 直接调原生 API。 |
| 已完成图节点不重跑 | **原生**恢复语义 | 恢复只重入 pending 节点；节点**内部**副作用不在此保证内（§8 幂等另管）。 |
| P7 窗口收紧 | **原生** `durability="sync"` 参数 | 可让 checkpoint 先落盘再推进，上线前评估，文档此前未提。 |
| 图内暂停/恢复 | 原生 `interrupt` + `Command(resume)`，**MVP 不用** | 取舍见上表；列为 A4 演进备选而非否定项。 |
| 启动恢复扫描、worker 单飞、`recovery_failed` 分类 | **自研** | LangGraph 是库不是任务服务，无「重启后恢复所有未完成 thread」概念；只能借 `saver.alist` 低层遍历。 |
| nodes_version / 契约钉版校验 | **自研** | 业务版本策略，原生无对应物。 |
| review 列表/审计/并发 409/override 校验 | **自研** `review_pauses` | checkpoint 是 per-thread KV 快照，无跨任务业务索引；两方案下都要建。 |
| A1 Agent 结果缓存、A2 业务写入幂等 | **自研** | 在 LangGraph 边界之外（消息队列与业务表），两方案下工作量相同。 |

## 10. Subagent 能力边界

DeepSeek Harness、Codex 等底座对编排层都是黑盒，外层只依赖 command/result。
Agent 进程自身崩溃后的内部续跑也不属于 C2；外层只能按上述同键语义重入。

| 场景 | 外层 C2 是否支持 | 准确含义 |
|---|---|---|
| Agent 内部仍在执行 | 部分支持 | 外层只有步骤前的 checkpoint；崩溃后可同键重投，不能冻结内部现场。 |
| Agent 已返回结果 | 支持 | 可保存外层 checkpoint，并在业务落库前 review pause。 |
| 恢复内部某个 LLM/工具步骤 | 不支持 | 需底座另提供 `run_id + snapshot/resume`，属于独立能力。 |
| 撤销 Agent 返回前的副作用 | 不支持 | 需 Agent 拆成 `prepare/commit` 或提供补偿操作。 |

## 11. 兼容性、发布与回滚

- `review_pauses` 和业务幂等约束只做增量迁移，不修改 envelope、queue 或 output schema。
- 两个开关默认关闭；nodes 配置沿用 gen 钉版语义，修改 review_pause 只影响新 gen。
- 已有 `waiting/resuming` 记录不受配置关闭影响，仍按原语义处理，避免流程卡死。
- 上线顺序：先验证 Agent 缓存 result 与业务 writer 幂等，再开自动恢复，最后逐 mode 开暂停。
- 关闭 `resume_on_start` 只停止启动自动扫描，不删除 checkpoint 或暂停记录。
- 回滚旧版本前，必须处理完或人工 replay `waiting/resuming` 项；旧版本不会推进这些记录。

## 12. 风险与可观测性

| 风险 | MVP 处理 |
|---|---|
| 人工长期不处理 | 不自动超时；暴露等待数量和最老等待时长。 |
| checkpoint 不兼容或恢复异常 | 标记 `recovery_failed`，禁止重试循环，人工 replay。 |
| 未认证调用方伪造 actor | 作为 MVP 已接受风险记录；保留完整 decision 审计。 |
| Agent 副作用重复或无法撤销 | 明确不作 exactly-once 承诺；后续由 prepare/commit 解决。 |

仅增加三个必要指标：当前等待数、最老等待时长、启动恢复失败数。
恢复日志必须携带 `task_id / gen / step_id / attempt / pause_id`，便于串起完整过程。

## 13. 测试用例设计

复用 `FakeGateway`；API 和状态竞争使用单元测试，续跑使用 Postgres 图测试，不依赖 RabbitMQ。

| ID | 场景 | 必须证明的结果 |
|---|---|---|
| C1 | 两个步骤之间重启 | 不重新规划；cursor/outputs 保留；已完成步骤不重跑。 |
| C2 | dispatch 后、step checkpoint 前崩溃 | 同 step/attempt/幂等键重入；Agent 重发缓存 result，不重新执行。 |
| C3 | 无 checkpoint、版本不兼容、恢复异常 | 标记 `recovery_failed`；不自动循环、不从头执行，可人工 replay。 |
| C4 | claim 命中但无缓存 result（Agent 执行中崩溃） | 同键重执行并落 result；不永久只 ack。 |
| C5 | 重发 result 先于编排层重投到达（RabbitMQ 重启重递竞态，U10） | 先到结果被标 late 不复活 attempt；编排层重投后 Agent 再次重发，流程最终走通。 |
| P1 | 参数化遍历 12 个 mode 开启暂停 | 均进入 `waiting_review`；无业务产物、成功事件或下游推进；Monitor 不建 task 行。 |
| P2 | `waiting` 期间重启 | 原输出和恢复上下文仍在；不重新 dispatch；Monitor 例外：标 `recovery_failed`，等下一轮巡检。 |
| P3 | `confirm` | 使用原输出；后续落库、输入和路由与未暂停时一致。 |
| P4 | `override` | reviewer 改判走现有新路由；另一个非 reviewer mode 验证最终输出进入下游。 |
| P5 | 非法请求、两个并发 resume、重复 resume | 分别返回 422/409；只有一个 decision；审计完整，流程只恢复一次。 |
| P6 | `resuming` 后、业务写入前崩溃 | 使用原 decision 恢复；不重新 dispatch，不允许覆盖 decision。 |
| P7 | 业务写入后、下一 checkpoint 前崩溃 | 重入不重复业务记录，不重复路由推进；即使暂停记录已 done 也可安全收尾。 |
| R0 | 两个功能开关均默认关闭 | 现有 `make test` 和 graph smoke 行为不变。 |
| R1 | 存在等待项时关闭功能或回滚 | 不删除记录；按设计恢复或人工 replay，不自动跑飞。 |
| X1 | DeepSeek/Codex 各用一个黑盒 fake adapter | 外层行为一致，不调用或依赖其内部 checkpoint API。 |

演示覆盖注记（2026-12-07）：C1/C2 的编排层侧语义（不重跑已完成步骤、原键重入）已由 D2 真库演示实证
（FakeGateway、无 MQ）；Agent 侧缓存重发与死账重执行由 D1 真 MQ 演示实证。两个演示互补，
不替代本表单测全矩阵（如 C5 竞态、P 系暂停用例仍待实现后覆盖）。

单测覆盖注记（2026-12-07）：C1（步骤间重启零重跑）、C3（无 checkpoint 标 recovery_failed）、
R0（默认关闭 no-op）已由 `orchestrator/tests/test_resume_on_start.py` 覆盖（MemorySaver + FakeDB，
4 条，RED 4 failed → GREEN 4/4，全量 564 passed）；C3 的版本不兼容分支已实现但未单测，
C2 编排层侧、C5 竞态仍待补。A3 扫描全链路（读真台账→判状态→查真 checkpoint→分流）
另由 D3 真 PG 批量恢复演示实证（专用库 ci_triage_d3，扫 3 救 2 标 1，RED 8/14 → GREEN 14/14，
进度文档 §15）。

## 14. 完成标准

- 上述用例全部通过，默认配置下现有测试保持通过。
- C2 证明 Agent 不重复执行；P6/P7 证明业务记录和路由不重复。
- 人工决定审计完整，并完成“开启 → 暂停 → 重启 → 恢复 → 关闭/回滚”的端到端验证。

## 15. 建议评审重点

1. 是否接受 at-least-once 命令与事件语义，以及业务幂等改造范围。
2. 是否接受“持久化暂停记录”而非本阶段拆 `_step` 使用原生 `interrupt`。
3. `waiting/resuming/done` 的崩溃恢复语义是否完整，尤其是 `done` 后重入。
4. 默认关闭、逐 mode 灰度及回滚前排空等待项是否可执行。
5. 无权限系统和 subagent 内部不暂停，是否明确作为 MVP 边界接受。

## 16. 上游对齐清单（本地已验证，对齐后合入）

A1 要改的几个文件，最近正被 develop 团队频繁修改（任务编号换代、工作流编译器、消息信封升级、
队列拆分，见 git 提交记录）。现在合入很容易和对方下一次合入撞车。所以把“要改什么、为什么改、
契约调整”逐条写清楚；本地实验只在 sub_feature 分支（不 commit 不 push），谈拢之前不合入。

| # | 要改什么 | 为什么改 | 契约调整 |
|---|---|---|---|
| U1 | 给 Agent 的防重复账本（msg_dedup 表）加一列“结果内容” | 账本现在只记“这条命令处理过”，不存处理结果。编排层重启后重发同一条命令，Agent 想把上次的结果再交一遍，却拿不出东西——得先存下来。 | 这张表的建表脚本在 Agent 侧和编排层侧各写了一份；加列必须两边一起改，不能我们单方面定。 |
| U2 | 把加列写成一份新的数据库升级脚本（编号 002） | 改数据库必须走升级脚本：不动旧数据、重复执行不报错。Agent 侧目前只有 001 号脚本，需要新编号。 | 已核实：编排层侧 002 已被占用（002_nodes_config，已编到 007），Agent 侧 002 尚空；两侧编号要不要对齐需先约定。 |
| U3 | 给数据库访问层（db.py）加“存结果”“取结果”方法 | 光加列不够，代码要有写入和读取的入口；保证“先把结果存进账本，再发消息”，崩溃时结果不丢。 | 团队约定“Agent 只能写证据表和防重复账本”，多写结果内容需管约定的人点头。另已核实：db.py 属共享层（orchestrator 为真源、两侧字节一致，契约测试强制），改动必然同时落到编排层副本，撞车面比预想大。 |
| U4 | 把 Agent 里两处“见到重复命令→只确认收货”改成“先把上次结果重发一遍，再确认收货” | 这是 C2 要修的核心 bug：编排层重启后重发命令，Agent 只确认收货不交结果，编排层永远等不到，任务卡死。 | 这段代码刚被对方改过（任务编号升级）；动手前必须先同步到对方最新版本，否则撞车。 |
| U5 | 约定“重发的结果到达时，编排层已判超时”该怎么处理 | 编排层等不到结果会判超时并安排重试；这时迟到的旧结果既不能丢，也不能当成新结果用（会打乱重试）。 | 已核实：现有代码把迟到结果只标 late（仅 dispatched/timeout/failed 可改），重发的成功结果不会复活已超时 attempt；重发走哪条路要和定超时/重试规则的一方（B 组契约）对齐。 |
| U6 | 处理“命令过期检查排在重复检查前面”的顺序问题 | 每条命令有保质期（默认 15 分钟，仅信封缺字段时才兜底 30 秒）。重启后重投的旧命令可能已过期，现代码见过期就直接回“已过期”，走不到“取缓存结果重发”那步（测试已证实），恢复流程还是拿不到结果。 | 要么重复检查提前，要么重投时刷新时间戳；选哪种需对齐。 |
| U7 | 给“账本有记录、但结果没存、进程也没在跑”的死账一条出路：允许重做这条命令 | Agent 干到一半自己崩了会留下这种死账；不给出路，这条命令永远只被确认收货，任务卡死。重做可能产生重复业务记录，靠“同一步只写一条”的业务防重复（A2）吸收。 | 业务防重复是 A2 的活，还没做；需对方确认各业务写入点能防住重复。 |
| U8 | 后续两项：编排层内核加“暂停出口”（B2）；业务写入防重复（A2） | 暂停时执行者必须“存进度下班”，否则 4 个并发名额被等人的任务占满，新任务进不来；崩溃恢复重跑时业务记录不能写两遍。 | 这两项改的是编排层核心文件（graph.py 和各业务写入点），撞车面更大；A3/A4 开工前同样要先谈。 |
| U9 | 修“编排层重投会把台账行打回未完成，Agent 兜底却只认已完成行”的时序冲突 | 编排层重投命令前会把 stage_runs 该行状态重置回 dispatched（stage_run_open 的 upsert）；而 U4 的兜底路径（从台账取结果重建）只查 done 行。真实时序是编排层先重置、Agent 后收到重复命令——兜底永远查不到，迁移前旧数据会重执行。**已真库实锤**（D1 S4：done 行被重置后兜底落空、旧数据重执行，进度文档 §11）。 | stage_runs 是两边共用的表：要么重投时不重置 done 行的状态，要么兜底查询不看状态只看 output 是否存在；改哪边需与 develop 对齐。 |
| U10 | 定“重启后旧命令被 RabbitMQ 抢先重递”的竞态语义与重发信封口径 | 编排层等结果的配对表（Future）是纯内存的，重启即清空。broker 可能先于编排层重投把旧命令重递给 Agent，重发的 result 到达时无人在等，被标 late 丢弃；靠“编排层重投→Agent 再重发”吸收。测试 C5 覆盖此竞态。**告警路径已真库实锤**（D1-UI：result_without_pending ×2；注入路径不登记 pending，首发与重发均触发，进度文档 §12）；重启竞态本身仍由 C5 单测覆盖。 | 重发的 result 用原信封还是新建信封（时间戳影响 late 判定与审计追溯）需定一个口径，写进 B 组契约；late 标记不得复活已判超时的 attempt（现有语义保持）。 |

本地测试证据（sub_feature/zx_checkpointing_and_review-pauses，未 commit）：`agents/tests/test_runtime_dedup_replay.py`
7 条覆盖 §5.3 三态 + C4 + U6，RED 5 failed/2 passed → GREEN 7/7；U1-U7 逐条核验结论与命令输出见 `docs/superpowers/progress/2026-12-04-c2-progress.md`。
真库演示证据（2026-12-07，同文档 §11/§12）：命令行五场景 7/7 PASS（`scripts/demo_d1_dedup_replay.py`）；
UI `/ops` 页同键两遍注入复现重发不重执行。**U9、U10 均已真库实锤**（S4 死账重执行、result_without_pending 告警），可作对齐材料。
C1 checkpoint 崩溃续跑真库演示（同文档 §13）：RED（不续跑）5/11 → GREEN（续跑）11/11 PASS
（`scripts/demo_d2_checkpoint_resume.py`，只需 dev PG）：已完成工序零重跑、台账不翻倍。
生产入口已最小实现（A3，2026-12-07）：`resume_on_start` 默认关闭，开启后 app 启动时
`resume_incomplete()` 扫描非终态 task 续跑；单测 C1/C3/R0 见 `orchestrator/tests/test_resume_on_start.py`，
实现记录见进度文档 §14。合入仍需先过 U8 对齐。
D3 真 PG 批量恢复演示（A3 实证，同文档 §15）：RED（开关关）8/14 → GREEN（开关开）14/14 PASS
（`scripts/demo_d3_batch_recovery.py`，专用隔离库 ci_triage_d3，护栏拒碰共享台账）：
两条断点不同的崩溃任务各自续跑零重跑、孤儿任务标 recovery_failed 零调用，
扫描分流恰为扫 3 救 2 标 1。checkpoint 最小闭环全部有实证：A1（D1）→原生续跑（D2）→生产入口（D3）。

对齐方式：拿这份清单和 develop 团队逐条确认；确认后把结论写回本节，先 rebase 最新 develop 再合入本地改动（测试与实现已就绪）。
