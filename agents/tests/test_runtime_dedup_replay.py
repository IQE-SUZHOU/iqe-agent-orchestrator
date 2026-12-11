"""A1 最小闭环：重复命令必须重发缓存 result 再 ack（设计稿 §5.3、§16 U1-U7）。

测试意图与 RED/GREEN 证据见旁路 test_runtime_dedup_replay.md 与进度文档。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from iqe_agents.common.config import cfg
from iqe_agents.common.envelope import (
    make_command,
    make_result,
    pack_command_headers,
    wire_command_body,
)
from iqe_agents.runtime import AgentRuntime

pytestmark = pytest.mark.unit

TASK_ID = "task_20261204000000000000000000000000_abcd1234abcd1234_0"
OUTPUT = {
    "task_id": TASK_ID,
    "rca": "test",
    "path": "internal",
    "confidence": 0.9,
    "evidence": [],
}


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(cfg, "mock_delay_ms", "0:0")
    monkeypatch.setattr(cfg, "mock_failure_rate", 0.0)


def _command() -> dict:
    return make_command(
        stage="triage",
        action="classify",
        mode="classify",
        payload={
            "mode": "classify",
            "input": {
                "task_id": TASK_ID,
                "source": "mock",
                "job": "job-a",
                "signal": "error",
                "signature": "pytest::dedup-replay",
            },
        },
        run_id="run_a",
        task_id=TASK_ID,
        step_id="t1",
        attempt=1,
    )


class FakeMessage:
    """按 wire v4 线路唯一档构造：headers 重建信封，body = 两段式业务内容。"""

    def __init__(self, env: dict):
        self.body = json.dumps(wire_command_body(env)).encode()
        self.headers = pack_command_headers(env)
        self.acked = 0
        self.nacked = 0

    async def ack(self):
        self.acked += 1

    async def nack(self, requeue: bool = False):
        self.nacked += 1


class FakeDB:
    """只实现 runtime 用到的幂等/缓存接口；events 记录跨组件顺序。"""

    def __init__(self, events: list):
        self.events = events
        self.claimed: set[str] = set()
        self.done: set[str] = set()
        self.cache: dict[str, dict] = {}
        self.stage_outputs: dict[str, dict] = {}

    async def claim(self, key: str, stage: str) -> bool:
        if key in self.claimed:
            return False
        self.claimed.add(key)
        return True

    async def has_result(self, key: str) -> bool:
        return key in self.done

    async def cached_result(self, key: str) -> dict | None:
        return self.cache.get(key)

    async def remember_result(self, key: str, result: dict) -> None:
        self.events.append(("remember", key))
        self.cache[key] = result

    async def stage_output_by_key(self, key: str) -> dict | None:
        return self.stage_outputs.get(key)

    async def save_evidence(self, **kw) -> str:
        return "db://evidence/fake"


class FakeBus:
    def __init__(self, events: list):
        self.events = events
        self.published: list[tuple[dict, dict]] = []

    async def publish_result(self, command: dict, body: dict):
        self.events.append(("publish", body["idempotency_key"]))
        self.published.append((command, body))


def _runtime(db: FakeDB, bus: FakeBus, calls: list) -> AgentRuntime:
    async def handler(ctx):
        calls.append(ctx.env["idempotency_key"])
        return dict(OUTPUT)

    rt = AgentRuntime("triage", handler, mode="classify")
    rt.db = db
    rt.bus = bus
    return rt


def _setup():
    events: list = []
    db, bus, calls = FakeDB(events), FakeBus(events), []
    return events, db, bus, calls, _runtime(db, bus, calls)


def test_fresh_command_caches_result_before_publish():
    """新命令：结果必须先落账本再发布（崩溃窗口内结果不丢）。"""
    events, db, bus, calls, rt = _setup()
    cmd = _command()
    key = cmd["idempotency_key"]
    msg = FakeMessage(cmd)
    asyncio.run(rt._handle(msg))
    assert calls == [key]
    assert len(bus.published) == 1 and msg.acked == 1
    assert db.cache.get(key) == bus.published[0][1]
    assert events.index(("remember", key)) < events.index(("publish", key))


def test_duplicate_done_replays_cached_result():
    """层 2：编排层已记 done，本地有缓存 → 重发缓存，不重新执行。"""
    _, db, bus, calls, rt = _setup()
    cmd = _command()
    key = cmd["idempotency_key"]
    prev = make_result(command=cmd, status="ok", output=OUTPUT, produced_by="triage")
    db.done.add(key)
    db.cache[key] = prev
    msg = FakeMessage(cmd)
    asyncio.run(rt._handle(msg))
    assert calls == []
    assert len(bus.published) == 1
    assert bus.published[0][1]["idempotency_key"] == key
    assert bus.published[0][1]["payload"]["output"] == OUTPUT
    assert msg.acked == 1


def test_duplicate_claim_without_done_replays_cached_result():
    """崩溃窗口：Agent 已发结果、编排层未落库（无 done 行）→ 凭本地缓存重发。"""
    _, db, bus, calls, rt = _setup()
    cmd = _command()
    key = cmd["idempotency_key"]
    prev = make_result(command=cmd, status="ok", output=OUTPUT, produced_by="triage")
    db.claimed.add(key)
    db.cache[key] = prev
    msg = FakeMessage(cmd)
    asyncio.run(rt._handle(msg))
    assert calls == []
    assert len(bus.published) == 1
    assert bus.published[0][1]["payload"]["output"] == OUTPUT
    assert msg.acked == 1


def test_done_without_local_cache_rebuilds_from_stage_output():
    """迁移前旧数据：无本地缓存但 stage_runs 有 output → 重建 result 重发。"""
    _, db, bus, calls, rt = _setup()
    cmd = _command()
    key = cmd["idempotency_key"]
    db.done.add(key)
    db.stage_outputs[key] = dict(OUTPUT)
    msg = FakeMessage(cmd)
    asyncio.run(rt._handle(msg))
    assert calls == []
    assert len(bus.published) == 1
    assert bus.published[0][1]["payload"]["status"] == "ok"
    assert bus.published[0][1]["payload"]["output"] == OUTPUT
    assert msg.acked == 1


def test_stale_claim_without_cache_reexecutes_same_key():
    """C4 死账：claim 命中、无缓存、本进程无在飞执行 → 同键重执行并落缓存。"""
    _, db, bus, calls, rt = _setup()
    cmd = _command()
    key = cmd["idempotency_key"]
    db.claimed.add(key)
    msg = FakeMessage(cmd)
    asyncio.run(rt._handle(msg))
    assert calls == [key]
    assert len(bus.published) == 1
    assert bus.published[0][1]["payload"]["status"] == "ok"
    assert key in db.cache
    assert msg.acked == 1


def test_inflight_duplicate_only_acks():
    """仍在执行：重复投递只 ack，由原执行负责发布（现有正确行为，防回归）。"""
    _events, _db, bus, calls, rt = _setup()
    cmd = _command()
    key = cmd["idempotency_key"]
    started, release = asyncio.Event(), asyncio.Event()

    async def slow_handler(ctx):
        calls.append(key)
        started.set()
        await release.wait()
        return dict(OUTPUT)

    rt.handler = slow_handler

    async def scenario():
        t1 = asyncio.create_task(rt._handle(FakeMessage(cmd)))
        await started.wait()
        msg2 = FakeMessage(cmd)
        await rt._handle(msg2)
        assert msg2.acked == 1
        assert bus.published == []
        release.set()
        await t1

    asyncio.run(scenario())
    assert calls == [key]
    assert len(bus.published) == 1


def test_expired_duplicate_hits_ttl_before_dedup():
    """U6 证据（现状 characterization）：过期检查在去重之前，缓存重发被绕过。

    本测试固化当前行为，证明 §16 U6 冲突真实存在；对齐结论出来前不改断言。
    """
    _, db, bus, calls, rt = _setup()
    cmd = _command()
    key = cmd["idempotency_key"]
    cmd["produced_at"] = "2020-01-01T00:00:00.000Z"
    cmd["ttl_ms"] = 1000
    prev = make_result(command=cmd, status="ok", output=OUTPUT, produced_by="triage")
    db.done.add(key)
    db.cache[key] = prev
    msg = FakeMessage(cmd)
    asyncio.run(rt._handle(msg))
    assert calls == []
    assert len(bus.published) == 1
    assert bus.published[0][1]["payload"]["status"] == "expired"
    assert msg.acked == 1
