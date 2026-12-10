-- A1 结果缓存：防重复账本存完整 result envelope，供重复命令重发（说明见 002_result_cache.md）
alter table msg_dedup add column if not exists result jsonb;