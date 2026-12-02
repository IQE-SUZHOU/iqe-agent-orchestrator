"""Event Bus 配置接口：现值合并、校验拦截、热改与重建的分野。

不打真 broker：``MgmtClient`` 换成一个记账的假对象 —— 这些用例要验的是**我们的顺序**
（先加绑定再删旧的、队列参数改动不落盘、重建按即将生效的配置声明），
真 broker 那份留给 ``make ui-check`` 与手工冒烟。

配置文件也用 ``BUS_QUEUES_PATH`` 指到 tmp，绝不写仓库里那份出厂默认值。
"""

from __future__ import annotations

import asyncio
import json
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

from iqe_orchestrator import bus_api
from iqe_orchestrator.app import app
from iqe_orchestrator.broker_mgmt import BrokerError
from iqe_orchestrator.common import bus_config

client = TestClient(app)


class FakeMgmt:
    """记账版管理客户端：返回可造的现值，并把每次写操作按顺序记下来。"""

    #: 类属性（ClassVar：测试里按需覆盖，实例上不存副本）
    queues_payload: ClassVar[list[dict]] = []
    exchanges_payload: ClassVar[list[dict]] = []
    bindings_payload: ClassVar[list[dict]] = []
    consumers_payload: ClassVar[list[dict]] = []
    #: 单队列 GET 的返回：列表接口不给 ``consumer_details``，只有单队列给
    queue_details: ClassVar[dict[str, dict]] = {}
    raise_on_read: ClassVar[BrokerError | None] = None
    #: 让某个写动作失败，用来验「做到一半失败」时配置与 broker 会不会长期不一致
    fail_on: ClassVar[str | None] = None
    #: 类级记账：TestClient 处理一次请求会新建客户端实例，写操作要记在类上才取得到
    writes: ClassVar[list[tuple]] = []

    def __init__(self, *a, **kw) -> None:
        self.vhost = "ci"
        self.base = "http://fake:15672"

    async def queues(self):
        if FakeMgmt.raise_on_read:
            raise FakeMgmt.raise_on_read
        return FakeMgmt.queues_payload

    async def exchanges(self):
        if FakeMgmt.raise_on_read:
            raise FakeMgmt.raise_on_read
        return FakeMgmt.exchanges_payload

    async def bindings(self):
        return FakeMgmt.bindings_payload

    async def consumers(self):
        return FakeMgmt.consumers_payload

    async def queue(self, name):
        if name in FakeMgmt.queue_details:
            return FakeMgmt.queue_details[name]
        for q in FakeMgmt.queues_payload:
            if q.get("name") == name:
                return q
        return {}

    async def queue_bindings(self, name):
        return [b for b in FakeMgmt.bindings_payload if b.get("destination") == name]

    async def add_binding(self, queue, exchange, routing_key):
        if FakeMgmt.fail_on == "add_binding":
            raise BrokerError("other", "HTTP 405 POST /api/bindings（模拟 mgmt 路由不认）")
        FakeMgmt.writes.append(("add", queue, exchange, routing_key))

    async def delete_binding(self, queue, exchange, properties_key):
        FakeMgmt.writes.append(("del", queue, exchange, properties_key))

    async def delete_queue(self, name, *, if_empty=False):
        FakeMgmt.writes.append(("drop", name))

    async def declare_queue(self, name, arguments):
        FakeMgmt.writes.append(("declare", name, arguments))


def _monitor_queue(**over) -> dict:
    args = {
        "x-message-ttl": 3_600_000,
        "x-dead-letter-exchange": "ci.dlx",
        "x-dead-letter-routing-key": "ci.dlq.monitor",
        "x-queue-type": "classic",
    }
    args.update(over.pop("arguments", {}))
    q = {
        "name": "q.agent.monitor",
        "vhost": "ci",
        "state": "running",
        "durable": True,
        "messages": 0,
        "messages_ready": 0,
        "messages_unacknowledged": 0,
        "consumers": 1,
        "memory": 6536,
        "message_stats": {"deliver_get": 3, "ack": 3},
        "arguments": args,
    }
    q.update(over)
    return q


@pytest.fixture
def fake_broker(monkeypatch):
    """装好 8 个 agent 队列 + monitor 的一个消费者，返回假客户端的实例工厂。"""
    FakeMgmt.raise_on_read = None
    FakeMgmt.writes = []
    FakeMgmt.queue_details = {}
    FakeMgmt.fail_on = None
    FakeMgmt.queues_payload = [_monitor_queue()] + [
        {
            "name": f"q.agent.{s}",
            "vhost": "ci",
            "state": "running",
            "messages": 0,
            "consumers": 0,
            "arguments": {},
        }
        for s in ("triage", "reviewer", "remediation", "reproduction", "regression", "ticketing", "reporting")
    ] + [
        {"name": "q.dlq", "vhost": "ci", "state": "running", "messages": 0, "consumers": 1, "arguments": {}}
    ]
    FakeMgmt.exchanges_payload = [
        {"name": "", "type": "direct"},
        {"name": "amq.topic", "type": "topic"},
        {"name": "ci.cmd", "type": "topic"},
        {"name": "ci.result", "type": "topic"},
        {"name": "ci.event", "type": "topic"},
        {"name": "ci.dlx", "type": "topic"},
    ]
    FakeMgmt.bindings_payload = [
        {
            "source": "ci.cmd",
            "destination": "q.agent.monitor",
            "destination_type": "queue",
            "routing_key": "ci.cmd.monitor.#",
            "properties_key": "ci.cmd.monitor.%23",
        },
        {
            "source": "",
            "destination": "q.agent.monitor",
            "destination_type": "queue",
            "routing_key": "q.agent.monitor",
            "properties_key": "q.agent.monitor",
        },
        {
            "source": "ci.dlx",
            "destination": "q.dlq",
            "destination_type": "queue",
            "routing_key": "ci.dlq.#",
            "properties_key": "ci.dlq.%23",
        },
    ]
    FakeMgmt.consumers_payload = [
        {
            "queue": {"name": "q.agent.monitor", "vhost": "ci"},
            "prefetch_count": 7,  # 与配置里的 1 不同：用来证明读的是运行值
            "channel_details": {"user": "ci_agent_monitor"},
        }
    ]
    monkeypatch.setattr(bus_api, "MgmtClient", FakeMgmt)
    return FakeMgmt


@pytest.fixture
def tmp_config(monkeypatch, tmp_path):
    p = tmp_path / "bus-queues.json"
    monkeypatch.setenv("BUS_QUEUES_PATH", str(p))
    bus_config._read.cache_clear()
    yield p
    bus_config._read.cache_clear()


# --------------------------------------------------------------------------- GET /api/bus/topology
def test_topology_reads_live_prefetch_and_account(fake_broker, tmp_config):
    res = client.get("/api/bus/topology")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["vhost"] == "ci"
    monitor = next(a for a in body["agents"] if a["stage"] == "monitor")
    # 消费者报的 prefetch 优先于配置文件里的 1
    assert monitor["prefetch"] == 7
    assert monitor["account"] == "ci_agent_monitor"
    assert monitor["binding_key"] == "ci.cmd.monitor.#"
    assert monitor["message_ttl_ms"] == 3_600_000
    assert monitor["queue_exists"] is True
    # agent 没起来的 stage：消费者数 0，prefetch 退回配置值（页面因此不会缺一行）
    triage = next(a for a in body["agents"] if a["stage"] == "triage")
    assert triage["consumers"] == 0
    assert triage["prefetch"] == 4


def test_topology_backfills_consumer_details(fake_broker, tmp_config):
    """``/api/consumers`` 漏报时（本机实测：空闲通道不上报），仍要读得出谁在消费。

    这是真实联调踩到的：8 个 agent 都在消费，统计接口只返回编排层自己的 3 条，
    页面于是显示「消费者 0 / prefetch=配置值」，看起来就像 PUT 改了没生效。
    队列对象上的 ``consumers`` 计数是准的 → 有计数没明细就补一次单队列 GET。
    """
    FakeMgmt.consumers_payload = []  # 统计口径漏报
    FakeMgmt.queue_details = {
        "q.agent.monitor": {
            "name": "q.agent.monitor",
            "consumers": 1,
            "consumer_details": [
                {"prefetch_count": 7, "channel_details": {"user": "ci_agent_monitor"}},
            ],
        }
    }
    monitor = next(a for a in client.get("/api/bus/topology").json()["agents"] if a["stage"] == "monitor")
    assert monitor["consumers"] == 1
    assert monitor["prefetch"] == 7, "要读运行值，不能退成配置里的 1"
    assert monitor["account"] == "ci_agent_monitor"


def test_topology_shape_matches_frontend_contract(fake_broker, tmp_config):
    """前端 ``BusTopologyResponse`` 的字段一个都不能少（少了页面上就是 undefined）。"""
    body = client.get("/api/bus/topology").json()
    assert len(body["agents"]) == 8
    for a in body["agents"]:
        for key in (
            "stage",
            "queue",
            "exchange",
            "binding_key",
            "prefetch",
            "message_ttl_ms",
            "dlq_exchange",
            "dlq_binding_key",
            "account",
            "http_port",
            "modes",
        ):
            assert key in a, f"{a.get('stage')} 缺字段 {key}"
        assert a["modes"], "modes 不能空，页面卡片要显示这个 agent 管哪些 mode"
    for e in body["exchanges"]:
        assert {"name", "type", "writers", "consumed_by"} <= set(e)
    for q in body["shared_queues"]:
        assert {"name", "bound_to", "binding_key", "ttl_ms", "max_length"} <= set(q)
    assert "rabbitmq-mgmt" in body["source"]


def test_topology_503_when_broker_unreachable(monkeypatch, tmp_config):
    monkeypatch.setattr(bus_api, "MgmtClient", _raising(BrokerError("unreachable", "Connection refused")))
    res = client.get("/api/bus/topology")
    # 「读不到 broker」必须是 503，不能伪装成 200 的空配置
    assert res.status_code == 503
    assert res.json()["detail"].startswith("broker 不可达")


def test_topology_503_names_management_tag(monkeypatch, tmp_config):
    monkeypatch.setattr(
        bus_api, "MgmtClient", _raising(BrokerError("unauthorized", 'HTTP 401 {"reason":"Not management user"}'))
    )
    res = client.get("/api/bus/topology")
    assert res.status_code == 503
    detail = res.json()["detail"]
    assert "management" in detail
    assert "setup_broker" in detail


def _raising(exc: BrokerError):
    class _Down:
        vhost = "ci"
        base = "http://down:15672"

        def __init__(self, *a, **kw) -> None:
            pass

        async def queues(self):
            raise exc

        async def exchanges(self):
            raise exc

        async def bindings(self):
            raise exc

        async def consumers(self):
            raise exc

    return _Down


# --------------------------------------------------------------------------- PUT /api/bus/agents/{stage}
def _body(**over) -> dict:
    base = {
        "queue": "q.agent.monitor",
        "exchange": "ci.cmd",
        "binding_key": "ci.cmd.monitor.#",
        "prefetch": 1,
        "message_ttl_ms": 3_600_000,
        "dlq_exchange": "ci.dlx",
        "dlq_binding_key": "ci.dlq.monitor",
        "account": "ci_agent_monitor",
        "note": "测试",
    }
    base.update(over)
    return base


def test_put_unknown_stage_404(fake_broker, tmp_config):
    res = client.put("/api/bus/agents/nobody", json=_body(prefetch=2))
    assert res.status_code == 404
    assert "monitor" in res.json()["detail"]  # 文案里给出可用的 stage 列表


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("binding_key", "ci.cmd.other.#"),
        ("queue", "q.agent.triage"),
        ("exchange", "ci.event"),
        ("prefetch", 0),
        ("prefetch", 1.5),
        ("prefetch", 99),
        ("message_ttl_ms", 10),
        ("dlq_exchange", "ci.nope"),
        ("dlq_binding_key", "dead.monitor"),
        ("account", "ci_agent_triage"),
    ],
)
def test_put_rejects_with_contract_errors(fake_broker, tmp_config, field, value):
    res = client.put("/api/bus/agents/monitor", json=_body(**{field: value}))
    assert res.status_code == 422, res.text
    body = res.json()
    assert body["detail"] == "配置不合法"
    paths = [e["path"] for e in body["contract_errors"]]
    assert field in paths, f"{field}={value} 应被拦下，实际报错 {paths}"
    # 422 之前不落任何东西：既不写文件也不动 broker
    assert not tmp_config.exists()


def test_put_prefetch_only_writes_config_not_broker(fake_broker, tmp_config):
    res = client.put("/api/bus/agents/monitor", json=_body(prefetch=3))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["changed"] == ["prefetch"]
    assert body["restart_required"] is True
    assert body["requires_queue_recreate"] is False
    assert body["broker_error"] is None
    doc = json.loads(tmp_config.read_text(encoding="utf-8"))
    assert doc["agents"]["monitor"]["prefetch"] == 3
    assert doc["version"], "改完要 bump version，否则无法判断读的是哪一代"


def test_put_queue_arg_change_writes_nothing(fake_broker, tmp_config):
    """改了 TTL 但没带 recreate：一个字段都不写。

    先把 bus-queues.json 改了、broker 上的队列没变，下一次编排层启动 declare_topology
    就会 406 PRECONDITION_FAILED —— 页面保存成功、系统起不来，是最坏的组合。
    """
    res = client.put("/api/bus/agents/monitor", json=_body(message_ttl_ms=7_200_000))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["requires_queue_recreate"] is True
    assert body["applied"] == "pending_recreate"
    assert "recreate=true" in "；".join(body["notes"])
    assert not tmp_config.exists()


def test_direct_call_default_is_real_bool(fake_broker, tmp_config):
    """直接调用端点函数（api_contract_check 就这么干）时，两个 query 默认值必须是真 bool。

    以前写成 ``dry_run: bool = Query(False)``：直接调用拿到的是一个恒真的 Query 实例，
    ``requires_queue_recreate = needs_recreate and not recreate`` 于是被算成 False。
    接口本身没错、TestClient 的测试也全绿，只有「不用重建队列」这句答复是假的。
    """
    res = asyncio.run(bus_api.bus_agent_update("monitor", bus_api.BusAgentPatch(message_ttl_ms=7_200_000)))
    assert res["requires_queue_recreate"] is True
    assert res["applied"] == "pending_recreate"


def test_put_dry_run_is_inert(fake_broker, tmp_config):
    res = client.put("/api/bus/agents/monitor?dry_run=true", json=_body(prefetch=4))
    assert res.status_code == 200
    body = res.json()
    assert body["dry_run"] is True
    assert body["changed"] == ["prefetch"]
    assert not tmp_config.exists()


def test_put_binding_key_rebinds_add_before_delete(fake_broker, tmp_config):
    """先加新绑定再删旧的：反过来会留出「谁都收不到命令」的窗口。"""
    res = client.put("/api/bus/agents/monitor", json=_body(binding_key="ci.cmd.monitor.scan"))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["changed"] == ["binding_key"]
    assert body["restart_required"] is False  # 绑定是热改
    assert body["applied"] == "rebinding"
    # 只操作 monitor 这一条队列
    kinds = [c for c in FakeMgmt.writes if c[0] in ("add", "del")]
    assert kinds[0][0] == "add", "必须先加新绑定"
    assert kinds[-1][0] == "del", "再删旧绑定"
    assert kinds[0][3] == "ci.cmd.monitor.scan"
    assert kinds[-1][3] == "ci.cmd.monitor.%23", "删除要用 broker 给的 properties_key（# 被编码成 %23）"


def test_put_recreate_declares_with_the_new_ttl(fake_broker, tmp_config):
    """?recreate=true 要按**即将生效**的配置声明，而不是文件里那份旧的。"""
    FakeMgmt.queues_payload = [_monitor_queue(messages=12), *_others()]
    res = client.put("/api/bus/agents/monitor?recreate=true", json=_body(message_ttl_ms=7_200_000))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["applied"] == "recreated"
    assert body["requires_queue_recreate"] is False
    assert body["discarded_messages"] == 12, "删队列前要报出会丢几条"
    calls = FakeMgmt.writes
    assert ("drop", "q.agent.monitor") in calls
    declare = next(c for c in calls if c[0] == "declare")
    assert declare[2]["x-message-ttl"] == 7_200_000
    doc = json.loads(tmp_config.read_text(encoding="utf-8"))
    assert doc["agents"]["monitor"]["message_ttl_ms"] == 7_200_000


def test_put_recreate_partial_failure_still_writes_config(fake_broker, tmp_config):
    """重建做到一半失败（补绑定挂了）：配置**必须**跟着 broker 落盘。

    真实联调踩到的顺序：删队列 → 按新参数声明成功 → 补绑定失败（mgmt 405）。
    这时若不写配置文件，「文件里的旧值」与「broker 上的新队列」会长期不一致，
    下一次 ``declare_topology`` 直接撞 406，编排层根本起不来 —— 比少一条绑定严重得多。
    """
    FakeMgmt.fail_on = "add_binding"
    res = client.put("/api/bus/agents/monitor?recreate=true", json=_body(message_ttl_ms=7_200_000))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["applied"] == "broker_error"
    assert "405" in body["broker_error"]
    doc = json.loads(tmp_config.read_text(encoding="utf-8"))
    assert doc["agents"]["monitor"]["message_ttl_ms"] == 7_200_000, "队列已重建，配置就得跟着走"
    notes = "；".join(body["notes"])
    assert "已按新参数重建" in notes and "把绑定补上" in notes, "要直接说清怎么收尾"


def test_put_no_change_is_a_noop(fake_broker, tmp_config):
    res = client.put("/api/bus/agents/monitor", json=_body())
    assert res.status_code == 200
    body = res.json()
    assert body["changed"] == []
    assert body["restart_required"] is False
    assert not tmp_config.exists()


def _others() -> list[dict]:
    return list(FakeMgmt.queues_payload[1:])



# --------------------------------------------------------------------------- GET /api/bus/queues
def test_queues_endpoint_lists_agent_queues_first(fake_broker, tmp_config):
    body = client.get("/api/bus/queues").json()
    names = [i["name"] for i in body["items"]]
    assert names[0] == "q.agent.monitor"
    mon = body["items"][0]
    assert mon["prefetch"] == 7
    assert mon["consumer_users"] == ["ci_agent_monitor"]
    assert {"exchange": "ci.cmd", "routing_key": "ci.cmd.monitor.#"} in mon["bindings"]
    assert mon["deliver"] == 3 and mon["ack"] == 3


# --------------------------------------------------------------------------- GET /api/bus/changes
def test_changes_degrades_without_db(fake_broker, tmp_config):
    """RT.db 为 None（没连 PG）时不炸，返回空列表并说明原因。"""
    body = client.get("/api/bus/changes").json()
    assert body["items"] == []
    assert body["storage"] == "none"
