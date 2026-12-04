-- 007_single_task_id.sql：取消 subtask 概念，tasks 成为唯一任务表
--
-- 口径（用户确认，与 common/ids.py 一致）：
--   task_<32位时间戳>_<16位随机>          下发给 monitor 的「触发 id」：不占 tasks 行，
--                                         归档在 scans.dispatch_task_ids，并写进每个派生 task
--   task_<32位时间戳>_<16位随机>_0        monitor 只回一个 jenkins pipeline job
--   task_<32位时间戳>_<16位随机>_<rand16> 回了多个 job，每个 task 各带一个新的 16 位随机段
-- 反查「最后 16 位 → 当时触发的 taskid」：走表达式索引 idx_tasks_trigger
--   （split_part(task_id, '_', 3)，`task_` 前缀占第 1 段）；Python 侧 ids.trigger_rand()。
--
-- 与 004 的关系：004 把「pipeline 级 task」和「job 级 subtask」分成两张表；本迁移取消前者
-- （pipeline 级只作为一次下发存在于 scans），把 job 级升格为唯一任务表。原 pipeline 级 task 的
-- pipeline / pipeline_url / 触发 id 搬到 job 行，信息不丢。
--
-- 幂等：init_schema() 会按文件名全量重放，所有动作都先判断存在性；改名后的二次重放是 no-op。

-- ---------- 1) scans 承接「下发/触发」这一层 ----------
alter table scans add column if not exists dispatch_task_ids jsonb not null default '[]'::jsonb;

do $$
declare
    t text;
begin
    -- ---------- 2) 旧的 job 级表还在 → 做一次性合并 ----------
    if exists (select 1 from information_schema.tables
                where table_schema = 'public' and table_name = 'subtasks') then

        alter table subtasks add column if not exists pipeline text;
        alter table subtasks add column if not exists pipeline_url text;
        alter table subtasks add column if not exists dispatch_task_id text;

        -- 2a) 旧 pipeline 级 task 的 pipeline 信息与触发 id 搬到 job 行
        update subtasks s
           set pipeline = t.pipeline,
               pipeline_url = t.pipeline_url,
               dispatch_task_id = t.task_id
          from tasks t
         where s.task_id = t.task_id;

        -- 2b) 每个 scan 的下发 id 列表归档到 scans（一个 scan 可下发多个 pipeline）
        update scans s
           set dispatch_task_ids = (
               select coalesce(jsonb_agg(t.task_id order by t.created_at), '[]'::jsonb)
                 from tasks t where t.scan_id = s.scan_id)
         where s.dispatch_task_ids = '[]'::jsonb;

        -- 2c) pipeline 级表退场：它的状态与计数本来就由 scans(status/counts/error) 承接。
        --     CASCADE 顺带拆掉 subtasks_task_id_fkey（旧「job→pipeline」外键），正是本迁移要取消的关系。
        drop table if exists tasks cascade;

        -- 2d) 旧的 pipeline 链接列让位给新 task_id（值已在 2a 落进 dispatch_task_id）
        alter table subtasks drop column if exists task_id;
        drop index if exists idx_subtasks_task_status;

        -- 2e) job 级升格为唯一任务表
        alter table subtasks rename to tasks;
        alter table tasks rename column subtask_id to task_id;
        if exists (select 1 from information_schema.columns
                    where table_schema = 'public' and table_name = 'tasks'
                      and column_name = 'subtask_report') then
            alter table tasks rename column subtask_report to task_report;
        end if;
    end if;

    -- ---------- 3) 其余表：subtask_id 列统一改名 task_id ----------
    foreach t in array array['dlq', 'evidence', 'kb_entries', 'plans', 'regressions',
                             'remediations', 'reviews', 'tickets', 'verifications', 'stage_runs']
    loop
        if exists (select 1 from information_schema.columns
                    where table_schema = 'public' and table_name = t and column_name = 'subtask_id') then
            execute format('alter table %I rename column subtask_id to task_id', t);
        end if;
    end loop;

    if exists (select 1 from information_schema.columns
                where table_schema = 'public' and table_name = 'daily_reports'
                  and column_name = 'subtasks') then
        alter table daily_reports rename column subtasks to tasks;
    end if;

    -- ---------- 4) 剩下那处外键重指 ----------
    -- 两个名字都可能出现：老库改名后留下的 stage_runs_case_id_fkey，与新建库 PG 自动命名的
    -- stage_runs_subtask_id_fkey（PG 不会随列改名自动改约束名）。统一收敛成 stage_runs_task_id_fkey。
    if exists (select 1 from pg_constraint where conname = 'stage_runs_case_id_fkey') then
        alter table stage_runs rename constraint stage_runs_case_id_fkey to stage_runs_task_id_fkey;
    end if;
    if exists (select 1 from pg_constraint where conname = 'stage_runs_subtask_id_fkey') then
        alter table stage_runs rename constraint stage_runs_subtask_id_fkey to stage_runs_task_id_fkey;
    end if;

    -- ---------- 5) 索引：改名对齐 + 反查用的表达式索引 ----------
    if exists (select 1 from pg_indexes where indexname = 'idx_stage_runs_subtask') then
        alter index idx_stage_runs_subtask rename to idx_stage_runs_task;
    end if;
    if exists (select 1 from pg_indexes where indexname = 'idx_evidence_subtask') then
        alter index idx_evidence_subtask rename to idx_evidence_task;
    end if;
    if exists (select 1 from pg_indexes where indexname = 'idx_reviews_subtask') then
        alter index idx_reviews_subtask rename to idx_reviews_task;
    end if;
    if exists (select 1 from pg_indexes where indexname = 'idx_subtasks_status') then
        alter index idx_subtasks_status rename to idx_tasks_status;
    end if;
    if exists (select 1 from pg_indexes where indexname = 'idx_subtasks_created') then
        alter index idx_subtasks_created rename to idx_tasks_created;
    end if;

    -- 触发随机段：给「只记得最后 16 位」的排查路径用（DLQ 文本、日志、大屏点击）。
    -- 注意：只见过 001~003 的库（还没有 tasks 表）也必须能重放，所以先判存在性。
    if exists (select 1 from information_schema.tables
                where table_schema = 'public' and table_name = 'tasks') then
        create index if not exists idx_tasks_trigger on tasks ((split_part(task_id, '_', 3)));
        create index if not exists idx_tasks_dispatch on tasks(dispatch_task_id);
    end if;
    create index if not exists idx_scans_dispatch_ids on scans using gin (dispatch_task_ids jsonb_path_ops);
end $$;
