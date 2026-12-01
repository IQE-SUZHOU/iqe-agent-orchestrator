"""大屏中枢（``bigscreen_hub``）：节点状态机、边 id、攒批、null 语义、埋点不许抛。

不打 broker、不打库：读数缓存留空（这正是「读不到」的样子），只验内存账本——
它也就是这个模块真正的本体。契约见
``docs/architecture/11-3D大屏后端接口实现与差异裁决.md``。
"""

from __future__ import annotations

import asyncio

import pytest

from iqe_orchestrator import agents_catalog
from iqe_orchestrator.bigscreen_hub import DLQ_NODE, MAX_FLOW_BUFFER, ORCH, BigscreenHub, Client

pytestmark = pytest.mark.unit

FLOW = agents_catalog.modes_payload()["default_flow"]
BY_ID = {n["id"]: n["mode"] for n in FLOW["nodes"]}


def cmd(
    hub: BigscreenHub,
    stage: str,
    mode: str,
    case_id: str = "case-1",
    queue: str | None = None,
    **kw,
) -> None:
    hub.on_command(
        stage=stage,
        mode=mode,
        key=f"{case_id}:{stage}.{mode}:1",
        case_id=case_id,
        routing_key=f"ci.cmd.{stage}.{mode}",
        queue=queue or f"q.agent.{stage}",
        **kw,
    )


def last_flow(hub: BigscreenHub) -> dict:
    assert hub._flow, "埋点没有产生任何 flow 事件"
    return hub._flow[-1]


def node(hub: BigscreenHub, mode_key: str) -> dict:
    return {r["mode_key"]: r for r in hub.node_status_rows()}[mode_key]


# --------------------------------------------------------------------------- 拓扑与边 id
def test_every_canvas_edge_resolves_to_its_own_id():
    """画布上 13 条边，一条都不能在边索引里丢了——``edge_id`` 是 WS 比轮询强的唯一理由。"""
    hub = BigscreenHub()
    for e in FLOW["edges"]:
        pair = (BY_ID[e["from"]], BY_ID[e["to"]])
        assert hub._edge(*pair).get("id") == e["id"], pair


def test_multi_predecessor_nodes_get_distinct_edge_ids():
    """``ticketing.create`` 有两个前驱（e10 / e11）：两条路必须报出两个不同的 edge_id。"""
    hub = BigscreenHub()
    incoming = [(BY_ID[e["from"]], BY_ID[e["to"]], e["id"]) for e in FLOW["edges"] if BY_ID[e["to"]] == "ticketing.create"]
    assert len(incoming) == 2, "画布变了：这个用例要跟着改"
    ids = set()
    for from_mode, to_mode, edge_id in incoming:
        cmd(hub, *from_mode.split("."), case_id=f"case-{edge_id}")
        cmd(hub, *to_mode.split("."), case_id=f"case-{edge_id}")
        item = last_flow(hub)
        assert item["from_mode"] == from_mode
        assert item["to_mode"] == to_mode
        assert item["edge_id"] == edge_id
        ids.add(item["edge_id"])
    assert len(ids) == 2


def test_agent_rows_cover_every_mode_key_verbatim():
    """``mode_key`` 与画布逐字一致：2D 的 live.ts 拿它当索引，差一个字符那栋楼就不亮。"""
    hub = BigscreenHub()
    rows = hub.agent_rows()
    assert [r["mode_key"] for r in rows] == [n["mode"] for n in FLOW["nodes"]]
    for r in rows:
        assert r["queue"] == f"q.agent.{r['agent']}"
        # 没有 broker / 没有库：这些字段必须是 null，不是 0
        assert r["queue_depth"] is None and r["unacked"] is None and r["consumers"] is None
        assert r["avg_ms"] is None
        assert r["status"] == "idle" and r["progress"] is None and r["started_at"] is None


# --------------------------------------------------------------------------- 状态机
def test_command_marks_processing_and_first_hop_from_orchestrator():
    hub = BigscreenHub()
    cmd(hub, "monitor", "scan")
    assert node(hub, "monitor.scan")["status"] == "processing"
    item = last_flow(hub)
    assert item["from_mode"] == ORCH  # 案件的第一跳没有上一个办公室，但不能给 null
    assert item["kind"] == "command"
    assert item["outcome"] is None


def test_second_hop_links_previous_mode_and_gate_decision_text():
    hub = BigscreenHub()
    cmd(hub, "triage", "classify")
    cmd(hub, "reviewer", "gate1")
    cmd(hub, "remediation", "fix")
    item = last_flow(hub)
    assert (item["from_mode"], item["to_mode"]) == ("reviewer.gate1", "remediation.fix")
    assert item["edge_id"] == "e3"
    # 刚走过的那条边的条件，挂在**上一个**闸门的门牌下面
    assert node(hub, "reviewer.gate1")["last_decision"] == "decision == internal"
    # 非闸门节点没有分支条件，就该是 null，不是编出来的文案
    assert node(hub, "monitor.scan")["last_decision"] is None


@pytest.mark.parametrize(
    "status,expect_outcome,expect_node",
    [
        ("ok", "ok", "idle"),
        ("blocked", "blocked", "blocked"),
        ("retryable", "retryable", "idle"),
        ("expired", "expired", "error"),
        ("timeout", "expired", "error"),  # send_probe 自己造的状态，等价于 expired
        ("rejected", "dlq", "error"),  # 被 agent 拒收：消息已经在 q.dlq 里
    ],
)
def test_result_status_maps_to_outcome_and_node_light(status, expect_outcome, expect_node):
    hub = BigscreenHub()
    cmd(hub, "triage", "classify")
    hub.on_result(stage="triage", status=status, key="case-1:triage.classify:1", latency_ms=123)
    item = last_flow(hub)
    assert item["outcome"] == expect_outcome
    assert item["status"] == status  # 原始信封状态保留，别只给归并后的词
    assert (item["from_mode"], item["to_mode"]) == ("triage.classify", ORCH)
    assert item["kind"] == "result"
    assert item["latency_ms"] == 123
    assert node(hub, "triage.classify")["status"] == expect_node


def test_result_without_matching_command_still_reports_with_unknown_mode():
    """结果信封里没有 mode，靠 idempotency_key 回去认；认不出就标 ``triage.?``，不许瞎猜。"""
    hub = BigscreenHub()
    hub.on_result(stage="triage", status="ok", key="case-9:unknown:1")
    item = last_flow(hub)
    assert item["from_mode"] == "triage.?"
    assert item["outcome"] == "ok"


def test_dlq_marks_error_and_emits_dlq_frame_with_mode_from_routing_key():
    hub = BigscreenHub()
    client = Client(ws=None)
    hub.clients.append(client)
    hub.on_dlq(stage="reviewer", reason="contract_violation: x", case_id="case-1", original_routing_key="ci.cmd.reviewer.gate1")
    frame = client.queue.get_nowait()
    assert frame["type"] == "dlq"
    assert frame["items"][0]["reason"].startswith("contract_violation")
    item = last_flow(hub)
    assert item["kind"] == "event"
    assert item["from_mode"] == "reviewer.gate1"
    # 2D 的 engine3d 就是按 "q.dlq" 这个字面量把驿使派去死信驿站的
    assert item["to_mode"] == DLQ_NODE == "q.dlq"
    assert item["outcome"] == "dlq"
    assert node(hub, "reviewer.gate1")["status"] == "error"


def test_dlq_without_mode_still_frames_to_dlq():
    hub = BigscreenHub()
    hub.on_dlq(stage="triage", reason="unknown", original_routing_key="ci.dlq.triage")
    item = last_flow(hub)
    assert item["from_mode"] == "triage"  # 认不出 mode 也要有起点，前端才不会把整条丢掉
    assert item["to_mode"] == DLQ_NODE


def test_prime_processing_picks_up_inflight_rows():
    """进程重启后，库里还挂着的 step 要立刻亮灯，否则画面像丢了数据。"""
    hub = BigscreenHub()
    hub.prime_processing([{"stage": "reproduction", "mode": "verify", "case_id": "case-1", "started_at": None}])
    assert node(hub, "reproduction.verify")["status"] == "processing"
    assert node(hub, "reproduction.verify")["case_id"] == "case-1"


# --------------------------------------------------------------------------- 攒批与丢弃
def test_flow_batches_at_most_50_per_frame():
    hub = BigscreenHub()
    for i in range(120):
        cmd(hub, "triage", "classify", case_id=f"case-{i}")
    client = Client(ws=None)
    hub.clients.append(client)
    sizes = []
    for _ in range(3):
        asyncio.run(hub._flush_flow())
        frame = client.queue.get_nowait()
        assert frame["type"] == "flow"
        sizes.append(len(frame["items"]))
    assert sizes == [50, 50, 20]
    asyncio.run(hub._flush_flow())
    assert client.queue.empty()  # 没有新事件就不该再造一帧空包


def test_flow_buffer_drops_oldest_and_counts():
    hub = BigscreenHub()
    for i in range(MAX_FLOW_BUFFER + 30):
        cmd(hub, "triage", "classify", case_id=f"case-{i}")
    assert len(hub._flow) == MAX_FLOW_BUFFER
    assert hub.dropped_frames == 30
    assert hub._flow[0]["case_id"] == "case-30"  # 丢的是最老的，不是最新的


def test_client_queue_full_drops_oldest_and_counts():
    hub = BigscreenHub()
    client = Client(ws=None)
    client.queue = asyncio.Queue(maxsize=2)
    hub.clients.append(client)
    for i in range(5):
        hub._broadcast("flow", {"type": "flow", "n": i})
    assert hub.dropped_frames == 3
    assert [client.queue.get_nowait()["n"] for _ in range(2)] == [3, 4]


def test_topics_filter_only_pushes_subscribed_frames():
    hub = BigscreenHub()
    client = Client(ws=None)
    hub.clients.append(client)
    hub.subscribe(client, ["flow"], 2000)
    hub._broadcast("flow", {"type": "flow", "items": []})
    hub._broadcast("dlq", {"type": "dlq", "items": []})
    assert client.queue.qsize() == 1
    hub.subscribe(client, [], 0)  # 空 topics 不改订阅；interval 被夹到下限
    assert client.interval_ms == 500
    assert "dlq" not in client.topics


# --------------------------------------------------------------------------- 速率 / peek / 诚实性
def test_rate_per_min_counts_last_60s_only():
    hub = BigscreenHub()
    for i in range(3):
        cmd(hub, "triage", "classify", case_id=f"case-{i}")
    row = [r for r in hub.agent_rows() if r["mode_key"] == "triage.classify"][0]
    assert row["rate_per_min"] == 3.0
    other = [r for r in hub.agent_rows() if r["mode_key"] == "monitor.scan"][0]
    assert other["rate_per_min"] == 0.0


def test_peek_ring_is_newest_first_and_capped():
    hub = BigscreenHub()
    for i in range(60):
        cmd(hub, "triage", "classify", case_id=f"case-{i}")
    items = hub.peek("q.agent.triage", 10)
    assert len(items) == 10
    assert items[0]["case_id"] == "case-59"  # 最新的在前
    assert len(hub.peek("q.agent.triage", 99)) == 50
    assert hub.peek("q.agent.nope", 10) == []
    assert "q.agent.triage" in hub.peek_known()


def test_timestamps_are_milliseconds():
    hub = BigscreenHub()
    cmd(hub, "monitor", "scan")
    started = node(hub, "monitor.scan")["started_at"]
    assert isinstance(started, int) and 10**12 <= started < 10**14
    assert 10**12 <= last_flow(hub)["ts"] < 10**14


def test_case_signal_and_scenario_hint_travel_with_the_case():
    hub = BigscreenHub()
    cmd(hub, "monitor", "scan", signal="error", scenario_hint="driver-crash")
    cmd(hub, "triage", "classify")  # 第二条没有再带信号：从案件账本里补
    hub.on_result(stage="monitor", status="ok", key="case-1:monitor.scan:1")
    assert last_flow(hub)["signal"] == "error"
    assert last_flow(hub)["scenario_hint"] == "driver-crash"


@pytest.mark.parametrize(
    "call",
    [
        lambda h: h.on_command(stage=None, mode=None, key=None, case_id=None),
        lambda h: h.on_result(stage=None, status=None, key=None),
        lambda h: h.on_dlq(stage=None, reason=None),
        lambda h: h.prime_processing([{"stage": None}, "not-a-dict"]),
    ],
)
def test_hooks_never_raise(call):
    """埋点在 dispatch 的热路径上：喂垃圾进去也只许安静地少一帧，不许把投递带崩。"""
    call(BigscreenHub())
