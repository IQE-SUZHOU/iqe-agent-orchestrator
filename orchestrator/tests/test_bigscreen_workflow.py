"""大屏画布联动帧（doc 03）：snapshot.workflow 段的聚合口径与空态。

不打真库：RT.db 换成假句柄，只验 `_refresh_workflow` 的取数与成形——
它是大屏 2D/3D 面板唯一的数据来源。
"""

from __future__ import annotations

import asyncio

import pytest

from iqe_orchestrator import app as app_mod
from iqe_orchestrator.bigscreen_hub import BigscreenHub

pytestmark = pytest.mark.unit


class _FakeConn:
    def __init__(self, rows: list[dict], running_n: int) -> None:
        self._rows = rows
        self._running_n = running_n

    async def fetch(self, sql: str, *args):
        return self._rows

    async def fetchrow(self, sql: str, *args):
        if "from tasks" in sql:
            return {"n": self._running_n}
        return None


class _Acquired:
    """asyncpg 风格：``async with pool.acquire() as conn``。"""

    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _FakeConn:
        return self._conn

    async def __aexit__(self, *exc) -> bool:
        return False


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    def acquire(self) -> _Acquired:
        return _Acquired(self._conn)


class _FakeDb:
    def __init__(self, active: dict | None, rows: list[dict], running_n: int) -> None:
        self.workflow_active_result = active
        self.pool = _FakePool(_FakeConn(rows, running_n))

    async def workflow_active(self, key: str) -> dict | None:
        return self.workflow_active_result


def _active_row() -> dict:
    return {
        "key": "orchestration",
        "version": 4,
        "sha256": "ab12cd34ef567890" * 2,
        "title": "默认编排",
        "published_at": None,
        "canvas": {
            "nodes": [
                {"id": "a1", "mode": "monitor.scan", "x": 40, "y": 200,
                 "branches": [{"id": "ba", "to": "g1", "verb": "done"}]},
                {"id": "g1", "mode": "reviewer.gate1", "x": 240, "y": 200,
                 "branches": [
                     {"id": "bi", "to": "f1", "verb": "internal"},
                     {"id": "be", "jump_to": "a1", "verb": "rework", "max_loops": 1},
                 ]},
                {"id": "f1", "mode": "remediation.fix", "x": 440, "y": 120,
                 "branches": [{"id": "bf", "to": "g2", "verb": "done"}]},
                {"id": "g2", "mode": "reviewer.gate2", "x": 640, "y": 200,
                 "branches": [{"id": "ba2", "end": True, "verb": "approve"}]},
            ],
            "edges": [],
        },
        "branch_map": {
            "a1": [{"id": "ba", "to": "g1", "verb": "done"}],
            "g1": [
                {"id": "bi", "to": "f1", "verb": "internal"},
                {"id": "be", "jump_to": "a1", "verb": "rework"},
            ],
            "f1": [{"id": "bf", "to": "g2", "verb": "done"}],
            "g2": [{"id": "ba2", "end": True, "verb": "approve"}],
        },
    }


def _stage_rows() -> list[dict]:
    return [
        {"stage": "monitor", "mode": "monitor.scan", "done24": 7, "blocked24": 0, "late24": 0, "inflight": 1, "avg_ms": 120.5},
        {"stage": "reviewer", "mode": "reviewer.gate1", "done24": 5, "blocked24": 2, "late24": 1, "inflight": 0, "avg_ms": 80.25},
        # remediation 的行只有短 mode：节点匹配要能兜住（per_mode 短键回落）
        {"stage": "remediation", "mode": "fix", "done24": 3, "blocked24": 0, "late24": 0, "inflight": 2, "avg_ms": None},
    ]


def _hub_with(monkeypatch, db: _FakeDb | None) -> BigscreenHub:
    monkeypatch.setattr(app_mod.RT, "db", db)
    return BigscreenHub()


def test_workflow_frame_shape_and_counts(monkeypatch):
    hub = _hub_with(monkeypatch, _FakeDb(_active_row(), _stage_rows(), 3))
    frame = asyncio.run(hub._refresh_workflow(force=True))
    assert frame is not None
    assert frame["version"] == 4
    assert frame["sha"] == "ab12cd34ef56"  # 12 位指纹前缀，够水印用
    assert frame["running_tasks"] == 3
    assert frame["takeover"] is True
    by_id = {n["id"]: n for n in frame["nodes"]}
    assert by_id["a1"]["done24"] == 7 and by_id["a1"]["inflight"] == 1
    assert by_id["g1"]["blocked24"] == 2  # 卡点着色吃这格
    assert by_id["f1"]["done24"] == 3, "短 mode 行要能匹配回全名节点"
    assert by_id["g2"]["done24"] == 0 and by_id["g2"]["avg_ms"] is None, "没有行就是无流转，不补假数"
    # 边从 branch_map 复原：jump_to 一条、to 若干、end 不成边
    kinds = {(e["from"], e["to"], e["kind"]) for e in frame["edges"]}
    assert ("g1", "a1", "jump") in kinds
    assert ("a1", "g1", "forward") in kinds and ("f1", "g2", "forward") in kinds
    assert not any(e["from"] == "g2" for e in frame["edges"]), "end 分支不该画线"


def test_workflow_frame_null_without_active(monkeypatch):
    hub = _hub_with(monkeypatch, _FakeDb(None, [], 0))
    frame = asyncio.run(hub._refresh_workflow(force=True))
    assert frame is None
    payload = asyncio.run(hub.snapshot_payload())
    assert payload["workflow"] is None, "空态恒发 null 键，前端据此隐藏面板"


def test_workflow_frame_null_without_db(monkeypatch):
    hub = _hub_with(monkeypatch, None)
    frame = asyncio.run(hub._refresh_workflow(force=True))
    assert frame is None


def test_workflow_frame_cached_then_forced(monkeypatch):
    db = _FakeDb(_active_row(), _stage_rows(), 3)
    hub = _hub_with(monkeypatch, db)
    asyncio.run(hub._refresh_workflow(force=True))  # 先灌一次缓存
    db.workflow_active_result = None  # 撤下接管：不 force 时吃缓存，force 后如实变 null
    cached = asyncio.run(hub._refresh_workflow())
    assert cached is not None and cached["version"] == 4
    forced = asyncio.run(hub._refresh_workflow(force=True))
    assert forced is None
