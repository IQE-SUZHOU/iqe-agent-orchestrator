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
        self.account = "guest"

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

    async def identity(self):
        # 真客户端里这个方法会打 /api/overview；测试给一个稳定的假节点身份
        return {
            "mgmt_url": self.base,
            "mgmt_host": "fake",
            "amqp_host": "127.0.0.1:5672",
            "same_host_as_amqp": False,
            "vhost": self.vhost,
            "account": self.account,
            "node": "rabbit@fake",
            "cluster_name": "fake-cluster",
            "rabbitmq_version": "3.13.0",
        }


def one(rows, **kv):
    """按字段取唯一一行。取不到 / 取多时把候选列出来，比 IndexError 或 StopIteration 好读。"""
    hits = [r for r in rows if all(r.get(k) == v for k, v in kv.items())]
    assert len(hits) == 1, (
        f"期望唯一一行 {kv}，实际 {len(hits)} 行；候选 "
        f"{[r.get('name') or r.get('mode_key') or r.get('subtask_id') for r in rows]}"
    )
    return hits[0]


def _q(
    name: str,
    ready: int,
    unacked: int,
    *,
    publish: float | None = None,
    deliver: float | None = None,
) -> dict:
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
    # 队列按 mode 拆分之后的形状：一 mode 一条收队列 + 一条回程队列，
    # 老的 stage 级 q.agent.<stage> 与编排层自用的 q.orch.results 都不该再出现。
    FakeMgmt.queues_payload = [
        _q("q.agent.triage.classify", 3, 1, publish=2.5, deliver=1.75),
        _q("q.reply.triage.classify", 1, 0, publish=0.5),
        _q("q.agent.reviewer.gate1", 0, 0),
        # 三条「不该还在」的：旧 stage 级、编排层自用旧队列、别人的应用
        _q("q.agent.monitor", 40, 0),
        _q("q.orch.results", 179, 0),
        _q("harbor.scan", 1, 0),
    ]
    FakeMgmt.error = None
    monkeypatch.setattr(bus_api, "MgmtClient", FakeMgmt)
    return FakeMgmt


@pytest.fixture
def fake_hub_broker(monkeypatch):
    """中枢的 broker 读数换成固定值：既不去敲真管理口，也让 ``queue_exists`` 有据可判。"""

    async def fake(self: BigscreenHub, *, force: bool = False) -> bool:
        self._broker = {
            "q.agent.triage.classify": {"queue_depth": 3, "unacked": 1, "consumers": 1},
            "q.reply.triage.classify": {"queue_depth": 1, "unacked": 0, "consumers": 1},
            "q.agent.reviewer.gate1": {"queue_depth": 0, "unacked": 0, "consumers": 1},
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
    HUB._subtask_mode.clear()
    HUB._subtask_meta.clear()
    HUB._subtask_task.clear()
    HUB._broker_meta.clear()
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
    row = one(body["items"], name="q.agent.triage.classify")
    # 老字段一个不能少（Event Bus 页与 2D 大屏都在读）
    for key in (
        "name",
        "messages_ready",
        "messages_unacknowledged",
        "consumers",
        "bindings",
        "prefetch",
    ):
        assert key in row, key
    # 新字段
    assert row["queue"] == row["name"]
    assert row["unacked"] == 1
    assert row["publish_rate"] == 2.5
    assert row["deliver_rate"] == 1.75


def test_queues_say_which_broker_and_classify_each_queue(fake_mgmt):
    """「不同机器看到的队列数不同」的自证：响应要说清读的是谁、多出来的是什么。"""
    body = client.get("/api/bus/queues").json()
    broker = body["broker"]
    assert broker["mgmt_url"] == "http://fake:15672"
    assert broker["node"] == "rabbit@fake"  # 节点名才是硬身份：三个 broker 都可能叫 127.0.0.1
    assert "account" not in broker or broker["account"] == "guest"
    assert all(sep not in str(v) for v in broker.values() if isinstance(v, str) for sep in ("pass", "token"))

    counts = body["counts"]
    assert counts["total"] == 6
    assert counts["expected_total"] == 27  # 拓扑表里该有的条数，与 broker 现状无关
    assert counts["expected"] == 3  # 这次 fake 里只有 3 条在表上
    assert counts["by_category"] == {
        "agent_cmd": 2,
        "agent_reply": 1,
        "legacy_orch": 1,
        "legacy_stage": 1,
        "foreign": 1,
    }
    assert sorted(counts["unexpected"]) == ["harbor.scan", "q.agent.monitor", "q.orch.results"]
    # 一条都不在表上 = 管理口指错了 broker，这比「条数不同」更该被单独标出来
    assert counts["consistency"] == "partial"

    row = one(body["items"], name="q.agent.monitor")
    assert row["expected"] is False and row["category"] == "legacy_stage"
    assert "stage" in row["note"]
    assert one(body["items"], name="harbor.scan")["category"] == "foreign"
    assert one(body["items"], name="q.agent.triage.classify")["expected"] is True


def test_queues_rates_are_null_not_zero_when_mgmt_has_no_sample(fake_mgmt):
    res = client.get("/api/bus/queues")
    row = one(res.json()["items"], name="q.agent.reviewer.gate1")
    assert row["publish_rate"] is None
    assert row["deliver_rate"] is None


def test_queues_prefix_filter(fake_mgmt):
    res = client.get("/api/bus/queues", params={"prefix": "q.agent."})
    body = res.json()
    names = [r["name"] for r in body["items"]]
    # 旧的 stage 级队列也在 q.agent.* 里：筛完它照样看得见（靠 category 认，不是靠看不见就当没有）
    assert names == ["q.agent.monitor", "q.agent.reviewer.gate1", "q.agent.triage.classify"]
    # 但 counts 是全 vhost 口径：跟着 prefix 变就会出现「筛完就干净了」的假象
    assert body["counts"]["total"] == 6
    # 回程队列自成一族（q.reply.<stage>.<mode>）：大屏要能单独把它筛出来看积压
    reply = client.get("/api/bus/queues", params={"prefix": "q.reply."}).json()
    assert [r["name"] for r in reply["items"]] == ["q.reply.triage.classify"]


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
        subtask_id="case-1",
        routing_key="ci.cmd.triage.classify",
        queue="q.agent.triage.classify",
    )
    res = client.get("/api/bus/queues/q.agent.triage.classify/peek", params={"limit": 5})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["queue"] == "q.agent.triage.classify"
    assert body["source"] == "orchestrator-memory"  # 不是 broker 现值，页面得这么说
    assert body["total"] == 1
    assert body["items"][0]["subtask_id"] == "case-1"
    assert body["items"][0]["mode"] == "triage.classify"
    assert body["items"][0]["routing_key"] == "ci.cmd.triage.classify"


def test_peek_unknown_queue_is_404(fake_hub_broker):
    assert client.get("/api/bus/queues/q.agent.nope/peek").status_code == 404
    # stage 级旧队列名已经不存在：记账和 broker 读数都只认 q.agent.<stage>.<mode>
    assert client.get("/api/bus/queues/q.agent.triage/peek").status_code == 404


def test_peek_limit_is_bounded(fake_hub_broker):
    assert (
        client.get(
            "/api/bus/queues/q.agent.triage.classify/peek", params={"limit": 999}
        ).status_code
        == 422
    )


# --------------------------------------------------------------------------- snapshot
def test_snapshot_endpoint_shape(fake_hub_broker):
    res = client.get("/api/bigscreen/snapshot")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["type"] == "snapshot"
    assert body["broker_reachable"] is True
    assert body["topology_version"]
    assert len(body["agents"]) == 12
    # 队列按 mode 拆分：12 行 = 12 个 mode，每行两条队列都在，名字精确到 mode
    assert {a["queue"] for a in body["agents"]} == {
        "q.agent.monitor.scan",
        "q.agent.triage.classify",
        "q.agent.reviewer.gate1",
        "q.agent.reviewer.gate2",
        "q.agent.reviewer.gate3",
        "q.agent.remediation.fix",
        "q.agent.reproduction.evidence",
        "q.agent.reproduction.verify",
        "q.agent.regression.check",
        "q.agent.regression.bisect",
        "q.agent.ticketing.create",
        "q.agent.reporting.subtask",
    }
    assert {a["reply_queue"] for a in body["agents"]} == {
        q.replace("q.agent.", "q.reply.", 1) for q in {a["queue"] for a in body["agents"]}
    }
    # 旧形状一个都不许复活：stage 级收队列、编排层自用回传队列
    assert not {f"q.agent.{a['agent']}" for a in body["agents"]} & {
        a["queue"] for a in body["agents"]
    }
    assert "q.orch.results" not in {a["queue"] for a in body["agents"]} | {
        a["reply_queue"] for a in body["agents"]
    }
    # 死信井的节点名不跟着队列改名一起动：3D 前端是按 "q.dlq" 这个字面量派消息的
    assert bigscreen_hub.DLQ_NODE == "q.dlq"
    triage = one(body["agents"], mode_key="triage.classify")
    assert triage["queue"] == "q.agent.triage.classify"
    assert triage["reply_queue"] == "q.reply.triage.classify"
    assert triage["queue_depth"] == 3
    assert triage["unacked"] == 1
    assert triage["consumers"] == 1
    assert triage["reply_depth"] == 1  # 回程积压（编排层没及时收）现在看得见
    assert triage["status"] == "idle"
    assert triage["progress"] is None  # 真 agent 没有进度回调：null，不是 0
    # broker 里没报数的 mode，两条队列都是 null，不是 0
    bisect_row = one(body["agents"], mode_key="regression.bisect")
    assert bisect_row["queue_depth"] is None and bisect_row["reply_depth"] is None
    assert "e2e_avg_ms" in body and body["totals"] is None  # 没连库


# --------------------------------------------------------------------------- WS
def test_ws_first_frame_is_snapshot_then_subscribe_then_flow(fake_hub_broker):
    with client.websocket_connect("/ws/bigscreen") as ws:
        first = ws.receive_json()
        assert first["type"] == "snapshot"
        assert len(first["agents"]) == 12

        ws.send_json(
            {
                "type": "subscribe",
                "topics": ["topology", "agent_metrics", "flow", "node_status", "dlq"],
                "interval_ms": 2000,
            }
        )
        ack = _recv_until(ws, "subscribed")
        assert "node_status" in ack["topics"]  # 3D 比 2D 多订的那一个

        HUB.on_command(
            stage="triage",
            mode="classify",
            key="case-ws:triage.classify:1",
            subtask_id="case-ws",
            routing_key="ci.cmd.triage.classify",
            queue="q.agent.triage.classify",
            signal="error",
            scenario_hint="new_failure",
        )
        # flow 帧由后台周期任务每 1s 推一批：这里真等一拍，验的是周期任务本身
        frame = _recv_until(ws, "flow")
        item = one(frame["items"], subtask_id="case-ws")
        assert item["kind"] == "command"
        assert item["from_mode"] == "orchestrator"
        assert item["to_mode"] == "triage.classify"
        # 命令帧的队列名精确到 mode（前端按它点亮某一条线）
        assert item["queue"] == "q.agent.triage.classify"
        assert item["routing_key"] == "ci.cmd.triage.classify"
        assert item["signal"] == "error"
        assert item["scenario_hint"] == "new_failure"
        assert 10**12 <= item["ts"] < 10**14

        metrics = _recv_until(ws, "agent_metrics", limit=20)
        row = one(metrics["agents"], mode_key="triage.classify")
        assert row["status"] == "processing"
        assert row["queue"] == "q.agent.triage.classify"
        assert row["reply_queue"] == "q.reply.triage.classify"
        assert row["rate_per_min"] >= 1


def test_ws_result_frame_reports_per_mode_reply_queue(fake_hub_broker):
    """回传那一条：``queue`` = ``q.reply.<stage>.<mode>``、``routing_key`` = ``ci.result.<stage>.<mode>``。

    拆分之前这里发的是编排层自用的 ``q.orch.results`` + 只到 stage 的 ``ci.result.<stage>``，
    前端没法知道是 reviewer.gate1 还是 gate3 交卷 —— 现在必须说清楚。
    """
    with client.websocket_connect("/ws/bigscreen") as ws:
        assert ws.receive_json()["type"] == "snapshot"
        ws.send_json({"type": "subscribe", "topics": ["flow"], "interval_ms": 500})
        _recv_until(ws, "subscribed")
        HUB.on_command(
            stage="reviewer",
            mode="gate2",
            key="case-r:reviewer.gate2:1",
            subtask_id="case-r",
            routing_key="ci.cmd.reviewer.gate2",
            queue="q.agent.reviewer.gate2",
        )
        HUB.on_result(
            stage="reviewer",
            status="ok",
            key="case-r:reviewer.gate2:1",
            mode="gate2",
            queue="q.reply.reviewer.gate2",
            routing_key="ci.result.reviewer.gate2",
        )
        result = None
        for _ in range(20):
            frame = ws.receive_json()
            if frame.get("type") != "flow":
                continue
            hits = [
                i
                for i in frame["items"]
                if i.get("subtask_id") == "case-r" and i.get("kind") == "result"
            ]
            if hits:
                result = hits[0]
                break
        assert result is not None, "flow 帧里等不到这条回传"
        assert result["from_mode"] == "reviewer.gate2"
        assert result["queue"] == "q.reply.reviewer.gate2"
        assert result["routing_key"] == "ci.result.reviewer.gate2"
        assert result["queue"] != "q.orch.results"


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
