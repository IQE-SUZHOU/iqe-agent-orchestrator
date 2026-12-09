# 008_review_pauses.sql — 评审暂停两张表

设计稿 `docs/superpowers/specs/2026-12-04-checkpointing-review-pauses-design.md` §6.5；
实现计划 `docs/superpowers/plans/2026-12-07-review-pauses.md` Task 1。

复盘后方案改用 LangGraph 原生 `interrupt()`：**暂停态本身落 checkpoint（PG）**，
这两张表不再承担"恢复上下文"，只做三件原生 checkpoint 给不了的事：

1. **断点配置**（`review_breakpoints`）：per-task 定点，API 随时可配。
2. **跨任务业务索引 / 审计**（`review_pauses`）：列表 API、Agent 原输出留档、人工 decision 审计。
3. **并发 409**（`review_pauses.status` 条件更新）：只有一个 resume 请求能抢到 `waiting→resuming`。

## review_breakpoints（断点配置）

| 列 | 类型 | 语义 |
|---|---|---|
| `task_id` | text | 三段式 task_id（`common/ids.py`），与 tasks 行对应 |
| `step_id` | text | 计划步骤 id（`progress.plan_steps` 里的某一步） |
| `created_at` | timestamptz | 下断点时间 |

主键 `(task_id, step_id)`：同一步重复下断点幂等（`add_breakpoint` upsert do nothing）。
开关 `REVIEW_PAUSES_ENABLED=False` 时本表有行也**绝不暂停**（R0 守卫在 `cfg` 短路）。

## review_pauses（暂停台账 / 审计）

| 列 | 类型 | 语义 |
|---|---|---|
| `pause_id` | text PK | 确定性键 `f"{task_id}#{gen}:{step_id}:{attempt}"`，重入稳定（不用 ULID） |
| `task_id` | text | 同上 |
| `gen` | int | 执行代次；thread_id = `task_id#gen` |
| `step_id` | text | 暂停发生的步骤 |
| `attempt` | int | 该步尝试号；重试成功后才暂停时 attempt>1 |
| `mode` | text | `f"{stage}:{mode}"`，如 `reviewer:gate2` |
| `agent_output` | jsonb | Agent 原输出，confirm/override 都不得改写它（审计基线） |
| `status` | text | `waiting`→`resuming`→`done`（默认 waiting） |
| `decision` | jsonb | 人工决定 `{action, output?, actor, reason?}`，claim 时写入后不可变 |
| `created_at` | timestamptz | 进入等待时间 |
| `decided_at` | timestamptz | claim 成功时间（人工决定落库时刻） |

唯一键 `(task_id, gen, step_id, attempt)`：防同一步生成多份暂停；
`create_pause` 用 `on conflict ... do nothing`，**重入不覆盖已有 decision/status**。

### 状态机与并发

- `claim_pause`：`update ... set status='resuming', decision=$2, decided_at=now()
  where pause_id=$1 and status='waiting' returning pause_id`；命中返回 True。
  两个并发 resume 只有一个能赢，另一个 409。
- `finish_pause`：`resuming→done`（业务写入完成后）。
- `done` 只表示本暂停记录业务处理完成，不代表下一 checkpoint 已落盘；
  节点重入仍须能用保存的 decision 安全收尾（设计稿 §6.3）。

## 幂等与重放

全 `create table if not exists`；`init_schema()` 按文件名全量重放，二次执行 no-op。
与 007 的关系：007 确立 tasks 为唯一任务表，本迁移只新增两张旁路表，不改 tasks/envelope/queue。

## 验证

```bash
docker exec -i ci-dev-infra-postgres psql -U ci_triage_app -d ci_triage \
  -f - < orchestrator/src/iqe_orchestrator/migrations/008_review_pauses.sql
# 连跑两次第二次无错；\d review_pauses 确认 unique 约束就位
```