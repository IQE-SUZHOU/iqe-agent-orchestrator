-- 010_review_idempotent.sql：save_review 业务写入幂等化（L4-d 崩溃恢复缺陷修复，doc 16 §5.2 L4）
-- 「before_finish_pause 前崩溃 → 恢复重放」会把同 (task_id, gate, loop_seq) 评审行重复落库：
-- reviews 无唯一键，insert 无防御。加唯一键 + save_review 改 ON CONFLICT DO NOTHING，
-- 重放语义 = 「每轮恰好一行，不重不丢」。gate 在 review writer 路径恒有值（node 声明必带）。
-- 幂等：去重仅在有重复时删一轮（保留最早一行），二次执行 no-op；CREATE UNIQUE INDEX 已存在则跳过。

delete from reviews a
    using reviews b
    where a.task_id = b.task_id
      and a.gate is not distinct from b.gate
      and a.loop_seq = b.loop_seq
      and a.id > b.id;

create unique index if not exists uq_reviews_task_gate_loop
    on reviews(task_id, coalesce(gate, ''), loop_seq);
