"""迁移链重放安全性（集成）：init_schema() 每次启动都重放全部迁移，这里钉住它不删数据。

背景（实测事故，两次）：
1. 001 会在「已经是 007 之后」的库上抢建出一张空 subtasks，007 于是把真正的 tasks 表
   当成旧 pipeline 级表 drop 掉——sim 库实测丢过 2027 行。修法是把「合没合过」写成硬标志
   （tasks.dispatch_task_id 有没有这列），001/004/006 也都对 subtasks 不存在的情况做了存在性判断。
2. venv 是 editable 安装，指向上一次 ``make install`` 的那个 worktree。在多 worktree 的仓库里，
   「跑测试」和「被测代码」可能来自两条分支——所以本文件先钉住被测的迁移链就是本 worktree 的。

这条用例只读 + 重放（重放就是服务启动时会做的事），对已迁移的库无副作用；
需要从头搭 legacy 库的完整演练请用 tools/chain_replay_check.py（要显式指定专用库）。

    PG_DSN="postgresql://ci_triage_app:…@127.0.0.1:5432/ci_triage" make test-integration
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import asyncpg
import pytest

pytestmark = pytest.mark.integration

PG = os.environ.get("PG_DSN", "postgresql://postgres@127.0.0.1:5432/ci_triage")
TABLES = ("tasks", "stage_runs", "evidence", "plans", "scans")
EXPECTED_CHAIN = [
    "001_init.sql",
    "002_nodes_config.sql",
    "003_bus_config.sql",
    "004_task_subtask.sql",
    "005_jenkins_envs.sql",
    "006_workflow_versions.sql",
    "007_single_task_id.sql",
]
REPO_ROOT = Path(__file__).resolve().parents[2]


def _with_conn(fn):
    """按仓库惯例：一次 asyncio.run 里开连接、跑完、关掉（跨 event loop 用连接会直接炸）。"""

    async def _main():
        try:
            conn = await asyncpg.connect(PG, timeout=20)
        except Exception as e:  # 环境没起来就别红：集成层按设计需要外部栈
            pytest.skip(f"PG 不可用：{type(e).__name__}: {e}")
        try:
            if await conn.fetchval("select to_regclass('public.tasks')") is None:
                pytest.skip("目标库还没有 tasks 表：先跑一次编排层启动或 tools/chain_replay_check.py")
            return await fn(conn)
        finally:
            await conn.close()

    return asyncio.run(_main())


async def _counts(conn) -> dict[str, int]:
    out = {}
    for t in TABLES:
        out[t] = await conn.fetchval(f"select count(*) from {t}")
    return out


async def _stale_names(conn) -> list[str]:
    rows = await conn.fetch(
        """
        select 'index:' || indexname k from pg_indexes
         where indexname like '%subtask%' or indexname like '%case%'
        union all
        select 'constraint:' || conname from pg_constraint
         where conname like '%subtask%' or conname like '%case%'
        union all
        select 'column:' || table_name || '.' || column_name from information_schema.columns
         where column_name like '%subtask%' or column_name like '%case%'
        union all
        select 'table:' || tablename from pg_tables
         where tablename like '%subtask%' or tablename = 'cases'
        """
    )
    return [r["k"] for r in rows]


def test_the_chain_under_test_is_this_worktrees():
    """钉住「被测的是这个 worktree」：editable 安装指到哪，测试就跑到哪。

    这条不连库，专门挡「改了 A 分支的迁移、绿的是 B 分支的迁移」这类假绿灯。
    """
    from iqe_orchestrator.common.paths import migrations_dir

    md = Path(migrations_dir()).resolve()
    assert md.is_relative_to(REPO_ROOT), f"导入的迁移链不在本 worktree：{md}（应为 {REPO_ROOT}/…/migrations）"
    names = sorted(p.name for p in md.glob("*.sql"))
    assert names == EXPECTED_CHAIN, names


def test_replaying_migrations_twice_keeps_every_row():
    """重放两轮 init_schema，行数必须一字不差——这是「每次启动都重放」的代价上限。"""
    from iqe_orchestrator.common.db import DB

    async def _run(conn):
        before = await _counts(conn)
        pool = await asyncpg.create_pool(PG, min_size=1, max_size=1)
        try:
            await DB(pool).init_schema()
            await DB(pool).init_schema()
        finally:
            await pool.close()
        after = await _counts(conn)
        assert after == before, f"重放迁移删了数据：{before} → {after}"
        return before

    _with_conn(_run)


def test_no_resurrected_subtasks_table():
    """007 之后不允许再有 subtasks / cases 表（001 抢建空表那条路已经封掉）。"""

    async def _run(conn):
        rows = await conn.fetch("select tablename from pg_tables where schemaname='public'")
        tables = {r["tablename"] for r in rows}
        assert "subtasks" not in tables and "cases" not in tables, sorted(tables)

    _with_conn(_run)


def test_task_id_is_the_only_ruler():
    """库里不能还有第二把尺：任何 subtask_id 列、任何旧名约束/索引都算回归。"""

    async def _run(conn):
        cols = await conn.fetch(
            "select table_name from information_schema.columns where column_name = 'subtask_id'"
        )
        assert not cols, [r["table_name"] for r in cols]
        stale = await _stale_names(conn)
        assert not stale, stale

    _with_conn(_run)


def test_reverse_lookup_index_exists_and_is_used():
    """「只记得最后 16 位」的排查路径靠 idx_tasks_trigger；顺便验证规划器真会选中它。"""

    async def _run(conn):
        assert await conn.fetchval(
            "select count(*) from pg_indexes where indexname = 'idx_tasks_trigger'"
        ) == 1, "缺 idx_tasks_trigger（split_part(task_id,'_',3) 表达式索引）"
        assert await conn.fetchval(
            "select count(*) from pg_indexes where indexname = 'idx_tasks_dispatch'"
        ) == 1
        rows = await conn.fetch(
            "explain select task_id from tasks where split_part(task_id,'_',3) = 'aaaaaaaaaaaaaaaa'"
        )
        plan = "\n".join(r["QUERY PLAN"] for r in rows)
        assert "idx_tasks_trigger" in plan, plan[:300]

    _with_conn(_run)


def test_scans_carry_the_dispatch_layer():
    """下发层存在于 scans.dispatch_task_ids，并且有 gin 索引可供反查。"""

    async def _run(conn):
        cols = await conn.fetch(
            "select column_name from information_schema.columns where table_name = 'scans'"
        )
        assert "dispatch_task_ids" in {r["column_name"] for r in cols}
        assert await conn.fetchval(
            "select count(*) from pg_indexes where indexname = 'idx_scans_dispatch_ids'"
        ) == 1

    _with_conn(_run)
