-- 006：workflow 版本管理 + task/subtask 绑定版本 + 节点级台账补列
--
-- 背景（见 docs/architecture/10-前端编排驱动执行与路由DSL规划.md 的 B2/B3/B4/B6，以及
-- PLAN-workflow-single-versioning.md）：编排层要收敛成「唯一 workflow + 版本链」，画布是
-- 唯一可编辑源，执行层吃的是编译产物 steps，每个 case 开局钉死它跑的是哪一版。
--
-- 为什么不照 doc10:464 的原口径「无新表、草稿发布都塞 config_revisions(kind='workflow')」：
--   1) subtasks 要能按版本追溯甚至 FK 到版本快照，config_revisions 是通用文档表，
--      被 FK 之后 nodes/contracts 的世代语义会被牵连；
--   2) 「同一 workflow 只允许一个生效版本」需要部分唯一索引，通用表给不了硬约束；
--   3) 今天草稿走 config_put，它把 key 写进 version 列（common/db.py:623-626），
--      同 key 再保存直接覆盖 → 草稿没有历史、没有回滚。发布产物必须换一张有版本号的表。
-- 草稿本身暂时仍留在 config_revisions(kind='workflow_drafts')，kind 收敛另议（doc10 B2/B3）。
--
-- 版本号为整数递增：对齐 workflows.version（001:155）与 plan.py:406 Workflow.version: int，
-- 不换 nodes 的 'YYYY-MM-DD.N'，也不换 contracts 的 'YYYY.MM.DD.HHMMSS'。

-- ---------- 版本链（key + version 一版一行，历史整份留档） ----------
create table if not exists workflow_revisions (
  id             bigserial primary key,
  key            text not null,                       -- 等于 workflows.key（V1 只有 'orchestration'）
  version        integer not null,                    -- 每个 key 从 1 递增
  status         text not null default 'draft',       -- draft | published | retired
  active         boolean not null default false,      -- 同一 key 只允许一条 true（见下面的部分唯一索引）
  title          text,
  canvas         jsonb not null default '{}'::jsonb,  -- 画布原文：nodes/edges/分支（UI 回显与重放编译）
  steps          jsonb not null default '[]'::jsonb,  -- 编译产物：执行层吃这个（plan.schema.json 形状）
  branch_map     jsonb not null default '{}'::jsonb,  -- {step_id: [when 分支]}，字段驱动分支的执行形态
  contract_pins  jsonb not null default '{}'::jsonb,  -- {mode_key: {version, digest}}，编译期钉契约
  sha256         text not null,                       -- {key, steps} 内容指纹（不采信写入方传的 sha）
  validator      text,                                -- 'workflow-validator/v2'
  step_count     integer,
  violations     jsonb not null default '[]'::jsonb,  -- 不可发布时把违规留档，排障有据
  note           text,
  actor          text,
  created_at     timestamptz not null default now(),
  published_at   timestamptz,
  unique (key, version)
);
-- 索引与补列要挑「表主」：workflow_revisions / workflows 有可能是运维账号建的
-- （一次性搬迁或演练时用超户跑过 006，本机与生产都出现过），业务角色对别人的表
-- 既不能建索引也不能补列，PG 会直接抛 "must be owner of table …"，
-- 而 init_schema 是每次启动都跑的——现象就是编排层起不来。
-- 规则：目标状态已经达成就跳过；没达成又没权限，就把话说清楚，不要留半套结构。
DO $$
declare
  wfrev_owner text;
  wf_owner    text;
begin
  select tableowner into wfrev_owner from pg_tables where tablename = 'workflow_revisions';
  select tableowner into wf_owner    from pg_tables where tablename = 'workflows';

  if not (exists (select 1 from pg_indexes where indexname = 'idx_workflow_revisions_live')
          and exists (select 1 from pg_indexes where indexname = 'uniq_workflow_revisions_active')) then
    if wfrev_owner is distinct from current_user then
      raise exception 'workflow_revisions 的表主是 %，当前角色 % 无权补建它的索引（uniq_workflow_revisions_active 是「生效版本唯一」的硬约束，不能少）。请用表主身份重跑 006，或 alter table workflow_revisions owner to %',
        wfrev_owner, current_user, current_user;
    end if;
    create index if not exists idx_workflow_revisions_live
      on workflow_revisions(key, status, published_at desc);      -- 名字照 idx_config_revisions_live
    create unique index if not exists uniq_workflow_revisions_active
      on workflow_revisions(key) where active;                    -- 「切换生效版本」的硬约束
  end if;

  if not (exists (select 1 from information_schema.columns
                   where table_name = 'workflows' and column_name = 'active_version')
          and exists (select 1 from information_schema.columns
                   where table_name = 'workflows' and column_name = 'canvas')
          and exists (select 1 from information_schema.columns
                   where table_name = 'workflows' and column_name = 'step_count')) then
    if wf_owner is distinct from current_user then
      raise exception 'workflows 的表主是 %，当前角色 % 无权补列（active_version/canvas/step_count 是版本切换的落库字段）。请用表主身份重跑 006，或 alter table workflows owner to %',
        wf_owner, current_user, current_user;
    end if;
    -- ---------- workflows 表升级为「身份 + 当前生效版本」的镜像 ----------
    -- 语义变化：从今天「YAML 注册表的只读镜像」改成「active 版本的可读投影」，
    -- 由 db.workflow_publish/workflow_activate 写，不再由启动装载覆盖。
    alter table workflows add column if not exists active_version integer not null default 1;
    alter table workflows add column if not exists canvas        jsonb;   -- 当前版本的画布，大屏/编辑器回显
    alter table workflows add column if not exists step_count    integer;
  end if;
end $$;

-- ---------- 绑定：每个 case 记住自己跑的是哪一版 ----------
-- workflow_version 落成列（不是只塞 progress jsonb）：要按版本统计、要建索引、要排障直查。
DO $$ BEGIN
IF to_regclass('subtasks') IS NOT NULL THEN
  alter table subtasks add column if not exists workflow_version integer;
  alter table subtasks add column if not exists workflow_sha256  text;
  -- 顺带补今天的一个真缺口：nodes_version 只在正常收尾时写进 progress（graph.py:315），
  -- 中途崩溃就查不到这一轮钉的是哪一代节点配置。
  alter table subtasks add column if not exists nodes_version    text;
  alter table subtasks add column if not exists cursor           integer;   -- 续跑游标（今天只在 progress 里）
  create index if not exists idx_subtasks_workflow_version on subtasks(workflow_version);
  -- 「按 task 找未完成 subtask」今天只能全表扫：补复合索引
  create index if not exists idx_subtasks_task_status on subtasks(task_id, status);

END IF;
END $$;

alter table tasks add column if not exists workflow_key     text;
alter table tasks add column if not exists workflow_version integer;

alter table plans add column if not exists workflow_version integer;

-- ---------- 节点级台账：不新表，stage_runs 本来就是逐跳台账，补三列就够 ----------
alter table stage_runs add column if not exists branch_id       text;  -- 命中了画布上哪个分支（含 fallback）
alter table stage_runs add column if not exists next_step_id    text;  -- 编译期已定的下一节点
alter table stage_runs add column if not exists workflow_version integer;

-- ---------- 回填：已有 workflows 行（今天三份 YAML 镜像）各登记一个 v1 版本 ----------
-- 只回填一次（有历史就不动），与 hotreload.config_seed 的「有历史绝不覆盖」同一口径。
do $$
declare
  r record;
  doc_sha text;
begin
  for r in select key, title, steps from workflows where source = 'file' loop
    if exists (select 1 from workflow_revisions where key = r.key) then
      continue;
    end if;
    doc_sha := md5(coalesce(r.steps::text, '[]'));
    insert into workflow_revisions(key, version, status, active, title, canvas, steps, sha256,
                                   validator, step_count, note, actor, published_at)
    values (r.key, 1, 'published', true, r.title, '{}'::jsonb, coalesce(r.steps::jsonb, '[]'::jsonb),
            doc_sha, 'workflow-validator/v1-import',
            jsonb_array_length(coalesce(r.steps::jsonb, '[]'::jsonb)),
            '从 YAML 注册表回填的历史基线（迁移 006）', 'migration-006', now());
    update workflows set active_version = 1, step_count = jsonb_array_length(coalesce(r.steps::jsonb, '[]'::jsonb))
      where key = r.key;
  end loop;
end $$;
