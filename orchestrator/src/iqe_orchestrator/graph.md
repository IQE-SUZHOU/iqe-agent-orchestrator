# graph.py — TaskEngine 案件图内核

`TaskEngine`：把一条 observation 按 workflow 计划逐步 dispatch 到总线 agent，
落业务产物、按 verb 路由，直到终态。LangGraph `StateGraph` + checkpoint
（`AsyncPostgresSaver`）承载执行状态；业务台账在 PG（`common/db.py`）。
本文件是 `graph.py` 的旁路文档（AGENTS.md Companion 规则）。

设计文档：
- checkpointing / 恢复：`docs/superpowers/specs/2026-12-04-checkpointing-review-pauses-design.md` §5
- 评审暂停：同文档 §6/§7；实现计划 `docs/superpowers/plans/2026-12-07-review-pauses.md`
- 节点注册表 / 路由：doc 09（nodes.json 世代 pin）

## 结构总览

- `TERMINAL_STATUSES = ("blocked", "closed", "closed_rejected")`：`_finalize` 用的终态词表。
- `TaskState`（TypedDict）：cursor / plan / attempts / outputs / completed / loops /
  trace / gen / nodes_version 等，全部可 JSON 序列化进 checkpoint。
- 图节点：`_resolve_plan` → `_validate_plan` → `_step` → `_advance`（循环）→ `_finalize`。
  节点语义全部来自注册表快照（`_nodes(s)` 按 task 级 pin 取世代），内核不解释 stage/mode。

### 对外入口

| 方法 | 语义 |
|---|---|
| `start_task` | 新 task（gen=1）；可钉 workflow + 起始节点（手动试跑） |
| `replay_task` | 新 gen 从头重跑；attempts 以历史最大值播种（新幂等键，A1 缓存不吸收） |
| `resume_incomplete` | A3 启动恢复扫描：续跑有 checkpoint 的非终态 task；`resume_on_start=False` 时 no-op |
| `resume_review` | 人工放行：同 gen 从 checkpoint 断点续跑（见下节） |
| `drain` | 等所有在飞 worker 收尾 |

`workers: dict[thread, asyncio.Task]` 保证同一 `task#gen` 至多一个 worker；
`_SCAN_EXCLUDE` 是启动扫描排除词表：终态 + `recovery_failed` + `waiting_external` +
`waiting_review`（等人审的任务重启不得自动续跑，只能 `resume_review`）。

### `_run` 三态输入

```
Command(resume=decision)  # 人工放行（review_decision 非 None）
None                      # 崩溃续跑（resume=True，状态全来自 checkpoint）
dict(state)               # 首跑初始状态
```

`ainvoke` 返回含 `__interrupt__` → 暂停态已落 checkpoint：progress 去掉 `finished_at`、
task 置 `waiting_review`、不发完成事件、Semaphore 随 `_run` 返回自然释放（存进度下班）。

## 评审暂停（§6，REVIEW_PAUSES_ENABLED 默认 False）

### `_step` 暂停点

位置：dispatch ok、契约 pin 检查通过之后，**业务写入（_store_artifacts）之前**。

- `pause_id = f"{task_id}#{gen}:{step_id}:{attempt}"`（确定性键，重入稳定）。
- **重入守卫**：`has_bp or existing.status in ("waiting", "resuming")` 才进 `interrupt()`。
  只看断点不够——断点删除后 `Command(resume)` 的 decision 会被 LangGraph 丢弃
  （Task 3 探针实证）；pause 记录仍在 waiting/resuming 就必须重入 interrupt 接收 decision。
- **一次性断点（2026-12-09 拍板）**：命中即拆——`delete_breakpoint` 在 create_pause 之后、
  interrupt 之前执行；重试/回环再进同一步不会二次暂停，想再停须重新设断点。
  create 与 delete 之间崩溃由重投递的下一轮补删；重入守卫只依赖 pause 行，不依赖断点行。
- **开关边界（§11/R1，终审修复）**：`REVIEW_PAUSES_ENABLED` 只门控**新断点命中**
  （`has_bp = cfg.review_pauses_enabled and get_breakpoint(...)`）；存量 pause 的
  重入守卫与 done+override 复用分支不受开关影响——中途关开关不得静默丢弃已裁决
  decision。代价：开关关时每步多一次 pause 主键点查（无 pause 行时行为仍零变化，R0）。
- **P7 崩溃重入**：`existing.status == "done"` 且 decision 是 override → 直接复用已落库
  decision，不再暂停（业务写入已完成、checkpoint 可能未落盘的窗口）。
- `interrupt(payload)`：payload 含 pause_id / task_id / step_id / agent_output / verb；
  图执行自然结束，checkpoint 落库。重入时中断节点从头重执行，dispatch 重发由 A1 缓存吸收。
- decision 形状：`{"action": "confirm"|"override", "output"?: dict, "actor", "reason"?}`。
  override 只替换 output，verb/route 仍由 `node_reg.resolve_verb` + `_route_for` 计算
  （人工不能直接提交 verb/cursor/目标步骤）。
- 业务写入 + `_persist` 之后 `finish_pause(pause_id)`（resuming→done）。

### `resume_review(task_id, decision)`

decision 已由 API 层 `claim_pause` 原子落库（waiting→resuming，并发只赢一个）；
这里只管 worker 单飞与启动：读 task 行取 gen → thread；`workers` 有未完成任务 →
`RuntimeError("busy")`（API 转 409）；task 不存在 → `RuntimeError("task_not_found")`；
否则 `create_task(_run(resume=True, review_decision=decision))` 并注册 tasks/workers。

### attempt 重放语义

中断节点的 attempts 写入未提交 → 续跑从 `attempt_prev+1` 起重放；
`max_attempts` 限制的是"本次访问"内的重试，attempt 在 Case 生命周期内单调递增。

## 测试

- `orchestrator/tests/test_review_pauses.py`（+ 同名 .md）：R0 / RP1-RP6 / API 五用例。
- `orchestrator/tests/test_resume_on_start.py`：A3 恢复扫描 C1/C3/R0。
- 真库演示：`scripts/demo_d1_dedup_replay.py`、D2（checkpointing）；D4/D5 见计划 Task 5/6。