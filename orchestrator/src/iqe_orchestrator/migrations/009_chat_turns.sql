-- 009：聊天台账（chat_turns）
--
-- 为什么要有这张表：浏览器把聊天那条流掐掉时（关标签页、点停止、Firefox 的
-- "Error in input stream"），页面上只剩一句「流中断」，看着像失败。可服务端那一轮
-- 常常照样跑完，**已经发生的写也不会撤回**。中继陪跑读完以后把结论落这里，
-- 页面就能问「这一轮到底跑出了什么」，而不是让用户重问一遍——在带写操作的轮次里，
-- 重问一遍是危险动作。
--
-- 存的是「服务端收到了什么」，不是「页面渲染了什么」：partial 分开记这两个状态。
create table if not exists chat_turns (
    id bigserial primary key,
    session_id text,                       -- 页面侧会话 id；助手新建的会话由 meta 帧补上
    question text not null,
    answer text,                           -- 正文（增量拼接，或模型只给全文时的全文）
    reasoning text,                        -- 思考链原文；界面上进「思考」折叠块，不进正文
    tools jsonb not null default '[]'::jsonb,      -- 这一轮跑过的工具名，按发生顺序
    usage jsonb not null default '{}'::jsonb,      -- 最后一次的 token 记账（下划线口径）
    model text,
    provider text,
    outcome text not null,                 -- 完成 / 客户端先挂 / 上游报错 / 助手不可达 / …
    error text,                            -- 给页面的那句失败话，或陪跑超限的说明
    frames integer not null default 0,     -- 真正推给页面的数据帧
    keepalives integer not null default 0, -- 补的保活注释帧：安静有多久，这里有证据
    first_frame_ms integer,                -- 首帧延迟；没出帧为 null
    elapsed_s numeric(8, 2),
    partial boolean not null default false, -- 上游没说完就被截断：这条答案不完整
    created_at timestamptz not null default now()
);

-- 取回是按会话查最近几条，没有这个索引就是全表扫
create index if not exists chat_turns_session_created_idx
    on chat_turns (session_id, created_at desc);
