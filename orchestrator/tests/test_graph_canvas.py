"""引擎级画布接管测试（doc 03 §4 T3）：真实 TaskEngine + 真实编译产物 + 假网关/假库。

验证的不只是「分支求值」，而是整条接管链路：
  active 画布版本 → _resolve_plan(canvas) → 任务 progress 钉版本 → _step 按 branch_map
  路由 → 回炉预算/invalidation 复用原机制 → 无命中 blocked → 安全阀回落。

网关直接复用 tools/graph_smoke 的 FakeGateway——它的出参形状与线上契约一致。
"""

from __future__ import annotations

import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from iqe_orchestrator import workflow_compile as wc
from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.graph import TaskEngine
from iqe_orchestrator.plan import LLMPlanner, PlanResolver, PlanStore
from iqe_orchestrator.tools.graph_smoke import FakeGateway

pytestmark = pytest.mark.unit

WF_KEY = "orchestration"

# 测试画布（UI 草稿形状）：t1 → g1(internal→fix / external→ticket) → fix → gate2
# gate2 approve→reporting；needs_info→jump 回 fix（max_loops=1）。
# reporting 只从 gate2/ticketing 入边——保证 BFS 编译序里 reporting 落最后（V5 前向）。
CANVAS = {
    "title": "引擎测试画布",
    "nodes": [
        {"id": "t1", "mode": "triage.classify", "branches": [
            {"id": "b1", "field": "path", "op": "exists", "value": "", "fallback": False}]},
        {"id": "g1", "mode": "reviewer.gate1", "branches": [
            {"id": "bi", "field": "decision", "op": "==", "value": "internal", "fallback": False},
            {"id": "be", "field": "decision", "op": "==", "value": "external", "fallback": False}]},
        {"id": "f1", "mode": "remediation.fix", "branches": [
            {"id": "bx", "field": "fixed", "op": "==", "value": "true", "fallback": False},
            {"id": "bf", "field": "", "op": "exists", "value": "", "fallback": True}]},
        {"id": "g2", "mode": "reviewer.gate2", "branches": [
            {"id": "ba", "field": "verdict", "op": "==", "value": "approve", "fallback": False},
            {"id": "bn", "field": "verdict", "op": "==", "value": "needs_info", "fallback": False, "max_loops": 1}]},
        {"id": "tk", "mode": "ticketing.create", "branches": [
            {"id": "bd", "field": "", "op": "exists", "value": "", "fallback": True}]},
        {"id": "rg", "mode": "reporting.subtask", "branches": [
            {"id": "br", "field": "", "op": "exists", "value": "", "fallback": True}]},
    ],
    "edges": [
        {"id": "e1", "from": "t1", "branch": "b1", "to": "g1"},
        {"id": "e2", "from": "g1", "branch": "bi", "to": "f1"},
        {"id": "e3", "from": "g1", "branch": "be", "to": "tk"},
        {"id": "e4", "from": "f1", "branch": "bx", "to": "g2"},
        {"id": "e5", "from": "f1", "branch": "bf", "to": "g2"},
        {"id": "e6", "from": "g2", "branch": "ba", "to": "rg"},
        {"id": "e7", "from": "g2", "branch": "bn", "to": "f1", "kind": "jump"},
        {"id": "e8", "from": "tk", "branch": "bd", "to": "rg"},
    ],
}

OBS = {
    "job": "os-staging-test",
    "build": 100,
    "signal": "error",
    "signature": None,
    "source": "mock",
    "log_excerpt": "log",
    "context": {"mock_scenario": "default"},
}


class CanvasFakeDB:
    """tasks/workflow_active 内存壳：set_task_status 把 progress 原样存下，供钉版本断言。"""

    def __init__(self, steps: list[dict], branch_map: dict, version: int) -> None:
        self.active_row = {
            "key": WF_KEY,
            "version": version,
            "steps": steps,
            "branch_map": branch_map,
            "title": "引擎测试画布",
            "sha256": "b" * 64,
        }
        self.tasks: dict[str, dict] = {}
        self.artifacts: list[str] = []

    def set_active(self, *, version: int) -> None:
        self.active_row = {**self.active_row, "version": version}

    async def workflow_active(self, key: str) -> dict | None:
        return self.active_row if key == self.active_row["key"] else None

    async def create_task(self, **kw) -> None:
        self.tasks[kw["task_id"]] = {"task_id": kw["task_id"], "status": kw["status"], "progress": {}, "blocked_reason": None}

    async def get_task(self, task_id: str) -> dict | None:
        return self.tasks.get(task_id)

    async def set_task_status(self, task_id: str, status: str, **extra) -> None:
        row = self.tasks.setdefault(task_id, {"task_id": task_id, "status": status, "progress": {}})
        row["status"] = status
        if "progress" in extra:
            row["progress"] = extra["progress"]
        if "blocked_reason" in extra:
            row["blocked_reason"] = extra["blocked_reason"]

    async def evidence(self, task_id: str) -> list[dict]:
        return []

    async def max_attempt_by_step(self, task_id: str) -> dict[str, int]:
        return {}

    async def upsert_plan(self, **kw) -> None:
        pass

    async def kb_write(self, entry: dict) -> None:
        self.artifacts.append("kb")

    async def save_review(self, **kw) -> None:
        self.artifacts.append("review")

    async def save_remediation(self, **kw) -> None:
        self.artifacts.append("remediation")

    async def save_verification(self, **kw) -> None:
        self.artifacts.append("verification")

    async def save_regression(self, **kw) -> None:
        self.artifacts.append("regression")

    async def save_ticket(self, **kw) -> None:
        self.artifacts.append("ticket")

    async def save_daily_report(self, **kw) -> None:
        self.artifacts.append("report")

    async def get_pause(self, pause_id: str) -> dict | None:
        return None  # 评审暂停：画布用例不设断点，恒无暂停行（graph 每步会查）


def _compile_canvas() -> tuple[list[dict], dict]:
    compiled = wc.canvas_from_draft(CANVAS)
    res = wc.compile_canvas(compiled, key=WF_KEY, canvas_exempt=True)
    assert res["ok"], res["canvas_violations"] + res["violations"]
    return res["steps"], wc.branch_map_from_canvas(compiled)


async def _run_one(tmp_path, gw: FakeGateway, db: CanvasFakeDB) -> dict:
    resolver = PlanResolver(str(tmp_path / "wf"))
    resolver.load_registry()
    engine = TaskEngine(db, gw, resolver, LLMPlanner(), PlanStore(str(tmp_path / "plans")), InMemorySaver())
    cid = await engine.start_task(obs=OBS, run_id="R-canvas-test", scan_id=None)
    await engine.drain()
    return await db.get_task(cid)


def _stack(tmp_path):
    steps, bmap = _compile_canvas()
    return CanvasFakeDB(steps, bmap, version=1)


def test_canvas_forward_routing(tmp_path) -> None:
    """decision=internal 走修复链；external 走建单链；序列与终态都由画布决定。"""
    db = _stack(tmp_path)
    gw = FakeGateway(path="internal")
    task = asyncio.run(_run_one(tmp_path, gw, db))
    assert task["status"] == "closed", task["blocked_reason"]
    assert gw.calls == [
        "triage:classify", "reviewer:gate1", "remediation:fix", "reviewer:gate2", "reporting:subtask",
    ]
    prog = task["progress"]
    assert prog["plan_source"] == "canvas"
    assert prog["workflow_version"] == 1, "任务 progress 必须钉住创建时的画布版本"

    db2 = _stack(tmp_path)
    gw2 = FakeGateway(path="external")
    task2 = asyncio.run(_run_one(tmp_path, gw2, db2))
    assert task2["status"] == "closed", task2["blocked_reason"]
    assert gw2.calls == ["triage:classify", "reviewer:gate1", "ticketing:create", "reporting:subtask"]


def test_canvas_rework_jump_with_budget(tmp_path) -> None:
    """gate2 needs_info 按画布 jump 回 fix；第二次触顶 max_loops=1 → blocked。"""
    db = _stack(tmp_path)
    gw = FakeGateway(path="internal", verdicts={"gate2": ["needs_info", "needs_info"]})
    task = asyncio.run(_run_one(tmp_path, gw, db))
    assert task["status"] == "blocked"
    assert "回炉超过 1 轮" in (task["blocked_reason"] or "")
    assert gw.calls.count("reviewer:gate2") == 2
    assert gw.calls.count("remediation:fix") == 2, "jump 后 fix 重新执行（invalidation 复用原机制）"


def test_canvas_branch_unmatched_blocks(tmp_path) -> None:
    """出参合法（decision=none）但画布没有兜底分支 → blocked，不落 DLQ、不回落内置。"""
    db = _stack(tmp_path)
    gw = FakeGateway(path="internal", verdicts={"gate1": ["needs_info"]})
    task = asyncio.run(_run_one(tmp_path, gw, db))
    assert task["status"] == "blocked"
    assert "画布分支没有命中" in (task["blocked_reason"] or "")
    assert gw.calls == ["triage:classify", "reviewer:gate1"], "无命中后不再派发下游"


def test_canvas_version_pinning_across_publish(tmp_path) -> None:
    """任务钉创建时的版本：发布 v2 只影响之后的任务，不追改进行中的任务。"""
    db = _stack(tmp_path)
    task1 = asyncio.run(_run_one(tmp_path, FakeGateway(path="internal"), db))
    assert task1["progress"]["workflow_version"] == 1

    db.set_active(version=2)  # 模拟「发布新版本并立即生效」
    task2 = asyncio.run(_run_one(tmp_path, FakeGateway(path="internal"), db))
    assert task2["progress"]["workflow_version"] == 2
    assert task1["progress"]["workflow_version"] == 1, "已跑完的任务不被新版本追改"

    db.set_active(version=3)  # 进行中语义：重放/新任务读当下 active（决策 D4）
    task3 = asyncio.run(_run_one(tmp_path, FakeGateway(path="internal"), db))
    assert task3["progress"]["workflow_version"] == 3


def test_takeover_valve_off_falls_back(tmp_path, monkeypatch) -> None:
    """CI_CANVAS_TAKEOVER=off：画布在库里生效也不吃，回落 registry/LLM/builtin 链路。"""
    monkeypatch.setattr(cfg, "canvas_takeover", False)
    db = _stack(tmp_path)
    task = asyncio.run(_run_one(tmp_path, FakeGateway(path="internal"), db))
    assert task["progress"]["plan_source"] != "canvas"
    assert task["progress"].get("workflow_version") is None


def test_canvas_no_db_uses_old_chain(tmp_path) -> None:
    """没有 active 画布版本（库里查不到）→ 老链路，行为与接管批次上线前一致。"""

    class NoCanvasDB(CanvasFakeDB):
        async def workflow_active(self, key: str) -> dict | None:
            return None

    db = NoCanvasDB(*_compile_canvas(), version=1)
    task = asyncio.run(_run_one(tmp_path, FakeGateway(path="internal"), db))
    assert task["progress"]["plan_source"] != "canvas"
