"""A1–A5 checkpoint 标准 API（doc 16 §3.2，端点编号 61–64 + replay #18 扩展）。

观测面以 LangGraph 原语为准，不自造 second source of truth：A1/A2/A3/A5 的
checkpoint 关联全部从 checkpointer（get_state_history / get_state）读，
业务表只做索引与审计。测试基建照 test_review_pauses.py 惯例：
MemorySaver + ReviewFakeDB + FakeGateway + ASGITransport（不起 lifespan）。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from urllib.parse import quote

import pytest
from langgraph.checkpoint.memory import MemorySaver

from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.logs import counters
from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.tools.graph_smoke import FakeGateway

from test_review_pauses import (  # type: ignore[import-not-found]
    ReviewFakeDB,
    _api,
    _engine,
    _pause_at,
    _paused_engine,
)

pytestmark = pytest.mark.unit

_OBS = {"job": "os-staging-driver", "build": 100, "signal": "error", "source": "jenkins"}


class CkptFakeDB(ReviewFakeDB):
    """补 A5 用的按 task 维度台账查询（语义与 DB.list_pauses_by_task 一致）。"""

    async def list_pauses_by_task(self, task_id: str, limit: int = 200) -> list[dict]:
        rows = [p for p in self.pauses.values() if p["task_id"] == task_id]
        return sorted(rows, key=lambda p: p["_seq"])[:limit]


async def _run_to_closed(
    db: ReviewFakeDB, gw: FakeGateway, tid: str, saver: MemorySaver
) -> None:
    e = _engine(db, gw, saver)
    await e.start_task(task_id=tid, obs=_OBS, run_id="r-ckpt", scan_id=None)
    await asyncio.gather(*list(e.tasks))
    assert (await db.get_task(tid))["status"] == "closed"


# ── A1：GET /api/tasks/{task_id}/checkpoints ────────────────────────────────


def test_a1_checkpoint_history_basic() -> None:
    async def scenario() -> None:
        db, gw, saver = CkptFakeDB(), FakeGateway(), MemorySaver()
        tid = ulid()
        await _run_to_closed(db, gw, tid, saver)
        async with _api(db, _engine(db, gw, saver)) as c:
            r = await c.get(f"/api/tasks/{tid}/checkpoints")
            assert r.status_code == 200
            body = r.json()
            assert body["task_id"] == tid
            assert body["gen"] == 1
            assert body["thread_id"] == f"{tid}#1"
            assert body["count"] == len(body["items"]) >= 2
            # 倒序：最新在前，values.status 是终态；每项带完整快照形状
            first = body["items"][0]
            assert first["values"]["status"] == "closed"
            assert first["checkpoint_id"]
            assert first["thread_id"] == f"{tid}#1"
            assert first["created_at"]
            assert first["metadata"]["source"] == "loop"
            assert isinstance(first["values"], dict)
            for it in body["items"]:
                assert set(it) >= {
                    "checkpoint_id",
                    "thread_id",
                    "parent_checkpoint_id",
                    "next",
                    "metadata",
                    "created_at",
                    "values",
                    "tasks",
                }
            # 倒序链：第一项是最后一项的后代
            assert first["parent_checkpoint_id"] == body["items"][1]["checkpoint_id"]

            # 404：task 不存在
            assert (await c.get(f"/api/tasks/{ulid()}/checkpoints")).status_code == 404

    asyncio.run(scenario())


def test_a1_gen_param_selects_thread() -> None:
    async def scenario() -> None:
        db, gw, saver = CkptFakeDB(), FakeGateway(), MemorySaver()
        tid = ulid()
        await _run_to_closed(db, gw, tid, saver)
        e = _engine(db, gw, saver)
        res = await e.replay_task(tid)
        assert res["ok"] is True and res["gen"] == 2
        await asyncio.gather(*list(e.tasks))
        async with _api(db, e) as c:
            # 缺省 gen 取 progress.gen=2；显式 gen=1 仍能读旧代历史
            r2 = await c.get(f"/api/tasks/{tid}/checkpoints")
            assert r2.json()["thread_id"] == f"{tid}#2"
            r1 = await c.get(f"/api/tasks/{tid}/checkpoints", params={"gen": 1})
            assert r1.status_code == 200
            assert r1.json()["thread_id"] == f"{tid}#1"
            assert r1.json()["items"][0]["values"]["status"] == "closed"

    asyncio.run(scenario())


# ── A2：GET /api/tasks/{task_id}/checkpoints/{checkpoint_id} ────────────────


def test_a2_snapshot_at_checkpoint() -> None:
    async def scenario() -> None:
        db, gw, saver = CkptFakeDB(), FakeGateway(), MemorySaver()
        tid = ulid()
        await _run_to_closed(db, gw, tid, saver)
        async with _api(db, _engine(db, gw, saver)) as c:
            hist = (await c.get(f"/api/tasks/{tid}/checkpoints")).json()["items"]
            mid = next(
                it for it in reversed(hist)
                if it["next"] and it["values"].get("completed")
            )  # 旧→新第一个带未完工作的快照：时间旅行的目标点
            r = await c.get(f"/api/tasks/{tid}/checkpoints/{mid['checkpoint_id']}")
            assert r.status_code == 200
            snap = r.json()
            assert snap["checkpoint_id"] == mid["checkpoint_id"]
            assert snap["values"] == mid["values"]
            assert snap["metadata"]["step"] == mid["metadata"]["step"]
            # 未知 checkpoint_id → 404（不炸、不回最新快照）
            r404 = await c.get(f"/api/tasks/{tid}/checkpoints/does-not-exist")
            assert r404.status_code == 404
            assert r404.json()["detail"] == "checkpoint_not_found"

    asyncio.run(scenario())


# ── A3：GET /api/review-pauses/{pause_id} ───────────────────────────────────


def test_a3_pause_full_context(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)  # 在 g1 暂停
        pid = f"{tid}#1:g1:1"
        async with _api(db, e2) as c:
            r = await c.get(f"/api/review-pauses/{quote(pid, safe='')}")
            assert r.status_code == 200
            body = r.json()
            assert body["thread_id"] == f"{tid}#1"
            # 业务表行
            pause = body["pause"]
            assert pause["pause_id"] == pid
            assert pause["status"] == "waiting"
            assert pause["mode"] == "reviewer:gate1"
            assert pause["agent_output"]["verdict"] == "approve"
            # task 行
            assert body["task"]["task_id"] == tid
            assert body["task"]["status"] == "waiting_review"
            # interrupt（get_state.tasks[].interrupts）
            iv = body["interrupt"]
            assert iv is not None
            assert iv["checkpoint_id"]
            assert iv["payload"]["pause_id"] == pid
            assert iv["payload"]["step_id"] == "g1"
            assert iv["payload"]["agent_output"]["verdict"] == "approve"
            # 节点声明 + 断点来源（API 断点命中即拆，已不在表里）
            assert body["node_decl"]["stage"] == "reviewer"
            assert body["node_decl"]["mode"] == "gate1"
            src = body["breakpoint_source"]
            assert src["declarative"] is False
            assert src["api_breakpoint"] is None
            assert src["reentry"] is True

            # 404：未知 pause
            assert (await c.get("/api/review-pauses/nope")).status_code == 404

    asyncio.run(scenario())


def test_a3_pause_after_decision_interrupt_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        confirm = {"action": "confirm", "actor": "reviewer-a", "reason": "ok"}
        assert await db.claim_pause(pid, confirm)
        await e2.resume_review(tid, confirm)
        await asyncio.gather(*list(e2.tasks))
        assert (await db.get_task(tid))["status"] == "closed"
        async with _api(db, e2) as c:
            body = (await c.get(f"/api/review-pauses/{quote(pid, safe='')}")).json()
            assert body["pause"]["status"] == "done"
            assert body["pause"]["decision"] == confirm
            # 已裁决：最新快照不再挂 interrupt
            assert body["interrupt"] is None

    asyncio.run(scenario())


# ── A4：POST /api/tasks/{task_id}/replay 扩展 ───────────────────────────────


def test_a4_replay_new_gen_default_unchanged() -> None:
    async def scenario() -> None:
        db, gw, saver = CkptFakeDB(), FakeGateway(), MemorySaver()
        tid = ulid()
        await _run_to_closed(db, gw, tid, saver)
        e = _engine(db, gw, saver)
        async with _api(db, e) as c:
            # 无 body（老调用方）与显式 mode=new_gen 行为一致：gen+1
            r1 = await c.post(f"/api/tasks/{tid}/replay")
            assert r1.status_code == 200
            assert r1.json() == {"ok": True, "task_id": tid, "gen": 2}
            await asyncio.gather(*list(e.tasks))
            r2 = await c.post(f"/api/tasks/{tid}/replay", json={"mode": "new_gen"})
            assert r2.status_code == 200
            assert r2.json()["gen"] == 3
            await asyncio.gather(*list(e.tasks))
            assert db.tasks[tid]["status"] == "closed"
            assert db.tasks[tid]["progress"]["gen"] == 3

    asyncio.run(scenario())


def test_a4_replay_paused_task_released_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        async with _api(db, e2) as c:
            hist = (await c.get(f"/api/tasks/{tid}/checkpoints")).json()["items"]
            cid = hist[0]["checkpoint_id"]
            # from_checkpoint 与在途 interrupt 冲突：仍 409
            r2 = await c.post(
                f"/api/tasks/{tid}/replay",
                json={"mode": "from_checkpoint", "from_checkpoint_id": cid},
            )
            assert r2.status_code == 409
            assert r2.json()["detail"].startswith("paused_task_replay")
            # 默认放行（2026-12-10 拍板，doc 16 §6-2）：new_gen 直通换代
            r1 = await c.post(f"/api/tasks/{tid}/replay")
            assert r1.status_code == 200
            assert r1.json() == {"ok": True, "task_id": tid, "gen": 2}
            # 旧 gen 等待中暂停被作废：终态 done + 作废决定落库
            assert db.pauses[pid]["status"] == "done"
            assert db.pauses[pid]["decision"]["action"] == "abandoned_by_replay"
            assert db.pauses[pid]["decision"]["actor"] == "system"
        await asyncio.gather(*list(e2.tasks))
        # 新代次跑到收尾，无残留 waiting 暂停
        assert db.tasks[tid]["status"] == "closed"
        assert db.tasks[tid]["progress"]["gen"] == 2
        assert all(p["status"] == "done" for p in db.pauses.values())

    asyncio.run(scenario())


def test_a4_replay_mode_validation() -> None:
    async def scenario() -> None:
        db, gw, saver = CkptFakeDB(), FakeGateway(), MemorySaver()
        tid = ulid()
        await _run_to_closed(db, gw, tid, saver)
        async with _api(db, _engine(db, gw, saver)) as c:
            bad = [
                ({"mode": "bogus"}, 422),
                ({"mode": "golden_dataset"}, 422),  # 归 D2，未实现（契约 IC-D-02）
                ({"mode": "from_checkpoint"}, 422),  # 缺 from_checkpoint_id
                ({"from_checkpoint_id": "abc"}, 422),  # 缺 mode=from_checkpoint
            ]
            for body, code in bad:
                r = await c.post(f"/api/tasks/{tid}/replay", json=body)
                assert r.status_code == code, (body, r.status_code)
            # 任务不存在 → 404
            r404 = await c.post(f"/api/tasks/{ulid()}/replay")
            assert r404.status_code == 404

    asyncio.run(scenario())


# ── 效能口径：GET /api/review-pauses/stats（doc 16 §5.3）────────────────────


def test_review_pause_stats_latency_recovery_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        # 计数器是进程级单例，跨测试累计；先清掉本用例关心的两个 key
        counters.c.pop(("tasks_resume_scanned_total", ()), None)
        counters.c.pop(("tasks_resume_resumed_total", ()), None)
        db, gw, saver = CkptFakeDB(), FakeGateway(), MemorySaver()
        t0 = datetime(2026, 12, 10, 9, 0, 0)
        # 播 3 行已裁决暂停：两行正常人工裁决（lag 120s / 240s），一行 replay 作废
        for i, (lag, abandoned) in enumerate([(120, False), (240, False), (60, True)]):
            pid = f"p{i}"
            await db.create_pause(
                pause_id=pid,
                task_id=f"t{i}",
                gen=1,
                step_id="g1",
                attempt=1,
                mode="reviewer:g1",
                agent_output={},
                created_at=t0,
                decided_at=t0 + timedelta(seconds=lag),
            )
            if abandoned:
                row = db.pauses[pid]
                row["status"] = "done"
                row["decision"] = {"action": "abandoned_by_replay", "actor": "system"}
        async with _api(db, _engine(db, gw, saver)) as c:
            r = await c.get("/api/review-pauses/stats")
            assert r.status_code == 200
            body = r.json()
            # 命中率分母需 N5 设岗审计列，落地前恒 null（前端 null 隐藏）
            assert body["hit_rate"] is None
            # 作废行不计入时延样本；P50/P90 在 2 个样本上取 120/240
            assert body["latency_seconds"]["samples"] == 2
            assert body["latency_seconds"]["p50"] == 120.0
            assert body["latency_seconds"]["p90"] == 240.0
            # 尚未跑过恢复扫描：恢复口径为空形态
            assert body["recovery"] == {"scanned": 0, "resumed": 0, "success_rate": None}
        # 走一轮恢复扫描（running 行无 checkpoint → recovery_failed），计数器落账
        monkeypatch.setattr(cfg, "resume_on_start", True)
        tid = ulid()
        db.tasks[tid] = {
            "task_id": tid,
            "status": "running",
            "progress": {"gen": 1},
            "run_id": "r-stats",
            "scan_id": None,
            "signal": "error",
        }
        summary = await _engine(db, gw, saver).resume_incomplete()
        assert summary["scanned"] == 1 and summary["recovery_failed"] == 1
        # 进程内计数器仍在（/metrics 运行时观测），但指标口径已改持久化
        assert counters.c.get(("tasks_resume_scanned_total", ()), 0) == 1
        assert counters.c.get(("tasks_resume_resumed_total", ()), 0) == 0
        # 011 持久化：扫描落一行，stats 端读 SUM——重启归零的旧口径不再出现
        assert db.recovery_scans == [
            {"scanned": 1, "resumed": 0, "recovery_failed": 1, "skipped_busy": 0}
        ]
        async with _api(db, _engine(db, gw, saver)) as c:
            r = await c.get("/api/review-pauses/stats")
            assert r.json()["recovery"] == {"scanned": 1, "resumed": 0, "success_rate": 0.0}
        # 模拟下一次重启：新引擎再扫一个新 task，全表 SUM 累计而非覆盖
        tid2 = ulid()
        db.tasks[tid2] = {
            "task_id": tid2,
            "status": "running",
            "progress": {"gen": 1},
            "run_id": "r-stats-2",
            "scan_id": None,
            "signal": "error",
        }
        await _engine(db, gw, saver).resume_incomplete()
        async with _api(db, _engine(db, gw, saver)) as c:
            r = await c.get("/api/review-pauses/stats")
            assert r.json()["recovery"] == {"scanned": 2, "resumed": 0, "success_rate": 0.0}

    asyncio.run(scenario())


def test_review_pause_stats_hit_rate_invariants() -> None:
    """733% 事故回归拦截器（2026-12-10）：台账行数不得进分子，命中率恒 ≤100%。

    现场复现：review_pauses 里灌大量暂停行（声明式岗哨的暂停 + N5 审计前的旧数据），
    review_breakpoints 只有 2 行——旧口径拿台账行数当分子就爆出 733%。
    三条不变量：① hit_rate ≤ 1；② 与 hit_rate_factors 自洽（hits/placed）；
    ③ hits ≤ placed（分子只可能来自命中拆除的岗）。
    """

    async def scenario() -> None:
        db, gw, saver = CkptFakeDB(), FakeGateway(), MemorySaver()
        await db.add_breakpoint("tA", "g1")
        await db.add_breakpoint("tA", "g2")
        await db.delete_breakpoint("tA", "g1", reason="hit")
        await db.delete_breakpoint("tA", "g2", reason="manual")
        # 台账灌 20 行暂停（733% 现场的污染源）
        for i in range(20):
            await db.create_pause(
                pause_id=f"leg{i}", task_id=f"t{i % 4}", gen=1, step_id="g1",
                attempt=i + 1, mode="reviewer:g1", agent_output={},
            )
        assert len(db.pauses) == 20  # 污染源确实存在
        async with _api(db, _engine(db, gw, saver)) as c:
            body = (await c.get("/api/review-pauses/stats")).json()
            hr, f = body["hit_rate"], body["hit_rate_factors"]
            assert hr == 0.5, f"台账行数污染了分子：{hr}（应为 hits/placed=1/2）"
            assert f == {"placed": 2, "hits": 1}
            # 三条不变量（对任何数据形态都必须成立）
            assert hr is None or hr <= 1.0
            assert f is None or hr == round(f["hits"] / f["placed"], 4)
            assert f is None or f["hits"] <= f["placed"]

    asyncio.run(scenario())


def test_review_pause_stats_fresh_db_no_fake_ratio() -> None:
    """全新库（设岗 0 + 台账有行）：hit_rate 必须 null，不得算出除零/无限大/爆表值。"""

    async def scenario() -> None:
        db, gw, saver = CkptFakeDB(), FakeGateway(), MemorySaver()
        for i in range(5):
            await db.create_pause(
                pause_id=f"leg{i}", task_id=f"t{i}", gen=1, step_id="g1",
                attempt=1, mode="reviewer:g1", agent_output={},
            )
        async with _api(db, _engine(db, gw, saver)) as c:
            body = (await c.get("/api/review-pauses/stats")).json()
            assert body["hit_rate"] is None
            assert body["hit_rate_factors"] == {"placed": 0, "hits": 0}
            assert body["latency_seconds"]["p50"] is None  # 无已裁决样本

    asyncio.run(scenario())


def test_a4_replay_from_checkpoint_resumes() -> None:
    async def scenario() -> None:
        db, gw, saver = CkptFakeDB(), FakeGateway(), MemorySaver()
        tid = ulid()
        await _run_to_closed(db, gw, tid, saver)
        calls_before = list(gw.calls)
        e = _engine(db, gw, saver)
        async with _api(db, e) as c:
            hist = (await c.get(f"/api/tasks/{tid}/checkpoints")).json()["items"]
            mid = next(
                it for it in reversed(hist)
                if it["next"] and "t1" in (it["values"].get("completed") or [])
            )  # t1 已完成、还有未完工作的快照
            r = await c.post(
                f"/api/tasks/{tid}/replay",
                json={"mode": "from_checkpoint", "from_checkpoint_id": mid["checkpoint_id"]},
            )
            assert r.status_code == 200
            body = r.json()
            assert body["ok"] is True
            assert body["mode"] == "from_checkpoint"
            assert body["gen"] == 1  # 同 gen 时间旅行，不换代
            assert body["checkpoint_id"] == mid["checkpoint_id"]
        await asyncio.gather(*list(e.tasks))
        assert db.tasks[tid]["status"] == "closed"
        assert db.tasks[tid]["progress"]["gen"] == 1
        # 前置零重跑：triage:classify 只发过一次；checkpoint 之后的节点确实重放
        assert gw.calls.count("triage:classify") == 1
        assert len(gw.calls) > len(calls_before)
        # 未知 checkpoint_id → 404
        async with _api(db, e) as c:
            r404 = await c.post(
                f"/api/tasks/{tid}/replay",
                json={"mode": "from_checkpoint", "from_checkpoint_id": "nope"},
            )
            assert r404.status_code == 404
            assert r404.json()["detail"] == "checkpoint_not_found"

    asyncio.run(scenario())


# ── A5：GET /api/tasks/{task_id}/pauses ─────────────────────────────────────


def test_a5_task_pauses_cross_view(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        # 两个断点 → 两次暂停（RP6 同构）
        e = _engine(db, gw, saver)
        await db.add_breakpoint(tid, "g2")
        await _pause_at(db, e, tid, "g1")
        confirm = {"action": "confirm", "actor": "reviewer-a", "reason": "ok"}
        assert await db.claim_pause(f"{tid}#1:g1:1", confirm)
        await e.resume_review(tid, confirm)
        await asyncio.gather(*list(e.tasks))

        async with _api(db, _engine(db, gw, saver)) as c:
            r = await c.get(f"/api/tasks/{tid}/pauses")
            assert r.status_code == 200
            body = r.json()
            assert body["task_id"] == tid
            assert body["count"] == 2
            items = body["items"]
            by_pid = {it["pause_id"]: it for it in items}
            # 旧→新
            assert [it["step_id"] for it in items] == ["g1", "g2"]
            for _pid, it in by_pid.items():
                assert it["checkpoint_thread_id"] == f"{tid}#1"
                assert it["checkpoint_id"]  # 交叉自 get_state_history 的 interrupt 载荷
                assert it["gen"] == 1
            done = by_pid[f"{tid}#1:g1:1"]
            assert done["status"] == "done"
            assert done["decision"] == confirm
            waiting = by_pid[f"{tid}#1:g2:1"]
            assert waiting["status"] == "waiting"
            assert waiting["decision"] is None
            # 404：task 不存在
            assert (await c.get(f"/api/tasks/{ulid()}/pauses")).status_code == 404

    asyncio.run(scenario())
