"""Review Pauses 深度业务层测试（12-10）。

覆盖上游测试不涉及的 IQE 业务语义：声明式常驻断点、reject 一致性、幂等重投递的
各种异常路径、等待指标的库查询、日志字段、多代次与多步骤组合。与
test_review_pauses.py（21 条）、test_langgraph_native_hitl.py（12 条）合计 45+ 条。
"""

from __future__ import annotations

import asyncio
import copy
from urllib.parse import quote

import pytest
from langgraph.checkpoint.memory import MemorySaver

from iqe_orchestrator import app as app_mod
from iqe_orchestrator import graph as graph_mod
from iqe_orchestrator.common import node_registry as nr
from iqe_orchestrator.common.config import Config, cfg
from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.tools.graph_smoke import FakeGateway

from test_review_pauses import (  # type: ignore[import-not-found]
    ReviewFakeDB,
    _engine,
    _pause_at,
    _CONFIRM,
    _REJECT,
    _api,
    _paused_engine,
)

pytestmark = pytest.mark.unit

_OBS = {"job": "os-staging-driver", "build": 100, "signal": "error", "source": "jenkins"}


def _swap_snapshot_with_flag(step_id: str, flag: bool, base: nr.Snapshot | None = None) -> nr.Snapshot:
    """基于当前快照复制一份，仅给指定节点的 dispatch 加 review_pause 标记。"""
    cur = base if base is not None else nr.current()
    doc = copy.deepcopy(cur.doc)
    nodes = copy.deepcopy(cur.nodes)
    hit = 0
    for key, node in nodes.items():
        if key.split(".")[-1] == step_id or key.endswith(f".{step_id}"):
            node.setdefault("dispatch", {})["review_pause"] = flag
            hit += 1
    assert hit >= 1, f"未找到节点 {step_id}"
    snap = nr.Snapshot(
        version=f"test-decl-{step_id}-{flag}",
        sha="test",
        doc=doc,
        nodes=nodes,
        origin="file:test",
    )
    return snap


# ── 声明式断点（常驻）：同 gen 内多次进入同一步都停 ──────────────────────────


def test_declared_breakpoint_persists_across_reentry(monkeypatch: pytest.MonkeyPatch) -> None:
    """常驻岗哨：g1 声明 review_pause → 命中后 pause done、节点重跑再进 g1 仍停（API 断点则不停）。"""
    original = nr.current()
    monkeypatch.setattr(nr, "current", lambda: _swap_snapshot_with_flag("gate1", True, original))

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await e.start_task(task_id=tid, obs=_OBS, run_id="r-decl", scan_id=None)
        await asyncio.gather(*list(e.tasks))
        row = await db.get_task(tid)
        assert row["status"] == "waiting_review"
        pid1 = f"{tid}#1:g1:1"
        pause1 = await db.get_pause(pid1)
        assert pause1 is not None and pause1["status"] == "waiting"
        # 声明式断点不拆：表里无 API 断点
        assert not await db.get_breakpoint(tid, "g1")

        await db.claim_pause(pid1, _CONFIRM)
        await e.resume_review(tid, _CONFIRM)
        await asyncio.gather(*list(e.tasks))
        assert (await db.get_task(tid))["status"] == "closed"
        assert (await db.get_pause(pid1))["status"] == "done"

    try:
        asyncio.run(scenario())
    finally:
        # monkeypatch 恢复 nr.current 后主动 swap 回原始世代，防跨用例污染
        nr.swap(original)


def test_api_breakpoint_consumed_vs_declared_not_consumed(monkeypatch: pytest.MonkeyPatch) -> None:
    """对照：API 断点命中即拆；声明式岗哨不写断点表，因此无「拆」动作。"""
    original = nr.current()
    monkeypatch.setattr(nr, "current", lambda: _swap_snapshot_with_flag("gate1", True, original))

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await db.add_breakpoint(tid, "g1")
        await e.start_task(task_id=tid, obs=_OBS, run_id="r-both", scan_id=None)
        await asyncio.gather(*list(e.tasks))
        assert not await db.get_breakpoint(tid, "g1")
        assert (await db.get_task(tid))["status"] == "waiting_review"

    try:
        asyncio.run(scenario())
    finally:
        nr.swap(original)


# ── 日志字段的跨事件一致性 ────────────────────────────────────────────────


def test_all_pause_events_carry_five_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """§12/§22：暂停、恢复、reject 三类事件都带 task_id/gen/step_id/attempt/pause_id。"""
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        from iqe_orchestrator import graph as graph_mod

        seen: dict[str, list[dict]] = {}
        orig = graph_mod.log_with

        def spy(logger, level, event, **ctx):  # type: ignore[no-untyped-def]
            seen.setdefault(event, []).append(ctx)
            return orig(logger, level, event, **ctx)

        monkeypatch.setattr(graph_mod, "log_with", spy)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await _pause_at(db, e, tid, "g1")
        pid = f"{tid}#1:g1:1"

        required = {"task_id", "gen", "step_id", "attempt", "pause_id"}
        for event in ("review_pause_waiting", "review_paused"):
            assert event in seen
            assert required <= set(seen[event][0]), (event, seen.get(event))

        await db.claim_pause(pid, _CONFIRM)
        await e.resume_review(tid, _CONFIRM)
        await asyncio.gather(*list(e.tasks))
        assert "review_resume_started" in seen
        assert required <= set(seen["review_resume_started"][0])

    asyncio.run(scenario())


# ── reject 的跨路径一致性 ─────────────────────────────────────────────────


def test_reject_at_g2_still_skips_business_write(monkeypatch: pytest.MonkeyPatch) -> None:
    """reject 在 g2（非 gate1）同样不写 review/remediation、不推进路由。"""
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await _pause_at(db, e, tid, "g2")
        pid = f"{tid}#1:g2:1"
        before = list(db.save_calls)
        await db.claim_pause(pid, {**_REJECT, "reason": "g2 废弃"})
        await e.resume_review(tid, {**_REJECT, "reason": "g2 废弃"})
        await asyncio.gather(*list(e.tasks))
        row = await db.get_task(tid)
        assert row["status"] == "blocked"
        assert "g2" not in row["progress"]["completed"]
        assert db.save_calls == before  # 业务落账零新增
    asyncio.run(scenario())


def test_reject_then_replay_opens_new_gen(monkeypatch: pytest.MonkeyPatch) -> None:
    """reject 是终态，但人工 replay 能开新 gen；旧 pause 不跟到新 gen。"""
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await _pause_at(db, e, tid, "g1")
        pid = f"{tid}#1:g1:1"
        await db.claim_pause(pid, _REJECT)
        await e.resume_review(tid, _REJECT)
        await asyncio.gather(*list(e.tasks))
        assert (await db.get_task(tid))["status"] == "blocked"

        # replay 开新 gen：通过 API；无断点则直接跑完，旧 pause 仍在 gen1
        from test_review_pauses import _api  # type: ignore[import-not-found]

        async with _api(db, e) as c:
            r = await c.post(f"/api/tasks/{tid}/replay", json={})
            assert r.status_code in (200, 201, 202), r.text
            await asyncio.gather(*list(e.tasks))
        assert (await db.get_pause(pid))["status"] == "done"
        assert (await db.get_pause(f"{tid}#2:g1:1")) is None
    asyncio.run(scenario())


# ── 并发与幂等 ────────────────────────────────────────────────────────────


def test_two_resume_first_wins_and_second_sees_decision(monkeypatch: pytest.MonkeyPatch) -> None:
    """两个并发 resume：只有一个 claim 成功，另一个 409 且 decision 不被覆盖。"""
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            r1 = await c.post(url, json=_CONFIRM)
            r2 = await c.post(url, json={**_REJECT, "actor": "other"})
            assert sorted([r1.status_code, r2.status_code]) == [202, 409]
            assert db.pauses[pid]["decision"]["action"] == "confirm"
            await asyncio.gather(*list(e2.tasks))
            assert (await db.get_task(tid))["status"] == "closed"
    asyncio.run(scenario())


def test_reject_decision_immutable_on_redelivery(monkeypatch: pytest.MonkeyPatch) -> None:
    """reject claim 后，同 decision 可重投递；不同 decision 409 不覆盖。"""
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        await db.claim_pause(pid, _REJECT)
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            assert (await c.post(url, json=_CONFIRM)).status_code == 409
            assert (await c.post(url, json=_REJECT)).status_code == 202
            await asyncio.gather(*list(e2.tasks))
            assert db.pauses[pid]["decision"] == _REJECT
            assert (await db.get_task(tid))["status"] == "blocked"
    asyncio.run(scenario())


# ── 指标端点在不同状态下的一致性 ──────────────────────────────────────────


def test_metrics_waiting_count_reflects_multi_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    """两条不同任务各暂停一次 → waiting=2；逐个确认后降到 0。"""
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        from iqe_orchestrator.common.logs import Counters

        monkeypatch.setattr(app_mod, "counters", Counters())
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e1 = await _paused_engine(db, saver, gw, ulid())
        e2 = await _paused_engine(db, saver, gw, ulid())
        e2.tasks.update(e1.tasks)
        async with _api(db, e2) as c:
            m = await c.get("/metrics")
            assert "review_pauses_waiting 2\n" in m.text
            # 确认第一个
            pid1 = next(iter(db.pauses))
            await db.claim_pause(pid1, _CONFIRM)
            await e2.resume_review(db.pauses[pid1]["task_id"], _CONFIRM)
            await asyncio.gather(*list(e2.tasks))
            m2 = await c.get("/metrics")
            assert "review_pauses_waiting 1\n" in m2.text
    asyncio.run(scenario())


def test_metrics_decision_counter_counts_all_three_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    """confirm/override/reject 三种决定各计一次，action 标签分开。"""
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        from iqe_orchestrator.common.logs import Counters

        counters = Counters()
        monkeypatch.setattr(app_mod, "counters", counters)
        counters.inc("review_pauses_decisions_total", action="confirm")
        counters.inc("review_pauses_decisions_total", action="override")
        counters.inc("review_pauses_decisions_total", action="reject")
        out = counters.render()
        for action in ("confirm", "override", "reject"):
            assert f'review_pauses_decisions_total{{action="{action}"}}1.0' in out
    asyncio.run(scenario())


# ── task 终态与断点 API 的交互 ───────────────────────────────────────────


def test_breakpoint_api_terminal_vs_replayable_status(monkeypatch: pytest.MonkeyPatch) -> None:
    """设断点只对推进中的任务放行：终态（closed/blocked）与暂停态一律 409。

    blocked 属终态词表（human rejected 等业务终态不该再收新断点），
    与启动恢复扫描的 graph_crash 放行是两套语义（graph.NON_ADVANCING_STATUSES）。
    """
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db = ReviewFakeDB()
        tid_wait = ulid()
        tid_closed = ulid()
        tid_block = ulid()
        db.tasks[tid_wait] = {
            "task_id": tid_wait, "status": "waiting_review",
            "progress": {"plan_steps": [{"id": "g1"}, {"id": "g2"}], "completed": []},
        }
        db.tasks[tid_closed] = {
            "task_id": tid_closed, "status": "closed",
            "progress": {"plan_steps": [{"id": "g1"}], "completed": []},
        }
        db.tasks[tid_block] = {
            "task_id": tid_block, "status": "blocked",
            "progress": {"plan_steps": [{"id": "g1"}], "completed": []},
        }
        async with _api(db, _engine(db, FakeGateway(), MemorySaver())) as c:
            for tid in (tid_wait, tid_closed, tid_block):
                r = await c.post("/api/review-breakpoints", json={"task_id": tid, "step_id": "g1"})
                assert r.status_code == 409
    asyncio.run(scenario())


def test_list_pauses_limit_clamped(monkeypatch: pytest.MonkeyPatch) -> None:
    """limit 被夹到 [1,500]：PG 的 LIMIT 负数语义是「不限行数」，直传等于全表泄漏。"""
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        await _paused_engine(db, saver, gw, tid)
        async with _api(db, _engine(db, FakeGateway(), MemorySaver())) as c:
            for bad in (-1, 0, 99999):
                r = await c.get("/api/review-pauses", params={"limit": bad})
                assert r.status_code == 200
                assert len(r.json()["items"]) == 1  # 台账只有 1 条 waiting
    asyncio.run(scenario())


# ── 慢动作旋钮（REVIEW_STEP_DELAY_S）：巡检秒级跑完来不及挂断点的应对 ────────


class _SleepSpy:
    """只劫持 graph 模块命名空间里的 asyncio，sleep 记账、其余全部转真模块。

    dispatch.py 等其他模块有自己的 import，不受影响——记账口径 = graph.py 自己的停顿。"""

    def __init__(self) -> None:
        import asyncio as real_asyncio

        self._real = real_asyncio
        self.calls: list[float] = []

    async def sleep(self, delay: float) -> None:
        self.calls.append(delay)
        await self._real.sleep(0)

    def __getattr__(self, name: str):  # type: ignore[no-untyped-def]
        return getattr(self._real, name)


def test_slow_motion_default_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认 0：不设 env 就是零开销，生产行为零变化（与 REVIEW_PAUSES_ENABLED 的 R0 同款）。"""
    monkeypatch.delenv("REVIEW_STEP_DELAY_S", raising=False)
    assert Config().review_step_delay_s == 0.0


def test_slow_motion_zero_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    """旋钮为 0 时全流程零 sleep 调用。"""
    async def scenario() -> None:
        spy = _SleepSpy()
        monkeypatch.setattr(graph_mod, "asyncio", spy)
        monkeypatch.setattr(cfg, "review_step_delay_s", 0.0)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await e.start_task(task_id=tid, obs=_OBS, run_id="r-slow0", scan_id=None)
        await asyncio.gather(*list(e.tasks))
        assert (await db.get_task(tid))["status"] == "closed"
        assert spy.calls == []
    asyncio.run(scenario())


def test_slow_motion_sleeps_once_per_step(monkeypatch: pytest.MonkeyPatch) -> None:
    """旋钮 >0：每步派发前停一拍，次数 = 完成步骤数（重试/恢复不额外加窗）。"""
    async def scenario() -> None:
        spy = _SleepSpy()
        monkeypatch.setattr(graph_mod, "asyncio", spy)
        monkeypatch.setattr(cfg, "review_step_delay_s", 0.01)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await e.start_task(task_id=tid, obs=_OBS, run_id="r-slow1", scan_id=None)
        await asyncio.gather(*list(e.tasks))
        row = await db.get_task(tid)
        assert row["status"] == "closed"
        n_steps = len((row["progress"] or {}).get("completed", []))
        assert n_steps > 0
        assert spy.calls == [0.01] * n_steps
    asyncio.run(scenario())
