"""Review Pauses（per-task 定点评审暂停，设计稿 §6/§7 复盘后方案）。

R0：REVIEW_PAUSES_ENABLED 默认 False，开关关或断点表空 = 现有行为零变化。
后续任务在此续写：暂停点（RP1）、续跑（RP2-RP6）、API 四态。
测试基建照 test_resume_on_start.py 惯例：MemorySaver + FakeDB + FakeGateway。
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, UTC
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from langgraph.checkpoint.memory import MemorySaver

from iqe_orchestrator import app as app_mod
from iqe_orchestrator.common.config import Config, cfg
from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.dispatch import StepResult
from iqe_orchestrator.graph import TaskEngine
from iqe_orchestrator.plan import LLMPlanner, PlanResolver, PlanStore
from iqe_orchestrator.tools.graph_smoke import FakeGateway

pytestmark = pytest.mark.unit


def test_r0_review_pauses_default_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REVIEW_PAUSES_ENABLED", raising=False)
    assert Config().review_pauses_enabled is False


class ReviewFakeDB:
    """内存台账：tasks + 业务写入记录 + 评审暂停十方法（语义与 008 SQL 一致）。"""

    def __init__(self) -> None:
        self.tasks: dict[str, dict] = {}
        self.status_calls: list[tuple[str, str]] = []
        self.save_calls: list[tuple[str, dict]] = []
        self.breakpoints: dict[tuple[str, str], dict] = {}
        self.pauses: dict[str, dict] = {}
        self._pause_unique: dict[tuple, str] = {}
        self._seq = 0
        self.recovery_scans: list[dict] = []  # 011：每次启动扫描一行（SUM = 持久累计）

    # -- tasks --
    async def create_task(self, **kw: Any) -> None:
        self.tasks[kw["task_id"]] = {**kw, "progress": {}}

    async def set_task_status(self, task_id: str, status: str, **extra: Any) -> None:
        self.status_calls.append((task_id, status))
        row = self.tasks.setdefault(task_id, {"task_id": task_id})
        row["status"] = status
        row.update(extra)

    async def get_task(self, task_id: str) -> dict | None:
        return self.tasks.get(task_id)

    async def list_tasks(self, **kw: Any) -> list[dict]:
        return list(self.tasks.values())

    async def evidence(self, task_id: str) -> list:
        return []

    async def max_attempt_by_step(self, task_id: str) -> dict:
        return {}

    async def upsert_plan(self, *a: Any, **kw: Any) -> None:
        pass

    async def kb_write(self, *a: Any, **kw: Any) -> None:
        self.save_calls.append(("kb_write", dict(kw)))

    # -- 业务 writer：只记调用 --
    async def save_review(self, **kw: Any) -> None:
        self.save_calls.append(("review", kw))

    async def save_remediation(self, **kw: Any) -> None:
        self.save_calls.append(("remediation", kw))

    async def save_verification(self, **kw: Any) -> None:
        self.save_calls.append(("verification", kw))

    async def save_regression(self, **kw: Any) -> None:
        self.save_calls.append(("regression", kw))

    async def save_ticket(self, **kw: Any) -> None:
        self.save_calls.append(("ticket", kw))

    async def save_daily_report(self, **kw: Any) -> None:
        self.save_calls.append(("daily_report", kw))

    # -- 断点配置（008 review_breakpoints + 009 软删审计，与 SQL 语义同构）--
    async def add_breakpoint(self, task_id: str, step_id: str) -> None:
        row = self.breakpoints.setdefault(
            (task_id, step_id), {"task_id": task_id, "step_id": step_id}
        )
        row.update(status="standing", removed_at=None, removed_reason=None)

    async def get_breakpoint(self, task_id: str, step_id: str) -> dict | None:
        row = self.breakpoints.get((task_id, step_id))
        return row if row is not None and row["status"] == "standing" else None

    async def list_breakpoints(self, task_id: str | None = None) -> list[dict]:
        return [
            v
            for (t, _), v in self.breakpoints.items()
            if v["status"] == "standing" and (task_id is None or t == task_id)
        ]

    async def delete_breakpoint(self, task_id: str, step_id: str, reason: str = "manual") -> bool:
        row = self.breakpoints.get((task_id, step_id))
        if row is None or row["status"] != "standing":
            return False
        row.update(status="removed", removed_reason=reason)
        return True

    async def breakpoint_hit_stats(self) -> dict:
        rows = list(self.breakpoints.values())
        return {
            "placed": len(rows),
            "standing": sum(1 for r in rows if r["status"] == "standing"),
            "hits": sum(1 for r in rows if r.get("removed_reason") == "hit"),
        }

    # -- 暂停台账（008 review_pauses）--
    async def create_pause(self, **kw: Any) -> None:
        uniq = (kw["task_id"], kw["gen"], kw["step_id"], kw["attempt"])
        if uniq in self._pause_unique:  # on conflict do nothing：不覆盖 decision/status
            return
        # 真库列默认 now() 兜底 created_at；naive UTC 与显式传值的种子行同口径，
        # 避免 aware/naive 混比 TypeError
        kw.setdefault("created_at", datetime.now(UTC).replace(tzinfo=None))
        self._seq += 1
        self._pause_unique[uniq] = kw["pause_id"]
        self.pauses[kw["pause_id"]] = {
            **kw,
            "status": "waiting",
            "decision": None,
            "_seq": self._seq,
        }

    async def get_pause(self, pause_id: str) -> dict | None:
        return self.pauses.get(pause_id)

    async def pause_counts_by_task(self) -> list[dict]:
        """按 task 聚合台账（waiting/done/latest，latest 倒序），语义与真库一致。

        resuming 等过渡态不计入 waiting/done，但 task 行仍出现（group by 语义）。
        """
        by: dict[str, dict] = {}
        for p in self.pauses.values():
            row = by.setdefault(
                p["task_id"],
                {"task_id": p["task_id"], "waiting": 0, "done": 0, "latest_created_at": None},
            )
            if p["status"] == "waiting":
                row["waiting"] += 1
            elif p["status"] == "done":
                row["done"] += 1
            if row["latest_created_at"] is None or p["created_at"] > row["latest_created_at"]:
                row["latest_created_at"] = p["created_at"]
        return sorted(by.values(), key=lambda r: r["latest_created_at"], reverse=True)

    async def list_pauses(self, status: str | None = None, limit: int = 50) -> list[dict]:
        rows = [p for p in self.pauses.values() if status is None or p["status"] == status]
        # 与真库 db.list_pauses 同语义：（created_at desc, pause_id desc），同秒行由
        # pause_id 决胜负——不靠插入序隐式稳定，单测才测得出真库的排序契约
        return sorted(
            rows, key=lambda p: (p["created_at"], p["pause_id"]), reverse=True
        )[:limit]

    async def claim_pause(self, pause_id: str, decision: dict) -> bool:
        row = self.pauses.get(pause_id)
        if row is None or row["status"] != "waiting":
            return False
        row["status"] = "resuming"
        row["decision"] = decision
        return True

    async def finish_pause(self, pause_id: str) -> None:
        row = self.pauses.get(pause_id)
        if row is not None and row["status"] == "resuming":
            row["status"] = "done"

    async def pause_decided_lags(self, limit: int = 5000) -> list[float]:
        rows = [
            r for r in self.pauses.values()
            if r.get("decided_at") is not None
            and r.get("created_at") is not None
            and (r.get("decision") or {}).get("action") != "abandoned_by_replay"
        ]
        rows.sort(key=lambda r: r["decided_at"], reverse=True)
        return [
            (r["decided_at"] - r["created_at"]).total_seconds() for r in rows[:limit]
        ]

    async def pause_waiting_stats(self) -> tuple[int, float]:
        waiting = [p for p in self.pauses.values() if p["status"] == "waiting"]
        return len(waiting), 0.0

    # -- 启动恢复扫描审计（011 recovery_scans，与 SQL 语义同构）--
    async def record_recovery_scan(
        self, *, scanned: int, resumed: int, recovery_failed: int, skipped_busy: int
    ) -> None:
        self.recovery_scans.append(
            {
                "scanned": scanned,
                "resumed": resumed,
                "recovery_failed": recovery_failed,
                "skipped_busy": skipped_busy,
            }
        )

    async def recovery_scan_totals(self) -> dict:
        keys = ("scanned", "resumed", "recovery_failed", "skipped_busy")
        return {k: sum(r[k] for r in self.recovery_scans) for k in keys}


def _engine(db: ReviewFakeDB, gw: FakeGateway, saver: MemorySaver) -> TaskEngine:
    resolver = PlanResolver()
    resolver.load_registry()
    return TaskEngine(db, gw, resolver, LLMPlanner(), PlanStore(), saver)


_OBS = {"job": "os-staging-driver", "build": 100, "signal": "error", "source": "jenkins"}


# ── RP1：断点命中 → 业务写入前暂停，信号量释放 ─────────────


def test_review_paused_log_carries_five_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        from iqe_orchestrator import graph as graph_mod

        seen: list[dict] = []
        orig = graph_mod.log_with

        def spy(logger, level, event, **ctx):  # type: ignore[no-untyped-def]
            if event == "review_paused":
                seen.append(ctx)
            return orig(logger, level, event, **ctx)

        monkeypatch.setattr(graph_mod, "log_with", spy)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await _pause_at(db, e, tid, "g1")

        assert len(seen) == 1
        ctx = seen[0]
        assert ctx["task_id"] == tid
        assert ctx["gen"] == 1
        assert ctx["step_id"] == "g1"
        assert ctx["attempt"] == 1
        assert ctx["pause_id"] == f"{tid}#1:g1:1"
        assert ctx["thread"] == f"{tid}#1"

    asyncio.run(scenario())


def test_rp1_breakpoint_pauses_before_business_write(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await db.add_breakpoint(tid, "g1")  # 计划第 2 步 reviewer:gate1
        await e.start_task(task_id=tid, obs=_OBS, run_id="r-rp1", scan_id=None)
        await asyncio.gather(*list(e.tasks))

        row = await db.get_task(tid)
        assert row["status"] == "waiting_review"
        # 下游 dispatch 零出现：只跑了 t1 与暂停步 g1
        assert gw.calls == ["triage:classify", "reviewer:gate1"]
        # g1 的业务写入（save_review）未发生
        assert not any(w == "review" for w, _ in db.save_calls)
        assert "g1" not in row["progress"]["completed"]
        assert "finished_at" not in row["progress"]
        # 信号量已释放（存进度下班，不占并发名额）
        assert not e.sem.locked()
        pause = await db.get_pause(f"{tid}#1:g1:1")
        assert pause is not None
        assert pause["status"] == "waiting"
        assert pause["agent_output"]["verdict"] == "approve"

    asyncio.run(scenario())


# ── R0：开关关但断点表有行 → 绝不暂停 ───────────────────


def test_r0_flag_off_breakpoint_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", False)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await db.add_breakpoint(tid, "g1")
        await e.start_task(task_id=tid, obs=_OBS, run_id="r-r0off", scan_id=None)
        await asyncio.gather(*list(e.tasks))

        row = await db.get_task(tid)
        assert row["status"] == "closed"
        assert await db.list_pauses() == []
        assert "reviewer:gate1" in gw.calls  # 正常跑完，未被拦

    asyncio.run(scenario())


_CONFIRM = {"action": "confirm", "actor": "reviewer-a", "reason": "evidence checked"}


async def _pause_at(db: ReviewFakeDB, e: TaskEngine, tid: str, step: str) -> None:
    await db.add_breakpoint(tid, step)
    await e.start_task(task_id=tid, obs=_OBS, run_id=f"r-{step}", scan_id=None)
    await asyncio.gather(*list(e.tasks))
    assert (await db.get_task(tid))["status"] == "waiting_review"


# ── RP2：confirm 断点续跑，暂停步重发恰 +1，前置零重跑 ────────


def test_rp2_confirm_resumes_from_breakpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await _pause_at(db, e, tid, "g1")

        # 生产顺序：API 先 claim（waiting→resuming）再 engine 放行
        assert await db.claim_pause(f"{tid}#1:g1:1", _CONFIRM)
        ret = await e.resume_review(tid, _CONFIRM)
        assert ret["ok"] is True
        await asyncio.gather(*list(e.tasks))

        assert (await db.get_task(tid))["status"] == "closed"
        # t1 零重跑；g1 重发恰 +1；后续步各 1
        assert gw.calls == [
            "triage:classify",
            "reviewer:gate1",  # 暂停前
            "reviewer:gate1",
            "remediation:fix",
            "reproduction:verify",
            "reviewer:gate2",
            "reporting:subtask",  # 续跑
        ]
        assert (await db.get_pause(f"{tid}#1:g1:1"))["status"] == "done"

    asyncio.run(scenario())


# ── RP3：override 改判 rework → 走 on.rework 回炉路由 ──────────


def test_rp3_override_reroutes(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver = ReviewFakeDB(), MemorySaver()
        # 不预置 verdicts 队列：重执行 g2 会再消费一次，默认 approve 即可
        gw = FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await _pause_at(db, e, tid, "g2")
        before = list(gw.calls)
        # 放行后不再拦：断点是一次性的，命中时已自动拆（否则 rework 回炉重访 g2 会再次暂停）
        assert not await db.get_breakpoint(tid, "g2")
        assert await db.claim_pause(f"{tid}#1:g2:1", {"action": "override", "actor": "a"})

        rework = {
            "task_id": tid,
            "gate": "gate2",
            "verdict": "rework",
            "decision": "none",
            "reason_code": "insufficient_evidence",
            "requested_info": ["补齐关键帧"],
            "checks": [{"id": "evidence_present", "pass": False}],
            "quality_scores": {"overall": 0.9},
        }
        await e.resume_review(tid, {"action": "override", "output": rework, "actor": "a"})
        await asyncio.gather(*list(e.tasks))

        assert (await db.get_task(tid))["status"] == "closed"
        after = gw.calls[len(before) :]
        # 重执行 g2 后走 jump r1 回炉（confirm 版只会 g2→p1）
        assert after == [
            "reviewer:gate2",
            "remediation:fix",
            "reproduction:verify",
            "reviewer:gate2",
            "reporting:subtask",
        ]
        assert gw.calls.count("remediation:fix") == 2

    asyncio.run(scenario())


# ── RP4：重启后扫描排除 waiting_review，人工放行才续跑（D5 单测版）──


def test_rp4_restart_skips_waiting_and_resumes(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        monkeypatch.setattr(cfg, "resume_on_start", True)
        db, saver = ReviewFakeDB(), MemorySaver()
        gw1 = FakeGateway()
        e1 = _engine(db, gw1, saver)
        tid = ulid()
        await _pause_at(db, e1, tid, "g1")

        # 新引擎（模拟重启）：同 saver + 台账，新网关
        gw2 = FakeGateway()
        e2 = _engine(db, gw2, saver)
        summary = await e2.resume_incomplete()
        assert summary["scanned"] == 0  # waiting_review 被排除，不当崩溃任务瞎续
        assert gw2.calls == []
        assert (await db.get_task(tid))["status"] == "waiting_review"

        await e2.resume_review(tid, _CONFIRM)
        await asyncio.gather(*list(e2.tasks))
        assert (await db.get_task(tid))["status"] == "closed"
        assert "triage:classify" not in gw2.calls  # 前置零重跑
        assert gw2.calls[0] == "reviewer:gate1"

    asyncio.run(scenario())


# ── RP5：重试成功后才暂停（attempt>1），续跑不乱 attempt ────────


class RetryOnceGateway(FakeGateway):
    """reproduction:verify 的 attempt1 永远 retryable、attempt2 ok。

    按 attempt 而非调用次数决定：模拟 A1 缓存重放语义（重入同键拿到同样结果）。
    """

    async def dispatch(self, **kw: Any) -> StepResult:
        if kw["stage"] == "reproduction" and kw["mode"] == "verify" and kw["attempt"] == 1:
            self.calls.append("reproduction:verify")
            return StepResult(
                stage=kw["stage"],
                step_id=kw["step_id"],
                attempt=kw["attempt"],
                key=f"{kw['task_id']}:{kw['step_id']}:{kw['attempt']}",
                status="retryable",
                output={},
                error={"code": "transient", "detail": "retry once"},
                latency_ms=10,
            )
        return await super().dispatch(**kw)


def test_rp5_retry_then_pause_resumes(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), RetryOnceGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await _pause_at(db, e, tid, "v1")
        pause = await db.get_pause(f"{tid}#1:v1:2")
        assert pause is not None and pause["attempt"] == 2

        assert await db.claim_pause(f"{tid}#1:v1:2", _CONFIRM)
        await e.resume_review(tid, _CONFIRM)
        await asyncio.gather(*list(e.tasks))
        assert (await db.get_task(tid))["status"] == "closed"
        # 重入从 attempt1 起重放（retryable→ok），走到原 attempt2，不产生 attempt3
        assert gw.calls.count("reproduction:verify") == 4
        assert (await db.get_pause(f"{tid}#1:v1:2"))["status"] == "done"
        assert await db.get_pause(f"{tid}#1:v1:3") is None

    asyncio.run(scenario())


# ── RP6：一条任务两个断点 → 两次暂停，不是一放到底 ───────────


def test_rp6_two_breakpoints_pause_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await db.add_breakpoint(tid, "g2")
        await _pause_at(db, e, tid, "g1")

        assert await db.claim_pause(f"{tid}#1:g1:1", _CONFIRM)
        await e.resume_review(tid, _CONFIRM)
        await asyncio.gather(*list(e.tasks))
        row = await db.get_task(tid)
        assert row["status"] == "waiting_review"  # 第二个断点再次暂停
        assert (await db.get_pause(f"{tid}#1:g1:1"))["status"] == "done"
        assert (await db.get_pause(f"{tid}#1:g2:1"))["status"] == "waiting"

        assert await db.claim_pause(f"{tid}#1:g2:1", _CONFIRM)
        await e.resume_review(tid, _CONFIRM)
        await asyncio.gather(*list(e.tasks))
        assert (await db.get_task(tid))["status"] == "closed"
        assert (await db.get_pause(f"{tid}#1:g2:1"))["status"] == "done"

    asyncio.run(scenario())


# ── Task 4：HTTP API（httpx ASGITransport 不起 lifespan，手工注入 RT）──
# 不用 TestClient：它每个请求建独立 portal loop，请求结束 loop 关闭，
# 202 后的后台 worker 会被冻住；ASGITransport 全程同一 loop，可 gather 收尾。


@asynccontextmanager
async def _api(db: ReviewFakeDB, e: TaskEngine):
    """注入 RT.db/RT.engine，用完恢复（不污染其他测试的降级形态）。"""
    old_db, old_engine = app_mod.RT.db, app_mod.RT.engine
    app_mod.RT.db, app_mod.RT.engine = db, e
    transport = httpx.ASGITransport(app=app_mod.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        try:
            yield c
        finally:
            app_mod.RT.db, app_mod.RT.engine = old_db, old_engine


async def _paused_engine(
    db: ReviewFakeDB, saver: MemorySaver, gw: FakeGateway, tid: str, step: str = "g1"
) -> TaskEngine:
    """造暂停现场后换新引擎挂 RT（RP4 同构：旧 worker 已退出）。"""
    await _pause_at(db, _engine(db, gw, saver), tid, step)
    return _engine(db, gw, saver)


def test_api_breakpoint_lifecycle() -> None:
    async def scenario() -> None:
        db = ReviewFakeDB()
        e = _engine(db, FakeGateway(), MemorySaver())
        tid = ulid()
        # 运行态中间状态（_persist 每步落 progress）：断点 API 的合法窗口
        db.tasks[tid] = {
            "task_id": tid,
            "status": "remediating",
            "progress": {
                "plan_steps": [{"id": "t1"}, {"id": "g1"}, {"id": "r1"}, {"id": "g2"}],
                "completed": ["t1", "g1", "r1"],
            },
        }
        closed_tid = ulid()
        db.tasks[closed_tid] = {"task_id": closed_tid, "status": "closed", "progress": {}}
        async with _api(db, e) as c:
            post = "/api/review-breakpoints"
            assert (
                await c.post(post, json={"task_id": "nope", "step_id": "g1"})
            ).status_code == 404
            assert (
                await c.post(post, json={"task_id": closed_tid, "step_id": "g1"})
            ).status_code == 409
            assert (await c.post(post, json={"task_id": tid, "step_id": "nope"})).status_code == 422
            assert (await c.post(post, json={"task_id": tid, "step_id": "t1"})).status_code == 409
            assert (await c.post(post, json={"task_id": tid, "step_id": "g2"})).status_code == 201
            items = (await c.get(post, params={"task_id": tid})).json()["items"]
            assert [it["step_id"] for it in items] == ["g2"]
            assert (await c.delete(f"{post}/{tid}/g2")).status_code == 200
            assert (await c.delete(f"{post}/{tid}/g2")).status_code == 404

    asyncio.run(scenario())


def test_breakpoint_soft_delete_audit_revive() -> None:
    """N5 软删审计（migrations/009，doc 16 §5.3）：拆留痕、二次拆 404、拆后再设复活。"""

    async def scenario() -> None:
        db = ReviewFakeDB()
        tid = ulid()
        await db.add_breakpoint(tid, "g1")
        await db.add_breakpoint(tid, "g2")
        assert await db.breakpoint_hit_stats() == {
            "placed": 2, "standing": 2, "hits": 0,
        }
        # 命中拆（engine）：留痕不删行；二次拆 = API 404 语义
        assert await db.delete_breakpoint(tid, "g1", reason="hit") is True
        assert await db.delete_breakpoint(tid, "g1", reason="hit") is False
        assert await db.get_breakpoint(tid, "g1") is None  # 重入守卫只认 standing
        assert [bp["step_id"] for bp in await db.list_breakpoints(tid)] == ["g2"]
        assert await db.breakpoint_hit_stats() == {
            "placed": 2, "standing": 1, "hits": 1,
        }
        # 手工拆（DELETE API）留痕但不计入命中
        assert await db.delete_breakpoint(tid, "g2", reason="manual") is True
        assert await db.breakpoint_hit_stats() == {
            "placed": 2, "standing": 0, "hits": 1,
        }
        # 拆后再设 = 复活同一行：placed 不涨、命中清零（复活清 reason）
        await db.add_breakpoint(tid, "g2")
        assert await db.get_breakpoint(tid, "g2") is not None
        assert await db.breakpoint_hit_stats() == {
            "placed": 2, "standing": 1, "hits": 1,
        }

    asyncio.run(scenario())


def test_api_resume_confirm_202(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        async with _api(db, e2) as c:
            listing = (await c.get("/api/review-pauses", params={"status": "waiting"})).json()[
                "items"
            ]
            assert [it["pause_id"] for it in listing] == [pid]
            assert listing[0]["agent_output"]["verdict"] == "approve"
            # pause_id 含 '#'：路径里必须 percent-encode，否则被当 fragment
            r = await c.post(f"/api/review-pauses/{quote(pid, safe='')}/resume", json=_CONFIRM)
            assert r.status_code == 202 and r.json()["status"] == "resuming"
            await asyncio.gather(*list(e2.tasks))
            assert db.tasks[tid]["status"] == "closed"
            assert db.pauses[pid]["status"] == "done"
            assert gw.calls.count("triage:classify") == 1  # 前置零重跑

    asyncio.run(scenario())


def test_api_resume_invalid_422(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            bad_bodies = [
                {"action": "bogus", "actor": "a"},  # 非法 action
                {"action": "confirm", "actor": " "},  # 空 actor
                {"action": "override", "actor": "a"},  # override 缺 output
                {"action": "override", "actor": "a", "output": {"verdict": "rework"}},  # 缺必填字段
            ]
            for body in bad_bodies:
                assert (await c.post(url, json=body)).status_code == 422, body
            # 422 全部保持 waiting，decision 未落库
            assert db.pauses[pid]["status"] == "waiting"
            assert db.pauses[pid]["decision"] is None
            assert db.tasks[tid]["status"] == "waiting_review"

    asyncio.run(scenario())


def test_api_resume_concurrent_409(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            first = await c.post(url, json=_CONFIRM)
            assert first.status_code == 202
            # 第二次（不同 actor）：resuming/done 都 409，不覆盖原 decision
            second = await c.post(url, json={"action": "confirm", "actor": "reviewer-b"})
            assert second.status_code == 409
            assert db.pauses[pid]["decision"]["actor"] == "reviewer-a"
            await asyncio.gather(*list(e2.tasks))
            assert db.tasks[tid]["status"] == "closed"

        # worker busy → 409（claim 已落库，状态停在 resuming 等幂等恢复）
        db2, saver2, gw2 = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid2 = ulid()
        e3 = await _paused_engine(db2, saver2, gw2, tid2)
        pid2 = f"{tid2}#1:g1:1"

        class _Busy:
            def done(self) -> bool:
                return False

        e3.workers[f"{tid2}#1"] = _Busy()  # type: ignore[assignment]
        async with _api(db2, e3) as c:
            r = await c.post(f"/api/review-pauses/{quote(pid2, safe='')}/resume", json=_CONFIRM)
            assert r.status_code == 409
            assert db2.pauses[pid2]["status"] == "resuming"

    asyncio.run(scenario())


def test_api_resume_unknown_404() -> None:
    async def scenario() -> None:
        db = ReviewFakeDB()
        async with _api(db, _engine(db, FakeGateway(), MemorySaver())) as c:
            r = await c.post("/api/review-pauses/nope/resume", json=_CONFIRM)
            assert r.status_code == 404
            assert (await c.get("/api/review-pauses")).json()["items"] == []

    asyncio.run(scenario())


# ── 终审修复 1：claim 后投递中断，同 decision 重试 → 幂等重投递（规格 §6.3）──


def test_api_resume_resuming_same_decision_redelivers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        # 模拟 claim 后崩溃/投递中断：decision 已落库、worker 空闲、task 仍 waiting_review
        assert await db.claim_pause(pid, _CONFIRM)
        async with _api(db, e2) as c:
            # 不同 decision → 409（decision 不可变，不覆盖）
            other = {"action": "confirm", "actor": "reviewer-b"}
            assert (await c.post(url, json=other)).status_code == 409
            assert db.pauses[pid]["decision"]["actor"] == "reviewer-a"
            # 同 decision 重试 → 202 幂等重投递，不再永久死局
            r = await c.post(url, json=_CONFIRM)
            assert r.status_code == 202 and r.json()["status"] == "resuming"
            await asyncio.gather(*list(e2.tasks))
            assert db.tasks[tid]["status"] == "closed"
            assert db.pauses[pid]["status"] == "done"
            assert gw.calls.count("triage:classify") == 1  # 前置零重跑

    asyncio.run(scenario())


def test_api_resume_resuming_busy_same_decision_409(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        assert await db.claim_pause(pid, _CONFIRM)

        class _Busy:
            def done(self) -> bool:
                return False

        e.workers[f"{tid}#1"] = _Busy()  # type: ignore[assignment]
        async with _api(db, e) as c:
            r = await c.post(f"/api/review-pauses/{quote(pid, safe='')}/resume", json=_CONFIRM)
            assert r.status_code == 409
            assert db.pauses[pid]["status"] == "resuming"

    asyncio.run(scenario())


# ── 终审修复 2：开关中途关闭，存量暂停的 decision 仍生效（规格 §11/R1）──


def test_r1_flag_off_existing_pause_honors_decision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver = ReviewFakeDB(), MemorySaver()
        gw = FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await _pause_at(db, e, tid, "g2")
        before = list(gw.calls)
        # 一次性断点：命中时已自动拆，放行后 rework 回炉重访 g2 不会再次暂停
        assert not await db.get_breakpoint(tid, "g2")
        rework = {
            "task_id": tid,
            "gate": "gate2",
            "verdict": "rework",
            "decision": "none",
            "reason_code": "insufficient_evidence",
            "requested_info": ["补齐关键帧"],
            "checks": [{"id": "evidence_present", "pass": False}],
            "quality_scores": {"overall": 0.9},
        }
        override = {"action": "override", "actor": "a", "output": rework}
        assert await db.claim_pause(f"{tid}#1:g2:1", override)
        # 中途关开关：存量 resuming 仍须按已落库 decision 收尾（§11），不得静默丢弃
        monkeypatch.setattr(cfg, "review_pauses_enabled", False)
        await e.resume_review(tid, override)
        await asyncio.gather(*list(e.tasks))
        assert (await db.get_task(tid))["status"] == "closed"
        after = gw.calls[len(before) :]
        # override 生效 → jump r1 回炉，而非按原输出静默直行
        assert after == [
            "reviewer:gate2",
            "remediation:fix",
            "reproduction:verify",
            "reviewer:gate2",
            "reporting:subtask",
        ]
        assert (await db.get_pause(f"{tid}#1:g2:1"))["status"] == "done"

    asyncio.run(scenario())


# ── RP7：reject 废弃任务（设计稿 §6.6）─────────────────────


_REJECT = {"action": "reject", "actor": "reviewer-a", "reason": "证据造假"}


def test_rp7_reject_marks_blocked_without_write_or_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        e = _engine(db, gw, saver)
        tid = ulid()
        await _pause_at(db, e, tid, "g1")
        before = list(gw.calls)

        assert await db.claim_pause(f"{tid}#1:g1:1", _REJECT)
        await e.resume_review(tid, _REJECT)
        await asyncio.gather(*list(e.tasks))

        row = await db.get_task(tid)
        assert row["status"] == "blocked"
        assert row["blocked_reason"].startswith("human rejected: 证据造假")
        # reject 不写业务产物、不推进路由：只有重跑暂停步自身一次 dispatch
        assert gw.calls[len(before) :] == ["reviewer:gate1"]
        assert not any(w == "review" for w, _ in db.save_calls)
        assert "g1" not in row["progress"]["completed"]
        pause = await db.get_pause(f"{tid}#1:g1:1")
        assert pause["status"] == "done"
        assert pause["decision"] == _REJECT

    asyncio.run(scenario())


def test_api_resume_reject_with_output_422(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            r = await c.post(url, json={**_REJECT, "output": {"verdict": "approve"}})
            assert r.status_code == 422
            assert db.pauses[pid]["status"] == "waiting"

    asyncio.run(scenario())


def test_api_resume_after_reject_409(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            r = await c.post(url, json=_REJECT)
            assert r.status_code == 202
            await asyncio.gather(*list(e2.tasks))
            assert db.tasks[tid]["status"] == "blocked"
            # reject 后任务为终态：第二次 resume 409（task 非 waiting_review）
            r2 = await c.post(url, json=_CONFIRM)
            assert r2.status_code == 409

    asyncio.run(scenario())


# ── R2：可观测指标（设计稿 §12）─────────────────────────────


def test_metrics_exposes_review_pauses_indicators(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        # 决议计数是进程全局：换一个空计数器隔离本用例，避免受前面用例影响。
        from iqe_orchestrator.common.logs import Counters

        monkeypatch.setattr(app_mod, "counters", Counters())
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            m = await c.get("/metrics")
            assert m.status_code == 200
            assert "review_pauses_waiting 1\n" in m.text
            assert "review_pauses_oldest_waiting_seconds 0.000\n" in m.text
            assert (await c.post(url, json=_CONFIRM)).status_code == 202
            await asyncio.gather(*list(e2.tasks))
            m2 = await c.get("/metrics")
            assert 'review_pauses_decisions_total{action="confirm"}1.0' in m2.text
            assert "review_pauses_waiting 0\n" in m2.text

    asyncio.run(scenario())
