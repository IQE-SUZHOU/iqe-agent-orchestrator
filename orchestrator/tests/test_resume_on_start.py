"""A3 启动恢复扫描（设计稿 §5.2 / §13 用例 C1、C3、R0）。

三条行为约定：
- C1：进程在两道工序之间崩溃后，新引擎以同一 saver 启动扫描，
  只补跑未完成工序，已完成工序零重跑（checkpoint 原生续跑）；
- C3：非终态 task 在 saver 里没有 checkpoint → 标 recovery_failed，
  不发起任何 worker、不碰业务表；
- R0：resume_on_start 默认 False；关闭时扫描是 no-op，不改任何 task 状态。

测试基建与仓库惯例一致：asyncio.run() 包异步场景；MemorySaver 替代
AsyncPostgresSaver（真库路径已由 scripts/demo_d2_checkpoint_resume.py 实证）；
FakeDB 只记录调用，网关用 graph_smoke.FakeGateway。
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from langgraph.checkpoint.memory import MemorySaver

from iqe_orchestrator.common.config import Config, cfg
from iqe_orchestrator.graph import TaskEngine
from iqe_orchestrator.plan import LLMPlanner, PlanResolver, PlanStore
from iqe_orchestrator.tools.graph_smoke import FakeGateway

pytestmark = pytest.mark.unit


class FakeDB:
    """tasks 内存台账 + 状态变更记录；业务写入方法只记调用。"""

    def __init__(self) -> None:
        self.tasks: dict[str, dict] = {}
        self.status_calls: list[tuple[str, str]] = []
        self.recovery_scans: list[dict] = []  # 011：每次启动扫描落一行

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
        rows = list(self.tasks.values())
        offset = kw.get("offset", 0)
        return rows[offset:offset + kw.get("limit", 100)]

    async def evidence(self, task_id: str) -> list:
        return []

    async def max_attempt_by_step(self, task_id: str) -> dict:
        return {}

    async def get_pause(self, pause_id: str) -> dict | None:
        # 无暂停台账：review-pauses 存量守卫（§11）每步必查，返回 None 即 no-op
        return None

    async def upsert_plan(self, *a: Any, **kw: Any) -> None:
        pass

    async def kb_write(self, *a: Any, **kw: Any) -> None:
        pass

    async def save_review(self, *a: Any, **kw: Any) -> None:
        pass

    async def save_remediation(self, *a: Any, **kw: Any) -> None:
        pass

    async def save_verification(self, *a: Any, **kw: Any) -> None:
        pass

    async def save_regression(self, *a: Any, **kw: Any) -> None:
        pass

    async def save_ticket(self, *a: Any, **kw: Any) -> None:
        pass

    async def save_daily_report(self, *a: Any, **kw: Any) -> None:
        pass


class CrashGateway(FakeGateway):
    """在指定工序 dispatch 时抛异常（模拟 D2 的 graph_crash 现场）。"""

    def __init__(self, crash_at: str) -> None:
        super().__init__()
        self.crash_at = crash_at
        self.crashed = False

    async def dispatch(self, **kw: Any) -> Any:
        tag = f"{kw['stage']}:{kw['mode']}"
        if not self.crashed and tag == self.crash_at:
            self.crashed = True
            self.calls.append(tag)
            raise RuntimeError(f"simulated crash at {tag}")
        return await super().dispatch(**kw)


def _engine(db: FakeDB, gw: FakeGateway, saver: MemorySaver) -> TaskEngine:
    resolver = PlanResolver()
    resolver.load_registry()
    return TaskEngine(db, gw, resolver, LLMPlanner(), PlanStore(), saver)


# ── C1：步骤间重启，已完成工序零重跑 ─────────────────────────


def test_c1_restart_between_steps_no_rerun(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "resume_on_start", True)
        db, saver = FakeDB(), MemorySaver()
        gw1 = CrashGateway("reproduction:verify")
        e1 = _engine(db, gw1, saver)
        tid = await e1.start_task(
            obs={"job": "os-staging-driver", "build": 100, "signal": "error", "source": "jenkins"},
            run_id="r-c1",
            scan_id=None,
        )
        await asyncio.gather(*list(e1.tasks))
        row = await db.get_task(tid)
        assert row["status"] == "blocked"
        assert str(row.get("blocked_reason", "")).startswith("graph_crash")
        assert len(gw1.calls) == 4  # 崩溃现场：t1/g1/r1/v1

        # 「新进程」：新引擎 + 新网关，共享同一 saver 与台账
        gw2 = FakeGateway()
        e2 = _engine(db, gw2, saver)
        summary = await e2.resume_incomplete()
        await asyncio.gather(*list(e2.tasks))

        assert summary["resumed"] == 1
        # 只补跑未完成三道；已完成工序在新网关里零出现
        assert gw2.calls == [
            "reproduction:verify",
            "reviewer:gate2",
            "reporting:subtask",
        ]
        assert gw1.calls.count("triage:classify") == 1
        row = await db.get_task(tid)
        assert row["status"] == "closed"

    asyncio.run(scenario())


# ── blocked 终态细分：graph_crash 可续跑，human rejected 不扫 ──


def test_business_blocked_not_scanned(monkeypatch: pytest.MonkeyPatch) -> None:
    """human rejected 等业务终态 blocked 跳过扫描（不计 scanned、不标 recovery_failed）。

    与 C1 对照：C1 的 blocked_reason 以 graph_crash 开头 → resumed == 1。
    """
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "resume_on_start", True)
        db, saver = FakeDB(), MemorySaver()
        await db.create_task(
            task_id="task_rejected",
            run_id="r-hr",
            scan_id=None,
            signal="error",
            status="blocked",
        )
        db.tasks["task_rejected"]["blocked_reason"] = "human rejected: 误报，人工废弃"
        gw = FakeGateway()
        e = _engine(db, gw, saver)
        summary = await e.resume_incomplete()

        assert summary == {
            "enabled": True,
            "scanned": 0,
            "resumed": 0,
            "recovery_failed": 0,
            "skipped_busy": 0,
        }
        assert db.status_calls == []  # 未被标 recovery_failed
        assert gw.calls == []  # 未发起任何 worker
        assert db.recovery_scans == [
            {"scanned": 0, "resumed": 0, "recovery_failed": 0, "skipped_busy": 0}
        ]

    asyncio.run(scenario())


# ── C3：无 checkpoint → recovery_failed，不跑图 ──────────────


def test_paging_scans_all_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    """F3：任务数超过单页 500 也要翻页扫全量——最旧的未完成任务不许静默漏扫。"""
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "resume_on_start", True)
        db, saver = FakeDB(), MemorySaver()
        for i in range(600):  # 两页：500 + 100
            db.tasks[f"task_p{i:03d}"] = {
                "task_id": f"task_p{i:03d}", "run_id": "r-paging", "status": "running",
            }
        gw = FakeGateway()
        e = _engine(db, gw, saver)
        summary = await e.resume_incomplete()

        assert summary["scanned"] == 600  # 截断版只会扫到 500
        assert summary["recovery_failed"] == 600  # 无 checkpoint 全标失败（页 2 的 100 个也在内）
        assert gw.calls == []  # recovery_failed 不发起 worker

    asyncio.run(scenario())


def test_c3_no_checkpoint_marks_recovery_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "resume_on_start", True)
        db, saver = FakeDB(), MemorySaver()
        await db.create_task(
            task_id="task_orphan",
            run_id="r-c3",
            scan_id=None,
            signal="error",
            status="running",
        )
        gw = FakeGateway()
        e = _engine(db, gw, saver)
        summary = await e.resume_incomplete()

        assert summary["recovery_failed"] == 1
        row = await db.get_task("task_orphan")
        assert row["status"] == "recovery_failed"
        assert gw.calls == []  # 未发起任何执行
        assert not e.tasks  # 没有 worker 被创建
        # 011：扫描结束落一行审计（持久化口径的数据源）
        assert db.recovery_scans == [
            {"scanned": 1, "resumed": 0, "recovery_failed": 1, "skipped_busy": 0}
        ]

    asyncio.run(scenario())


# ── R0：默认关闭，行为不变 ───────────────────────────────────


def test_r0_config_default_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RESUME_ON_START", raising=False)
    assert Config().resume_on_start is False


def test_crash_point_vocab_fail_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """F5：CRASH_POINT 拼错在 Config 构造时 fail-fast——静默不命中等于故障注入失效。"""
    monkeypatch.setenv("CRASH_POINT", "after_disptach")  # 故意拼错
    with pytest.raises(ValueError, match="CRASH_POINT 非法"):
        Config()
    monkeypatch.setenv("CRASH_POINT", "after_dispatch")
    assert Config().crash_point == "after_dispatch"
    monkeypatch.delenv("CRASH_POINT", raising=False)
    assert Config().crash_point == ""  # 空 = 关闭，不校验


def test_r0_off_scan_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(cfg, "resume_on_start", False)
        db, saver = FakeDB(), MemorySaver()
        await db.create_task(
            task_id="task_idle",
            run_id="r-r0",
            scan_id=None,
            signal="error",
            status="running",
        )
        gw = FakeGateway()
        e = _engine(db, gw, saver)
        summary = await e.resume_incomplete()

        assert summary["enabled"] is False
        assert db.status_calls == []  # 关闭时不碰任何 task 状态
        assert db.recovery_scans == []  # no-op 也不落审计行
        row = await db.get_task("task_idle")
        assert row["status"] == "running"
        assert gw.calls == []

    asyncio.run(scenario())
