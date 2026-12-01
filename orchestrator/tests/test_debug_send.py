"""「点我试试」的模拟投递接口：先校验后投递、DLQ 原因回显、台账落点。

不连 PG 也不连总线：``RT.db`` / ``RT.gw`` 换成记账假对象。
这里要守住的是几条**行为**约定（前端契约 + 不把 DLQ 灌垃圾），
真跑通一次留给 ``make ui-check`` 与手工冒烟。
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from iqe_orchestrator import app as app_mod
from iqe_orchestrator.app import app

client = TestClient(app)


class FakeDB:
    def __init__(self) -> None:
        self.cases: list[dict] = []
        self.status: list[tuple[str, str]] = []
        self.evidence_rows: list[dict] = []
        self.trace_rows: list[dict] | None = None
        self.gw: FakeGateway | None = None

    async def create_case(self, **kw: Any) -> None:
        self.cases.append(kw)

    async def evidence(self, case_id: str) -> list[dict]:
        return self.evidence_rows

    async def trace(self, case_id: str) -> list[dict]:
        if self.trace_rows is not None:
            return self.trace_rows
        # 真库里 trace 行带 idempotency_key，端点靠它对上这一次投递
        if self.gw and self.gw.sent:
            return [
                {
                    "stage": self.gw.sent[-1]["stage"],
                    "mode": self.gw.sent[-1]["payload"]["mode"],
                    "status": "done",
                    "error": None,
                    "idempotency_key": self.gw.sent[-1]["idempotency_key"],
                }
            ]
        return []

    async def set_case_status(self, case_id: str, status: str, **extra: Any) -> None:
        self.status.append((case_id, status))


class FakeGateway:
    """只实现 send_probe，并把收到的信封记下来（顺序、字段都要能验）。"""

    def __init__(self, probe: dict) -> None:
        self.probe = probe
        self.sent: list[dict] = []

    async def send_probe(self, env: dict, *, timeout_s: float = 20.0) -> dict:
        self.sent.append({**env, "_timeout_s": timeout_s})
        return self.probe


@pytest.fixture
def rt(monkeypatch):
    db = FakeDB()
    gw = FakeGateway(
        {
            "status": "ok",
            "run_status": "done",
            "output": {"findings": 1},
            "error": None,
            "latency_ms": 320,
            "dlq_rows": 0,
            "dlq_reason": None,
        }
    )
    monkeypatch.setattr(app_mod.RT, "db", db, raising=False)
    monkeypatch.setattr(app_mod.RT, "gw", gw, raising=False)
    # publish 走总线：给个非 None 占位，端点用它判断「编排层是否已连上」
    monkeypatch.setattr(app_mod.RT, "bus", object(), raising=False)
    db.gw = gw
    return db, gw


OK_SCAN = {"mode": "scan", "input": {"scan_id": "scan-9f2c1a", "lookback": "24h"}}


def test_happy_path_returns_counts_and_case(rt):
    db, _gw = rt
    db.evidence_rows = [{"id": 1, "stage": "monitor", "kind": "log", "excerpt": "boom"}]
    res = client.post("/api/dev/agents/monitor/send", json=OK_SCAN)
    assert res.status_code == 200, res.text
    body = res.json()
    for key in (
        "case_id",
        "idempotency_key",
        "stage",
        "mode",
        "published",
        "evidence_rows",
        "dlq_rows",
    ):
        assert key in body, f"前端契约缺 {key}"
    assert body["evidence_rows"] == 1
    assert body["dlq_rows"] == 0 and body["dlq_reason"] is None
    assert body["contract_errors"] == []
    assert body["stage_runs"] == [
        {"stage": "monitor", "mode": "scan", "status": "done", "detail": None}
    ]
    # 台账里好认：case_id 统一 mock- 前缀，idempotency_key 与之同源
    assert body["case_id"].startswith("mock-")
    assert body["idempotency_key"] == f"{body['case_id']}:s1:1"
    assert body["published"] == 1
    assert db.cases and db.cases[0]["case_id"] == body["case_id"]


def test_foreign_trace_rows_are_not_echoed(rt):
    """同一个 case 上别的老流水不能混进这次的结果（页面只显示「刚刚这一次」）。"""
    db, _gw = rt
    db.trace_rows = [
        {"stage": "monitor", "mode": "scan", "status": "done", "idempotency_key": "other:1"}
    ]
    res = client.post("/api/dev/agents/monitor/send", json=OK_SCAN)
    assert res.json()["stage_runs"] == []


def test_envelope_carries_short_mode(rt):
    """``payload.mode`` 是短名（scan），不是 monitor.scan —— 全名会被 agent 契约拒收。"""
    _, gw = rt
    client.post("/api/dev/agents/monitor/send", json=OK_SCAN)
    env = gw.sent[0]
    assert env["payload"]["mode"] == "scan"
    assert env["stage"] == "monitor"
    assert env["payload"]["input"] == OK_SCAN["input"]
    assert env["case_id"] == env["correlation_id"]


def test_unknown_stage_404(rt):
    res = client.post("/api/dev/agents/nobody/send", json=OK_SCAN)
    assert res.status_code == 404
    # 404 在前端等于「接口未接入」，所以只有 stage 真不存在才用这个码
    assert "monitor" in res.json()["detail"]


@pytest.mark.parametrize("mode", ["monitor.scan", "classify", "bogus", ""])
def test_wrong_mode_422_and_nothing_published(rt, mode):
    db, gw = rt
    res = client.post("/api/dev/agents/monitor/send", json={"mode": mode, "input": {}})
    assert res.status_code == 422, res.text
    body = res.json()
    assert body["detail"]
    assert any(e["path"] == "mode" for e in body["contract_errors"])
    assert gw.sent == [], "校验不过就不能投递，否则往 DLQ 灌垃圾"
    assert db.cases == []


def test_missing_required_input_422(rt):
    _, gw = rt
    res = client.post(
        "/api/dev/agents/monitor/send",
        json={"mode": "scan", "input": {"lookback": "24h"}},  # 缺 scan_id
    )
    assert res.status_code == 422
    errors = res.json()["contract_errors"]
    assert any("scan_id" in e["message"] for e in errors), errors
    assert gw.sent == []


def test_skip_validation_publishes_anyway_and_echoes_errors(rt):
    _db, gw = rt
    res = client.post(
        "/api/dev/agents/monitor/send",
        json={"mode": "scan", "input": {}, "skip_validation": True},
    )
    assert res.status_code == 200, res.text
    assert len(gw.sent) == 1, "跳过校验就是要真投一次，用来演练 DLQ"
    body = res.json()
    assert body["contract_errors"], "把服务端本会拦下的问题回显，页面才能解释死信原因"


def test_rejected_send_reports_dlq_reason(rt):
    db, gw = rt
    gw.probe = {
        "status": "rejected",
        "run_status": "rejected",
        "output": None,
        "error": None,
        "latency_ms": 900,
        "dlq_rows": 1,
        "dlq_reason": "contract_violation: 'scan_id' is a required property",
    }
    res = client.post(
        "/api/dev/agents/monitor/send",
        json={"mode": "scan", "input": {}, "skip_validation": True},
    )
    body = res.json()
    assert body["dlq_rows"] == 1
    assert "required" in body["dlq_reason"]
    assert body["evidence_rows"] == 0
    assert db.status and db.status[0][1] == "mock_rejected"


def test_timeout_send_is_bounded(rt):
    _, gw = rt
    gw.probe = {
        "status": "timeout",
        "run_status": "timeout",
        "output": None,
        "error": None,
        "latency_ms": 20_000,
        "dlq_rows": 0,
        "dlq_reason": None,
    }
    res = client.post("/api/dev/agents/monitor/send", json={**OK_SCAN, "timeout_s": 999})
    assert res.status_code == 200
    assert gw.sent[0]["_timeout_s"] == 120.0, "上限夹到 120s，别让一个页面挂死工作线程"
    assert res.json()["status"] == "timeout"


def test_no_bus_503(rt, monkeypatch):
    monkeypatch.setattr(app_mod.RT, "gw", None, raising=False)
    res = client.post("/api/dev/agents/monitor/send", json=OK_SCAN)
    assert res.status_code == 503
    assert "总线" in res.json()["detail"]


def test_every_stage_accepts_its_own_first_mode(rt):
    """8 个 stage 都要能发自己第一个 mode（前端列表来自 /api/agents/contracts）。"""
    from iqe_orchestrator.common.contracts import STAGES, stage_modes

    db, gw = rt
    for stage in STAGES:
        mode = stage_modes(stage)[0]
        db.evidence_rows = []
        res = client.post(
            f"/api/dev/agents/{stage}/send",
            json={"mode": mode, "input": {}, "skip_validation": True},
        )
        assert res.status_code == 200, f"{stage}.{mode} 应能投递：{res.text}"
    assert len(gw.sent) == len(STAGES)
