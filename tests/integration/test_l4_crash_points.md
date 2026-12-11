# test_l4_crash_points.py — L4 故障注入（graph 四崩溃点钩子，doc 16 §5.2 L4 层）

用 `CRASH_POINT` env（graph.py `_crash`，SIGKILL 自杀）在四个观测点注入精确崩溃，
每类崩一次、重启恢复，断言「不丢 decision、不重复落账」。跑法同 L3（见
test_l3_negative_e2e.md）。钩子位置与语义见 graph.md「崩溃注入钩子」节。

## 四崩溃点实测结论（2026-12-11）

| 崩溃点 | 崩溃现场 | 恢复路径（实测） | 结论 |
|---|---|---|---|
| a `after_dispatch` | t1 dispatch 返回后 | 启动扫描 None 输入续跑；同幂等键重发被 A1 缓存吸收，t1 attempt 1 恰一行终态 done | **通过**：不丢进度、不重复落账 |
| b `after_decision` | interrupt 返回 decision（API 已 claim） | 任务行仍 waiting_review（_persist 未跑）→ 启动扫描排除 → 人工幂等重投递同 decision 续跑 | **通过**：decision 不丢（pause 行 resuming + decision 原样）；pause 收 done；业务写入恰好一次 |
| c `before_artifacts` | writer 循环内、第一行业务写入前 | 任务行 waiting_review → 幂等重投递 → 重放写入恰好一次 | **通过**：崩溃时 reviews 零行，恢复后每 loop_seq 恰一行 |
| d `before_finish_pause` | pause 收尾前（写入与 _persist 已发生） | 任务行已被 _persist 推进（triaged）→ 启动扫描自动续跑，Command(resume) 的 decision 已随 checkpoint 落盘，None 输入直接拿到 | **通过**（2026-12-11 修复后）：decision 不丢、pause 收 done、stage_runs 不重行、reviews 每轮恰一行 |

## ✅ 缺陷修复记录（2026-12-11，原登记见 git 历史）

**save_review 对中断节点重放不幂等已修复**：迁移 `010_review_idempotent.sql`
（先去重存量重复行，再建表达式唯一索引 `uq_reviews_task_gate_loop` =
`(task_id, coalesce(gate,''), loop_seq)`），`db.save_review` 改
`ON CONFLICT … DO NOTHING`。重放语义 = 每轮恰好一行、不重不丢；
`test_l4_before_finish_pause_replay_rewrites_reviews` 已从 `dup == {1}` 现状固化
改为 `dup == set()` 正确断言。gate 在 review writer 路径恒有值（node 声明必带），
表达式 coalesce 只兜 `output.get("gate")` 的防御分支。

- 同族 writer（`save_remediation` / `save_verification` / ticket 等）本轮**未**加唯一键：
  它们崩溃重放窗口同样存在理论重复风险，但无 loop_seq 维度、唯一键口径需要单独立项
  拍板（哪些字段构成业务同一行），不许顺手扩。
- 钩子覆盖不到的注入面用 /api/ops/inject 演练（既有 test_duplicate_command /
  test_bad_command_goes_to_dlq 已覆盖重复命令与毒消息）。
