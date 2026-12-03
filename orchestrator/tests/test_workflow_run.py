"""手动触发 workflow（POST /api/workflows/{key}/run）：task_id 透传 + 起始节点解析。

这里守住三条行为约定：
1. 触发必须带任务标识——调用方给的 task_id 原样进台账与信封，subtask_id 由它派生；
2. from_step 只认计划里真实存在的节点，解析不到就 422（不静默回退到第一步）；
3. 钉住的计划与游标一起交给引擎，_resolve_plan 不得再按 signal 重新匹配。
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from iqe_orchestrator import app as app_mod
from iqe_orchestrator.app import app
from iqe_orchestrator.plan import PlanResolver, resolve_start_cursor

pytestmark = pytest.mark.unit

client = TestClient(app)

FLOW = """key: s2_full
title: 测试流程（首节点 → 中间节点 → 末节点）
enabled: true
priority: 100
match: {signal: error}
steps:
  - {id: t1, stage: triage, mode: classify}
  - {id: g1, stage: reviewer, mode: gate1}
  - {id: r1, stage: remediation, mode: fix}
  - {id: p1, stage: reporting, mode: subtask}
"""


class FakeDB:
    def __init__(self) -> None:
        self.tasks: list[dict] = []
        self.task_status: list[tuple[str, str]] = []

    async def create_task(self, **kw: Any) -> None:
        self.tasks.append(kw)

    async def set_task_status(self, task_id: str, status: str, **extra: Any) -> None:
        self.task_status.append((task_id, status))

    async def get_subtask(self, subtask_id: str) -> dict:
        return {"subtask_id": subtask_id, "status": "running"}

    async def trace(self, subtask_id: str) -> list[dict]:
        return []


class FakeEngine:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def start_subtask(self, **kw: Any) -> str:
        self.calls.append(kw)
        return kw["subtask_id"]

    async def drain(self) -> None:
        return None


@pytest.fixture
def rt(monkeypatch, tmp_path):
    db = FakeDB()
    engine = FakeEngine()
    wfdir = tmp_path / "workflows"
    wfdir.mkdir()
    (wfdir / "s2_full.yaml").write_text(FLOW, encoding="utf-8")
    resolver = PlanResolver(str(wfdir))
    resolver.load_registry()
    monkeypatch.setattr(app_mod.RT, "db", db, raising=False)
    monkeypatch.setattr(app_mod.RT, "engine", engine, raising=False)
    monkeypatch.setattr(app_mod.RT, "resolver", resolver, raising=False)

    async def _noop(*_a: Any, **_k: Any) -> None:
        return None

    # task 收口是后台协程，单测里不真跑（否则会挂在 2s 轮询上）
    monkeypatch.setattr(app_mod, "_watch_manual_task", _noop)
    return db, engine


def test_from_first_node_carries_caller_task_id(rt):
    db, engine = rt
    res = client.post(
        "/api/workflows/s2_full/run",
        json={"task_id": "task_manual_0001", "job": "demo-job"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["task_id"] == "task_manual_0001"
    assert body["subtask_id"].startswith("task_manual_0001_")
    assert body["start_cursor"] == 0 and body["start_step_id"] == "t1"
    assert db.tasks and db.tasks[0]["task_id"] == "task_manual_0001"
    assert db.tasks[0]["scan_id"] is None
    call = engine.calls[0]
    assert call["task_id"] == "task_manual_0001"
    assert call["plan_key"] == "s2_full"
    assert call["start_step"] is None


def test_from_middle_node_sets_plan_cursor(rt):
    _db, engine = rt
    res = client.post(
        "/api/workflows/s2_full/run",
        json={"task_id": "task_manual_0002", "from_step": "r1"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["start_cursor"] == 2 and body["start_step_id"] == "r1"
    assert engine.calls[0]["start_step"] == "r1"


def test_auto_task_id_when_caller_omits_it(rt):
    _db, engine = rt
    body = client.post("/api/workflows/s2_full/run", json={}).json()
    assert body["task_id"].startswith("task_")
    assert body["subtask_id"].startswith(body["task_id"] + "_")
    assert engine.calls[0]["task_id"] == body["task_id"]


def test_unknown_from_step_is_rejected(rt):
    _db, engine = rt
    res = client.post(
        "/api/workflows/s2_full/run",
        json={"task_id": "task_manual_0003", "from_step": "nope"},
    )
    assert res.status_code == 422
    assert "没有节点" in res.json()["detail"]
    assert engine.calls == []


def test_unknown_workflow_is_404(rt):
    res = client.post("/api/workflows/none/run", json={})
    assert res.status_code == 404


def test_bad_signal_is_422(rt):
    res = client.post("/api/workflows/s2_full/run", json={"signal": "boom"})
    assert res.status_code == 422


def test_resolve_start_cursor_accepts_stage_and_stage_mode(tmp_path):
    wfdir = tmp_path / "workflows"
    wfdir.mkdir()
    (wfdir / "s2_full.yaml").write_text(FLOW, encoding="utf-8")
    resolver = PlanResolver(str(wfdir))
    resolver.load_registry()
    plan = resolver.plan_by_key("s2_full", signal="error")
    assert plan is not None
    assert resolve_start_cursor(plan, None) == 0
    assert resolve_start_cursor(plan, "r1") == 2
    assert resolve_start_cursor(plan, "remediation") == 2
    assert resolve_start_cursor(plan, "reviewer.gate1") == 1
    with pytest.raises(ValueError, match="没有节点"):
        resolve_start_cursor(plan, "reviewer.gate9")
