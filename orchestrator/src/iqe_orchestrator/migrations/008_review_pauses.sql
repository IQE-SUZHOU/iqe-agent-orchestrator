-- 008_review_pauses.sql：per-task 定点评审暂停（设计稿 §6 复盘后方案）
-- 幂等：init_schema() 按文件名全量重放，二次执行 no-op。字段语义见旁路 008_review_pauses.md。

create table if not exists review_breakpoints (
    task_id    text not null,
    step_id    text not null,
    created_at timestamptz not null default now(),
    primary key (task_id, step_id)
);

create table if not exists review_pauses (
    pause_id     text primary key,
    task_id      text not null,
    gen          int  not null,
    step_id      text not null,
    attempt      int  not null,
    mode         text not null,
    agent_output jsonb not null,
    status       text not null default 'waiting',
    decision     jsonb,
    created_at   timestamptz not null default now(),
    decided_at   timestamptz,
    unique (task_id, gen, step_id, attempt)
);