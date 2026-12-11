# app.py — 编排层服务入口

FastAPI 应用：LangGraph 引擎 + 总线网关 + Admin API + Web UI（Vue SPA 托管）。
本文件是 `app.py` 的旁路文档（AGENTS.md Companion 规则）；存量端点语义以源码短注释为准，
本文重点记录模块骨架与评审暂停 API（2026-12-07 新增）的完整语义。

## 模块骨架

- **请求模型**：`ScanRequest` / `WorkflowRunRequest` / `InspectionPlan*` / `AgentContract*` /
  `InjectRequest` / `ReviewBreakpointRequest` / `ReviewResumeRequest` 等 pydantic 模型集中在文件头部。
- **`Runtime`（单例 `RT`）**：lifespan 里装配 `db / bus / gw / resolver / planner / store /
  saver / engine / runner / inspections / scheduler`。未启动时各字段为 `None`——
  GET 类端点可降级只读，写端点应给 503。
- **lifespan 顺序**：DB 迁移 → 节点配置 hotreload → 总线连接 → workflow 注册 →
  checkpoint 池（`AsyncPostgresSaver`）→ `TaskEngine` → A3 启动恢复扫描
  （`resume_on_start` 开启时）→ 巡检/调度器 → 大屏冷启动灌数 → `/readyz` 放行。
- **路由分组**：健康（healthz/readyz/metrics）、扫描/日报、巡检、tasks（含 replay）、
  **评审暂停**、**checkpoint 标准 API（观测面）**、计划/workflow/DLQ、agents 契约、大屏、
  运维注入、dev 工具。
  `bus_api` / `jenkins_env_api` / `bigscreen` 三个 router 必须排在 `mount_web_ui` 之前
  （SPA 回落会把未注册路径回 HTML）。

## 评审暂停 API（设计稿 §6/§7）

设计稿：`docs/superpowers/specs/2026-12-04-checkpointing-review-pauses-design.md`；
实现计划：`docs/superpowers/plans/2026-12-07-review-pauses.md` Task 4。
开关 `REVIEW_PAUSES_ENABLED` 默认 False；暂停/续跑内核语义见 `graph.md` 与
`orchestrator/tests/test_review_pauses.md`。

### 端点与状态码矩阵

| 端点 | 成功 | 失败 |
|---|---|---|
| `POST /api/review-breakpoints` `{task_id, step_id}` | 201 | task 不存在 404；状态 ∈ `graph.NON_ADVANCING_STATUSES`（终态词表 ∪ `_SCAN_EXCLUDE`，含 blocked）409；step 不在 `progress.plan_steps` 422；step 已在 `progress.completed` 409 |
| `GET /api/review-breakpoints?task_id=` | 200 `{items}` | — |
| `DELETE /api/review-breakpoints/{task_id}/{step_id}` | 200 | 不存在 404 |
| `GET /api/review-pauses?status=&limit=` | 200 `{items}`（含 `agent_output`；limit 夹取 [1,500]） | — |
| `POST /api/review-pauses/{pause_id}/resume` `{action, output?, actor, reason?}` | 202 `{status:"resuming"}`（waiting 首次 claim；或 resuming 同 decision 重试的幂等重投递）；resuming 残留且任务已终态/已换代 → 202 `{status:"done"}`（F4 收敛，decision 不变） | pause 不存在 404；action/actor 非法、reject 带 output、override output 过不了 mode output schema 422；非 waiting / claim 竞态失败 / resuming 不同 decision / 任务同 gen 且推进中（非 waiting_review） / worker busy 409 |
| `GET /api/review-pauses/stats` | 200 `{hit_rate, latency_seconds:{p50,p90,samples}, recovery:{scanned,resumed,success_rate}}`（效能口径，见下） | —（无 404；db 缺席时 latency 全 null、recovery 仍回计数实际值） |
| `GET /api/review-pauses/counts` | 200 `{items:[{task_id, waiting, done, latest_created_at}]}`（按 latest 倒序；resuming 等过渡态不计入口径但 task 行仍出现） | —（无 404；空台账回空 items）。任务下拉「暂停×N」徽标数据源；**必须注册在 `{pause_id}` 路由之前**（FastAPI 注册序匹配，落在后面 "counts" 被当 pause_id 吞掉） |

`action` 三态（12-09 增补 §6.6）：`confirm` / `override` / `reject`。reject 不得带 output（422），
任务转终态 `blocked` 后不可再 resume（409，首次 claim 路径也补了 task 状态守卫）。
决议计数在 claim 成功后 `counters.inc("review_pauses_decisions_total", action=…)`，
幂等重投递不重复计数（F4 收敛路径同样不计数）。`/metrics` 另暴露等待数/最老等待秒数
（库查询）与恢复失败数。

### resuming 残留收敛（F4，2026-12-11）

claim 后、投递/收尾前崩溃会留下 resuming 行，两种残留各有收敛出口：

- **人工 decision 残留**（同 gen 崩溃后任务又走到终态，或 replay 换代）：
  同 decision 重试 resume → 任务终态（TERMINAL_STATUSES）或 pause.gen ≠ 任务当前 gen
  时直接 finish_pause 收尾，回 202 `{status:"done"}`；任务同 gen 且推进中仍 409
  （不能抢在 worker 前面收尾）。
- **replay 作废残留**（abandoned_by_replay 行 claim→finish 间崩溃）：
  下次对 waiting_review 任务 replay(new_gen) 时补 finish_pause，不改已落库 decision。

所有端点经 `_review_ready()` 门卫：`RT.db` 或 `RT.engine` 未就绪 → 503。

### 关键语义

- **断点合法窗口**：`progress.plan_steps` 由 `_persist` 每步落库，所以运行态中间状态
  （triaging/remediating/…）可设断点；created 刚建行时 progress 为空 → 422。
  拒绝词表用 `NON_ADVANCING_STATUSES`（`TERMINAL_STATUSES ∪ _SCAN_EXCLUDE`，计划钉死）：
  终态（含 `blocked`，human rejected 等业务终态不该再收新断点）、`recovery_failed`、
  `waiting_external`、`waiting_review` 都不设断点——**暂停中想给后续步骤加断点也会被 409**，
  需在任务仍在跑时预设（或暂停前一次性设多个）。graph_crash 的 blocked 可被启动扫描续跑，
  但那是内核恢复语义，不影响这里的终态判定。
- **resume 顺序**：校验 → `claim_pause`（`WHERE status='waiting'` 原子条件更新，
  decision 落库不可变）→ `engine.resume_review` → 202。202 只表示决定已持久化，
  执行进度走现有 task API 查询。
- **override 硬校验**：`TaskEngine._check_output` 是软校验（只告警不抛错），
  API 门口必须真拦——直接 `jsonschema.validate` + `validate_stage_contract(stage, "output", mode)`，
  `ValidationError` → 422（唯一纠错线索，无表单提示）。
- **路由语义不变**：人工只提交 output，verb/route 仍由 `node_reg.resolve_verb` + `_route_for` 计算。
- **pause_id 含 `#` 与 `:`**（`{task_id}#{gen}:{step_id}:{attempt}`）：
  URL 路径里必须 percent-encode（`#` → `%23`），否则被客户端当 fragment 截断。
  curl 示例：`curl -X POST ".../api/review-pauses/${tid}%231:g1:1/resume" -d '{"action":"confirm","actor":"zx"}'`。
- **busy 409 的残留态与幂等重投递**：claim 成功后 `resume_review` 抛 busy → 409，但 decision 已落库、
  pause 停在 `resuming`。此时**同 decision 重试**（请求体与已落库 decision 完全一致）且
  task 仍 `waiting_review`、worker 空闲 → 直接用已落库 decision 重投递 → 202（规格 §6.3
  幂等恢复，覆盖 claim 后崩溃/投递中断窗口）；不同 decision → 409（不可变）；
  task 非 waiting_review → 409（不向已推进/终态 thread 盲发 Command）。
- **replay ≠ resume**：replay 是新 gen 从头重跑（放弃已保存的 Agent 输出）；
  resume 是同 gen 断点续跑。`waiting_review` 下误点 replay 会丢暂停现场。

### 测试

`orchestrator/tests/test_review_pauses.py`（Task 4 五条 API 用例）。
测试用 **httpx `ASGITransport`** 而非 `TestClient`：starlette TestClient 每个请求建独立
portal loop，请求结束 loop 关闭，202 之后的后台 worker 会被冻住；ASGITransport 不起
lifespan、全程同一 loop，可直接 `asyncio.gather` 收尾。`RT.db`/`RT.engine` 手工注入、
用完恢复（contextmanager），不污染其他测试的降级形态。

## checkpoint 标准 API（观测面，doc 16 §3.2，端点 61–64）

规格：`docs/architecture/16-Checkpoint-Pause-Review标准API与测试策略.md` §3.2。
原则：**以 LangGraph 原语为准，不自造 second source of truth**——快照链一律从
checkpointer（`graph.aget_state_history` / `graph.aget_state`）读，业务表只做索引与审计。
契约冻结：`thread_id = task_id#gen`、`pause_id = task_id#gen:step_id:attempt`；
`checkpoint_id` 由 checkpointer 生成，业务侧只存引用。

| 端点 | LangGraph 原语 | 说明 |
|---|---|---|
| `GET /api/tasks/{task_id}/checkpoints?gen=&limit=`（A1） | `get_state_history(thread_id=task_id#gen)` | 倒序快照链，`?gen=` 选代（缺省 progress.gen）；每项含 checkpoint_id/parent_checkpoint_id/next/metadata/created_at/values/tasks[].interrupts |
| `GET /api/tasks/{task_id}/checkpoints/{checkpoint_id}`（A2） | `get_state(config with checkpoint_id)` | 时间旅行查看任意快照；同 A1 单项形状 |
| `GET /api/review-pauses/{pause_id}`（A3） | `get_state.tasks[].interrupts` | pause 行 + task 行 + interrupt 载荷（pause_id/agent_output/step_id）+ 节点声明（nodes.json）+ 断点来源（declarative / api_breakpoint / reentry） |
| `GET /api/tasks/{task_id}/pauses`（A5） | 业务表 × `get_state_history` | 每次 pause 交叉出 checkpoint_id（来自历史 interrupt 载荷）与 decision |

效能三口径（doc 16 §5.3，`GET /api/review-pauses/stats`，供检查点页副标题行内联 KPI）：
时延 P50/P90 来自 `db.pause_decided_lags`（排除 replay 放行的 `abandoned_by_replay` 作废行）；
恢复 scanned/resumed 读 `recovery_scans` 全表 SUM（migrations/011：`resume_incomplete` 每次
启动扫描落一行审计，持久累计、不随重启归零；`db.recovery_scan_totals`）；命中率已接真值
（N5，migrations/009 软删审计）：
分子 = 命中拆除的岗（`removed_reason='hit'`），分母 = `review_breakpoints` 全表行数
（`db.breakpoint_hit_stats`，命中拆 reason=hit / 手工拆 reason=manual 留痕，拆后再设复活
同一行清 reason 不涨分母）；**≤100% 恒成立**——刻意不用 review_pauses 行数当分子（台账
混声明式岗哨暂停与旧数据，会爆表，实测 733%）；分母 0（全新库）为 null，前端 null 整枚隐藏。
仅 API 一次性断点计入，声明式岗哨常驻不落表。

辅助函数：`_snapshot_to_dict`（StateSnapshot → JSON，serde 值 default=str 兜底）、
`_interrupt_at`（最新快照按 pause_id 找 interrupt）、`_history_interrupt_map`
（扫各 gen 历史建 pause_id → checkpoint_id 映射）。门卫 `_ckpt_ready()` 同 `_review_ready()`。

**坑**：`aget_state` 对不存在的 checkpoint **回显请求 config**（checkpoint_id 恒非空），
判「不存在」用 `snap.created_at is None`，不能比 config 里的 id。

### A4：replay 三态扩展（`POST /api/tasks/{task_id}/replay`）

`TaskReplayRequest`：`mode`（new_gen 缺省 / from_checkpoint / golden_dataset）、
`from_checkpoint_id`、`include_pauses`。不带 body 的老调用方行为零变化。

| 状态码 | 条件 |
|---|---|
| 200 | new_gen：`engine.replay_task`（gen+1）；from_checkpoint：`engine.replay_from_checkpoint`（同 gen 时间旅行） |
| 404 | task 不存在；from_checkpoint 且 `checkpoint_not_found` |
| 409 | **task 处于 waiting_review（暂停中）——一律拒绝**（继承/放行策略待拍板 doc 16 §6-2）；worker busy |
| 422 | mode 白名单外；golden_dataset（归 D2，契约 IC-D-02）；from_checkpoint 缺 `from_checkpoint_id`；`from_checkpoint_id` 出现在非 from_checkpoint mode |

`from_checkpoint` 的 LangGraph 语义（use-time-travel#replay）：None 输入 +
带 checkpoint_id 的 config invoke——checkpoint 之前不重跑，之后全重放，
interrupt 重新触发等新的 Command(resume)。`include_pauses` 仅显式入参位，不改变暂停行为。

### 测试

`orchestrator/tests/test_checkpoint_api.py`（10 条，A1–A5 覆盖矩阵见
`test_checkpoint_api.py.md`）；基建照 test_review_pauses（MemorySaver + ReviewFakeDB
子类 + ASGITransport），**MemorySaver 必须跨引擎共享同一实例**（快照链才可见）。