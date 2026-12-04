"""手动触发 workflow（POST /api/workflows/{key}/run）：task_id 透传 + 起始节点解析。

这里守住三条行为约定：
1. 触发必须带任务标识——只有一把 task_id：调用方给的原样进引擎与信封，没给就由服务端
   造一次下发 id（``task_<ts32>_<rand16>``）并派生出第三段固定 ``0`` 的那一条 task；
2. from_step 只认计划里真实存在的节点，解析不到就 422（不静默回退到第一步）；
3. 钉住的计划与游标一起交给引擎，_resolve_plan 不得再按 signal 重新匹配。
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from iqe_orchestrator import app as app_mod
from iqe_orchestrator.app import app
from iqe_orchestrator.common.ids import segments, trigger_rand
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

    async def get_task(self, task_id: str) -> dict:
        return {"task_id": task_id, "status": "running"}

    async def trace(self, task_id: str) -> list[dict]:
        return []


class FakeEngine:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def start_task(self, **kw: Any) -> str:
        self.calls.append(kw)
        return kw["task_id"]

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
    _db, engine = rt
    res = client.post(
        "/api/workflows/s2_full/run",
        json={"task_id": "task_manual_0001", "job": "demo-job"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    # 只有一把 id：调用方给的 taskid 原样进引擎与响应，不再派生第二把
    assert body["task_id"] == "task_manual_0001"
    # 手填的 legacy 形状算不出下发归属 → null。凭空造一个下发 id，
    # 等于给这条任务安上一次根本没发生过的 monitor 触发（台账会骗人）。
    assert body["dispatch_task_id"] is None and body["trigger_rand"] is None
    assert body["start_cursor"] == 0 and body["start_step_id"] == "t1"
    call = engine.calls[0]
    assert call["task_id"] == "task_manual_0001" and call["dispatch_task_id"] is None
    assert call["scan_id"] is None, "手动触发不属于任何巡检批次"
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
    """没给 taskid：服务端造一次下发 id，并派生出第三段固定 0 的那一条 task。"""
    _db, engine = rt
    body = client.post("/api/workflows/s2_full/run", json={}).json()
    dispatch, task = body["dispatch_task_id"], body["task_id"]
    assert re.fullmatch(r"task_\d{32}_[0-9a-f]{16}", dispatch), dispatch
    assert task == f"{dispatch}_0", "手动触发只产出一条 task：第三段必须是 0"
    assert body["trigger_rand"] == trigger_rand(dispatch) == segments(dispatch)[2]
    call = engine.calls[0]
    assert call["task_id"] == task and call["dispatch_task_id"] == dispatch


def test_three_segment_task_id_from_caller_keeps_its_dispatch(rt):
    """调用方给的已经是三段式 taskid：下发归属直接从它本身算出来，不重新造。"""
    _db, engine = rt
    dispatch = "task_20260101120000123456000000_abcd1234ef567890"
    body = client.post("/api/workflows/s2_full/run", json={"task_id": f"{dispatch}_0"}).json()
    assert body["task_id"] == f"{dispatch}_0"
    assert body["dispatch_task_id"] == dispatch
    assert body["trigger_rand"] == "abcd1234ef567890"
    assert engine.calls[0]["dispatch_task_id"] == dispatch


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
