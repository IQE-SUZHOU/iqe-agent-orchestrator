-- Case → task/subtask 体系重构（004）：
-- （001 现为 subtask 原生结构；004 仅对 cases 时代的老库执行 rename，新库自动跳过）
--   task    = pipeline 级巡检任务（taskid 在巡检拆分时生成，每个 pipeline 推一条 monitor 命令）
--   subtask = job 级分诊任务（原 cases 表；subtaskid = taskid 拼接 16 位随机数）
-- 幂等可重复执行；存量 cases 迁移后以原 ULID 作 subtask_id 保留、task_id 置 NULL（legacy）。

create table if not exists tasks (
  task_id      text primary key,
  scan_id      text references scans(scan_id) on delete set null,
  pipeline     text not null,
  pipeline_url text,
  source       text not null default 'jenkins',
  status       text not null default 'running',
  counts       jsonb not null default '{}'::jsonb,
  error        jsonb,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now()
);
create index if not exists idx_tasks_scan on tasks(scan_id);
create index if not exists idx_tasks_created on tasks(created_at desc);

-- cases → subtasks：表名与主键列一起改（Postgres 会自动跟随 FK 依赖更新引用）。
-- rename 没有 IF NOT EXISTS，用 DO 块保证幂等。
DO $$ BEGIN
  IF to_regclass('cases') IS NOT NULL THEN
    IF to_regclass('subtasks') IS NOT NULL THEN
      -- 防御：001 若在 cases 时代的库上抢建过空 subtasks 表会挡住 rename；确认是空的才清掉
      IF EXISTS (SELECT 1 FROM subtasks LIMIT 1) THEN
        RAISE EXCEPTION 'cases 与 subtasks 并存且 subtasks 非空，无法自动迁移（请人工确认数据）';
      END IF;
      DROP TABLE subtasks;
    END IF;
    ALTER TABLE cases RENAME TO subtasks;
  END IF;
END $$;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'subtasks' AND column_name = 'case_id') THEN
    ALTER TABLE subtasks RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;
-- 老库的报告列名随术语更名（graph.py writer subtask_report 落 subtask_report 列）。
-- 兼容两列并存：001 已先建出 subtask_report 时不能直接 rename，回填数据后清旧列。
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'subtasks' AND column_name = 'case_report') THEN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'subtasks' AND column_name = 'subtask_report') THEN
      UPDATE subtasks SET subtask_report = case_report
        WHERE case_report IS NOT NULL AND subtask_report IS NULL;
      ALTER TABLE subtasks DROP COLUMN case_report;
    ELSE
      ALTER TABLE subtasks RENAME COLUMN case_report TO subtask_report;
    END IF;
  END IF;
END $$;

-- 007 之后的库没有 subtasks 表了：这两句必须判存在性，否则重放直接报错。
DO $$ BEGIN
  IF to_regclass('subtasks') IS NOT NULL THEN
    ALTER TABLE subtasks ADD COLUMN IF NOT EXISTS task_id text REFERENCES tasks(task_id);
    CREATE INDEX IF NOT EXISTS idx_subtasks_task ON subtasks(task_id);
  END IF;
END $$;

DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'stage_runs' AND column_name = 'case_id') THEN
    ALTER TABLE stage_runs RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'evidence' AND column_name = 'case_id') THEN
    ALTER TABLE evidence RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'tickets' AND column_name = 'case_id') THEN
    ALTER TABLE tickets RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'reviews' AND column_name = 'case_id') THEN
    ALTER TABLE reviews RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'plans' AND column_name = 'case_id') THEN
    ALTER TABLE plans RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;

-- 其余带 subtask_id（原 case_id）引用列的次级表（001 全量对齐）
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'dlq' AND column_name = 'case_id') THEN
    ALTER TABLE dlq RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'remediations' AND column_name = 'case_id') THEN
    ALTER TABLE remediations RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'verifications' AND column_name = 'case_id') THEN
    ALTER TABLE verifications RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'regressions' AND column_name = 'case_id') THEN
    ALTER TABLE regressions RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'kb_entries' AND column_name = 'case_id') THEN
    ALTER TABLE kb_entries RENAME COLUMN case_id TO subtask_id;
  END IF;
END $$;

-- 日报里的 Case 台账列随术语更名（reporting.py 同步改为写 subtasks）
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'daily_reports' AND column_name = 'cases') THEN
    ALTER TABLE daily_reports RENAME COLUMN cases TO subtasks;
  END IF;
END $$;

-- 索引收口：rename 只改表/列名，索引名不跟随——001 的 DO 块又在 rename 前跳过了
-- 新名索引（当时列还叫 case_id），存量库迁移后必须在这里补齐新名索引、
-- 清掉跟随 rename 的旧名冗余索引，并把主键索引名对齐。
DO $$ BEGIN
  IF to_regclass('subtasks') IS NOT NULL THEN
    create index if not exists idx_subtasks_status on subtasks(status);
    create index if not exists idx_subtasks_created on subtasks(created_at desc);
    ALTER INDEX IF EXISTS cases_pkey RENAME TO subtasks_pkey;
    drop index if exists idx_cases_status;
    drop index if exists idx_cases_created;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'stage_runs' AND column_name = 'subtask_id') THEN
    create index if not exists idx_stage_runs_subtask on stage_runs(subtask_id, started_at);
    drop index if exists idx_stage_runs_case;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'evidence' AND column_name = 'subtask_id') THEN
    create index if not exists idx_evidence_subtask on evidence(subtask_id, id);
    drop index if exists idx_evidence_case;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'tickets' AND column_name = 'subtask_id') THEN
    create unique index if not exists uniq_tickets_subtask_backend on tickets(subtask_id, backend);
    drop index if exists uniq_tickets_case_backend;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'reviews' AND column_name = 'subtask_id') THEN
    create index if not exists idx_reviews_subtask on reviews(subtask_id, loop_seq);
    drop index if exists idx_reviews_case;
  END IF;
END $$;
