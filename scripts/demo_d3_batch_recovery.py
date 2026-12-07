#!/usr/bin/env python3
"""D3 演示：A3 启动恢复扫描·真 PG 批量恢复（只需 dev PG，不需要 MQ/真 Agent）。

剧本：2 条崩溃任务（有 checkpoint）+ 1 条孤儿任务（无 checkpoint）→
走生产入口 resume_incomplete() 一次扫描：2 条各自断点续跑、1 条标 recovery_failed。
说明见旁路 demo_d3_batch_recovery.md。日志走 develop 规范：log_with 结构化 JSON 行。

隔离护栏：只允许跑在专用演示库 ci_triage_d3（每轮开局重置），绝不碰共享 ci_triage。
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
from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.common.logs import log_with, setup_logging
from iqe_orchestrator.graph import TaskEngine
from iqe_orchestrator.plan import LLMPlanner, PlanResolver, PlanStore
from iqe_orchestrator.tools.graph_smoke import FakeGateway

log = logging.getLogger("demo_d3")

RESULTS: list[tuple[str, bool, str]] = []
CRASH_A = "reproduction:verify"  # s2_full 第 4 道：崩时前 3 道已完成（同 D2）
CRASH_B = "remediation:fix"  # 第 3 道：崩时前 2 道已完成（断点更早，演「批量各救各的」）


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((label, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'} {label}" + (f"  {detail}" if detail else ""))
    log_with(log, "info" if ok else "error", "demo_step", step=label, ok=ok, detail=detail)


class CrashGateway(FakeGateway):
    """在指定工序抛一次异常模拟进程崩溃；其余行为与 FakeGateway 一致（同 D2）。"""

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


class TaggedGateway(FakeGateway):
    """续跑阶段一个网关服务多条任务：按 task_id 归属记录调用。"""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.tagged: list[tuple[str, str]] = []

    async def dispatch(self, **kw):
        self.tagged.append((kw["task_id"], f"{kw['stage']}:{kw['mode']}"))
        return await super().dispatch(**kw)

    def calls_for(self, task_id: str) -> list[str]:
        return [tag for tid, tag in self.tagged if tid == task_id]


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


async def ledger_counts(db: DB, task_id: str) -> dict:
    async with db.pool.acquire() as conn:
        gates = [
            r["gate"]
            for r in await conn.fetch(
                "select gate from reviews where task_id=$1 order by id", task_id
            )
        ]
        n_fix = await conn.fetchval("select count(*) from remediations where task_id=$1", task_id)
        n_ver = await conn.fetchval("select count(*) from verifications where task_id=$1", task_id)
        n_kb = await conn.fetchval("select count(*) from kb_entries where task_id=$1", task_id)
    return {"reviews": gates, "remediations": n_fix, "verifications": n_ver, "kb_entries": n_kb}


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--no-scan",
        action="store_true",
        help="RED 变体：开关关闭，扫描 no-op（R0），下面 P2 断言应 FAIL",
    )
    ap.add_argument("--evidence", default=".run/demo-d3-evidence.json")
    args = ap.parse_args()
    setup_logging()

    # 隔离护栏：专用演示库才许跑（脚本会重置整库，共享库绝不可碰）
    if not cfg.pg_dsn.rstrip("/").endswith("/ci_triage_d3"):
        print(
            "[demo-d3] 拒绝执行：PG_DSN 必须指向专用演示库 ci_triage_d3"
            f"（当前 {cfg.pg_dsn.split('@')[-1]}）。建库与导出见旁路 md。"
        )
        return 2

    db = await DB.create()
    # 每轮开局重置演示库：上一轮（含 RED 变体）遗留不污染本轮计数
    async with db.pool.acquire() as conn:
        await conn.execute("drop schema public cascade")
        await conn.execute("create schema public")
    await db.init_schema()
    pool1, saver1 = await new_saver()
    resolver = PlanResolver()
    resolver.load_registry()
    store = PlanStore()
    run_id = f"D3-{int(time.time())}"
    obs = {
        "job": "os-staging-driver",
        "build": 100,
        "signal": "error",
        "signature": "driver:crash:aaa",
        "source": "mock",
        "log_excerpt": "log",
        "context": {"mock_scenario": "default"},
    }

    # 现场：A 崩在第 4 道、B 崩在第 3 道（各自引擎/网关，共享台账与 checkpoint 库）
    gwA1 = CrashGateway(CRASH_A, path="internal")
    engineA = TaskEngine(db, gwA1, resolver, LLMPlanner(), store, saver1)
    tidA = await engineA.start_task(obs=obs, run_id=run_id, scan_id=None)
    await engineA.drain()
    gwB1 = CrashGateway(CRASH_B, path="internal")
    engineB = TaskEngine(db, gwB1, resolver, LLMPlanner(), store, saver1)
    tidB = await engineB.start_task(obs=obs, run_id=run_id, scan_id=None)
    await engineB.drain()
    # C：孤儿——台账有名、checkpoint 库无页（模拟笔记丢失/迁移前旧数据）
    tidC = ulid()
    await db.create_task(
        task_id=tidC,
        run_id=run_id,
        job=obs["job"],
        signal="error",
        status="running",
        source="mock",
        payload={"observation": obs},
    )
    print(f"[demo-d3] A={tidA}(crash@{CRASH_A}) B={tidB}(crash@{CRASH_B}) C={tidC}(孤儿)")

    # 阶段 1：崩溃现场
    rowA, rowB = await db.get_task(tidA), await db.get_task(tidB)
    check(
        "P1 A 崩溃记 blocked(graph_crash)",
        rowA["status"] == "blocked" and "graph_crash" in (rowA["blocked_reason"] or ""),
        f"status={rowA['status']}",
    )
    check(
        "P1 A 崩溃前跑完 3 道 + 收到第 4 道工单",
        gwA1.calls
        == ["triage:classify", "reviewer:gate1", "remediation:fix", "reproduction:verify"],
        str(gwA1.calls),
    )
    check(
        "P1 B 崩溃记 blocked(graph_crash)",
        rowB["status"] == "blocked" and "graph_crash" in (rowB["blocked_reason"] or ""),
        f"status={rowB['status']}",
    )
    check(
        "P1 B 崩溃前跑完 2 道 + 收到第 3 道工单",
        gwB1.calls == ["triage:classify", "reviewer:gate1", "remediation:fix"],
        str(gwB1.calls),
    )
    cvA = cvB = {}
    for tid, want_cursor, label in ((tidA, 3, "A"), (tidB, 2, "B")):
        tup = await saver1.aget_tuple({"configurable": {"thread_id": f"{tid}#1"}})
        cv = (tup.checkpoint.get("channel_values") if tup else {}) or {}
        if label == "A":
            cvA = cv
        else:
            cvB = cv
        check(
            f"P1 {label} 笔记记到第 {want_cursor} 道完成",
            tup is not None
            and cv.get("cursor") == want_cursor
            and len(cv.get("completed", [])) == want_cursor,
            f"cursor={cv.get('cursor')} completed={cv.get('completed')}",
        )
    tupC = await saver1.aget_tuple({"configurable": {"thread_id": f"{tidC}#1"}})
    check("P1 C 台账 running 且 checkpoint 库查无此页", tupC is None)

    # 阶段 2：模拟重启 → 走 A3 生产入口（新连接池 + 新引擎 + 带归属的新网关）
    cfg.resume_on_start = not args.no_scan
    gw2 = TaggedGateway(path="internal")
    pool2, saver2 = await new_saver()
    engine2 = TaskEngine(db, gw2, resolver, LLMPlanner(), store, saver2)
    summary = await engine2.resume_incomplete()
    await engine2.drain()
    if args.no_scan:
        print("[demo-d3] --no-scan：开关关闭，扫描 no-op（RED 变体，P2 断言应 FAIL）")
    print(f"[demo-d3] 扫描汇总：{summary}")

    check(
        "P2 扫描分流精确（扫 3 救 2 标失败 1）",
        summary
        == {"enabled": True, "scanned": 3, "resumed": 2, "recovery_failed": 1, "skipped_busy": 0},
        str(summary),
    )
    check(
        "P2 A 只补剩余 3 道（verify 重试 + gate2 + reporting）",
        gw2.calls_for(tidA) == ["reproduction:verify", "reviewer:gate2", "reporting:subtask"],
        str(gw2.calls_for(tidA)),
    )
    check(
        "P2 B 只补剩余 4 道（fix 重试 + verify + gate2 + reporting）",
        gw2.calls_for(tidB)
        == ["remediation:fix", "reproduction:verify", "reviewer:gate2", "reporting:subtask"],
        str(gw2.calls_for(tidB)),
    )
    allA = gwA1.calls + gw2.calls_for(tidA)
    allB = gwB1.calls + gw2.calls_for(tidB)
    check(
        "P2 已完成工序全程零重跑（A 前 3 道 / B 前 2 道各 1 次）",
        allA.count("triage:classify") == 1
        and allA.count("reviewer:gate1") == 1
        and allA.count("remediation:fix") == 1
        and allB.count("triage:classify") == 1
        and allB.count("reviewer:gate1") == 1,
        f"A={allA} B={allB}",
    )
    rowA2, rowB2 = await db.get_task(tidA), await db.get_task(tidB)
    check(
        "P2 A/B 台账恢复 closed",
        rowA2["status"] == "closed" and rowB2["status"] == "closed",
        f"A={rowA2['status']} B={rowB2['status']}",
    )
    rowC2 = await db.get_task(tidC)
    check(
        "P2 C 标 recovery_failed(no_checkpoint) 且零调用",
        rowC2["status"] == "recovery_failed"
        and rowC2["blocked_reason"] == "no_checkpoint"
        and gw2.calls_for(tidC) == [],
        f"status={rowC2['status']} reason={rowC2['blocked_reason']}",
    )
    cntA, cntB = await ledger_counts(db, tidA), await ledger_counts(db, tidB)
    check(
        "P2 A/B 业务台账各落 1 行不翻倍",
        cntA["reviews"] == ["gate1", "gate2"]
        and cntB["reviews"] == ["gate1", "gate2"]
        and (cntA["remediations"], cntA["verifications"], cntA["kb_entries"]) == (1, 1, 1)
        and (cntB["remediations"], cntB["verifications"], cntB["kb_entries"]) == (1, 1, 1),
        f"A={cntA} B={cntB}",
    )

    ev = Path(args.evidence)
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "tasks": {"A": tidA, "B": tidB, "C_orphan": tidC},
                "crash_at": {"A": CRASH_A, "B": CRASH_B},
                "no_scan": args.no_scan,
                "scan_summary": summary,
                "phase1_calls": {"A": gwA1.calls, "B": gwB1.calls},
                "phase2_calls": {
                    "A": gw2.calls_for(tidA),
                    "B": gw2.calls_for(tidB),
                    "C": gw2.calls_for(tidC),
                },
                "checkpoint_cursor": {"A": cvA.get("cursor"), "B": cvB.get("cursor")},
                "db_counts": {"A": cntA, "B": cntB},
                "final_status": {"A": rowA2["status"], "B": rowB2["status"], "C": rowC2["status"]},
                "checks": [
                    {"label": label, "ok": ok, "detail": detail} for label, ok, detail in RESULTS
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[demo-d3] 证据 → {ev}")
    await pool2.close()
    await pool1.close()
    await db.close()

    failed = [x for x in RESULTS if not x[1]]
    print(f"\n[demo-d3] 汇总：{len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for label, ok, _ in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'} {label}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
