#!/usr/bin/env python3
"""D2 演示：C1 checkpoint 崩溃续跑（只需 dev PG，不需要 MQ/真 Agent）。

说明见旁路 demo_d2_checkpoint_resume.md。日志走 develop 规范：log_with 结构化 JSON 行。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool

from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.db import DB
from iqe_orchestrator.common.logs import log_with, setup_logging
from iqe_orchestrator.graph import TaskEngine
from iqe_orchestrator.plan import LLMPlanner, PlanResolver, PlanStore
from iqe_orchestrator.tools.graph_smoke import FakeGateway

log = logging.getLogger("demo_d2")

RESULTS: list[tuple[str, bool, str]] = []
CRASH_AT = "reproduction:verify"  # s2_full 第 4 道工序：崩溃时前 3 道已完成


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((label, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'} {label}" + (f"  {detail}" if detail else ""))
    log_with(log, "info" if ok else "error", "demo_step", step=label, ok=ok, detail=detail)


class CrashGateway(FakeGateway):
    """在指定工序抛一次异常模拟进程崩溃；其余行为与 FakeGateway 一致。"""

    def __init__(self, crash_at: str | None, **kw):
        super().__init__(**kw)
        self.crash_at = crash_at
        self.crashed = False

    async def dispatch(self, **kw):
        tag = f"{kw['stage']}:{kw['mode']}"
        if self.crash_at and tag == self.crash_at and not self.crashed:
            self.crashed = True
            self.calls.append(tag)  # 崩溃前已收到工单（真执行未完成）
            raise RuntimeError(f"simulated crash at {tag}")
        return await super().dispatch(**kw)


async def new_saver() -> tuple[AsyncConnectionPool, AsyncPostgresSaver]:
    pool = AsyncConnectionPool(
        conninfo=cfg.pg_dsn,
        min_size=1,
        max_size=4,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0},
    )
    await pool.open(wait=True, timeout=30)
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    return pool, saver


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--no-resume", action="store_true", help="RED 变体：崩溃后不续跑")
    ap.add_argument("--evidence", default=".run/demo-d2-evidence.json")
    args = ap.parse_args()
    setup_logging()

    db = await DB.create()
    await db.init_schema()
    pool1, saver1 = await new_saver()
    resolver = PlanResolver()
    resolver.load_registry()
    store = PlanStore()
    run_id = f"D2-{int(time.time())}"

    gw1 = CrashGateway(CRASH_AT, path="internal")
    engine1 = TaskEngine(db, gw1, resolver, LLMPlanner(), store, saver1)
    obs = {
        "job": "os-staging-driver",
        "build": 100,
        "signal": "error",
        "signature": "driver:crash:aaa",
        "source": "mock",
        "log_excerpt": "log",
        "context": {"mock_scenario": "default"},
    }
    cid = await engine1.start_task(obs=obs, run_id=run_id, scan_id=None)
    await engine1.drain()
    thread = f"{cid}#1"
    print(f"[demo-d2] task={cid} thread={thread} crash_at={CRASH_AT}")

    # 阶段 1：崩溃现场
    row = await db.get_task(cid)
    check(
        "P1 崩溃后任务记 blocked(graph_crash)",
        row["status"] == "blocked" and "graph_crash" in (row["blocked_reason"] or ""),
        f"status={row['status']}",
    )
    check(
        "P1 崩溃前只跑完 3 道工序 + 收到第 4 道工单",
        gw1.calls
        == ["triage:classify", "reviewer:gate1", "remediation:fix", "reproduction:verify"],
        str(gw1.calls),
    )
    tup = await saver1.aget_tuple({"configurable": {"thread_id": thread}})
    cv = (tup.checkpoint.get("channel_values") if tup else {}) or {}
    check("P1 checkpoint 已落 PG（笔记存在）", tup is not None)
    check(
        "P1 笔记记到第 3 道完成（cursor=3, completed=3）",
        cv.get("cursor") == 3 and len(cv.get("completed", [])) == 3,
        f"cursor={cv.get('cursor')} completed={cv.get('completed')}",
    )

    # 阶段 2：模拟重启（新连接池 + 新引擎 + 新假网关）→ 原生续跑
    gw2 = CrashGateway(None, path="internal")
    final = None
    pool2 = saver2 = engine2 = None
    if not args.no_resume:
        pool2, saver2 = await new_saver()
        engine2 = TaskEngine(db, gw2, resolver, LLMPlanner(), store, saver2)
        final = await engine2.graph.ainvoke(
            None,
            config={
                "configurable": {"thread_id": thread},
                "recursion_limit": cfg.recursion_limit,
            },
        )
        await db.set_task_status(
            cid,
            final.get("status", "closed"),
            progress={
                "cursor": final.get("cursor"),
                "completed": final.get("completed", []),
                "resumed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            },
        )
    else:
        print("[demo-d2] --no-resume：跳过续跑（RED 变体，下面断言应 FAIL）")

    check(
        "P2 续跑只补未完成工序（verify 重试 + gate2 + reporting）",
        gw2.calls == ["reproduction:verify", "reviewer:gate2", "reporting:subtask"],
        str(gw2.calls),
    )
    allcalls = gw1.calls + gw2.calls
    check(
        "P2 已完成工序全程零重跑（triage/gate1/fix 各 1 次）",
        allcalls.count("triage:classify") == 1
        and allcalls.count("reviewer:gate1") == 1
        and allcalls.count("remediation:fix") == 1,
        str(allcalls),
    )
    check(
        "P2 崩溃工序恰好重试 1 次（共 2 次调用）",
        allcalls.count("reproduction:verify") == 2,
        str(allcalls),
    )
    check(
        "P2 续跑后终态 closed",
        final is not None and final.get("status") == "closed",
        f"final={None if final is None else final.get('status')}",
    )
    row2 = await db.get_task(cid)
    check("P2 台账任务恢复 closed", row2["status"] == "closed", f"status={row2['status']}")

    async with db.pool.acquire() as conn:
        gates = [
            r["gate"]
            for r in await conn.fetch("select gate from reviews where task_id=$1 order by id", cid)
        ]
        n_fix = await conn.fetchval("select count(*) from remediations where task_id=$1", cid)
        n_ver = await conn.fetchval("select count(*) from verifications where task_id=$1", cid)
        n_kb = await conn.fetchval("select count(*) from kb_entries where task_id=$1", cid)
    check("P2 闸门台账不重复（gate1/gate2 各 1 行）", gates == ["gate1", "gate2"], str(gates))
    check(
        "P2 修复/验证/知识库各落 1 行不翻倍",
        (n_fix, n_ver, n_kb) == (1, 1, 1),
        f"fix={n_fix} ver={n_ver} kb={n_kb}",
    )

    ev = Path(args.evidence)
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(
        json.dumps(
            {
                "task_id": cid,
                "thread": thread,
                "crash_at": CRASH_AT,
                "no_resume": args.no_resume,
                "phase1_calls": gw1.calls,
                "phase2_calls": gw2.calls,
                "checkpoint_cursor": cv.get("cursor"),
                "checkpoint_completed": cv.get("completed"),
                "db_counts": {
                    "reviews": gates,
                    "remediations": n_fix,
                    "verifications": n_ver,
                    "kb_entries": n_kb,
                },
                "checks": [
                    {"label": label, "ok": ok, "detail": detail} for label, ok, detail in RESULTS
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[demo-d2] 证据 → {ev}")
    if pool2:
        await pool2.close()
    await pool1.close()
    await db.close()

    failed = [x for x in RESULTS if not x[1]]
    print(f"\n[demo-d2] 汇总：{len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for label, ok, _ in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'} {label}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
