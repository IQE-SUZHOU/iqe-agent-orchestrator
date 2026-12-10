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
| `replay_from_checkpoint` | A4 时间旅行重放（doc 16 §3.2）：**同 gen** 从指定 checkpoint 续跑，见下节 |
| `resume_incomplete` | A3 启动恢复扫描：续跑有 checkpoint 的非终态 task；`resume_on_start=False` 时 no-op |
| `resume_review` | 人工放行：同 gen 从 checkpoint 断点续跑（见下节） |
| `drain` | 等所有在飞 worker 收尾 |

`workers: dict[thread, asyncio.Task]` 保证同一 `task#gen` 至多一个 worker；
`_SCAN_EXCLUDE` 是启动扫描排除词表：终态 + `recovery_failed` + `waiting_external` +
`waiting_review`（等人审的任务重启不得自动续跑，只能 `resume_review`）。

### `_run` 四态输入

```
Command(resume=decision)                    # 人工放行（review_decision 非 None）
None（config 带 checkpoint_id）              # A4 时间旅行（from_checkpoint_id 非 None）
None                                        # 崩溃续跑（resume=True，状态全来自 checkpoint）
dict(state)                                 # 首跑初始状态
```

`ainvoke` 返回含 `__interrupt__` → 暂停态已落 checkpoint：progress 去掉 `finished_at`、
task 置 `waiting_review`、不发完成事件、Semaphore 随 `_run` 返回自然释放（存进度下班）。

### `replay_from_checkpoint(task_id, checkpoint_id)`

LangGraph 时间旅行语义（use-time-travel#replay）：`graph.aget_state` 校验 checkpoint
属于该 task 当前 gen 的 thread（**不存在时 aget_state 回显请求 config，用
`created_at is None` 判不存在**），然后 None 输入 + 带 checkpoint_id 的 config invoke——
checkpoint 之前的节点不重跑，之后全重放（dispatch 重发由 A1 缓存吸收），
interrupt 重新触发等新的 Command(resume)。worker 单飞/409 语义与 `resume_review` 同构；
`include_pauses` 仅记日志（继承旧暂停策略待拍板，doc 16 §6-2）。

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
- 命中条件（12-09 增补 §6.7）：开关开且（API 断点 **或** 节点声明
  `dispatch.review_pause`）。API 断点一次性（命中即拆）；声明式岗哨常驻
  （每次 attempt 都停，重入守卫 + pause_id 含 attempt 保证同一次暂停不重复）。
- `reject` 决定（12-09 增补 §6.6）：在 override 分支前早退——不写业务产物、不发事件、
  不推进路由，`_persist` 置 `terminated=True/status=blocked/blocked_reason=human rejected: …`，
  再 `finish_pause`；P7 崩溃重入分支的 done 复用从只认 override 扩为 override|reject，
  避免已废弃任务被重入时当普通 step 重新写入。

### 慢动作旋钮（REVIEW_STEP_DELAY_S，默认 0）

demo/dev 用：巡检一轮秒级跑完，人手来不及在检查点页给未跑步骤挂断点（2026-12-10 用户实测）。
旋钮 >0 时 `_step` 每步派发前 `asyncio.sleep` 该秒数，把「上一步完成 → 下一步断点检查」
的时间窗拉宽到秒级；=0 完全不进该分支（R0 同款零变化）。只在每步首次进入时停一次，
重试与恢复重放不额外加窗；恢复重放路径会再经过一次 sleep（节点从头重执行的固有语义）。
生产必须保持 0；env 启动时定型，改了要重启编排进程。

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