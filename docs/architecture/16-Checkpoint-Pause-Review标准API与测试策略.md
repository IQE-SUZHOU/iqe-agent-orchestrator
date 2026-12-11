# 16 Checkpoint / Pause / Review 的标准 API 边界、日志与测试策略

> 2026-12-10 建立。来源：分支同步盘点、C 组契约矩阵（`IQE_Agent_Pipeline_C组_契约接口依赖矩阵_内部对齐底稿.md`）、
> B 组契约对齐差距分析（`07-组B契约对齐差距分析.md`）、LangGraph 1.2.24 上游测试与 AWS Step Functions /
> Conductor 的 HITL 标准形态调研。本文只写**边界与契约面**，不写实现代码；
> 实现细节仍在设计稿 `docs/superpowers/specs/2026-12-04-checkpointing-review-pauses-design.md`。

## 1. 结论先行

1. **当前 checkpoint/pause/review 只有「操作面」5 个端点，没有「观测面」标准 API**——
   LangGraph 原生的 `get_state_history` / `update_state` / `checkpoint_id` 在编排层**零使用**，
   trace 端点只读 `stage_runs` 业务轨迹，两者不是一回事。
2. **trace 链路追踪与 replay 一定会撞上 checkpoint pause review**：C 组契约矩阵已把
   `checkpoint replay` vs `golden-dataset replay` 的关系标 **TBD**（IC-D-02），
   而 `POST /api/tasks/{task_id}/replay` 目前对暂停任务是「新 gen 直通」——
   旧 gen 的 pause 成孤儿，这是接口契约缺口，不是 UI 缺口。
3. **日志格式无冲突但无产品化能力**：develop 基线是 stdout JSON Lines（`ts/level/svc/event` + ctx 平铺），
   无文件 handler、无 dump/导出、无日志回滚；C2 已沿用该格式并补齐五字段（设计稿 §22）。
4. **测试此前全是正向**：43 条测试覆盖 interrupt / resume / 三态 / 指标，但负向与端到端空白；
   外部标准给出四类必须补的负向场景（见 §5）。

## 2. 分支同步状态（2026-12-10 实测）

| 分支 | 状态 |
|---|---|
| `feature/zx_checkpointing` | 本地 09fc67e；其全部提交已包含在 `feature/zx_review-pauses`（29 ahead / 0 behind） |
| `feature/zx_review-pauses` | 本地 d8cc31e（已合入 checkpointing 的交付文档提交）；`origin/feature/zx_review-pauses` 与本地一致 |
| `origin/feature/zx_checkpointing_and_review-pauses` | 远程另有此合并分支，含 4 个设计稿提交（本地 HEAD 已含其内容，但提交对象不同）——**存在双合并分支，需沟通日定主干** |
| `origin/develop` | 95d2f25，比本地多 32 提交（openHarness / 模型网关 / 聊天页等别的组工作） |
| 本地脏文件 | 18 个（本轮 reject + 声明式断点 + 指标 + 43 条测试 + UI 修复），其中 5 个与 develop 变更重叠（`app.py` / `db.py`×2 / `client.ts` / `CHANGELOG.md`） |

**同步结论**：checkpointing → review-pauses 方向已同步完毕；develop 合并因脏文件重叠需先提交本轮工作再合，
不可在脏工作树上直接 `git merge`（会被 git 拒绝）。

## 3. 标准 API 缺口（为 trace / replay / 其他站点预留）

### 3.1 现状：只有操作面，没有观测面

现有 5 个端点（`docs/api/README.md` §2 编号 56–60）：

| 面 | 端点 | 作用 |
|---|---|---|
| 断点配置 | `POST/GET/DELETE /api/review-breakpoints` | 设/查/拆 per-task 断点 |
| 暂停台账 | `GET /api/review-pauses` | 查 waiting/resuming/done 行（含 agent_output 与 decision） |
| 人工裁决 | `POST /api/review-pauses/{pause_id}/resume` | confirm/override/reject |

`get_state_history` / `update_state` / `checkpoint_id` **零使用**；
`GET /api/tasks/{task_id}/trace` 读的是 `stage_runs` 业务轨迹，不含 checkpoint 版本链。

### 3.2 必须补的标准 API（建议形态，待拍板）

> 原则：**以 LangGraph 原语为准，不自造 second source of truth**。
> checkpoint 历史从 checkpointer 读，不从业务表推断；业务表只做索引与审计。

| # | 建议端点 | 对应 LangGraph 原语 | 与 trace/replay 的关系 |
|---|---|---|---|
| A1 | `GET /api/tasks/{task_id}/checkpoints` | `get_state_history(thread_id=task_id#gen)` | trace 页展示「状态快照链」的数据源；与 `stage_runs` 按 `(task_id, gen, step_id, attempt)` 对齐 |
| A2 | `GET /api/tasks/{task_id}/checkpoints/{checkpoint_id}` | `get_state(config with checkpoint_id)` | 时间旅行查看任意快照；`pause_id` 的四段因果可作为索引键 |
| A3 | `GET /api/review-pauses/{pause_id}` | `get_state.tasks[].interrupts` | 单点查询待裁决卡片的完整上下文（原输出 + 节点声明 + 断点来源） |
| A4 | `POST /api/tasks/{task_id}/replay` **扩展参数** | `update_state(as_node=…)` + 从指定 checkpoint 恢复 | 当前只开新 gen；需支持 `from_checkpoint_id`（时间旅行重放）与 `include_pauses`（是否继承旧暂停）——与 D2 golden-dataset replay **必须区分**（契约 IC-D-02） |
| A5 | `GET /api/tasks/{task_id}/pauses` | 业务表 `review_pauses` | 与 checkpoints 历史的交叉视图：每次暂停对应的 checkpoint_id 与决定 |

**契约冻结项**（写给 D 组/C1/C5 对齐）：
- `thread_id = task_id#gen`，`pause_id = task_id#gen:step_id:attempt`——两者是跨 API 的唯一关联键。
- `checkpoint_id` 由 checkpointer 生成，**不**由业务侧分配；业务表只存引用。
- `replay` 的三态语义：新 gen（当前） / 从 checkpoint 续（时间旅行） / golden-dataset 批量评测（D2）——
  三者不可混用同一个端点参数空间，建议用 `mode` 显式区分。
- 暂停中的任务 replay 默认策略已拍板（2026-12-10）：**放行**——`mode=new_gen` 直通换代，
  旧 gen 等待中的暂停一并作废（终态 done + `abandoned_by_replay` 决定落库，防跨 gen resume 注入）；
  `mode=from_checkpoint` 对暂停中任务仍拒绝（与在途 interrupt 冲突，须先裁决）。

## 4. 日志现状与评价

| 维度 | develop 基线 | C2 现状 | 评价 |
|---|---|---|---|
| 格式 | stdout JSON Lines（`ts/level/svc/event` + ctx 平铺） | 沿用，无新 formatter | ✅ 无格式冲突 |
| 落盘/dump/回滚 | 无 FileHandler、无 dump、无日志回滚 | 同基线 | ⚠️ 产品化缺口，但属 deliberate（设计稿 §22） |
| 五字段 | 无 checkpoint 类事件 | `review_pause_waiting` / `review_paused` / `review_rejected` / `review_resume_started` / `resume_recovery_failed` 均带 `task_id/gen/step_id/attempt/pause_id` | ✅ 规格 §12 已落地 |
| 脱敏 | 日志层无；`Config.redacted()` 掩 DSN/token | 同基线，`LOG_IO=1` 默认关 | ⚠️ 生产化前需补 |
| 业务轨迹 vs 应用日志 | `stage_runs` 落库 / stdout 两条链路 | 同基线，未打通 | ⚠️ trace 页若要做「全链路」需 A1/A2 端点 |

**结论**：日志「处理得怎么样」= **格式与字段已达标，产品化能力（dump/导出/脱敏/链路打通）未做**，
且后三项不在当前 MVP 范围，属 develop 侧统一演进项，不应在 C2 分支单独加。

## 5. 负向测试与端到端测试策略（此前空白）

### 5.1 外部标准中值得抄的四类场景

| 来源 | 负向场景 | 本地对应测试（待补） |
|---|---|---|
| LangGraph 上游 `test_strict_resume.py` | 未知 / 已消费 interrupt id 拒绝，拒绝后 checkpoint 不变 | 已有适配（12 条之一）；IQE 侧补：不同 decision 409 后 pause 行仍 waiting |
| AWS Step Functions 任务令牌 | 令牌过期 / 重复回调 / 心跳超时 | 对应：同 decision 重投递幂等、worker busy 409、长时间 waiting 不自动超时 |
| Conductor 信号载决策 | 非法决策载荷（shape /schema 不符） | 已有：reject 带 output 422、override 过不了契约 422；补：actor 为空、reason 超长 |
| 故障注入四观测点 | 发命令后 / 落 decision 后 / 业务写入前 / finish_pause 前崩溃 | D4/D5 已覆盖部分；补：kill -9 在飞崩溃、多副本 worker 单飞（Q5 剩余项） |

### 5.2 本地负向测试分层（目标，不立即实现）

| 层 | 已有 | 待补 |
|---|---|---|
| L1 原生机制 | 12 条（interrupt_after / response_schema / strict resume / 歧义 / 重启可见） | 并行 interrupt 部分失败不吞其他已答任务（上游 `test_invalid_resume_lets_other_answered_tasks_finish` 已适配） |
| L2 IQE 业务 | 21+10=31 条（三态 / 日志 / 指标 / 并发 / 声明式） | 12 mode 参数化、非 reviewer 节点 override 下游路由、旧 gen pause claim（Q1/Q3） |
| L3 端到端 | D1–D5 正向演练（真 PG，FakeGateway 或 dev 栈真 MQ）；✅ **负向五场景已落地（2026-12-11，真 PG + 真 MQ dev 栈）**：`tests/integration/test_l3_negative_e2e.py` 5 条全过——kill -9 在飞（同幂等键重发被 A1 缓存吸收、decision 不丢）、多副本单飞（确认「多副本会坏」并留账面证据，不修多副本）、真 MQ 迟到结果（记 late 台账、不进 DLQ、不复活 attempt）、暂停期间 replay（new_gen 作废旧暂停 + from_checkpoint 409）、长 waiting 后关开关（不自动续跑、存量暂停可放行）。实测结论见旁路 `tests/integration/test_l3_negative_e2e.md` | 多副本守卫的声明性兜底验证（k8s 层，仓库外） |
| L4 故障注入 | ✅ **graph 四崩溃点钩子已落地（2026-12-11）**：`CRASH_POINT` env（after_dispatch / after_decision / before_artifacts / before_finish_pause，SIGKILL 自杀、关闭零开销），`tests/integration/test_l4_crash_points.py` 4 条全过——四点「不丢 decision、不重复落账」**全部通过**（before_finish_pause 曾实测出 save_review 无幂等键的真实缺陷，已修复：迁移 010 表达式唯一键 + ON CONFLICT DO NOTHING，用例转为正确断言，修复记录见旁路 `tests/integration/test_l4_crash_points.md`）。钩子覆盖不到的注入面继续用 `/api/ops/inject`（test_duplicate_command / test_bad_command_goes_to_dlq） | 同族 writer（remediation/verification/ticket）幂等键口径需单独立项拍板 |

### 5.3 效能评估口径（用户要求「评估当前效能」）

建议用三个可测指标，都是已有数据、不用新埋点：
1. **断点命中率**：实际暂停次数（`review_pauses` 行数）÷ 设岗次数（`review_breakpoints`
   全表行数）。✅ N5 已落地（migrations/009 软删审计 + `db.breakpoint_hit_stats`）：
   命中即拆从硬 DELETE 改留痕（status/removed_at/removed_reason），分母可回溯；
   仅覆盖 API 一次性断点，声明式岗哨常驻不落表、不计入。
2. **人工响应时延**：`decided_at - created_at`（已落库，前端 13:34 已展示双时间）。
3. **恢复成功率**：`resume_incomplete()` 的 `resumed / scanned`（D3 已 8/14 → 14/14）。
   ✅ 持久化已落地（migrations/011）：每次启动扫描落一行 `recovery_scans` 审计表，
   stats 端 SUM 全表累计——原进程内计数器口径重启归零丢历史，已弃用。

## 6. 待拍板（沟通日）

1. A1–A5 标准 API 是否纳入 C2 范围，还是单独立项「checkpoint 可观测性」？
2. ~~`replay` 三态是否共用一个端点，以及暂停中任务 replay 的默认策略（拒绝 / 继承 / 强制放行）。~~
   **已拍板（2026-12-10）**：共用 replay 端点 + `mode` 参数区分三态；暂停中任务默认放行
   （new_gen 换代作废旧暂停，from_checkpoint 仍拒绝）。
3. 双合并分支（`feature/zx_review-pauses` vs `feature/zx_checkpointing_and_review-pauses`）哪条是主干。
4. develop 的 32 提交与本轮 18 脏文件的合并窗口；谁负责解 5 个重叠文件。
5. ~~负向端到端（kill -9 / 多副本 / 真 MQ 迟到）排期与演练环境归属（上海侧 shadow mode？）。~~
   **已落地（2026-12-11，本机 dev 栈）**：L3 五场景 + L4 四崩溃点注入（CRASH_POINT 钩子）
   全部可复跑（`../.venv/bin/python -m pytest tests/integration/test_l3_negative_e2e.py
   tests/integration/test_l4_crash_points.py -m integration`）；唯一实测缺陷
   （save_review 重放不幂等）已登记，见 `tests/integration/test_l4_crash_points.md`。
6. 日志产品化（dump/导出/脱敏）是否在 C6「Tracing + delivery package」里一并做。

## 7. 与其他文档的关系

- 设计稿 §22：日志基线事实与 C2 增量 → 本文 §4 引用。
- 设计稿 §19 R2/Q5：可观测与负向演练待办 → 本文 §3/§5 展开。
- 契约矩阵 IC-D-02：checkpoint replay vs golden-dataset replay TBD → 本文 §3.2 A4 给出建议形态。
- B 组差距分析 §ID 体系：`trace_id` 与 `case_id/task_id` 独立 → 本文 §3.2 明确 `thread_id/pause_id` 关联键。
