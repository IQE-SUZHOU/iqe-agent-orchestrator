#!/usr/bin/env python3
"""D5 演示：暂停期间进程重启——暂停态存活，扫描不误续，人工放行才跑（真 PG）。

说明见旁路 demo_d5_pause_restart.md。日志走 develop 规范：log_with 结构化 JSON 行。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path
from urllib.parse import quote

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool

from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.db import DB
from iqe_orchestrator.common.ids import new_dispatch_task_id, new_task_id
from iqe_orchestrator.common.logs import log_with, setup_logging
from iqe_orchestrator.graph import TaskEngine
from iqe_orchestrator.plan import LLMPlanner, PlanResolver, PlanStore
from iqe_orchestrator.tools.graph_smoke import FakeGateway

log = logging.getLogger("demo_d5")

RESULTS: list[tuple[str, bool, str]] = []
API_BASE = "http://127.0.0.1:8000"


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((label, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'} {label}" + (f"  {detail}" if detail else ""))
    log_with(log, "info" if ok else "error", "demo_step", step=label, ok=ok, detail=detail)


def curl(method: str, path: str, body: dict | None = None) -> None:
    data = (
        f" -H 'Content-Type: application/json' -d '{json.dumps(body, ensure_ascii=False)}'"
        if body
        else ""
    )
    print(f"  [等价 curl] curl -X {method} '{API_BASE}{path}'{data}")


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
    ap.add_argument("--no-resume", action="store_true", help="RED 对照：暂停后不放行")
    ap.add_argument("--evidence", default=".run/demo-d5-evidence.json")
    args = ap.parse_args()
    setup_logging()

    # 隔离护栏：专用演示库才许跑（脚本会重置整库，共享库绝不可碰）
    if not cfg.pg_dsn.rstrip("/").endswith("/ci_triage_d5"):
        print("[demo-d5] 拒绝执行：PG_DSN 必须指向专用演示库 ci_triage_d5", file=sys.stderr)
        return 2

    cfg.review_pauses_enabled = True
    cfg.resume_on_start = True  # 让 A3 扫描真跑，证明 waiting_review 被排除
    db = await DB.create()
    async with db.pool.acquire() as conn:
        await conn.execute("drop schema public cascade")
        await conn.execute("create schema public")
    await db.init_schema()
    pool1, saver1 = await new_saver()
    resolver = PlanResolver()
    resolver.load_registry()
    store = PlanStore()
    run_id = f"D5-{int(time.time())}"
    gw1 = FakeGateway(path="internal")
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

    # ── 阶段 1：任务暂停在 g1 断点（同 D4 前半）────────────────────
    tid = new_task_id(new_dispatch_task_id(), single_job=True)
    pid = f"{tid}#1:g1:1"
    await db.add_breakpoint(tid, "g1")
    curl("POST", "/api/review-breakpoints", {"task_id": tid, "step_id": "g1"})
    await engine1.start_task(task_id=tid, obs=obs, run_id=run_id, scan_id=None)
    await engine1.drain()
    print(f"[demo-d5] task={tid} 暂停于 g1，准备模拟重启")
    row = await db.get_task(tid)
    check(
        "P1 任务停在 waiting_review", row["status"] == "waiting_review", f"status={row['status']}"
    )
    check(
        "P1 只跑 t1+g1，pause waiting",
        gw1.calls == ["triage:classify", "reviewer:gate1"]
        and (await db.get_pause(pid) or {}).get("status") == "waiting",
        str(gw1.calls),
    )
    # 旧进程退场：drain 已完成，关旧连接池（checkpoint/台账都在 PG，不在内存）
    await pool1.close()
    await db.close()

    # ── 阶段 2：新引擎实例（新 DB 池 + 新 saver 池 + 新网关）────────
    db2 = await DB.create()
    pool2, saver2 = await new_saver()
    gw2 = FakeGateway(path="internal")
    engine2 = TaskEngine(db2, gw2, resolver, LLMPlanner(), store, saver2)
    bp = await db2.get_breakpoint(tid, "g1")
    pause = await db2.get_pause(pid)
    check(
        "P2 重启后 pause 行仍在（PG 持久化）；API 断点命中即拆（一次性，12-09 拍板）",
        bp is None and pause is not None and pause["status"] == "waiting",
        f"bp={bp is not None} pause={None if pause is None else pause['status']}",
    )
    summary = await engine2.resume_incomplete()
    check(
        "P2 A3 扫描排除 waiting_review（scanned=0，不误续跑）",
        summary["scanned"] == 0 and summary["resumed"] == 0,
        str(summary),
    )
    row = await db2.get_task(tid)
    check(
        "P2 扫描后仍 waiting_review、新网关零调用",
        row["status"] == "waiting_review" and gw2.calls == [],
        f"status={row['status']} calls={gw2.calls}",
    )

    # ── 阶段 3：人工放行（新引擎 resume_review）────────────────────
    confirm = {"action": "confirm", "actor": "reviewer-a", "reason": "evidence checked"}
    if not args.no_resume:
        claimed = await db2.claim_pause(pid, confirm)
        check("P3 claim_pause 原子获胜", claimed)
        await engine2.resume_review(tid, confirm)
        await engine2.drain()
        curl("POST", f"/api/review-pauses/{quote(pid, safe='')}/resume", confirm)
    else:
        print("[demo-d5] --no-resume：不放行（RED 对照，P3 断言应 FAIL）")

    row = await db2.get_task(tid)
    check("P3 放行后终态 closed", row["status"] == "closed", f"status={row['status']}")
    check(
        "P3 前序零重跑（新网关从 g1 重执行起，无 triage）",
        gw2.calls
        == [
            "reviewer:gate1",
            "remediation:fix",
            "reproduction:verify",
            "reviewer:gate2",
            "reporting:subtask",
        ],
        str(gw2.calls),
    )
    p = await db2.get_pause(pid)
    check("P3 pause 行 done", p is not None and p["status"] == "done")
    async with db2.pool.acquire() as conn:
        gates = [
            r["gate"]
            for r in await conn.fetch("select gate from reviews where task_id=$1 order by id", tid)
        ]
        n_fix = await conn.fetchval("select count(*) from remediations where task_id=$1", tid)
        n_ver = await conn.fetchval("select count(*) from verifications where task_id=$1", tid)
    check(
        "P3 台账各 1 行不翻倍（gate1/gate2、fix、ver）",
        gates == ["gate1", "gate2"] and n_fix == 1 and n_ver == 1,
        f"gates={gates} fix={n_fix} ver={n_ver}",
    )

    ev = Path(args.evidence)
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "task_id": tid,
                "pause_id": pid,
                "no_resume": args.no_resume,
                "phase1_calls": gw1.calls,
                "phase2_calls": gw2.calls,
                "scan_summary": summary,
                "final_status": row["status"],
                "checks": [
                    {"label": label, "ok": ok, "detail": detail} for label, ok, detail in RESULTS
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[demo-d5] 证据 → {ev}")
    await pool2.close()
    await db2.close()

    failed = [x for x in RESULTS if not x[1]]
    print(f"\n[demo-d5] 汇总：{len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for label, ok, _ in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'} {label}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
