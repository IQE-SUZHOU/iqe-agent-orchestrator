#!/usr/bin/env python3
"""D4 演示：per-task 定点评审暂停（真 PG checkpoint + 真台账，FakeGateway）。

说明见旁路 demo_d4_review_pause.md。日志走 develop 规范：log_with 结构化 JSON 行。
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

log = logging.getLogger("demo_d4")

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


async def counts(db: DB, tid: str) -> dict:
    async with db.pool.acquire() as conn:
        gates = [
            r["gate"]
            for r in await conn.fetch("select gate from reviews where task_id=$1 order by id", tid)
        ]
        n_fix = await conn.fetchval("select count(*) from remediations where task_id=$1", tid)
        n_ver = await conn.fetchval("select count(*) from verifications where task_id=$1", tid)
        n_kb = await conn.fetchval("select count(*) from kb_entries where task_id=$1", tid)
    return {"reviews": gates, "remediations": n_fix, "verifications": n_ver, "kb_entries": n_kb}


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--no-pause", action="store_true", help="RED 变体：开关关闭直跑对照")
    ap.add_argument("--evidence", default=".run/demo-d4-evidence.json")
    args = ap.parse_args()
    setup_logging()

    # 隔离护栏：专用演示库才许跑（脚本会重置整库，共享库绝不可碰）
    if not cfg.pg_dsn.rstrip("/").endswith("/ci_triage_d4"):
        print("[demo-d4] 拒绝执行：PG_DSN 必须指向专用演示库 ci_triage_d4", file=sys.stderr)
        return 2

    cfg.review_pauses_enabled = not args.no_pause
    db = await DB.create()
    async with db.pool.acquire() as conn:
        await conn.execute("drop schema public cascade")
        await conn.execute("create schema public")
    await db.init_schema()
    pool, saver = await new_saver()
    resolver = PlanResolver()
    resolver.load_registry()
    store = PlanStore()
    run_id = f"D4-{int(time.time())}"
    gw = FakeGateway(path="internal")
    engine = TaskEngine(db, gw, resolver, LLMPlanner(), store, saver)
    obs = {
        "job": "os-staging-driver",
        "build": 100,
        "signal": "error",
        "signature": "driver:crash:aaa",
        "source": "mock",
        "log_excerpt": "log",
        "context": {"mock_scenario": "default"},
    }
    print(f"[demo-d4] review_pauses_enabled={cfg.review_pauses_enabled} run_id={run_id}")

    # ── 场景 A：g1 断点 → confirm 放行 ─────────────────────────────
    tid_a = new_task_id(new_dispatch_task_id(), single_job=True)
    pid_a = f"{tid_a}#1:g1:1"
    await db.add_breakpoint(tid_a, "g1")  # 与 POST /api/review-breakpoints 同一代码路径
    curl("POST", "/api/review-breakpoints", {"task_id": tid_a, "step_id": "g1"})
    await engine.start_task(task_id=tid_a, obs=obs, run_id=run_id, scan_id=None)
    await engine.drain()
    print(f"[demo-d4] 场景 A task={tid_a} 断点=g1")

    row = await db.get_task(tid_a)
    pause = await db.get_pause(pid_a)
    check(
        "P1 断点命中：任务停在 waiting_review",
        row["status"] == "waiting_review",
        f"status={row['status']}",
    )
    check(
        "P1 pause 行 waiting，原输出已保存",
        pause is not None
        and pause["status"] == "waiting"
        and (pause["agent_output"] or {}).get("verdict") == "approve",
        f"pause={None if pause is None else pause['status']}",
    )
    check(
        "P1 前序步完成、下游零 dispatch（只跑 t1+g1）",
        gw.calls == ["triage:classify", "reviewer:gate1"],
        str(gw.calls),
    )
    ca = await counts(db, tid_a)
    check("P1 业务零写入（reviews 空）", ca["reviews"] == [], str(ca))
    check("P1 信号量已释放（存进度下班）", not engine.sem.locked())
    curl("GET", "/api/review-pauses?status=waiting")

    confirm = {"action": "confirm", "actor": "reviewer-a", "reason": "evidence checked"}
    claimed = await db.claim_pause(pid_a, confirm)  # API 层原子 claim 的同一方法
    check("P2 claim_pause 原子获胜（waiting→resuming）", claimed)
    if claimed:
        await engine.resume_review(tid_a, confirm)
        await engine.drain()
    curl(
        "POST",
        f"/api/review-pauses/{quote(pid_a, safe='')}/resume",
        confirm,
    )
    row = await db.get_task(tid_a)
    check("P2 confirm 续跑后终态 closed", row["status"] == "closed", f"status={row['status']}")
    check(
        "P2 前序零重跑、暂停步重发恰 +1、后续各 1",
        gw.calls
        == [
            "triage:classify",
            "reviewer:gate1",
            "reviewer:gate1",
            "remediation:fix",
            "reproduction:verify",
            "reviewer:gate2",
            "reporting:subtask",
        ],
        str(gw.calls),
    )
    ca = await counts(db, tid_a)
    check(
        "P2 业务台账各 1 行不翻倍",
        ca["reviews"] == ["gate1", "gate2"]
        and ca["remediations"] == 1
        and ca["verifications"] == 1
        and ca["kb_entries"] == 1,
        str(ca),
    )
    pa = await db.get_pause(pid_a)
    check("P2 pause 行 done", pa is not None and pa["status"] == "done")

    # ── 场景 B：g2 断点 → override 改判 rework → 回炉路由 ──────────
    tid_b = new_task_id(new_dispatch_task_id(), single_job=True)
    pid_b = f"{tid_b}#1:g2:1"
    await db.add_breakpoint(tid_b, "g2")
    curl("POST", "/api/review-breakpoints", {"task_id": tid_b, "step_id": "g2"})
    await engine.start_task(task_id=tid_b, obs=obs, run_id=run_id, scan_id=None)
    await engine.drain()
    before_b = len(gw.calls)  # 暂停后的切片基准：续跑段从 g2 重执行起
    print(f"[demo-d4] 场景 B task={tid_b} 断点=g2")
    row_b = await db.get_task(tid_b)
    pb = await db.get_pause(pid_b)
    check(
        "P3 g2 断点命中 waiting_review（前 5 道已跑）",
        row_b["status"] == "waiting_review" and pb is not None and pb["status"] == "waiting",
        f"status={row_b['status']}",
    )
    # 放行后不再拦：删断点（rework 回炉会重访 g2）
    await db.delete_breakpoint(tid_b, "g2")
    curl("DELETE", f"/api/review-breakpoints/{tid_b}/g2")
    rework = {
        "task_id": tid_b,
        "gate": "gate2",
        "verdict": "rework",
        "decision": "none",
        "reason_code": "insufficient_evidence",
        "requested_info": ["补齐关键帧"],
        "checks": [{"id": "evidence_present", "pass": False}],
        "quality_scores": {"overall": 0.9},
    }
    override = {
        "action": "override",
        "output": rework,
        "actor": "reviewer-a",
        "reason": "evidence incomplete",
    }
    claimed_b = await db.claim_pause(pid_b, override)
    check("P3 override claim 获胜", claimed_b)
    if claimed_b:
        await engine.resume_review(tid_b, override)
        await engine.drain()
    curl("POST", f"/api/review-pauses/{quote(pid_b, safe='')}/resume", override)
    row_b = await db.get_task(tid_b)
    after_b = gw.calls[before_b:]
    check("P3 override 后终态 closed", row_b["status"] == "closed", f"status={row_b['status']}")
    check(
        "P3 改判 rework 走回炉路由（g2重执行→r1→v1→g2→p1，与 confirm 版不同）",
        after_b
        == [
            "reviewer:gate2",
            "remediation:fix",
            "reproduction:verify",
            "reviewer:gate2",
            "reporting:subtask",
        ],
        str(after_b),
    )
    cb = await counts(db, tid_b)
    check(
        "P3 回炉台账：gate2 审计两行；fix/ver/kb 幂等覆盖仍各 1 行（A2 upsert）",
        cb["reviews"] == ["gate1", "gate2", "gate2"]
        and cb["remediations"] == 1
        and cb["verifications"] == 1
        and cb["kb_entries"] == 1,
        str(cb),
    )

    ev = Path(args.evidence)
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "no_pause": args.no_pause,
                "review_pauses_enabled": cfg.review_pauses_enabled,
                "scenario_a": {"task_id": tid_a, "pause_id": pid_a, "counts": ca},
                "scenario_b": {"task_id": tid_b, "pause_id": pid_b, "counts": cb},
                "gateway_calls": gw.calls,
                "checks": [
                    {"label": label, "ok": ok, "detail": detail} for label, ok, detail in RESULTS
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[demo-d4] 证据 → {ev}")
    await pool.close()
    await db.close()

    failed = [x for x in RESULTS if not x[1]]
    print(f"\n[demo-d4] 汇总：{len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for label, ok, _ in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'} {label}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
