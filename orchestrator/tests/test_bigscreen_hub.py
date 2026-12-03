"""大屏中枢（``bigscreen_hub``）：节点状态机、边 id、攒批、null 语义、埋点不许抛。

不打 broker、不打库：读数缓存留空（这正是「读不到」的样子），只验内存账本——
它也就是这个模块真正的本体。契约见
``docs/architecture/13-3D大屏后端接口实现与差异裁决.md``。
"""

from __future__ import annotations

import asyncio

import pytest

from iqe_orchestrator import agents_catalog
from iqe_orchestrator.bigscreen_hub import (
    DLQ_NODE,
    MAX_FLOW_BUFFER,
    ORCH,
    TASK_WAIT_TRIES,
    BigscreenHub,
    Client,
)
from iqe_orchestrator.common import bus_config

pytestmark = pytest.mark.unit

FLOW = agents_catalog.modes_payload()["default_flow"]
BY_ID = {n["id"]: n["mode"] for n in FLOW["nodes"]}


def one(rows, **kv):
    """按字段取唯一一行。取不到 / 取多时把候选列出来，比 IndexError 或 StopIteration 好读。"""
    hits = [r for r in rows if all(r.get(k) == v for k, v in kv.items())]
    assert len(hits) == 1, (
        f"期望唯一一行 {kv}，实际 {len(hits)} 行；候选 "
        f"{[r.get('name') or r.get('mode_key') or r.get('subtask_id') for r in rows]}"
    )
    return hits[0]


def cmd(
    hub: BigscreenHub,
    stage: str,
    mode: str,
    subtask_id: str = "case-1",
    queue: str | None = None,
    **kw,
) -> None:
    hub.on_command(
        stage=stage,
        mode=mode,
        key=f"{subtask_id}:{stage}.{mode}:1",
        subtask_id=subtask_id,
        routing_key=f"ci.cmd.{stage}.{mode}",
        queue=queue or f"q.agent.{stage}.{mode}",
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
    incoming = [
        (BY_ID[e["from"]], BY_ID[e["to"]], e["id"])
        for e in FLOW["edges"]
        if BY_ID[e["to"]] == "ticketing.create"
    ]
    assert len(incoming) == 2, "画布变了：这个用例要跟着改"
    ids = set()
    for from_mode, to_mode, edge_id in incoming:
        cmd(hub, *from_mode.split("."), subtask_id=f"case-{edge_id}")
        cmd(hub, *to_mode.split("."), subtask_id=f"case-{edge_id}")
        item = last_flow(hub)
        assert item["from_mode"] == from_mode
        assert item["to_mode"] == to_mode
        assert item["edge_id"] == edge_id
        ids.add(item["edge_id"])
    assert len(ids) == 2


def test_agent_rows_cover_every_mode_key_verbatim():
    """``mode_key`` 与画布逐字一致：2D 的 live.ts 拿它当索引，差一个字符那栋楼就不亮。

    队列按 mode 拆分之后，一行 = 一个 mode = 两条队列（收 ``q.agent.<mode>`` +
    回程 ``q.reply.<mode>``）。名字以 ``bus-queues.json`` 的 modes 表为准，这里把它
    逐条钉死：漏一个 mode、少一条队列、或者悄悄退回 stage 级的 ``q.agent.<stage>``，
    本用例都要当场红。
    """
    hub = BigscreenHub()
    rows = hub.agent_rows()
    assert [r["mode_key"] for r in rows] == [n["mode"] for n in FLOW["nodes"]]
    # 12 个 mode，一 mode 一行；权威清单（bus-queues.json）也正好 12 条
    # （行序按画布 flow 的 order 走，权威清单是配置文件里的声明序，只比集合不比顺序）
    assert len(rows) == 12 == len(bus_config.mode_keys())
    assert {r["mode_key"] for r in rows} == set(bus_config.mode_keys())
    assert {r["queue"] for r in rows} == {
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
    assert {r["reply_queue"] for r in rows} == {
        "q.reply.monitor.scan",
        "q.reply.triage.classify",
        "q.reply.reviewer.gate1",
        "q.reply.reviewer.gate2",
        "q.reply.reviewer.gate3",
        "q.reply.remediation.fix",
        "q.reply.reproduction.evidence",
        "q.reply.reproduction.verify",
        "q.reply.regression.check",
        "q.reply.regression.bisect",
        "q.reply.ticketing.create",
        "q.reply.reporting.subtask",
    }
    for r in rows:
        # 队列名取自 bus-queues.json（不是在这儿拼字符串），两边必须一致
        mcfg = bus_config.mode(r["mode_key"])
        assert r["queue"] == mcfg["cmd_queue"] == f"q.agent.{r['mode_key']}"
        assert r["reply_queue"] == mcfg["reply_queue"] == f"q.reply.{r['mode_key']}"
        # stage 是 8 个办公室名（前端配色用），但行不能落在 stage 级队列上
        assert r["agent"] == r["mode_key"].split(".")[0]
        assert r["queue"] != f"q.agent.{r['agent']}"
        # 死信井只有一口，字面量不许动（3D 前端硬匹配）
        assert DLQ_NODE == "q.dlq" and r["queue"] != DLQ_NODE
        # 没有 broker / 没有库：这些字段必须是 null，不是 0
        assert r["queue_depth"] is None and r["unacked"] is None and r["consumers"] is None
        assert r["reply_depth"] is None and r["reply_consumers"] is None
        assert r["avg_ms"] is None
        assert r["status"] == "idle" and r["progress"] is None and r["started_at"] is None


def test_agent_rows_read_cmd_and_reply_depths_per_mode():
    """一 mode 两条队列：积压要分别落在 cmd / reply 上，兄弟 mode 之间不许串台。"""
    hub = BigscreenHub()
    hub._broker = {
        "q.agent.triage.classify": {"queue_depth": 3, "unacked": 1, "consumers": 1},
        "q.reply.triage.classify": {"queue_depth": 5, "unacked": 2, "consumers": 1},
        "q.agent.reviewer.gate1": {"queue_depth": 7, "unacked": 0, "consumers": 1},
    }
    by_mode = {r["mode_key"]: r for r in hub.agent_rows()}
    assert by_mode["triage.classify"]["queue_depth"] == 3
    assert by_mode["triage.classify"]["unacked"] == 1
    assert by_mode["triage.classify"]["reply_depth"] == 5
    assert by_mode["triage.classify"]["reply_consumers"] == 1
    # 只报了 cmd 深度、broker 里没有 reply 队列的 mode：reply 侧留 None 而不是 0
    assert by_mode["reviewer.gate1"]["queue_depth"] == 7
    assert by_mode["reviewer.gate1"]["reply_depth"] is None
    # 同一个 stage 的其它 mode、以及没报数的 mode，都不许被上面那三条脏到
    assert by_mode["reviewer.gate2"]["queue_depth"] is None
    assert by_mode["reviewer.gate3"]["reply_depth"] is None
    assert by_mode["monitor.scan"]["queue_depth"] is None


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


def test_result_frame_carries_mode_and_per_mode_reply_queue():
    """回传帧精确到 mode：``queue`` = ``q.reply.<stage>.<mode>``，``routing_key`` = ``ci.result.<stage>.<mode>``。

    拆分之前回传都落编排层自用的 ``q.orch.results``，绑定键只到 stage（``ci.result.<stage>``）；
    现在哪条回程队列收到的就是答案，帧里必须带上 mode，否则前端分不清是 gate1 还是 gate3 回来的。
    """
    hub = BigscreenHub()
    cmd(hub, "reviewer", "gate2")
    hub.on_result(
        stage="reviewer",
        status="ok",
        key="case-1:reviewer.gate2:1",
        mode="gate2",
        queue="q.reply.reviewer.gate2",
        routing_key="ci.result.reviewer.gate2",
    )
    item = last_flow(hub)
    assert item["kind"] == "result"
    assert (item["from_mode"], item["to_mode"]) == ("reviewer.gate2", ORCH)
    assert item["queue"] == "q.reply.reviewer.gate2"
    assert item["routing_key"] == "ci.result.reviewer.gate2"
    # 没显式给 queue / routing_key 时按 mode 兜底拼，同样不许退回旧的编排层自用队列
    hub.on_result(stage="triage", status="ok", key="case-1:triage.classify:1", mode="classify")
    fallback = last_flow(hub)
    assert fallback["queue"] == "q.reply.triage.classify"
    assert fallback["routing_key"] == "ci.result.triage.classify"
    # 一 mode 一条：gate2 的回程不会被认成 gate1 / gate3
    assert node(hub, "reviewer.gate2")["status"] == "idle"
    assert node(hub, "reviewer.gate1")["status"] == "idle"
    legacy = {"q.orch.results", "q.orch.events"}
    assert not legacy & {f["queue"] for f in hub._flow if f["queue"]}


def test_dlq_marks_error_and_emits_dlq_frame_with_mode_from_routing_key():
    hub = BigscreenHub()
    client = Client(ws=None)
    hub.clients.append(client)
    hub.on_dlq(
        stage="reviewer",
        reason="contract_violation: x",
        subtask_id="case-1",
        original_routing_key="ci.cmd.reviewer.gate1",
    )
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
    hub.prime_processing(
        [{"stage": "reproduction", "mode": "verify", "subtask_id": "case-1", "started_at": None}]
    )
    assert node(hub, "reproduction.verify")["status"] == "processing"
    assert node(hub, "reproduction.verify")["subtask_id"] == "case-1"


def test_task_id_rides_every_frame_once_resolved():
    """subtask→task 一经回填，四类帧都要带上它（大屏按 task 分组，只有 subtask 就分不起来）。"""
    hub = BigscreenHub()
    hub.remember_task("case-1", "task-9")
    cmd(hub, "triage", "classify")
    assert last_flow(hub)["task_id"] == "task-9"
    assert node(hub, "triage.classify")["task_id"] == "task-9"
    assert one(hub.agent_rows(), mode_key="triage.classify")["task_id"] == "task-9"
    hub.on_result(stage="triage", status="ok", key="case-1:triage.classify:1", subtask_id="case-1")
    assert last_flow(hub)["task_id"] == "task-9"
    hub.on_dlq(stage="triage", reason="x", subtask_id="case-1")
    assert last_flow(hub)["task_id"] == "task-9"


def test_unknown_task_stays_null_instead_of_borrowing_subtask_id():
    """legacy 行没有 task_id：给 null，不许拿 subtask 号顶替（顶替=屏幕上假的归属）。"""
    hub = BigscreenHub()
    cmd(hub, "triage", "classify", subtask_id="legacy-1")
    assert hub._task_of("legacy-1") is None
    assert last_flow(hub)["task_id"] is None
    assert node(hub, "triage.classify")["task_id"] is None
    # 空 subtask_id 也不能误命中别人的映射
    hub.remember_task("case-2", "task-8")
    assert hub._task_of(None) is None and hub._task_of("") is None
    hub.remember_task("case-3", None)  # 库里 task_id 为 NULL
    assert hub._task_of("case-3") is None


def test_unresolved_subtask_is_queued_for_a_recheck_not_dropped():
    """帧不等库：查不到先给 null，但要把 id 记进待查表，下一轮 _refresh_pg 顺带补上。

    钉住三点：同一个 id 只排一次队（别把表撑爆）；库里真没这行时等几轮再定性，
    定性之后不再重查（legacy 行每 2s 打一次库纯属浪费）；查到 NULL 也算定性。
    """
    hub = BigscreenHub()
    assert hub._task_of("race-1") is None
    assert hub._task_wait["race-1"] == TASK_WAIT_TRIES
    hub._task_of("race-1")
    assert hub._task_wait["race-1"] == TASK_WAIT_TRIES  # 不叠加

    # 库里没这行：一轮查不到就扣一次，扣完才认它是 legacy
    for _ in range(TASK_WAIT_TRIES):
        hub._task_wait["race-1"] -= 1
        if hub._task_wait["race-1"] <= 0:
            hub._mark_task("race-1", None)
    assert hub._task_of("race-1") is None
    assert "race-1" not in hub._task_wait
    hub._task_of("race-1")
    assert "race-1" not in hub._task_wait  # 已经定性，不再回库

    # 有归属：立刻出队，帧里也就有了
    hub._mark_task("race-2", "task-77")
    assert hub._task_of("race-2") == "task-77" and "race-2" not in hub._task_wait


def test_prime_processing_carries_task_id_from_the_join():
    """冷启动那份 inflight 查询已经 join 出 task_id：不接住它，重启后第一轮全是「未归属」。"""
    hub = BigscreenHub()
    hub.prime_processing(
        [
            {
                "stage": "reproduction",
                "mode": "verify",
                "subtask_id": "case-1",
                "task_id": "task-3",
                "started_at": None,
            }
        ]
    )
    assert node(hub, "reproduction.verify")["task_id"] == "task-3"


# --------------------------------------------------------------------------- 攒批与丢弃
def test_flow_batches_at_most_50_per_frame():
    hub = BigscreenHub()
    for i in range(120):
        cmd(hub, "triage", "classify", subtask_id=f"case-{i}")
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
        cmd(hub, "triage", "classify", subtask_id=f"case-{i}")
    assert len(hub._flow) == MAX_FLOW_BUFFER
    assert hub.dropped_frames == 30
    assert hub._flow[0]["subtask_id"] == "case-30"  # 丢的是最老的，不是最新的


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
        cmd(hub, "triage", "classify", subtask_id=f"case-{i}")
    row = one(hub.agent_rows(), mode_key="triage.classify")
    assert row["rate_per_min"] == 3.0
    other = one(hub.agent_rows(), mode_key="monitor.scan")
    assert other["rate_per_min"] == 0.0


def test_peek_ring_is_newest_first_and_capped():
    hub = BigscreenHub()
    for i in range(60):
        cmd(hub, "triage", "classify", subtask_id=f"case-{i}")
    # peek 环按「投递时用的那条 mode 队列」记账：q.agent.<stage>.<mode>
    items = hub.peek("q.agent.triage.classify", 10)
    assert len(items) == 10
    assert items[0]["subtask_id"] == "case-59"  # 最新的在前
    assert items[0]["mode"] == "triage.classify"  # 环里也带上 mode，前端悬浮才认得
    assert len(hub.peek("q.agent.triage.classify", 99)) == 50
    assert hub.peek("q.agent.nope", 10) == []
    # stage 级旧队列名已经不存在：既不记账，也不在已知队列里
    assert hub.peek("q.agent.triage", 10) == []
    assert "q.agent.triage" not in hub.peek_known()
    assert "q.agent.triage.classify" in hub.peek_known()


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
        lambda h: h.on_command(stage=None, mode=None, key=None, subtask_id=None),
        lambda h: h.on_result(stage=None, status=None, key=None),
        lambda h: h.on_dlq(stage=None, reason=None),
        lambda h: h.prime_processing([{"stage": None}, "not-a-dict"]),
    ],
)
def test_hooks_never_raise(call):
    """埋点在 dispatch 的热路径上：喂垃圾进去也只许安静地少一帧，不许把投递带崩。"""
    call(BigscreenHub())
