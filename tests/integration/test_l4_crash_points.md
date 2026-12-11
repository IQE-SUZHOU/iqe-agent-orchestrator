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
| d `before_finish_pause` | pause 收尾前（写入与 _persist 已发生） | 任务行已被 _persist 推进（triaged）→ 启动扫描自动续跑，Command(resume) 的 decision 已随 checkpoint 落盘，None 输入直接拿到 | **业务写入重复（真实缺陷，见下）**；decision 不丢、pause 收 done、stage_runs 不重行 |

## ⚠️ 真实缺陷登记（现状固化，未修复）

**save_review 对中断节点重放不幂等**：`db.save_review` 是无唯一键的 plain INSERT。
`before_finish_pause` 崩溃后恢复重放会再走一次 `_store_artifacts` → 同一
(task, gate1, loop_seq) 落两行（`test_l4_before_finish_pause_replay_rewrites_reviews`
以 `dup == {1}` 固化现状）。

- 影响面：所有「业务写入已完成、pause 台账未收尾」窗口的崩溃恢复（对应 doc 16 §5.1
  P7 只保护了 pause=done 的窗口，resuming 窗口的 writer 重放没有幂等键保护）。
- 修复方向（后续提交）：save_review/save_remediation 等业务 writer 增加
  `(task_id, gate, loop_seq)` 维度的 ON CONFLICT 或写入前 SELECT 幂等化。
- 钩子覆盖不到的注入面用 /api/ops/inject 演练（既有 test_duplicate_command /
  test_bad_command_goes_to_dlq 已覆盖重复命令与毒消息）。
