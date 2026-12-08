-- CI Triage Agent Pipeline：编排层状态库（幂等，可重复执行）
-- 存量 cases 时代的库：subtasks 由 004 把 cases rename 而来，001 不能抢建空表挡住 rename；
-- 引用 subtask_id（或依赖 subtasks 表）的语句一律 DO 块保护——否则每轮启动重跑 001
-- 会在老列名（stage_runs.case_id 等）上炸掉整个隐式事务，编排层起不来。
DO $$ BEGIN
  -- 判据 dispatch_task_id：这一列只在 007 之后存在。没有它，007 之后的库每次启动都会被
  -- 抢建出一张空 subtasks，而 007 会把它当成「旧的 job 级表」再合并一次，把真 tasks 表 drop 掉。
  IF to_regclass('subtasks') IS NULL AND to_regclass('cases') IS NULL
     AND NOT EXISTS (SELECT 1 FROM information_schema.columns
                     WHERE table_name = 'tasks' AND column_name = 'dispatch_task_id') THEN
    create table subtasks (
      subtask_id       text primary key,
      run_id        text not null,
      scan_id       text,
      source        text not null default 'mock',
      job           text not null,
      build         integer,
      signal        text not null check (signal in ('none','error')),
      signature     text,
      status        text not null,
      workflow_key  text,
      plan_id       text,
      plan_source   text,
      priority      integer not null default 1,
      scenario_hint text,
      progress      jsonb not null default '{}'::jsonb,
      payload       jsonb not null default '{}'::jsonb,
      blocked_reason text,
      created_at    timestamptz not null default now(),
      updated_at    timestamptz not null default now()
    );
  END IF;
END $$;
DO $$ BEGIN
  IF to_regclass('subtasks') IS NOT NULL THEN
    create index if not exists idx_subtasks_status on subtasks(status);
    create index if not exists idx_subtasks_created on subtasks(created_at desc);
    alter table subtasks add column if not exists subtask_report jsonb;
  END IF;
END $$;

create table if not exists scans (
  scan_id     text primary key,
  run_id      text not null,
  scenario    text,
  started_at  timestamptz not null default now(),
  finished_at timestamptz,
  status      text not null default 'running',
  counts      jsonb not null default '{}'::jsonb,
  error       jsonb
);

create table if not exists stage_runs (
  id              bigserial primary key,
  subtask_id         text references subtasks(subtask_id) on delete cascade,
  run_id          text not null,
  scan_id         text,
  stage           text not null,
  step_id         text not null,
  mode            text,
  attempt         integer not null default 1,
  status          text not null default 'dispatched',
  idempotency_key text not null unique,
  started_at      timestamptz not null default now(),
  finished_at     timestamptz,
  latency_ms      integer,
  output          jsonb,
  error           jsonb
);
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'stage_runs' AND column_name = 'subtask_id') THEN
    create index if not exists idx_stage_runs_subtask on stage_runs(subtask_id, started_at);
  END IF;
END $$;
create index if not exists idx_stage_runs_stage on stage_runs(stage, started_at desc);

create table if not exists evidence (
  id         bigserial primary key,
  subtask_id    text,
  scan_id    text,
  stage      text not null,
  kind       text not null,
  uri        text,
  meta       jsonb not null default '{}'::jsonb,
  body       text,
  created_at timestamptz not null default now()
);
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'evidence' AND column_name = 'subtask_id') THEN
    create index if not exists idx_evidence_subtask on evidence(subtask_id, id);
  END IF;
END $$;
create index if not exists idx_evidence_scan on evidence(scan_id, id);

create table if not exists tickets (
  subtask_id        text not null,
  backend        text not null,
  external_key   text,
  url            text,
  ticket_status  text,
  duplicate_of   text,
  ticket_priority text,
  assignee_team  text,
  payload        jsonb not null default '{}'::jsonb,
  created_at     timestamptz not null default now()
);
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'tickets' AND column_name = 'subtask_id') THEN
    create unique index if not exists uniq_tickets_subtask_backend on tickets(subtask_id, backend);
  END IF;
END $$;

create table if not exists reviews (
  id             bigserial primary key,
  subtask_id        text not null,
  verdict        text not null,
  reason_code    text,
  requested_info jsonb not null default '[]'::jsonb,
  checks         jsonb not null default '[]'::jsonb,
  quality        jsonb not null default '{}'::jsonb,
  loop_seq       integer not null default 1,
  created_at     timestamptz not null default now()
);
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'reviews' AND column_name = 'subtask_id') THEN
    create index if not exists idx_reviews_subtask on reviews(subtask_id, loop_seq);
  END IF;
END $$;

create table if not exists daily_reports (
  day         date primary key,
  report_md   text not null,
  metrics     jsonb not null default '{}'::jsonb,
  subtasks       jsonb not null default '[]'::jsonb,
  published_at timestamptz not null default now()
);

create table if not exists msg_dedup (
  dedup_key  text primary key,
  stage      text not null,
  consumed_by text,
  created_at timestamptz not null default now()
);
create index if not exists idx_msg_dedup_created on msg_dedup(created_at);

create table if not exists workflows (
  key        text primary key,
  title      text,
  enabled    boolean not null default true,
  priority   integer not null default 0,
  match      jsonb not null default '{}'::jsonb,
  steps      jsonb not null default '[]'::jsonb,
  source     text,
  version    integer not null default 1,
  updated_at timestamptz not null default now()
);

create table if not exists plans (
  plan_id      text primary key,
  subtask_id      text,
  source       text not null,
  workflow_key text,
  degraded     boolean not null default false,
  file_path    text,
  yaml_sha256  text,
  validator    text,
  steps        jsonb not null default '[]'::jsonb,
  rationale    text,
  model        text,
  created_at   timestamptz not null default now()
);

create table if not exists dlq (
  id              bigserial primary key,
  stage           text,
  idempotency_key text,
  subtask_id         text,
  reason          text,
  original_routing_key text,
  redelivered     boolean not null default false,
  body            text,
  created_at      timestamptz not null default now()
);

-- LangGraph checkpoint 表由 AsyncPostgresSaver.setup() 自动创建（langgraph_ai_*）

-- ---------------------------------------------------------------- 12 步流水线（4a / 5a / 5b / 6c / 闸门）
-- reviews 增加 gate 列：同一 Subtask 会依次过 gate1 / gate2 / gate3。
alter table reviews add column if not exists gate text;

create table if not exists remediations (
  subtask_id      text primary key,
  change_type  text,
  target       text,
  fixed        boolean not null default false,
  work_item_key text,
  risk         text,
  diff_summary text,
  payload      jsonb not null default '{}'::jsonb,
  created_at   timestamptz not null default now()
);

create table if not exists verifications (
  subtask_id       text not null,
  mode          text not null,          -- evidence(4b) | verify(5a)
  reproducible  text,
  fix_verified  boolean,
  attempts      integer not null default 0,
  payload       jsonb not null default '{}'::jsonb,
  created_at    timestamptz not null default now(),
  primary key (subtask_id, mode)
);

create table if not exists regressions (
  subtask_id      text not null,
  mode         text not null,           -- check(5b) | bisect(6c)
  is_regression boolean,
  guilty_commit text,
  guilty_pr    text,
  confidence   numeric,
  payload      jsonb not null default '{}'::jsonb,
  created_at   timestamptz not null default now(),
  primary key (subtask_id, mode)
);

create table if not exists kb_entries (
  id           bigserial primary key,
  kind         text not null,
  component    text not null,
  signature    text,
  summary      text not null,
  subtask_id      text,
  created_at   timestamptz not null default now()
);
create index if not exists idx_kb_entries_lookup on kb_entries(component, signature);

-- ── 巡检计划（2026-12 重新实现）────────────────────────────────────────────
-- 「巡检」= 一条计划：选定的 Jenkins pipeline 列表 + 一种触发策略 + 参数。
-- 什么时候该跑（next_run_at）落库，编排层重启也不用重新猜；每轮执行另记台账。
create table if not exists inspection_plans (
  plan_id      text primary key,
  name         text not null,
  pipelines    jsonb not null default '[]'::jsonb,   -- Jenkins job 全名，可含文件夹路径（"team/job-a"）
  strategy     text not null,                        -- once | at | interval | daily | cron
  params       jsonb not null default '{}'::jsonb,   -- {at, interval_s, daily_at, cron}
  lookback     text not null default '24h',          -- 每轮往回看多长时间
  scenario     text,                                 -- Agent 侧数据源夹具名（Mock 口径）
  enabled      boolean not null default true,
  next_run_at  timestamptz,                          -- 策略算出的下次时刻；null = 不会再自动跑
  last_run_at  timestamptz,
  last_scan_id text,
  last_error   jsonb,
  run_count    integer not null default 0,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now()
);
create index if not exists idx_inspection_plans_due on inspection_plans(enabled, next_run_at);

create table if not exists inspection_execs (
  exec_id     text primary key,
  plan_id     text not null,
  scan_id     text,                                  -- 关联 scans.scan_id（那轮 Monitor 的实际记录）
  fire_reason text not null,                         -- schedule | manual
  pipelines   jsonb not null default '[]'::jsonb,    -- 本轮实际下发的 pipeline（留痕，计划后来被改也不影响历史）
  status      text not null default 'running',       -- running | done | blocked
  counts      jsonb not null default '{}'::jsonb,
  error       jsonb,
  started_at  timestamptz not null default now(),
  finished_at timestamptz
);
create index if not exists idx_inspection_execs_plan on inspection_execs(plan_id, started_at desc);
