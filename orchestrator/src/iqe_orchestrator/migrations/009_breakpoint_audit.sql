-- 009_breakpoint_audit.sql：review_breakpoints 改软删除（N5 设岗审计，doc 16 §5.3）
-- 「命中即拆」原是硬 DELETE，命中率分母（设岗总次数）无法回溯；改留痕后 placed = 全表行数。
-- 幂等：init_schema() 按文件名全量重放，二次执行 no-op。字段语义见旁路 009_breakpoint_audit.md。

alter table review_breakpoints
    add column if not exists status text not null default 'standing',
    add column if not exists removed_at timestamptz,
    add column if not exists removed_reason text;
