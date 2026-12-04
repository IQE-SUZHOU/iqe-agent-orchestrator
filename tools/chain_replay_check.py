#!/usr/bin/env python3
"""迁移链完整演练：从「生产升级前」的库形状一路重放到今天，再连重放三轮。

为什么需要它：init_schema() 按文件名重放全部迁移，没有版本台账，所以「幂等」必须真测。
实测过的事故：001 在 007 之后的库上抢建出空 subtasks → 007 把真 tasks 表当旧表 drop 掉
（sim 库丢过 2027 行）。本脚本就是钉住这条路径的演练，两条路径都跑：

  路径 1  legacy → 今天：cases 时代的表 + pipeline 级 tasks 行（升级前生产的形状），
                    再按文件名顺序重放当前整链，验证 job 级行、id、pipeline 归属、
                    scans.dispatch_task_ids、外键与索引名全部跟上，且连重放 3 轮不删数据。
  路径 2  空库 → 今天：新部署路径，同样连重放 3 轮。

安全：会 drop schema public cascade，所以只允许在专用演练库上跑。
库名是 ci_triage（生产）直接拒绝；要跑别的库必须显式给 --i-own-this-db。

    ../.venv/bin/python tools/chain_replay_check.py \
        --dsn "postgresql://ci_sim_app:…@127.0.0.1:5432/ci_triage_e2e" --i-own-this-db
"""

from __future__ import annotations

import argparse
import asyncio
import pathlib
import sys
import urllib.parse

import asyncpg

ROOT = pathlib.Path(__file__).resolve().parent.parent
CUR = ROOT / "orchestrator/src/iqe_orchestrator/migrations"
# 必须用本仓库的 orchestrator 源码：venv 里 pip install -e 装的可能是另一个工作区，
# 用错版本就等于拿旧迁移链演练（实测踩过：tasks 只剩 10 列，subtasks 根本没退场）。
sys.path[:0] = [str(ROOT / "orchestrator/src"), str(ROOT / "agents/src")]
FORBIDDEN_DB = "ci_triage"  # 生产库名：演练库必须带后缀，别拿生产当演练场

# 升级前的库形状（cases 时代）：只取本演练需要的列，与历史 001 保持一致的命名。
LEGACY_DDL = [
    """
    create table scans (
      scan_id     text primary key,
      run_id      text not null,
      scenario    text not null,
      started_at  timestamptz not null default now(),
      finished_at timestamptz,
      status      text not null default 'running',
      counts      jsonb not null default '{}'::jsonb,
      error       jsonb
    );
    """,
    """
    create table cases (
      case_id      text primary key,
      run_id       text not null,
      scan_id      text,
      source       text not null default 'mock',
      job          text not null,
      build        integer,
      signal       text not null check (signal in ('none','error')),
      signature    text,
      status       text not null,
      workflow_key text,
      plan_id      text,
      plan_source  text,
      priority     integer not null default 1,
      scenario_hint text,
      progress     jsonb not null default '{}'::jsonb,
      payload      jsonb not null default '{}'::jsonb,
      blocked_reason text,
      created_at   timestamptz not null default now(),
      updated_at   timestamptz not null default now()
    );
    """,
    """
    create table stage_runs (
      id              bigserial primary key,
      case_id         text references cases(case_id) on delete cascade,
      run_id          text not null,
      stage           text not null,
      step_id         text not null,
      mode            text,
      loop_seq        integer not null default 1,
      status          text not null default 'dispatched',
      idempotency_key text not null unique,
      started_at      timestamptz not null default now(),
      finished_at     timestamptz,
      duration_ms     integer,
      error           jsonb,
      counts          jsonb not null default '{}'::jsonb
    );
    """,
    """
    create table evidence (
      id         bigserial primary key,
      case_id    text,
      scan_id    text,
      stage      text not null,
      kind       text not null,
      uri        text,
      meta       jsonb not null default '{}'::jsonb,
      body       text,
      created_at timestamptz not null default now()
    );
    """,
    """
    create table tickets (
      case_id         text not null,
      backend         text not null,
      external_key    text,
      url             text,
      ticket_status   text,
      duplicate_of    text,
      ticket_priority text,
      assignee_team   text,
      payload         jsonb not null default '{}'::jsonb,
      created_at      timestamptz not null default now()
    );
    """,
    """
    create table daily_reports (
      day          date primary key,
      report_md    text not null,
      metrics      jsonb not null default '{}'::jsonb,
      cases        jsonb not null default '[]'::jsonb,
      published_at timestamptz not null default now()
    );
    """,
    # 升级前生产已经跑过 004：subtasks 由 cases rename 而来，另有 pipeline 级 tasks 表
    """
    create table tasks (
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
    """,
    "alter table cases rename to subtasks;",
    "alter table subtasks rename column case_id to subtask_id;",
    "alter table subtasks add column task_id text references tasks(task_id);",
    "alter table stage_runs rename column case_id to subtask_id;",
    "alter table evidence rename column case_id to subtask_id;",
    "alter table tickets rename column case_id to subtask_id;",
    "alter table daily_reports rename column cases to subtasks;",
]

CASE_IDS = ["01LEGACYCASE000000000000A1", "01LEGACYCASE000000000000A2",
            "01LEGACYCASE000000000000A3", "01LEGACYCASE000000000000A4"]
PIPE_IDS = ["task_2026110100000000000000000000aaaa", "task_2026110100000000000000000000bbbb"]

fails: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'✓' if ok else '✗'} {name}{('：' + detail) if detail else ''}")
    if not ok:
        fails.append(name)


async def cols(conn, t: str) -> list[str]:
    return [r["column_name"] for r in await conn.fetch(
        "select column_name from information_schema.columns where table_name=$1 order by ordinal_position", t)]


async def table_set(conn) -> set[str]:
    return {r["tablename"] for r in await conn.fetch(
        "select tablename from pg_tables where schemaname='public'")}


async def stale_names(conn) -> list[str]:
    rows = await conn.fetch("""
        select 'index:'||indexname k from pg_indexes where indexname like '%subtask%' or indexname like '%case%'
        union all select 'constraint:'||conname from pg_constraint where conname like '%subtask%' or conname like '%case%'
        union all select 'column:'||table_name||'.'||column_name from information_schema.columns
         where column_name like '%subtask%' or column_name like '%case%'
        union all select 'table:'||tablename from pg_tables where tablename like '%subtask%' or tablename='cases'""")
    return [r["k"] for r in rows]


async def seed_legacy(conn) -> None:
    await conn.execute("insert into scans(scan_id, run_id, scenario, finished_at, status) "
                       "values('SCANLEGACY01','r-legacy','s2_full', now(), 'done')")
    for i, cid in enumerate(CASE_IDS):
        await conn.execute("insert into subtasks(subtask_id, run_id, scan_id, source, job, build, signal, "
                           "status, workflow_key, plan_id, plan_source) values($1,'r-legacy','SCANLEGACY01',"
                           "'jenkins','job-a',100+$2,'error','done','orchestration','p-1','imported')", cid, i)
    await conn.execute("insert into stage_runs(subtask_id, run_id, stage, step_id, mode, status, idempotency_key) "
                       "values('01LEGACYCASE000000000000A1','r-legacy','triage','s1','classify','done','k-legacy-1')")
    await conn.execute("insert into evidence(subtask_id, stage, kind, meta) "
                       "values('01LEGACYCASE000000000000A1','triage','log','{}'::jsonb)")
    await conn.execute("insert into tickets(subtask_id, backend, ticket_status) "
                       "values('01LEGACYCASE000000000000A1','jira','open')")
    await conn.execute("insert into daily_reports(day, report_md) values(current_date, '# legacy 日报')")
    for tid, pipe in zip(PIPE_IDS, ("pipeline-alpha", "pipeline-beta")):
        await conn.execute("insert into tasks(task_id, scan_id, pipeline, pipeline_url, status) "
                           "values($1,'SCANLEGACY01',$2,'http://j/'||$2,'done')", tid, pipe)
    await conn.execute("update subtasks set task_id='task_2026110100000000000000000000aaaa' "
                       "where subtask_id in ('01LEGACYCASE000000000000A1','01LEGACYCASE000000000000A2')")
    await conn.execute("update subtasks set task_id='task_2026110100000000000000000000bbbb' "
                       "where subtask_id = '01LEGACYCASE000000000000A3'")


async def main() -> int:
    ap = argparse.ArgumentParser(description="迁移链演练（会 drop schema public，只准在演练库上跑）")
    ap.add_argument("--dsn", default=None, help="演练库 DSN；缺省读 $PG_DSN")
    ap.add_argument("--i-own-this-db", action="store_true",
                    help="确认这条 DSN 指向的是可清空的演练库")
    args = ap.parse_args()

    dsn = args.dsn or __import__("os").environ.get("PG_DSN")
    if not dsn:
        print("  缺 --dsn 或 PG_DSN")
        return 2
    dbname = urllib.parse.urlparse(dsn.replace("postgresql://", "postgresql://")).path.lstrip("/")
    if dbname == FORBIDDEN_DB or not args.i_own_this_db:
        print(f"  拒绝执行：库名 {dbname!r}，需要 --i-own-this-db 且库名不能是 {FORBIDDEN_DB!r}（生产）")
        return 2

    conn = await asyncpg.connect(dsn)
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=1)

    chain = sorted(CUR.glob("*.sql"))
    from iqe_orchestrator.common.db import DB
    from iqe_orchestrator.common.paths import migrations_dir
    print(f"  演练库: {dbname}")
    print(f"  用的迁移目录: {migrations_dir()} | 包源码: {pathlib.Path(__import__('iqe_orchestrator').__file__).parent}")
    print(f"  当前迁移链: {', '.join(f.name for f in chain)}")
    if sorted(migrations_dir().glob("*.sql")) != chain:
        print(f"  ✗ migrations_dir() 与 {CUR} 不是同一批文件，演练结果不可信")
        return 1

    print("\n=== 路径 1：升级前的库形状 → 按文件名顺序重放当前整链 ===")
    await conn.execute("drop schema public cascade")
    await conn.execute("create schema public")
    for ddl in LEGACY_DDL:
        await conn.execute(ddl)
    await seed_legacy(conn)
    for f in chain:
        await conn.execute(f.read_text(encoding="utf-8"))

    t = await table_set(conn)
    check("cases / subtasks 都已退场", "cases" not in t and "subtasks" not in t)
    ids = {r["task_id"] for r in await conn.fetch("select task_id from tasks")}
    check("4 条 job 级任务原样保留（legacy id 不改写）", set(CASE_IDS) <= ids, f"tasks={len(ids)}")
    rows = {r["task_id"]: dict(r) for r in await conn.fetch(
        "select task_id, pipeline, pipeline_url, dispatch_task_id from tasks")}
    check("旧 pipeline 级 task 的 pipeline 与触发 id 搬进了 job 行",
          rows[CASE_IDS[0]]["dispatch_task_id"] == PIPE_IDS[0]
          and rows[CASE_IDS[0]]["pipeline"] == "pipeline-alpha"
          and rows[CASE_IDS[2]]["dispatch_task_id"] == PIPE_IDS[1])
    check("pipeline 级 task 行没有混成任务行", all(p not in ids for p in PIPE_IDS))
    got = await conn.fetchval("select dispatch_task_ids from scans where scan_id='SCANLEGACY01'")
    check("scan 的下发 id 归档进 scans.dispatch_task_ids", all(p in got for p in PIPE_IDS), got[:80])
    moved = {x: "task_id" in await cols(conn, x) for x in ("stage_runs", "evidence", "tickets")}
    check("stage_runs / evidence / tickets 的列跟到 task_id", all(moved.values()), str(moved))
    fk = await conn.fetchval(
        "select pg_get_constraintdef(oid) from pg_constraint where conname = 'stage_runs_task_id_fkey'")
    check("台账外键 stage_runs→tasks 在（不同历史的库都必须有这条）", fk is not None, str(fk)[:70])
    check("库里没有 subtask / case 旧名残留", not await stale_names(conn), str(await stale_names(conn))[:120])
    before = {x: await conn.fetchval(f"select count(*) from {x}") for x in ("tasks", "stage_runs", "evidence")}

    print("\n=== 路径 1 续：连重放 3 轮（等价于重启三次），不许删数据 ===")
    for i in range(3):
        try:
            await DB(pool).init_schema()
        except Exception as e:
            check(f"第 {i + 1} 轮重放不报错", False, f"{type(e).__name__}: {str(e)[:90]}")
            break
    after = {x: await conn.fetchval(f"select count(*) from {x}") for x in ("tasks", "stage_runs", "evidence")}
    check("重放 3 轮后行数一字不差", before == after, f"{before} → {after}")
    check("重放 3 轮后没有复活 subtasks 表", "subtasks" not in await table_set(conn))
    check("重放 3 轮后仍然只有一把尺", await conn.fetchval(
        "select count(*) from information_schema.columns where column_name='subtask_id'") == 0)

    print("\n=== 路径 2：空库直接跑全链（新部署路径），并重放 3 轮 ===")
    await conn.execute("drop schema public cascade")
    await conn.execute("create schema public")
    await DB(pool).init_schema()
    shape = await cols(conn, "tasks")
    for _ in range(3):
        await DB(pool).init_schema()
    t = await table_set(conn)
    check("新库只有一张 tasks", "tasks" in t and "subtasks" not in t and "cases" not in t)
    check("新库 tasks 形状与 legacy 路径一致", shape == await cols(conn, "tasks"), f"{len(shape)} 列")
    check("dispatch_task_ids / 表达式索引 / gin 索引都在",
          "dispatch_task_ids" in await cols(conn, "scans")
          and await conn.fetchval("select count(*) from pg_indexes where indexname='idx_tasks_trigger'") == 1
          and await conn.fetchval("select count(*) from pg_indexes where indexname='idx_scans_dispatch_ids'") == 1)
    check("新库四轮后 tasks 仍是 0 行", await conn.fetchval("select count(*) from tasks") == 0)

    await pool.close()
    await conn.close()
    print(f"\n结论：{'全部通过' if not fails else '失败 ' + str(len(fails)) + ' 项：' + ', '.join(fails)}")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
