# 010_review_idempotent.sql — save_review 业务写入幂等化

对应缺陷：L4-d `before_finish_pause` 崩溃窗口（doc 16 §5.2 L4，实测发现于 2026-12-11）。

## 为什么

`before_finish_pause` 前崩溃 → 恢复重放会**再走一次** `_store_artifacts` 的 review
writer；原 `save_review` 是无唯一键的 plain INSERT，同一 `(task_id, gate, loop_seq)`
落两行。`stage_runs` / `review_pauses` / decision 都有各自的幂等保护，唯独业务
writer 这一层裸奔——这是「决策与台账防重」防线上的最后一个洞。

## 改了什么

1. 先去重存量重复行（保留 `id` 最小的一行），有重复才删、二次执行 no-op；
2. 建表达式唯一索引 `uq_reviews_task_gate_loop`：
   `(task_id, coalesce(gate, ''), loop_seq)`——用 coalesce 是因为 `save_review` 的
   `gate or output.get("gate")` 防御分支理论上可产 NULL，普通唯一索引对 NULL 不去重；
3. `db.save_review` 改 `ON CONFLICT (task_id, coalesce(gate,''), loop_seq) DO NOTHING`
   —— 冲突目标必须与索引表达式逐字一致才能命中。

## 语义

重放 = 「每轮恰好一行，不重不丢」。verdict 内容以**先落库那行为准**：重放与首次
写入的 output 来自同一 checkpoint 的同一 decision（重放就是拿着原 decision 走），所以
DO NOTHING 不会造成内容漂移。

## 边界（刻意不做）

`save_remediation` / `save_verification` / ticket 等同族 writer 本轮**不加**唯一键：
它们没有 loop_seq 这样的轮次维度，「哪些字段构成业务同一行」需要单独立项拍板，
不许顺手扩。
