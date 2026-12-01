"""大屏对外接口：``WS /ws/bigscreen``、``GET /api/bigscreen/snapshot``、队列 peek 与 ``/api/bus/queues`` 的大屏字段。

不打真 broker：``MgmtClient`` 换成假对象（沿用 ``test_bus_api`` 的做法），中枢的
``_refresh_broker`` 也给一份可造的现值。``/api/totals`` 的 ``e2e_avg_ms`` 要连库，
那条留给实机验收（文档 11 §8）。
"""

from __future__ import annotations

import time
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

from iqe_orchestrator import bigscreen_hub, bus_api
from iqe_orchestrator.app import app
from iqe_orchestrator.bigscreen_hub import HUB, BigscreenHub
from iqe_orchestrator.broker_mgmt import BrokerError

pytestmark = pytest.mark.unit

client = TestClient(app)


class FakeMgmt:
    """只读的假管理口：给几条队列 + 可选的 ``message_stats``，够覆盖大屏读的那几个字段。"""

    queues_payload: ClassVar[list[dict]] = []
    error: ClassVar[BrokerError | None] = None

    def __init__(self, *a, **kw) -> None:
        self.vhost = "ci"
        self.base = "http://fake:15672"

    async def queues(self):
        if FakeMgmt.error:
            raise FakeMgmt.error
        return FakeMgmt.queues_payload

    async def exchanges(self):
        return []

    async def bindings(self):
        return []

    async def consumers(self):
        return []

    async def queue(self, name):
        return {}


def _q(name: str, ready: int, unacked: int, *, publish: float | None = None, deliver: float | None = None) -> dict:
    stats: dict = {"ack": 10, "deliver_get": 10}
    if publish is not None:
        stats["publish_details"] = {"rate": publish}
    if deliver is not None:
        stats["deliver_get_details"] = {"rate": deliver}
    return {
        "name": name,
        "state": "running",
        "durable": True,
        "messages": ready + unacked,
        "messages_ready": ready,
        "messages_unacknowledged": unacked,
        "consumers": 1,
        "memory": 1024,
        "message_stats": stats,
    }


@pytest.fixture
def fake_mgmt(monkeypatch):
    FakeMgmt.queues_payload = [
        _q("q.agent.triage", 3, 1, publish=2.5, deliver=1.75),
        _q("q.agent.reviewer", 0, 0),
        _q("q.orch.results", 1, 0, publish=0.5),
    ]
    FakeMgmt.error = None
    monkeypatch.setattr(bus_api, "MgmtClient", FakeMgmt)
    return FakeMgmt


@pytest.fixture
def fake_hub_broker(monkeypatch):
    """中枢的 broker 读数换成固定值：既不去敲真管理口，也让 ``queue_exists`` 有据可判。"""

    async def fake(self: BigscreenHub, *, force: bool = False) -> bool:
        self._broker = {
            "q.agent.triage": {"queue_depth": 3, "unacked": 1, "consumers": 1},
            "q.agent.reviewer": {"queue_depth": 0, "unacked": 0, "consumers": 1},
        }
        self._broker_ok = True
        return True

    monkeypatch.setattr(BigscreenHub, "_refresh_broker", fake)
    _reset_hub()
    yield
    _reset_hub()


def _reset_hub() -> None:
    HUB._flow.clear()
    HUB._nodes.clear()
    HUB._case_mode.clear()
    HUB._case_meta.clear()
    HUB._pending.clear()
    HUB._peek.clear()
    HUB._cmd_ts.clear()
    HUB.dropped_frames = 0


def _recv_until(ws, frame_type: str, limit: int = 12) -> dict:
    """读到某一类帧为止（周期帧会插在中间，不能假定下一条就是它）。"""
    for _ in range(limit):
        frame = ws.receive_json()
        if frame.get("type") == frame_type:
            return frame
    raise AssertionError(f"连续 {limit} 帧里没有 {frame_type}")


# --------------------------------------------------------------------------- GET /api/bus/queues
def test_queues_adds_bigscreen_fields_without_renaming_old_ones(fake_mgmt):
    res = client.get("/api/bus/queues")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["vhost"] == "ci"
    assert body["collected_at"] == pytest.approx(int(time.time() * 1000), rel=0.01)
    row = [r for r in body["items"] if r["name"] == "q.agent.triage"][0]
    # 老字段一个不能少（Event Bus 页与 2D 大屏都在读）
    for key in ("name", "messages_ready", "messages_unacknowledged", "consumers", "bindings", "prefetch"):
        assert key in row, key
    # 新字段
    assert row["queue"] == row["name"]
    assert row["unacked"] == 1
    assert row["publish_rate"] == 2.5
    assert row["deliver_rate"] == 1.75


def test_queues_rates_are_null_not_zero_when_mgmt_has_no_sample(fake_mgmt):
    res = client.get("/api/bus/queues")
    row = [r for r in res.json()["items"] if r["name"] == "q.agent.reviewer"][0]
    assert row["publish_rate"] is None
    assert row["deliver_rate"] is None


def test_queues_prefix_filter(fake_mgmt):
    res = client.get("/api/bus/queues", params={"prefix": "q.agent."})
    names = [r["name"] for r in res.json()["items"]]
    assert names == ["q.agent.reviewer", "q.agent.triage"]


def test_queues_503_when_broker_unreachable(fake_mgmt, monkeypatch):
    FakeMgmt.error = BrokerError("unreachable", "Connection refused")
    res = client.get("/api/bus/queues")
    assert res.status_code == 503  # 大屏要把「读不到」和「真的 0 条」分开


# --------------------------------------------------------------------------- peek
def test_peek_returns_orchestrator_memory_registration(fake_hub_broker):
    HUB.on_command(
        stage="triage",
        mode="classify",
        key="case-1:triage.classify:1",
        case_id="case-1",
        routing_key="ci.cmd.triage.classify",
        queue="q.agent.triage",
    )
    res = client.get("/api/bus/queues/q.agent.triage/peek", params={"limit": 5})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["queue"] == "q.agent.triage"
    assert body["source"] == "orchestrator-memory"  # 不是 broker 现值，页面得这么说
    assert body["total"] == 1
    assert body["items"][0]["case_id"] == "case-1"
    assert body["items"][0]["mode"] == "triage.classify"
    assert body["items"][0]["routing_key"] == "ci.cmd.triage.classify"


def test_peek_unknown_queue_is_404(fake_hub_broker):
    assert client.get("/api/bus/queues/q.agent.nope/peek").status_code == 404


def test_peek_limit_is_bounded(fake_hub_broker):
    assert client.get("/api/bus/queues/q.agent.triage/peek", params={"limit": 999}).status_code == 422


# --------------------------------------------------------------------------- snapshot
def test_snapshot_endpoint_shape(fake_hub_broker):
    res = client.get("/api/bigscreen/snapshot")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["type"] == "snapshot"
    assert body["broker_reachable"] is True
    assert body["topology_version"]
    assert len(body["agents"]) == 12
    triage = [a for a in body["agents"] if a["mode_key"] == "triage.classify"][0]
    assert triage["queue"] == "q.agent.triage"
    assert triage["queue_depth"] == 3
    assert triage["unacked"] == 1
    assert triage["consumers"] == 1
    assert triage["status"] == "idle"
    assert triage["progress"] is None  # 真 agent 没有进度回调：null，不是 0
    assert "e2e_avg_ms" in body and body["totals"] is None  # 没连库


# --------------------------------------------------------------------------- WS
def test_ws_first_frame_is_snapshot_then_subscribe_then_flow(fake_hub_broker):
    with client.websocket_connect("/ws/bigscreen") as ws:
        first = ws.receive_json()
        assert first["type"] == "snapshot"
        assert len(first["agents"]) == 12

        ws.send_json({"type": "subscribe", "topics": ["topology", "agent_metrics", "flow", "node_status", "dlq"],
                      "interval_ms": 2000})
        ack = _recv_until(ws, "subscribed")
        assert "node_status" in ack["topics"]  # 3D 比 2D 多订的那一个

        HUB.on_command(
            stage="triage",
            mode="classify",
            key="case-ws:triage.classify:1",
            case_id="case-ws",
            routing_key="ci.cmd.triage.classify",
            queue="q.agent.triage",
            signal="error",
            scenario_hint="new_failure",
        )
        # flow 帧由后台周期任务每 1s 推一批：这里真等一拍，验的是周期任务本身
        frame = _recv_until(ws, "flow")
        item = [i for i in frame["items"] if i.get("case_id") == "case-ws"][0]
        assert item["kind"] == "command"
        assert item["from_mode"] == "orchestrator"
        assert item["to_mode"] == "triage.classify"
        assert item["signal"] == "error"
        assert item["scenario_hint"] == "new_failure"
        assert 10**12 <= item["ts"] < 10**14

        metrics = _recv_until(ws, "agent_metrics", limit=20)
        row = [a for a in metrics["agents"] if a["mode_key"] == "triage.classify"][0]
        assert row["status"] == "processing"
        assert row["rate_per_min"] >= 1


def test_ws_bad_frame_gets_error_not_disconnect(fake_hub_broker):
    with client.websocket_connect("/ws/bigscreen") as ws:
        assert ws.receive_json()["type"] == "snapshot"
        ws.send_text("not json")
        assert _recv_until(ws, "error")["code"] == "bad_frame"


def test_ws_subscribe_reports_only_requested_topics(fake_hub_broker):
    """2D 只订 4 个 topic：订阅回执要照实返回生效的那几个，服务端不擅自加。"""
    with client.websocket_connect("/ws/bigscreen") as ws:
        ws.receive_json()
        ws.send_json({"type": "subscribe", "topics": ["topology", "flow"], "interval_ms": 50})
        ack = _recv_until(ws, "subscribed")
        assert ack["topics"] == ["flow", "topology"]
        assert ack["interval_ms"] == 500  # 夹到下限：服务端最快就 2s 一帧周期数据


def test_ws_error_frame_when_broker_unreachable(monkeypatch):
    """管理口挂了：队列字段退回 null（不是 0），并推一帧 ``error/broker_unreachable`` 让徽章切「异常」。"""

    async def boom(self: BigscreenHub, *, force: bool = False) -> bool:
        self._broker = {}
        self._broker_ok = False
        return False

    monkeypatch.setattr(BigscreenHub, "_refresh_broker", boom)
    _reset_hub()
    with client.websocket_connect("/ws/bigscreen") as ws:
        first = ws.receive_json()
        assert first["type"] == "snapshot"
        assert first["broker_reachable"] is False
        assert all(a["queue_depth"] is None and a["unacked"] is None for a in first["agents"])
        frame = _recv_until(ws, "error")
        assert frame["code"] == "broker_unreachable"
    _reset_hub()


def test_hub_loop_stops_when_last_client_leaves(fake_hub_broker):
    with client.websocket_connect("/ws/bigscreen"):
        assert HUB._task is not None
    assert HUB.clients == []
    # 周期任务没有连接就自己退出（下一次 attach 会重新起来），不开大屏时不占 CPU
    assert HUB._task is None or HUB._task.done()
