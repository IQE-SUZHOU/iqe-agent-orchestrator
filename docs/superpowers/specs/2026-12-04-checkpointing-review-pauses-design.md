# C2 设计：Checkpointing + Review Pauses

## 0. 使用场景、实际收益与需求边界（2026-12-08 补）

本节面向沟通日，先讲清楚“给谁用、解决什么事、做到哪为止”，技术设计从 §1 开始。
带 **?** 的条目尚未确认，需要在沟通时定下来。

### 0.1 使用场景

| # | 场景 | 改造前 | 改造后 | 已有验证 |
|---|---|---|---|---|
| UC1 | 服务发版或崩溃后，有任务做到一半 | 任务停在“进行中”，只能人工整单重跑；已完成工序重复执行，业务记录重复 | 服务启动时自动清点未完成任务：有进度记录的从断点续跑，没有的标 `recovery_failed` 交人工 | D2 11/11；D3 14/14（扫 3 救 2 标 1） |
| UC2 | 同一条指令被送达两次（重启后补发、消息队列重投） | 执行方只回复“收到过”，不返回结果，任务一直等到超时 | 执行方保留上次结果并交回，不重复执行 | D1 7/7（真实消息队列 + 真实数据库） |
| UC3 | 关键工序（如修复方案、闸门判定）希望先由人看一眼 | 人只能事后查看；要干预只能整单重跑 | 给该任务的该道工序设检查岗，任务停下等待 | D4 15/15 |
| UC4 | 人工不同意系统的判定 | 只能重跑整条任务 | 人工改判，系统按改判后的结果重新安排后续工序，已完成工序不重做 | D4 场景 B（改判后走返工路线） |
| UC5 | 等待人工审核期间服务重启 | 没有“等待审核”状态 | 审核现场保留，服务恢复后仍停在等待，不自动继续 | D5 10/10 |
| UC6 | 巡检汇总流程也希望停下来等人确认 | — | **不在本次范围**（巡检汇总不经过任务流程，没有进度记录可停） | **?** 是否需要待确认 |

### 0.2 实际收益

已有实测数字（均为开发环境、真实数据库上的演练结果）：

- 续跑时已完成工序重复执行 **0 次**，修复 / 验证 / 闸门等业务记录重复 **0 条**（D2、D3、D4、D5）。
- 服务重启后无需人工逐条找回任务：D3 一次启动处理 3 条中断任务，2 条自动续跑完成，1 条正确标记为恢复失败。
- 人工改判只需重做受影响的后续工序，不再整单重跑（D4 场景 B）。

目前不能量化或不能确认的部分：

- **?** 能节省多少人工处理时间：当前是 Mock 演示系统，没有线上的故障率和任务中断次数数据。
- **?** 接入真实业务系统后的效果：除 D1 外，演练中的执行方是内置的模拟程序。
- **?** 业务方自行开发的执行程序是否遵循“保留结果、重复指令交回结果”的约定；不遵循时 UC2 不成立。
- **?** 收益从何时开始产生：两项功能均默认关闭且未合入 develop，合入并开启开关后才生效。
- **?** 人工审核的平均等待时长及其对交付时间的影响：目前没有统计。

### 0.3 需求边界

**包含（已实现并有验证）**

- 断点续跑：进度记录、重复指令不重复执行、服务启动时自动找回未完成任务。
- 人工检查岗：对任意任务的任意工序设置检查岗；人工确认或改判；每次决定留有记录；等待期间服务重启不丢失。
- 两个功能开关默认关闭，关闭时现有行为不变。

**不包含（本次明确不做）**

- 页面改造、权限与登录、通知。
- 多实例部署、巡检汇总流程的暂停。
- 人工整单重跑时的通用防重复写入。
- 对执行方对外操作（如真实调用 Jenkins、建单系统）保证只发生一次。
- 执行程序内部（例如一次模型调用中途）的暂停与恢复。

**待确认（?）**

- **?** 检查岗的使用者是谁、哪些工序默认需要人工审核。
- **?** 谁有权确认和改判，审核人身份如何核实（目前只记录一个名字）。
- **?** 任务停下后如何通知到人（目前只有日志和查询接口）。
- **?** 页面改造的范围和排期。
- **?** 两个开关在什么环境、按什么顺序开启；回滚前如何处理等待审核的任务。
- **?** 真实消息队列下的全链路演练，以及进程被强制终止、断电等情况的演练（目前重启为模拟方式）。
- **?** 与 develop 团队的 10 项协作约定（§16 的 U1–U10）。
- **?** 外部等待状态（`waiting_external`）在启动恢复中如何处理（现有实现排除该状态，属与规格的偏差）。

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
与规格的一处偏差：`waiting_external` 也被排除在扫描外（设计内等待而非中断，重启不应重发外部工单）。
更新（2026-12-07 review-pauses 实现）：`waiting_review` 也**排除**在扫描外（`_SCAN_EXCLUDE`）——
暂停态在 checkpoint 里，只有人工 `resume_review` 才应驱动它；扫描绝不把等人审的任务当崩溃任务瞎续跑
（D5 实证：重启后 scanned=0、新网关零调用）。原「纳入扫描但只继续等待」的要求由该语义取代。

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

实现决议（2026-12-07，feature/zx_review-pauses 已实现）：采用 LangGraph 原生
`interrupt()` / `Command(resume=…)` + **per-task API 断点**，取代初稿的 nodes.json
per-mode 配置与自研 waiting 出口。两张表（review_breakpoints / review_pauses）只做
断点配置、业务索引、审计与并发 409；暂停现场全部在原生 checkpoint。取舍反转见 §9。

### 6.1 覆盖范围与触发条件

任意任务的任意计划步骤都可通过 API 下断点（`POST /api/review-breakpoints`，per-task
粒度，覆盖全部 12 个 mode，不再按 nodes.json `dispatch.review_pause` 逐 mode 配置）；
全局开关 `REVIEW_PAUSES_ENABLED` 默认 False（R0 零变化）。Monitor scan 流程**移出
MVP**（不走图、无 checkpoint，见 §6.2 末注记）。

只有 Agent 返回 `ok` 且契约校验通过后才可能暂停；`retryable`、`timeout`、失败输出和
契约漂移仍走现有重试或 blocked 路径，不进入人工复核。断点在任务运行期随时可设/可删
（API 合法窗口见 §7.1）；已完成步骤不可设断点（409）。

### 6.2 正常流程

1. API 下断点：`review_breakpoints` upsert（同一步重复下断点幂等）。
2. `_step` 在 Agent ok 后、`_store_artifacts` 业务写入前，若开关开且重入守卫命中：
   先 `create_pause` 落原输出（唯一键幂等，重入不覆盖已有 decision），再调原生
   `interrupt(payload)`；payload 含 `pause_id / task_id / step_id / agent_output / verb`。
3. interrupt 使本轮图执行自然结束：checkpoint 落库，`_run` 检测 `__interrupt__` 键，
   task 置 `waiting_review`（不落终态、不发完成事件、不落业务产物、不推进路由），
   Semaphore 释放——B2「存进度下班」由原生出口现成提供。
4. 人工通过列表 API 查看原输出，提交 `confirm` 或 `override`。
5. API 校验（override output 过 mode 契约**硬校验**）→ `claim_pause` 原子条件更新
   waiting→resuming、decision 落库不可变 → `engine.resume_review`。
6. `resume_review` 用 `Command(resume=decision)` 调同一 thread `task_id#gen`：中断节点
   **从头重执行**（原生语义），dispatch 重发同幂等键，真 MQ 下由 A1 缓存重发吸收；
   重入守卫保证 waiting/resuming 的暂停记录仍进 interrupt 接收 decision（断点已删也不丢）。
7. override 分支只替换 output；verb/route 仍由 `node_reg.resolve_verb` + `_route_for` 计算。
8. 业务写入与 `_persist` 完成后 `finish_pause` 置 `done`；后续路由按现有规则。

B2 决议（存进度下班，已拍板）实现注记：初稿担心原地等待会冻结 MAX_INFLIGHT_TASKS=4、
且 `_finalize` 没有「暂停≠终止」出口；原生 interrupt 恰好提供该出口——`ainvoke` 遇
interrupt 直接返回（带 `__interrupt__` 键，不经 finalize），信号量自然释放。
自研 waiting 出口（原 A4 内核手术）不再需要。

Monitor 特殊点（**移出 MVP**）：scan 流程是纯内存汇总，不走图、无 checkpoint，启动恢复
接不回 scan；per-task 断点天然只覆盖 task 图路径。Monitor 暂停留作后续演进
（初稿的 resume_context 方案见 git 历史）。

### 6.3 暂停状态机

| 状态 | 含义 | 人工 resume | 进程重启后的行为 |
|---|---|---|---|
| `waiting` | 尚无人工决定，Agent 原输出已保存（暂停现场在 checkpoint）。 | 允许。 | A3 扫描排除 `waiting_review`，不自动续跑；只有人工 resume 才续（D5 实证）。 |
| `resuming` | decision 已保存，worker 可以消费。 | 不同 decision 返回 409；**同 decision 重试**且 task 仍 waiting_review、worker 空闲 → 202 幂等重投递（终审修复，覆盖 claim 后投递中断/崩溃窗口）。 | 重入守卫仍进 interrupt，用同一 decision 幂等恢复；同 decision 重试 API 即可驱动，不依赖启动扫描。 |
| `done` | 本次业务写入已完成，图可能尚未写下一 checkpoint。 | 返回 409。 | done+override 崩溃重入（P7）直接复用已落库 decision 收尾，不再暂停、不改 decision、不重跑 Agent。 |

`done` 只表示暂停记录对应的业务处理完成，不代表后续 checkpoint 一定已落盘。
因此，即使记录已是 `done`，节点重入仍必须能使用保存的 decision 安全完成图状态提交。

### 6.4 并发与崩溃规则

- 暂停记录唯一键 `(task_id, gen, step_id, attempt)`；`pause_id = f"{task_id}#{gen}:{step_id}:{attempt}"`
  确定性键（URL 路径中 `#` 必须 percent-encode 为 `%23`）。
- resume 使用 `WHERE status='waiting'` 条件更新（`claim_pause`），只有一个并发请求能进入
  `resuming`；decision 写入后不可变。
- **重入守卫**：断点存在 OR 暂停记录 waiting/resuming → 仍进 interrupt。只看断点会在
  断点删除后把 `Command(resume)` 的 decision 丢弃（LangGraph 语义，探针实证）。
- 业务落库后、checkpoint 前崩溃时，可按原 decision 重入；重复写入由业务幂等键吸收
  （A2：remediations/verifications 为 per-task upsert，D4 实证回炉不翻倍）。
- 启动扫描与 API 唤醒经同一 worker 注册入口（`resume_review` 复用 workers 单飞，
  busy → RuntimeError → API 409），避免两个 worker 同时推进同一 gen。

### 6.5 持久化数据

两张表（迁移 008，增量），不改变 Agent command/result envelope：

**review_breakpoints（断点配置）**：主键 `(task_id, step_id)` + `created_by / created_at`。
重复下断点幂等（upsert do nothing）；开关关闭时表有行也绝不暂停（守卫在 cfg 短路）。

**review_pauses（暂停记录 / 审计 / 并发仲裁）**：

| 字段组 | 内容与用途 |
|---|---|
| 身份 | `pause_id`（确定性键）+ 唯一键 `(task_id, gen, step_id, attempt)` + `mode`。 |
| 原结果 | `agent_output` 保存 Agent 原输出，确认和覆盖都不得改写它。 |
| 状态 | `status(waiting/resuming/done) / created_at / decided_at`。 |
| 人工决定 | `decision` 保存 `action / output(仅 override) / actor / reason`。 |

初稿的 `resume_context`（thread/cursor/nodes_version）**不再需要**——恢复上下文全部由
原生 checkpoint（thread `task_id#gen`）承担，这是原生方案的直接收益。

`actor` 只是调用方提交的审计标签，不代表经过认证的身份；无权限系统是 MVP 已接受的风险。

## 7. API 语义

实现注记（2026-12-07，app.py 已实现，状态码矩阵与 curl 范式见 `app.md`「评审暂停 API」节）：共 5 端点。

| 端点 | 成功 | 失败 |
|---|---|---|
| `POST /api/review-breakpoints` `{task_id, step_id}` | 201 | task 不存在 404；task 处于终态/不再自动推进（词表与 `_SCAN_EXCLUDE` 一致）409；step 不在 `progress.plan_steps` 422；step 已在 `progress.completed` 409 |
| `GET /api/review-breakpoints?task_id=` | 200 列表 | — |
| `DELETE /api/review-breakpoints/{task_id}/{step_id}` | 200 | 不存在 404 |
| `GET /api/review-pauses?status=&limit=` | 200 列表（含 agent_output） | — |
| `POST /api/review-pauses/{pause_id}/resume` `{action, output?, actor, reason?}` | 202 `{status:"resuming"}`（waiting 首次 claim；或 resuming 同 decision 重试的幂等重投递） | pause 不存在 404；action/actor 非法、override 缺 output 或过不了 mode 契约硬校验 422；非 waiting 或 claim 竞态失败、resuming 不同 decision、task 非 waiting_review、worker busy 409 |

`pause_id` 含 `#`，URL 路径中必须 percent-encode 为 `%23`。resume 端点顺序：校验 →
`claim_pause`（原子，decision 落库）→ `engine.resume_review` → 202。override output 在 API 层
直接 `jsonschema.validate` + `validate_stage_contract` **硬校验**（`TaskEngine._check_output`
是软校验只告警，不能当门口——实现裁决，见进度文档 §17）。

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
| 当前为 `resuming/done`，或并发请求未获胜 | `409` | 不覆盖原 decision。例外：`resuming` 且请求与已落库 decision 完全一致、task 仍 waiting_review、worker 空闲 → `202` 幂等重投递（§6.3，终审修复）。 |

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

实现反转（2026-12-07，feature/zx_review-pauses）：MVP 最终采用**原生 interrupt + per-task
API 断点**。初稿选自研 waiting 出口是担心与 develop 撞车；复盘探针（P1-P4，见实现计划
「背景」）证实 A1 已就绪、原生语义可用后取舍反转：waiting 出口现成、不拆 `_step`
（重入重发 dispatch 由 A1 缓存吸收），撞车面反而更小。

| 方案 | 优点 | 结论 |
|---|---|---|
| LangGraph 原生 `interrupt` + per-task API 断点（**本方案，已实现**） | 图内暂停语义标准；`ainvoke` 遇 interrupt 直接返回（不经 finalize），信号量自然释放，B2 的 waiting 出口现成；`Command(resume=值)` 与 confirm/override 语义对口；暂停现场全在 checkpoint，无需自研 resume_context。 | 恢复时节点从头重执行，interrupt 之前的 dispatch 重发同幂等键，由 A1 缓存吸收（D4 实证：暂停步重发恰 +1、前序零重跑）；跨任务列表/审计索引与并发 409 仍由 `review_pauses` 表承担（照建）。 |
| 持久化暂停记录 + 自研 waiting 出口（初稿，未采用） | 不拆分现有五节点内核。 | 需自研 A4 waiting 出口、worker 唤醒与 resume_context；探针证实原生出口免费提供这些，自研不再需要。重入守卫两条路都逃不开（原生语义：恢复时中断节点从头重执行）。 |
| 只保留 replay | 实现最少。 | 会重跑已完成步骤，不能满足崩溃续跑。 |

两方案的对等比较：A1（Agent 结果缓存）、A2（业务幂等）、启动扫描、列表/审计 API 的工作量
**完全相同**；差异只在暂停状态放哪——原生方案省 A4 且不拆节点（重投靠 A1 吸收），
初稿不拆节点但自研 waiting 出口与唤醒。A1 就绪后原生方案撞车面更小，故反转。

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
| 图内暂停/恢复 | **原生** `interrupt` + `Command(resume)`（**MVP 已采用**，2026-12-07 反转） | 暂停现场在 checkpoint；重入重发由 A1 缓存吸收；取舍见上表。 |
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
  实现注记（2026-12-07 终审修复）：开关只门控新断点命中；存量 pause 的重入守卫与
  done+override 复用分支不受开关影响（`test_r1_flag_off_existing_pause_honors_decision`）。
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

Review-pauses 覆盖注记（2026-12-07，feature/zx_review-pauses，16 条新测试均 RED→GREEN，
全量 `make test` **652 passed / 49 deselected**（636 基线 + 16）零回归）：
`orchestrator/tests/test_review_pauses.py`（MemorySaver + ReviewFakeDB + FakeGateway；
API 测试用 httpx ASGITransport，同 loop 收尾后台 worker）。

| 规格用例 | 新测试 / 实证 | 备注 |
|---|---|---|
| P1 | `test_rp1_breakpoint_pauses_before_business_write` | 单步实证：waiting_review、业务写入零、下游 dispatch 零、信号量释放、pause 行 waiting 且原输出非空。12 mode 参数化遍历未做——per-task 断点守卫在 `_step` 通用位置，mode 无关；Monitor 移出 MVP。 |
| P2 | `test_rp4_restart_skips_waiting_and_resumes` + D5 | 新引擎重启 scanned=0（waiting_review 排除）、不放行绝不自动跑；D5 真 PG（ci_triage_d5）GREEN 10/10 rc=0，RED（--no-resume）5/9 rc=1。 |
| P3 | `test_rp2_confirm_resumes_from_breakpoint` + D4 | confirm 用原输出、前序零重跑、暂停步重发恰 +1、台账不翻倍；D4 真 PG（ci_triage_d4）GREEN 15/15 rc=0，RED（无断点对照）4/15 rc=1。 |
| P4 | `test_rp3_override_reroutes` + D4 场景 B | reviewer override 成 rework → 走现有 on.rework 路由；非 reviewer mode 的 override 输出进下游未单独单测。 |
| P5 | `test_api_resume_invalid_422` / `test_api_resume_concurrent_409` / `test_api_resume_unknown_404` / `test_api_breakpoint_lifecycle` | 422/409/404 全覆盖；两次并发 claim 只赢一次、decision 不覆盖；worker busy 409；断点生命周期 201/404/409/422 四态。 |
| P6 | 重入守卫（waiting/resuming 仍进 interrupt，graph.py）+ `test_api_resume_resuming_same_decision_redelivers` / `test_api_resume_resuming_busy_same_decision_409`（终审修复） | claim 后投递中断/崩溃：同 decision 重试 → 202 幂等重投递收尾；不同 decision/busy → 409。 |
| P7 | done+override 崩溃重入复用已落库 decision（graph.py 守卫分支） | D4 实证回炉台账不翻倍（A2 per-task upsert 吸收）；done 重入的独立单测未写。 |
| R0 | `test_r0_review_pauses_default_off` / `test_r0_flag_off_breakpoint_ignored` | 默认关；断点表有行但开关关 → 零变化。 |
| R1 | `test_r1_flag_off_existing_pause_honors_decision`（终审修复） | 中途关开关：存量 resuming 的 override 仍生效、pause done，不静默丢弃（§11）。 |
| RP5/RP6（计划新增） | `test_rp5_retry_then_pause_resumes` / `test_rp6_two_breakpoints_pause_twice` | 重试成功后暂停（attempt>1），续跑从 attempt1 重放到原 attempt 不产生 attempt3；一条任务两个断点暂停两次，不是一放到底。 |

D4/D5 证据归档 `.run/demo-d4-dump/`、`.run/demo-d5-dump/`（log + evidence + key-events，照 D3 规范）；
复盘与诚实边界见进度文档 §17。

## 14. 完成标准

- 上述用例全部通过，默认配置下现有测试保持通过。
- C2 证明 Agent 不重复执行；P6/P7 证明业务记录和路由不重复。
- 人工决定审计完整，并完成“开启 → 暂停 → 重启 → 恢复 → 关闭/回滚”的端到端验证。

## 15. 建议评审重点

1. 是否接受 at-least-once 命令与事件语义，以及业务幂等改造范围。
2. 暂停方案已反转为原生 interrupt + per-task 断点（2026-12-07，见 §9）；确认接受重入重发 dispatch 由 A1 缓存吸收的语义。
3. `waiting/resuming/done` 的崩溃恢复语义是否完整，尤其是 `done` 后重入。
4. 默认关闭、逐 mode 灰度及回滚前排空等待项是否可执行。
5. 无权限系统和 subagent 内部不暂停，是否明确作为 MVP 边界接受。

## 16. 上游对齐清单（本地已验证，对齐后合入）

A1 要改的几个文件，最近正被 develop 团队频繁修改（任务编号换代、工作流编译器、消息信封升级、
队列拆分，见 git 提交记录）。现在合入很容易和对方下一次合入撞车。所以把“要改什么、为什么改、
契约调整”逐条写清楚；本地实验只在 sub_feature 分支（不 commit 不 push），谈拢之前不合入。

> **状态更新（2026-12-08）**：上面这句「不 commit 不 push」已由用户解除。原型代码已脱敏推送到
> `feature/zx_checkpointing`（2b5579d）与 `feature/zx_review-pauses`（5eaeb57，前者超集），
> 两个分支各带一份入口文档 `docs/features/{checkpointing,review-pauses}.md`（旁路 md 不入库）。
> 当前实现状态、实践发现的问题、待办与 develop 冲突分析见 **§17–§21**；U1–U10 本表仍是对齐主清单，未结论。

| # | 要改什么 | 为什么改 | 契约调整 |
|---|---|---|---|
| U1 | 给 Agent 的防重复账本（msg_dedup 表）加一列“结果内容” | 账本现在只记“这条命令处理过”，不存处理结果。编排层重启后重发同一条命令，Agent 想把上次的结果再交一遍，却拿不出东西——得先存下来。 | 这张表的建表脚本在 Agent 侧和编排层侧各写了一份；加列必须两边一起改，不能我们单方面定。 |
| U2 | 把加列写成一份新的数据库升级脚本（编号 002） | 改数据库必须走升级脚本：不动旧数据、重复执行不报错。Agent 侧目前只有 001 号脚本，需要新编号。 | 已核实：编排层侧 002 已被占用（002_nodes_config，已编到 007），Agent 侧 002 尚空；两侧编号要不要对齐需先约定。 |
| U3 | 给数据库访问层（db.py）加“存结果”“取结果”方法 | 光加列不够，代码要有写入和读取的入口；保证“先把结果存进账本，再发消息”，崩溃时结果不丢。 | 团队约定“Agent 只能写证据表和防重复账本”，多写结果内容需管约定的人点头。另已核实：db.py 属共享层（orchestrator 为真源、两侧字节一致，契约测试强制），改动必然同时落到编排层副本，撞车面比预想大。 |
| U4 | 把 Agent 里两处“见到重复命令→只确认收货”改成“先把上次结果重发一遍，再确认收货” | 这是 C2 要修的核心 bug：编排层重启后重发命令，Agent 只确认收货不交结果，编排层永远等不到，任务卡死。 | 这段代码刚被对方改过（任务编号升级）；动手前必须先同步到对方最新版本，否则撞车。 |
| U5 | 约定“重发的结果到达时，编排层已判超时”该怎么处理 | 编排层等不到结果会判超时并安排重试；这时迟到的旧结果既不能丢，也不能当成新结果用（会打乱重试）。 | 已核实：现有代码把迟到结果只标 late（仅 dispatched/timeout/failed 可改），重发的成功结果不会复活已超时 attempt；重发走哪条路要和定超时/重试规则的一方（B 组契约）对齐。 |
| U6 | 处理“命令过期检查排在重复检查前面”的顺序问题 | 每条命令有保质期（默认 15 分钟，仅信封缺字段时才兜底 30 秒）。重启后重投的旧命令可能已过期，现代码见过期就直接回“已过期”，走不到“取缓存结果重发”那步（测试已证实），恢复流程还是拿不到结果。 | 要么重复检查提前，要么重投时刷新时间戳；选哪种需对齐。 |
| U7 | 给“账本有记录、但结果没存、进程也没在跑”的死账一条出路：允许重做这条命令 | Agent 干到一半自己崩了会留下这种死账；不给出路，这条命令永远只被确认收货，任务卡死。重做可能产生重复业务记录，靠“同一步只写一条”的业务防重复（A2）吸收。 | 业务防重复是 A2 的活，还没做；需对方确认各业务写入点能防住重复。 |
| U8 | 后续两项：编排层内核加“暂停出口”（B2）；业务写入防重复（A2） | 暂停时执行者必须“存进度下班”，否则 4 个并发名额被等人的任务占满，新任务进不来；崩溃恢复重跑时业务记录不能写两遍。 | 更新（2026-12-07）：B2 waiting 出口由原生 interrupt **消解**（已实现，D4/D5 实证，无需内核手术）；A2 业务防重复仍未做（现有 per-task upsert 部分吸收，replay 新 attempt 路径仍需 A2）。 |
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

## 17. 实现状态总览（2026-12-08，两个原型分支均已完成）

| 能力 | 状态 | 开关（均默认关） | 入口 | 实证 |
|---|---|---|---|---|
| A1 Agent 结果缓存 | 完成 | 无（始终生效） | Agent 迁移 `002_result_cache.sql`；`db.remember_result` / `cached_result`；`runtime.py` 重复命令先重发缓存结果再 ack | D1 命令行 7/7 |
| 原生 checkpoint 续跑 | 完成 | 无 | `TaskEngine._run(resume=True)` → `ainvoke(None, 同 thread_id)` | D2 5/11 → 11/11 |
| A3 启动恢复扫描 | 完成 | `RESUME_ON_START` | app 启动 `resume_incomplete()` | D3 8/14 → 14/14（扫 3 救 2 标 1） |
| 评审暂停 + 人工决定 | 完成 | `REVIEW_PAUSES_ENABLED` | `_step` 暂停点、`resume_review`、迁移 `008_review_pauses.sql`、5 个 HTTP 端点（§7） | 16 条单测；D4 4/15 → 15/15；D5 10/10 |
| Monitor scan 暂停 | 未做（移出 MVP） | — | — | 见 §6.2 末注记 |
| 通用业务写入防重复（A2） | **未做** | — | — | 见 §19 R3 |

- 全量回归：`make test` 652 passed / 49 deselected；`make lint`、`make gen-check`、`make selfcheck`（143）通过。
- 演示全部走真 dev PG（D3/D4/D5 用专用库 + DSN 护栏），但 Agent 侧仍是 FakeGateway 进程内网关，**未在真 RabbitMQ 链路上跑 D4/D5**。
- 分支位置：`develop` = 193df92；`feature/zx_checkpointing` = 2b5579d（基点 6be4a30）；
  `feature/zx_review-pauses` = 5eaeb57（已含 develop 193df92）。
- 门禁两项未过，均非本特性新增（证据 `.run/c2-review-pauses-dashboard/gates/`，本地）：
  `make api-audit` 46 条待办，其中本特性 5 条 UNDOC（端点未登记文档），其余为 develop 侧存量；
  `make typecheck` 126 错 / 23 文件，改动文件内 61 条全部落在存量行，**新增行 0 错**。

## 18. 实践中发现的问题（原型阶段已处理或有明确结论）

| # | 现象 | 结论 / 处理 | 证据 |
|---|---|---|---|
| F1 | 初稿担心暂停会占住并发名额（MAX_INFLIGHT=4），需给内核加「暂停出口」 | 不需要。原生 interrupt 让 `ainvoke` 立即返回，信号量自然释放 | 探针 P1；D4 |
| F2 | 续跑时中断节点整节点重执行，dispatch **必然重发** | review-pauses 硬依赖 A1 结果缓存；两个分支必须按顺序合入 | 探针 P4；D4「重发恰 +1、台账不翻倍」 |
| F3 | decision 落库后、续跑前进程崩溃，暂停停在 `resuming` | 同 decision 重试返回 202 并幂等重投；不同 decision 409 | `test_api_resume_resuming_same_decision_redelivers` |
| F4 | 运行中关掉开关会不会丢已提交的决定 | 不会。开关只管「是否命中新断点」，存量暂停仍按已落库 decision 续跑 | `test_r1_flag_off_existing_pause_honors_decision` |
| F5 | 重试成功后才暂停的步骤，续跑会不会从头再来 | 不会。pause_id 含 attempt，续跑按缓存重放走到原 attempt | `test_rp5_retry_then_pause_resumes` |
| F6 | 一条任务两个断点会不会一放到底 | 不会，每到一个断点暂停一次 | `test_rp6_two_breakpoints_pause_twice` |
| F7 | override 的 output 校验有两套口径 | **未解决**：API 层硬校验（jsonschema + 单 mode 契约），图内 `_check_output` 为软校验 | §19 R4 |
| F8 | 前端不认识 `waiting_review` | **未解决**：状态词表无此值、任务列表无筛选、任务详情页的 replay 按钮对暂停任务可误点（开新 gen，旧暂停成孤儿） | §19 R1 |
| F9 | 暂停后没有任何提醒 | **未解决**：只有日志事件 `review_paused`，需轮询 `GET /api/review-pauses` | §19 R2 |
| F10 | 使用上的小坑 | 暂停中不能给后续步骤加断点（409）；`actor` 是自由字符串、无认证；`pause_id` 含 `#`，URL 中须写成 `%23` | §19 R5/R6 |
| F11 | 「重启」的实证强度 | D5 用新引擎实例模拟重启；Agent 调用在飞时被 kill -9、多副本均未演练（仅单测覆盖） | §19 Q5 |
| F12 | 真队列下的迟到结果 | broker 抢先重递、结果迟到被标 late 的路径只在 D1 和单测里实证，续跑链路未接真 MQ | U10；§19 Q5 |

## 19. 待办（按优先级，负责人待沟通日确定）

**P0：合入 develop 前必须完成**

| # | 类型 | 内容 | 依赖 |
|---|---|---|---|
| T1 | 合并 | 解决 `runtime.py` 冲突并确定两个分支的合入顺序（§20） | — |
| T2 | 文档 | 按 AGENTS.md §5.3 四步登记 5 个端点（`docs/api/CHANGELOG.md`、`docs/api/README.md`、`docs/architecture/07`、`make api-audit-update`） | 端点形状确认 |
| T3 | 约定 | api-audit 其余 41 条存量待办的归属（UI-LINE / UI-CALL / BREAKING，非本特性引入） | 文档 owner |
| T4 | 对齐 | U1–U10 逐条给结论，重点 U4（重复命令重发）、U6（过期检查顺序）、U9（stage_runs 重置）、U10（迟到结果口径） | Agent 侧 owner |
| T5 | 约定 | 迁移编号：编排层已到 007、本特性占 008；Agent 侧 001 + 新增 002，两侧是否对齐编号 | DB owner |
| T6 | 运维 | 灰度与回滚步骤：两个开关的开启顺序、回滚前排空 `waiting` 项 | 运维 |

**P1：从原型到可用（需求）**

| # | 需求 | 说明 |
|---|---|---|
| R1 | 前端支持 | `waiting_review` 进状态词表与筛选；任务详情页展示暂停卡片（原输出、confirm / override）；replay 对暂停任务二次确认 |
| R2 | 可见性 | 等待数量、最老等待时长两项指标；暂停事件通知 |
| R3 | A2 通用业务防重复 | replay 走新 attempt 的路径仍可能重复写入；需逐个确认业务写入点 |
| R4 | 校验口径统一 | override 与图内校验用同一套规则 |
| R5 | 审计与认证 | `actor` 接入认证；断点记录 `created_by`；override 的 `reason` 是否必填 |
| R6 | 暂停中加断点 | 允许给暂停任务的后续步骤下断点 |

**P2：后续**

| # | 内容 |
|---|---|
| Q1 | 补单测：12 个 mode 参数化、非 reviewer 节点 override 后的下游路由、`done` 后重入独立用例 |
| Q2 | Monitor scan 的暂停方案 |
| Q3 | 旧 gen 的暂停仍可被 claim（Minor）、等待时长指标 |
| Q4 | mypy 存量 126 错的清理（非本特性） |
| Q5 | 真 RabbitMQ 链路跑 D4/D5；kill -9 在飞崩溃演练；多副本下的 worker 单飞 |

## 20. 与 develop 的冲突分析（基线 develop = 193df92）

develop 自 6be4a30 以来改动的共享文件只有两个：`agents/src/iqe_agents/runtime.py`（+55/−14）与
`orchestrator/src/iqe_orchestrator/app.py`（约 99 行）；`graph.py`、两侧 `common/db.py`、`config.py` 无改动。

| 分支 | 与 develop 的文本冲突 | 说明 |
|---|---|---|
| `feature/zx_checkpointing`（2b5579d） | **1 处**：`agents/src/iqe_agents/runtime.py` 命令处理主流程（合并结果第 311–360 行：执行 handler → 组装 result 的区块）。develop 重排了这一段，A1 的缓存读写也改在同一处 | `app.py` 可自动合并 |
| `feature/zx_review-pauses`（5eaeb57） | **无**（`git merge-tree` 通过） | 它已包含 develop 193df92，上述冲突在合并提交 09fc67e 里解决过一次，并以 652 条测试通过验证；可直接作为 T1 的解决参考 |

建议的合入顺序：develop 先合 `feature/zx_checkpointing`（参照 09fc67e 解 `runtime.py`，跑
`agents/tests` 与 D1），再合 `feature/zx_review-pauses`（此时相对 develop 只剩 review-pauses 的
增量：迁移 008、`graph.py` 暂停点与 `resume_review`、`app.py` 5 端点、`common/db.py` 10 个方法、
两份测试、D4/D5 脚本）。备选：直接合 5eaeb57 一次到位，但评审面更大。

注意：文本无冲突不等于语义无冲突。develop 改了 `app.py` 的启动与路由段，合入后必须重跑
`make test`、D4、D5，并确认 `resume_incomplete()` 与 `init_schema()` 的启动顺序未被改动。

## 21. 沟通日待决事项

1. U1–U10 中哪些由 develop 团队认领、哪些留在特性分支；U4 / U6 / U9 / U10 的口径。
2. 两个分支的合入顺序与时间窗；谁负责解 `runtime.py` 冲突。
3. Agent 侧与编排侧的迁移编号规则（T5）。
4. P1 需求的范围与排期：前端（R1）、可见性（R2）、A2（R3）谁做、何时做。
5. 两个开关何时、按什么顺序在 dev / 线上开启；回滚条件。
6. 明确接受的边界：无认证、单实例、Monitor 不暂停、外部副作用不保证 exactly-once、真 MQ 链路未演练。
