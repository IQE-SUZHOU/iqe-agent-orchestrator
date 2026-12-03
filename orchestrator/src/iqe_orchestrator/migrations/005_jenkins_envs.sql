-- Jenkins 环境实体（005）：巡检计划按「环境 → pipeline → 地址」三层组织。
-- token 存库（仅 API 回显掩码、日志脱敏）；inspection_plans.pipelines 升级为
-- 对象数组 [{env_id, name, url}]，旧字符串数组读取侧兼容，无需数据迁移。
-- 幂等可重复执行。

create table if not exists jenkins_envs (
  env_id     text primary key,
  name       text not null unique,
  base_url   text not null,
  username   text not null default '',
  token      text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
