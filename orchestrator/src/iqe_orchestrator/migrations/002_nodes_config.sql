-- 002：节点配置的真源（doc 09 §6.1 / P4）。
--
-- 运行时读的还是文件（<PLANS_DIR>/nodes/current.json，保持 contracts.py 那套「读文件」模型），
-- 这张表负责三件事：**不丢**（Pod 的 emptyDir 重启就清空）、**可审计**（谁在什么时候发了什么）、
-- **可回滚**（历史版本整份留档，回滚走同一条校验管道）。
--
-- 写权：只有编排层的发布路径（hotreload.publish）会写；Agent 与其它服务只读。

create table if not exists config_revisions (
  id            bigserial primary key,
  kind          text not null,          -- 'nodes' | 'contracts' | 'workflow'
  version       text not null,          -- '2026-11-27.2'，与 doc.meta.version 同值
  sha256        text not null,          -- doc_sha()：meta 之外的内容指纹
  doc           jsonb not null,         -- 整份文档，回滚时直接物化它
  status        text not null,          -- draft | published | retired
  note          text,
  actor         text,
  created_at    timestamptz not null default now(),
  published_at  timestamptz,
  unique (kind, version)
);

-- 「当前生效的那一版」查得最多；历史列表按发布时间倒序
create index if not exists idx_config_revisions_live
  on config_revisions(kind, status, published_at desc);
