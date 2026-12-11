-- 011_recovery_scans.sql：启动恢复扫描落库持久化（doc 16 §5.3 恢复成功率口径修正）
-- resume_incomplete 的 scanned/resumed 原先只进进程内计数器（重启归零），而恢复成功率
-- 恰恰在重启最频繁的场景最需要历史；改每次启动扫描落一行，stats 端 SUM 聚合全表累计。
-- 编排层单实例（不变量 4）且 resume_incomplete 每进程只跑一次，无并发写，不设唯一键。
-- 幂等：init_schema() 按文件名全量重放，二次执行 no-op。字段语义见旁路 011_recovery_scans.md。

create table if not exists recovery_scans (
  id             bigserial primary key,
  scanned        integer not null default 0,
  resumed        integer not null default 0,
  recovery_failed integer not null default 0,
  skipped_busy   integer not null default 0,
  created_at     timestamptz not null default now()
);
