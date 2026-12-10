#!/usr/bin/env python3
"""D1 演示：A1 去重重发（真 MQ + 真 PG，编排层视角发命令/收回执）。

说明见旁路 demo_d1_dedup_replay.md。日志走 develop 规范：log_with 结构化 JSON 行。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

from iqe_agents.common import bus as bus_mod
from iqe_agents.common.db import DB
from iqe_agents.common.envelope import make_command
from iqe_agents.common.ids import new_dispatch_task_id, new_task_id
from iqe_agents.common.logs import log_with, setup_logging

log = logging.getLogger("demo_d1")

RESULTS: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((label, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'} {label}" + (f"  {detail}" if detail else ""))
    log_with(log, "info" if ok else "error", "demo_step", step=label, ok=ok, detail=detail)


def make_cmd(run_id: str, step: str, task_id: str) -> dict:
    return make_command(
        stage="triage",
        action="classify",
        mode="classify",
        payload={
            "mode": "classify",
            "input": {
                "task_id": task_id,
                "source": "mock",
                "job": "demo-d1",
                "signal": "error",
                "signature": "demo::d1",
            },
        },
        run_id=run_id,
        task_id=task_id,
        step_id=step,
        attempt=1,
    )


def agent_records(path: Path, key: str) -> list[dict]:
    """按 develop 规范读 agent 的 JSON 行日志，过滤指定幂等键。"""
    out = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("key") == key:
            out.append(rec)
    return out


def count_event(recs: list[dict], event: str) -> int:
    return sum(1 for r in recs if r.get("event") == event)


def ev_counts(path: Path, key: str) -> dict[str, int]:
    recs = agent_records(path, key)
    return {
        e: count_event(recs, e)
        for e in ("result_published", "dedup_replay", "dedup_stale_reexec", "dedup_skip")
    }


async def publish(bus: bus_mod.Bus, cmd: dict) -> None:
    res = await bus.publish("ci.cmd", "ci.cmd.triage.classify", cmd, message_id=cmd["msg_id"])
    if bus_mod.is_unroutable(res):
        raise RuntimeError("命令换不到队列（mandatory 退回）：检查拓扑/绑定")


async def wait_reply(q, key: str, timeout: float) -> dict | None:
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    async with q.iterator() as it:
        while loop.time() < deadline:
            try:
                msg = await asyncio.wait_for(it.__anext__(), timeout=deadline - loop.time())
            except (TimeoutError, StopAsyncIteration):
                break
            env = json.loads(msg.body)
            await msg.ack()
            if env.get("idempotency_key") == key:
                return env
    return None


async def sql(db: DB, query: str, *args):
    async with db.pool.acquire() as conn:
        return await conn.execute(query, *args)


async def fetchval(db: DB, query: str, *args):
    async with db.pool.acquire() as conn:
        return await conn.fetchval(query, *args)


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--agent-log", default=".run/demo-d1-agent.log")
    ap.add_argument("--evidence", default=".run/demo-d1-evidence.jsonl")
    ap.add_argument("--timeout", type=float, default=30.0)
    args = ap.parse_args()
    setup_logging()
    agent_log = Path(args.agent_log)

    run_id = f"demo_d1_{int(time.time())}"
    # 幂等键 = task_id:step:attempt：每轮全新 task_id 才是真正全新键（ids.py 三段式）
    task_id = new_task_id(new_dispatch_task_id(), single_job=True)
    cmd1 = make_cmd(run_id, "t1", task_id)
    key1 = cmd1["idempotency_key"]
    cmd2 = make_cmd(run_id, "t2", task_id)
    key2 = cmd2["idempotency_key"]
    print(f"[demo-d1] run_id={run_id} key1={key1} key2={key2}")

    db = await DB.create()
    has_col = await fetchval(
        db,
        "select 1 from information_schema.columns "
        "where table_name='msg_dedup' and column_name='result'",
    )
    if not has_col:
        print("[demo-d1] msg_dedup.result 列不存在：先执行 migrations/002_result_cache.sql")
        return 2
    # stage_runs.task_id 外键要求 tasks 行存在（007 后必填 run_id/job/signal/status）
    await sql(
        db,
        "insert into tasks(task_id,run_id,job,signal,status) "
        "values($1,$2,'demo-d1','error','running') on conflict (task_id) do nothing",
        task_id,
        run_id,
    )
    bus = await bus_mod.connect(declare=False, prefetch=1)
    q = await bus.channel.declare_queue("q.reply.triage.classify", durable=True, passive=True)

    async def roundtrip(label: str, cmd: dict, key: str) -> dict | None:
        await publish(bus, cmd)
        env = await wait_reply(q, key, args.timeout)
        if env is None:
            check(label, False, "等回执超时：tail .run/demo-d1-agent.log 看原因")
            return None
        log_with(log, "info", "demo_reply", key=key, status=env["payload"]["status"])
        await asyncio.sleep(0.3)  # result_published 日志在 ack 之后写，等一下再数
        return env

    try:
        # S1a 新命令：执行一次，先落缓存再发布
        r1 = await roundtrip("S1a 新命令执行并回 ok", cmd1, key1)
        if r1 is None:
            return 1
        recs = agent_records(agent_log, key1)
        check("S1a 执行一次", count_event(recs, "result_published") == 1)
        cached = await fetchval(
            db, "select result is not null from msg_dedup where dedup_key=$1", key1
        )
        check("S1a 结果已落账本缓存", bool(cached))
        out1 = r1["payload"].get("output")

        # S1b 崩溃窗口：claim 命中 + 有缓存、stage_runs 无行 → 重发不重执行
        before = ev_counts(agent_log, key1)
        r = await roundtrip("S1b 重复命令拿到回执", cmd1, key1)
        after = ev_counts(agent_log, key1)
        check(
            "S1b 崩溃窗口重发（dedup_replay +1，不重执行）",
            r is not None
            and r["payload"].get("output") == out1
            and after["dedup_replay"] - before["dedup_replay"] == 1
            and after["result_published"] == before["result_published"] == 1,
        )

        # S2 编排层已落库（done 行）→ 层 2 重发
        await sql(
            db,
            "insert into stage_runs(task_id,run_id,stage,step_id,mode,attempt,status,"
            "idempotency_key,output,finished_at) values($1,$2,'triage','t1','classify',1,"
            "'done',$3,$4::jsonb,now()) on conflict (idempotency_key) do update "
            "set status='done', output=excluded.output, finished_at=now()",
            task_id,
            run_id,
            key1,
            json.dumps(out1, ensure_ascii=False),
        )
        before = ev_counts(agent_log, key1)
        r = await roundtrip("S2 done 行命中拿到回执", cmd1, key1)
        after = ev_counts(agent_log, key1)
        check(
            "S2 done 层重发（dedup_replay +1，不重执行）",
            r is not None
            and after["dedup_replay"] - before["dedup_replay"] == 1
            and after["result_published"] == 1,
        )

        # S3 迁移前旧数据：done 行在、本地缓存清空 → 用 stage_runs.output 重建重发
        await sql(db, "update msg_dedup set result=null where dedup_key=$1", key1)
        before = ev_counts(agent_log, key1)
        r = await roundtrip("S3 无本地缓存拿到回执", cmd1, key1)
        after = ev_counts(agent_log, key1)
        check(
            "S3 兜底重建重发（output 一致，不重执行）",
            r is not None
            and r["payload"].get("output") == out1
            and after["dedup_replay"] - before["dedup_replay"] == 1
            and after["result_published"] == 1,
        )

        # S4 U9 实锤：模拟编排层重投把 done 行重置回 dispatched（stage_run_open upsert）
        await sql(
            db,
            "update stage_runs set status='dispatched', started_at=now() where idempotency_key=$1",
            key1,
        )
        before = ev_counts(agent_log, key1)
        r = await roundtrip("S4 重置后拿到回执", cmd1, key1)
        after = ev_counts(agent_log, key1)
        check(
            "S4 U9 实锤：兜底查不到 done → 死账重执行（result_published 变 2）",
            r is not None
            and after["dedup_stale_reexec"] - before["dedup_stale_reexec"] == 1
            and after["result_published"] == 2,
            "这就是 §16 U9 要对着 develop 改的时序冲突",
        )

        # S5 C4 死账：只有 claim 行、无缓存、无 done → 同键重执行并落缓存
        await sql(
            db,
            "insert into msg_dedup(dedup_key,stage) values($1,'triage') on conflict do nothing",
            key2,
        )
        r = await roundtrip("S5 死账命令拿到回执", cmd2, key2)
        recs2 = agent_records(agent_log, key2)
        cached2 = await fetchval(
            db, "select result is not null from msg_dedup where dedup_key=$1", key2
        )
        check(
            "S5 C4 死账重执行并落缓存",
            r is not None
            and r["payload"]["status"] == "ok"
            and count_event(recs2, "dedup_stale_reexec") == 1
            and count_event(recs2, "result_published") == 1
            and bool(cached2),
        )
    finally:
        # 证据 dump：两个 key 的 agent 原始 JSON 行 + 本脚本结构化日志
        ev = Path(args.evidence)
        ev.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            json.dumps(r, ensure_ascii=False)
            for k in (key1, key2)
            for r in agent_records(agent_log, k)
        ]
        ev.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"[demo-d1] agent 证据 {len(lines)} 行 → {ev}")
        await db.close()
        await bus.conn.close()

    failed = [x for x in RESULTS if not x[1]]
    print(f"\n[demo-d1] 汇总：{len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for label, ok, _detail in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'} {label}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
