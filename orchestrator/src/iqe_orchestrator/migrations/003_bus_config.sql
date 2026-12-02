-- Event Bus 配置的改动台账（003）
-- 为什么单独一张表，不塞进 config_revisions：
--   config_revisions 是「整份文档的一个版本」（节点清单 / Agent 契约），发布语义是「这一版生效」；
--   而 Event Bus 页改的是 8 个 agent 的单个字段，运维要的是流水账——
--   谁在什么时候把 monitor 的 prefetch 从 1 改成 2、当时为什么改、broker 那边到底落没落。
--   塞进 config_revisions 会让「配置页的每次点击」都变成一个待发布的文档版本，语义不对。
-- 生效动作可能是「热改绑定」「写配置文件」「要重建队列」三种之一，所以 applied 单独一列，
--   不要靠 changed 去猜有没有落到 broker。
create table if not exists bus_config_changes (
  id         bigserial primary key,
  stage      text not null,
  changed    jsonb not null default '[]'::jsonb,   -- ["prefetch","binding_key"]
  before     jsonb not null default '{}'::jsonb,   -- 改前的 8 个字段
  after      jsonb not null default '{}'::jsonb,   -- 改后
  note       text,                                 -- 运维写的一句话
  actor      text not null default 'web',
  applied    text not null default 'config',       -- config | rebinding | recreated | dry_run | broker_error
  detail     text,                                 -- 失败原因 / 丢弃消息数等人看的补充
  created_at timestamptz not null default now()
);
create index if not exists idx_bus_config_changes_stage on bus_config_changes(stage, created_at desc);
