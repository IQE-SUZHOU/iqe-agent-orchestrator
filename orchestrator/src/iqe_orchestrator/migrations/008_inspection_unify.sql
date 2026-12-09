-- 008：巡检统一下发型 {url, build}（方案 v1.5，无存量绿地：旧形状计划一律作废，不做迁移）
--
-- inspection_plans.pipelines 的 jsonb 内容直接换成新形状
--   [{url, build?: int|"auto", env_id?}]，列本身不变；
-- execs.watched：本轮是 watch 轮（台账徽章「盯 #N · 第 R 轮」的过滤位）；
-- plans.watch_state：watch 会话上下文 {build, round, started_at, session, dispatch_task_id}，
--   编排层重启后按它续盯；计划停（完成/超时）即清回 null。
alter table inspection_execs add column if not exists watched boolean not null default false;
alter table inspection_plans add column if not exists watch_state jsonb;
