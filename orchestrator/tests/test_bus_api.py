"""Event Bus 配置接口：mode 级拓扑现值、冻结边界拦截、热改与重建的分野。

不打真 broker：``MgmtClient`` 换成一个记账的假对象 —— 这些用例要验的是**我们的顺序**
（队列声明参数在没带 ``?recreate=true`` 时一个字段都不落盘；重建时先删旧队列、再按
**即将生效**的配置声明、最后补精确绑定；跨团队合同字段 queue/exchange/binding_key/account
冻结在页面上改不动，动了要么 422 要么按现值静默收下），
真 broker 那份留给 ``make ui-check`` 与手工冒烟。

拓扑口径见 ``docs/architecture/12``：**一个 mode = 一条命令队列 + 一条回程队列 + 一个账号**
（``q.agent.<stage>.<mode>`` / ``q.reply.<stage>.<mode>`` / ``ci_agent_<stage>_<mode>``），
绑定键一律 4 段精确到 mode，不再有 ``#`` 通配；``q.agent.<stage>`` 那种 stage 级队列是
拆分前的旧形状，本文件不再出现。broker 上共 39 条：12 收 + 12 发 + 12 配置 + ``q.dlq`` + 2 条审计镜像。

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

    async def add_binding(self, queue, exchange, routing_key):
        if FakeMgmt.fail_on == "add_binding":
            raise BrokerError("other", "HTTP 405 POST /api/bindings（模拟 mgmt 路由不认）")
        FakeMgmt.writes.append(("add", queue, exchange, routing_key))

    async def delete_queue(self, name, *, if_empty=False):
        if FakeMgmt.fail_on == "delete_queue_not_found":
            raise BrokerError(
                "not_found", "HTTP 404 DELETE /api/queues/ci/<name>（队列本来就不存在）"
            )
        FakeMgmt.writes.append(("drop", name))

    async def declare_queue(self, name, arguments):
        if FakeMgmt.fail_on == "declare_queue":
            raise BrokerError(
                "conflict",
                "HTTP 406 PUT /api/queues/ci/<name> PRECONDITION_FAILED（模拟队列参数冲突）",
                status=406,
            )
        FakeMgmt.writes.append(("declare", name, arguments))


def _mode_queue(name: str, **over) -> dict:
    """按队列名造一条 broker 队列对象：``q.agent.<stage>.<mode>`` / ``q.reply.<stage>.<mode>``。

    死信路由键精确到 mode（``ci.dlq.<stage>.<mode>``）——q.dlq 绑的是 ``ci.dlq.#``，
    少一段 mode 台账就认不出是哪个 mode 出的事（docs/architecture/12 §3.3）。
    """
    prefix = "q.agent." if name.startswith("q.agent.") else "q.reply."
    mode_key = name[len(prefix) :]
    args = {
        "x-message-ttl": 3_600_000,
        "x-dead-letter-exchange": "ci.dlx",
        "x-dead-letter-routing-key": f"ci.dlq.{mode_key}",
        "x-queue-type": "classic",
    }
    args.update(over.pop("arguments", {}))
    q = {
        "name": name,
        "vhost": "ci",
        "state": "running",
        "durable": True,
        "messages": 0,
        "messages_ready": 0,
        "messages_unacknowledged": 0,
        "consumers": 0,
        "memory": 6536,
        "message_stats": {"deliver_get": 3, "ack": 3},
        "arguments": args,
    }
    q.update(over)
    return q


@pytest.fixture
def fake_broker(monkeypatch):
    """装好新拓扑的 39 条队列（12 cmd + 12 reply + 12 cfg + q.dlq + 2 审计）与 monitor.scan 的一个消费者。

    队列名 / 绑定键都从 ``bus_config.modes()`` 取 —— 工厂只负责 broker 形状，
    名字对不对是数据文件的事，断言里两边都会撞上。
    """
    FakeMgmt.raise_on_read = None
    FakeMgmt.writes = []
    FakeMgmt.queue_details = {}
    FakeMgmt.fail_on = None
    queues: list[dict] = []
    for mode_key in bus_config.mode_keys():
        cfg = bus_config.mode(mode_key)
        queues.append(
            _mode_queue(cfg["cmd_queue"], consumers=1 if mode_key == "monitor.scan" else 0)
        )
        queues.append(_mode_queue(cfg["reply_queue"]))
        queues.append(_mode_queue(cfg["cfg_queue"]))
    queues += [
        {
            "name": "q.dlq",
            "vhost": "ci",
            "state": "running",
            "messages": 0,
            "consumers": 1,
            "arguments": {"x-message-ttl": 3_600_000},
        },
        {
            "name": "q.audit.results",
            "vhost": "ci",
            "state": "running",
            "messages": 0,
            "consumers": 0,
            "arguments": {"x-message-ttl": 604_800_000, "x-max-length": 50000},
        },
        {
            "name": "q.audit.events",
            "vhost": "ci",
            "state": "running",
            "messages": 0,
            "consumers": 0,
            "arguments": {"x-message-ttl": 2_592_000_000, "x-max-length": 50000},
        },
    ]
    FakeMgmt.queues_payload = queues
    FakeMgmt.exchanges_payload = [
        {"name": "", "type": "direct"},
        {"name": "amq.topic", "type": "topic"},
        {"name": "ci.cmd", "type": "topic"},
        {"name": "ci.result", "type": "topic"},
        {"name": "ci.event", "type": "topic"},
        {"name": "ci.dlx", "type": "topic"},
    ]
    FakeMgmt.bindings_payload = [
        # 命令队列只绑 4 段精确键，没有 ci.cmd.<stage>.# 这种通配（拆分的第一层强制）
        {
            "source": "ci.cmd",
            "destination": "q.agent.monitor.scan",
            "destination_type": "queue",
            "routing_key": "ci.cmd.monitor.scan",
            "properties_key": "ci.cmd.monitor.scan",
        },
        {
            "source": "ci.result",
            "destination": "q.reply.monitor.scan",
            "destination_type": "queue",
            "routing_key": "ci.result.monitor.scan",
            "properties_key": "ci.result.monitor.scan",
        },
        {
            "source": "",
            "destination": "q.agent.monitor.scan",
            "destination_type": "queue",
            "routing_key": "q.agent.monitor.scan",
            "properties_key": "q.agent.monitor.scan",
        },
        # q.dlq 保留 ci.dlq.# 通配绑定：12 条 mode 的死信都落到同一口井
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
            "queue": {"name": "q.agent.monitor.scan", "vhost": "ci"},
            "prefetch_count": 7,  # 与配置里的 1 不同：用来证明读的是运行值
            "channel_details": {"user": "ci_agent_monitor_scan"},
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
    # 一行 = 一个 mode：按 mode_key 取行，不再按 stage
    monitor = next(a for a in body["agents"] if a["mode_key"] == "monitor.scan")
    # 消费者报的 prefetch 优先于配置文件里的 1
    assert monitor["prefetch"] == 7
    assert monitor["account"] == "ci_agent_monitor_scan"
    assert monitor["queue"] == "q.agent.monitor.scan"
    assert monitor["reply_queue"] == "q.reply.monitor.scan"
    assert monitor["binding_key"] == "ci.cmd.monitor.scan"
    assert monitor["reply_binding_key"] == "ci.result.monitor.scan"
    assert monitor["message_ttl_ms"] == 3_600_000
    assert monitor["dlq_binding_key"] == "ci.dlq.monitor.scan"
    assert monitor["queue_exists"] is True
    assert monitor["reply_queue_exists"] is True
    assert body["queues_missing"] == []
    # agent 没起来的 mode：消费者数 0，prefetch / account 退回配置值（页面因此不会缺一行）
    triage = next(a for a in body["agents"] if a["mode_key"] == "triage.classify")
    assert triage["consumers"] == 0
    assert triage["prefetch"] == 4
    assert triage["account"] == "ci_agent_triage_classify"
    assert triage["binding_key"] == "ci.cmd.triage.classify"
    assert triage["reply_binding_key"] == "ci.result.triage.classify"


def test_topology_backfills_consumer_details(fake_broker, tmp_config):
    """``/api/consumers`` 漏报时（本机实测：空闲通道不上报），仍要读得出谁在消费。

    这是真实联调踩到的：agent 都在消费，统计接口只返回编排层自己的几条，
    页面于是显示「消费者 0 / prefetch=配置值」，看起来就像 PUT 改了没生效。
    队列对象上的 ``consumers`` 计数是准的 → 有计数没明细就补一次单队列 GET。
    """
    FakeMgmt.consumers_payload = []  # 统计口径漏报
    FakeMgmt.queue_details = {
        "q.agent.monitor.scan": {
            "name": "q.agent.monitor.scan",
            "consumers": 1,
            "consumer_details": [
                {"prefetch_count": 7, "channel_details": {"user": "ci_agent_monitor_scan"}},
            ],
        }
    }
    monitor = next(
        a
        for a in client.get("/api/bus/topology").json()["agents"]
        if a["mode_key"] == "monitor.scan"
    )
    assert monitor["consumers"] == 1
    assert monitor["prefetch"] == 7, "要读运行值，不能退成配置里的 1"
    assert monitor["account"] == "ci_agent_monitor_scan"


def test_topology_shape_matches_frontend_contract(fake_broker, tmp_config):
    """前端 ``BusTopologyResponse`` 的字段一个都不能少（少了页面上就是 undefined）。

    拆分后一行 = 一个 mode：12 行、``mode_key`` 唯一、``modes == [mode_key]``，
    ``all_modes`` 回的是该 stage 的全部 mode（页面画 stage 分组还要用它）。
    """
    body = client.get("/api/bus/topology").json()
    rows = body["agents"]
    assert len(rows) == 12, "一个 mode 一行：12 个 mode 就是 12 行"
    assert {r["mode_key"] for r in rows} == set(bus_config.mode_keys())
    for a in rows:
        for key in (
            "stage",
            "mode",
            "mode_key",
            "queue",
            "cmd_queue",
            "reply_queue",
            "exchange",
            "reply_exchange",
            "binding_key",
            "reply_binding_key",
            "prefetch",
            "message_ttl_ms",
            "dlq_exchange",
            "dlq_binding_key",
            "account",
            "http_port",
            "modes",
            "all_modes",
            # —— 附加字段：页面排障在用 ——
            "queue_exists",
            "reply_queue_exists",
            "state",
            "messages",
            "messages_unacknowledged",
            "consumers",
            "binding_keys",
            "reply_messages",
            "reply_consumers",
        ):
            assert key in a, f"{a.get('mode_key')} 缺字段 {key}"
        assert a["modes"] == [a["mode_key"]], "拆分后一行就是一个 mode"
        # 全名口径（stage.mode）：与 modes=[mode_key] 一致，页面按族分组才不撞名
        assert sorted(a["all_modes"]) == sorted(
            mk for mk in bus_config.mode_keys() if mk.startswith(f"{a['stage']}.")
        ), "all_modes 要回该 stage 全部 mode 的 stage.mode 全名"
        assert a["dlq_binding_key"] == f"ci.dlq.{a['mode_key']}"
        assert "#" not in " ".join(a["binding_keys"]), "命令队列上不该再有通配绑定（D3）"
    for e in body["exchanges"]:
        assert {"name", "type", "writers", "consumed_by"} <= set(e)
    for q in body["shared_queues"]:
        assert {"name", "bound_to", "binding_key", "ttl_ms", "max_length"} <= set(q)
    assert {q["name"] for q in body["shared_queues"]} == {
        "q.dlq",
        "q.audit.results",
        "q.audit.events",
    }
    assert "rabbitmq-mgmt" in body["source"]
    assert body["envelope_ttl_ms"] == 900_000


def test_topology_503_when_broker_unreachable(monkeypatch, tmp_config):
    monkeypatch.setattr(
        bus_api, "MgmtClient", _raising(BrokerError("unreachable", "Connection refused"))
    )
    res = client.get("/api/bus/topology")
    # 「读不到 broker」必须是 503，不能伪装成 200 的空配置
    assert res.status_code == 503
    assert res.json()["detail"].startswith("broker 不可达")


def test_topology_503_names_management_tag(monkeypatch, tmp_config):
    monkeypatch.setattr(
        bus_api,
        "MgmtClient",
        _raising(BrokerError("unauthorized", 'HTTP 401 {"reason":"Not management user"}')),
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


# --------------------------------------------------------------------------- PUT /api/bus/agents/{stage|mode}
def _body(mode_key: str = "monitor.scan", **over) -> dict:
    """按 mode 现值造「前端整表单回填」的请求体（含四个冻结字段），over 覆盖要改的字段。"""
    cfg = bus_config.mode(mode_key)
    base = {
        "queue": cfg["cmd_queue"],
        "exchange": cfg["cmd_exchange"],
        "binding_key": cfg["cmd_binding_key"],
        "prefetch": cfg["prefetch"],
        "message_ttl_ms": cfg["message_ttl_ms"],
        "dlq_exchange": cfg["dlq_exchange"],
        "dlq_binding_key": cfg["dlq_binding_key"],
        "account": cfg["account"],
        "note": "测试",
    }
    base.update(over)
    return base


def _stage_body(stage: str, **over) -> dict:
    """stage 级批量表单：死信路由键按 mode 各不相同，表单里不能带（见 422 用例）。"""
    first_mode = f"{stage}.{bus_config.stage_modes(stage)[0]}"
    base = _body(first_mode)
    base.pop("dlq_binding_key")
    base.update(over)
    return base


def test_put_unknown_key_404_lists_stages_and_modes(fake_broker, tmp_config):
    res = client.put("/api/bus/agents/nobody", json=_body(prefetch=2))
    assert res.status_code == 404
    detail = res.json()["detail"]
    # 文案要同时给出 stage 与 mode 两份清单（key 现在两种写法都收）
    assert "monitor" in detail
    assert "monitor.scan" in detail
    assert "reviewer.gate2" in detail


@pytest.mark.parametrize(
    ("field", "value"),
    [
        # —— 冻结字段：不属于这条 key 那一族现值的，一律 422 ——
        ("binding_key", "ci.cmd.other.#"),  # 拆分前的通配键
        ("binding_key", "ci.cmd.monitor"),  # 少一段 mode 的 stage 级旧键
        ("queue", "q.agent.triage"),  # stage 级旧队列名
        ("exchange", "ci.event"),
        ("account", "ci_agent_triage"),  # stage 级旧账号
        # —— 数值与死信校验 ——
        ("prefetch", 0),
        ("prefetch", 1.5),
        ("prefetch", 99),
        ("message_ttl_ms", 10),
        ("dlq_exchange", "ci.nope"),
        ("dlq_binding_key", "ci.dlq.monitor"),  # 少 mode 段：台账认不出是哪个 mode
    ],
)
def test_put_rejects_with_contract_errors(fake_broker, tmp_config, field, value):
    res = client.put("/api/bus/agents/monitor.scan", json=_body("monitor.scan", **{field: value}))
    assert res.status_code == 422, res.text
    body = res.json()
    assert body["detail"] == "配置不合法"
    paths = [e["path"] for e in body["contract_errors"]]
    assert field in paths, f"{field}={value} 应被拦下，实际报错 {paths}"
    # 422 之前不落任何东西：既不写文件也不动 broker
    assert not tmp_config.exists()
    assert FakeMgmt.writes == []


def test_put_frozen_fields_name_the_contract_in_error(fake_broker, tmp_config):
    """队列名 / 绑定键 / 账号 = 跨团队合同本身，改它们的 422 要说清去路（评审 + setup_broker）。

    旧用例「改 binding_key → 先加新绑定再删旧绑定」随拆分作废：
    命令队列只绑自己那一个精确键是 L1 强制层，页面上能改就等于把它变回软约束。
    """
    res = client.put(
        "/api/bus/agents/reviewer.gate2",
        json=_body("reviewer.gate2", binding_key="ci.cmd.reviewer.#"),
    )
    assert res.status_code == 422, res.text
    errs = {e["path"]: e["message"] for e in res.json()["contract_errors"]}
    assert "binding_key" in errs
    msg = errs["binding_key"]
    assert "不是页面可改字段" in msg
    assert "合同" in msg, "要点名这是跨团队交付合同"
    assert "setup_broker" in msg
    assert FakeMgmt.writes == []
    assert not tmp_config.exists()


def test_put_frozen_field_current_value_is_accepted_but_not_written(fake_broker, tmp_config):
    """还没跟进拆分的前端会把整张表单原样发回：冻结字段回显**本族现值** → 收下不报错，但不写。

    现值判定只看这条 key 自己那一族（``_frozen_diff`` 的 universe = 同 stage 的 mode），
    本条的回显值一定在里面，所以合法表单提交不会因为冻结字段而 422。
    """
    res = client.put("/api/bus/agents/monitor.scan", json=_body("monitor.scan", prefetch=5))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["changed"] == ["prefetch"], "冻结字段即使出现在表单里也不进 changed"
    doc = json.loads(tmp_config.read_text(encoding="utf-8"))
    mode_cfg = doc["modes"]["monitor.scan"]
    assert mode_cfg["prefetch"] == 5
    assert mode_cfg["cmd_queue"] == "q.agent.monitor.scan", "队列名不能被表单顺手改掉"
    assert mode_cfg["cmd_binding_key"] == "ci.cmd.monitor.scan"
    assert mode_cfg["account"] == "ci_agent_monitor_scan"


def test_put_rejects_frozen_value_borrowed_from_another_stage(fake_broker, tmp_config):
    """把别的 stage 的现值发给这条边界 → 422，不能被当成"回填值"咽下去。

    拆分前一个 stage 一条队列，前端不会串；拆分后 12 条边界同时出现在页面上，
    "行搞错了"是真实故障模式：发对了 URL、值来自另一行。它在 12 条现值里"存在"，
    但不属于这条 key —— 静默收下就等于告诉操作者"改好了"，而什么都没发生。
    """
    res = client.put(
        "/api/bus/agents/monitor.scan", json=_body("monitor.scan", queue="q.agent.reviewer.gate2")
    )
    assert res.status_code == 422, res.text
    errs = {e["path"]: e["message"] for e in res.json()["contract_errors"]}
    assert "queue" in errs
    assert "q.agent.monitor.scan" in errs["queue"], "要报出这条边界自己的现值，别让人去猜"
    assert FakeMgmt.writes == []
    assert not tmp_config.exists()


def test_put_stage_dlq_binding_key_422(fake_broker, tmp_config):
    """dlq 绑定键带 mode 段，12 条各不相同：stage 级整族下发本身就是歧义的，必须逐 mode 改。"""
    res = client.put(
        "/api/bus/agents/reviewer",
        json=_stage_body("reviewer", prefetch=4, dlq_binding_key="ci.dlq.reviewer.gate2"),
    )
    assert res.status_code == 422, res.text
    errs = {e["path"]: e["message"] for e in res.json()["contract_errors"]}
    assert "dlq_binding_key" in errs
    assert "整族" in errs["dlq_binding_key"]
    assert "reviewer.gate1" in errs["dlq_binding_key"], "要给出可抄的完整 mode URL"
    assert not tmp_config.exists()
    assert FakeMgmt.writes == []


def test_put_mode_key_writes_only_that_mode(fake_broker, tmp_config):
    """路径写完整 mode：只动这一格，同 stage 的兄弟 mode 不跟着变。"""
    res = client.put("/api/bus/agents/monitor.scan", json=_body("monitor.scan", prefetch=3))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["key"] == "monitor.scan"
    assert body["stage"] == "monitor"
    assert body["mode"] == "scan"
    assert body["targets"] == ["monitor.scan"], "targets 是 mode_key 列表"
    assert body["changed"] == ["prefetch"]
    assert body["restart_required"] is True
    assert body["requires_queue_recreate"] is False
    assert body["broker_error"] is None
    assert FakeMgmt.writes == [], "prefetch 是消费者侧参数，broker 上不用动"
    doc = json.loads(tmp_config.read_text(encoding="utf-8"))
    assert doc["modes"]["monitor.scan"]["prefetch"] == 3
    assert doc["version"], "改完要 bump version，否则无法判断读的是哪一代"


def test_put_stage_key_updates_every_mode_of_stage(fake_broker, tmp_config):
    """路径写 stage：一次改这个 stage 的全部 mode，且 stage 默认值与 modes 表要一起落。

    modes 表是运行时权威 —— 只写 agents 默认值不会生效，这是拆分后新增的坑。
    """
    res = client.put("/api/bus/agents/reviewer", json=_stage_body("reviewer", prefetch=6))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["key"] == "reviewer"
    assert body["stage"] == "reviewer"
    assert body["mode"] is None
    assert body["targets"] == ["reviewer.gate1", "reviewer.gate2", "reviewer.gate3"]
    doc = json.loads(tmp_config.read_text(encoding="utf-8"))
    assert doc["agents"]["reviewer"]["prefetch"] == 6
    for mk in ("reviewer.gate1", "reviewer.gate2", "reviewer.gate3"):
        assert doc["modes"][mk]["prefetch"] == 6, f"{mk} 没跟着 stage 默认值走"


def test_put_stage_key_skips_modes_already_at_target(fake_broker, tmp_config):
    """整族下发时值已经对的 mode 不进 targets（回执要诚实：它没被动过）。"""
    tmp_config.write_text(
        json.dumps({"modes": {"reviewer.gate2": {"prefetch": 6}}}, ensure_ascii=False),
        encoding="utf-8",
    )
    res = client.put("/api/bus/agents/reviewer", json=_stage_body("reviewer", prefetch=6))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["targets"] == ["reviewer.gate1", "reviewer.gate3"]
    notes = "；".join(body["notes"])
    assert "已是目标值" in notes and "reviewer.gate2" in notes


def test_put_queue_arg_change_writes_nothing(fake_broker, tmp_config):
    """改了 TTL 但没带 recreate：一个字段都不写。

    先把 bus-queues.json 改了、broker 上的队列没变，下一次编排层启动 declare_topology
    就会 406 PRECONDITION_FAILED —— 页面保存成功、系统起不来，是最坏的组合。
    """
    res = client.put(
        "/api/bus/agents/monitor.scan", json=_body("monitor.scan", message_ttl_ms=7_200_000)
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["requires_queue_recreate"] is True
    assert body["applied"] == "pending_recreate"
    assert "recreate=true" in "；".join(body["notes"])
    assert not tmp_config.exists()
    assert FakeMgmt.writes == []


def test_direct_call_default_is_real_bool(fake_broker, tmp_config):
    """直接调用端点函数（api_contract_check 就这么干）时，两个 query 默认值必须是真 bool。

    以前写成 ``dry_run: bool = Query(False)``：直接调用拿到的是一个恒真的 Query 实例，
    ``requires_queue_recreate = needs_recreate and not recreate`` 于是被算成 False。
    接口本身没错、TestClient 的测试也全绿，只有「不用重建队列」这句答复是假的。
    """
    res = asyncio.run(
        bus_api.bus_agent_update("monitor.scan", bus_api.BusAgentPatch(message_ttl_ms=7_200_000))
    )
    assert res["requires_queue_recreate"] is True
    assert res["applied"] == "pending_recreate"
    assert res["targets"] == ["monitor.scan"]


def test_put_dry_run_is_inert(fake_broker, tmp_config):
    res = client.put(
        "/api/bus/agents/monitor.scan?dry_run=true", json=_body("monitor.scan", prefetch=4)
    )
    assert res.status_code == 200
    body = res.json()
    assert body["dry_run"] is True
    assert body["applied"] == "dry_run"
    assert body["changed"] == ["prefetch"]
    assert body["targets"] == ["monitor.scan"]
    assert not tmp_config.exists()
    assert FakeMgmt.writes == []

    # 队列声明参数的 dry_run 要提前报出「要重建收+回两条、会丢几条」
    res = client.put(
        "/api/bus/agents/monitor.scan?dry_run=true",
        json=_body("monitor.scan", message_ttl_ms=600_000),
    )
    body = res.json()
    assert body["applied"] == "dry_run"
    notes = "；".join(body["notes"])
    assert "recreate=true" in notes
    assert "收 + 回两条一起重建" in notes
    assert not tmp_config.exists()
    assert FakeMgmt.writes == []


def test_put_recreate_declares_with_the_new_ttl(fake_broker, tmp_config):
    """?recreate=true 要按**即将生效**的配置声明，且收 + 回两条一起重建、绑定精确恢复。"""
    for q in FakeMgmt.queues_payload:
        if q["name"] == "q.agent.monitor.scan":
            q["messages"] = 12
        if q["name"] == "q.reply.monitor.scan":
            q["messages"] = 3
    res = client.put(
        "/api/bus/agents/monitor.scan?recreate=true",
        json=_body("monitor.scan", message_ttl_ms=7_200_000),
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["applied"] == "recreated"
    assert body["requires_queue_recreate"] is False
    assert body["discarded_messages"] == 15, "删队列前要报出会丢几条（收 12 + 回 3）"
    calls = FakeMgmt.writes
    # 每条队列：先删、再按新参数声明、最后补精确绑定
    i = calls.index(("drop", "q.agent.monitor.scan"))
    assert calls[i + 1][0] == "declare" and calls[i + 1][1] == "q.agent.monitor.scan"
    assert calls[i + 1][2] == {
        "x-message-ttl": 7_200_000,
        "x-dead-letter-exchange": "ci.dlx",
        "x-dead-letter-routing-key": "ci.dlq.monitor.scan",
    }, "声明必须用即将生效的新 TTL，而不是文件里那份旧的"
    assert calls[i + 2] == ("add", "q.agent.monitor.scan", "ci.cmd", "ci.cmd.monitor.scan")
    j = calls.index(("drop", "q.reply.monitor.scan"))
    assert (
        calls[j + 1][0] == "declare" and calls[j + 1][2]["x-message-ttl"] == 7_200_000
    ), "回程队列参数与命令队列同源"
    assert calls[j + 2] == ("add", "q.reply.monitor.scan", "ci.result", "ci.result.monitor.scan")
    # 别的 mode 的队列一条都不能被动
    assert {c[1] for c in calls} == {"q.agent.monitor.scan", "q.reply.monitor.scan"}
    doc = json.loads(tmp_config.read_text(encoding="utf-8"))
    assert doc["modes"]["monitor.scan"]["message_ttl_ms"] == 7_200_000


def test_put_recreate_tolerates_missing_queue(fake_broker, tmp_config):
    """``_delete_queue_quiet``：队列本来就不存在（手工删过 / 第一次建）不算失败。"""
    FakeMgmt.fail_on = "delete_queue_not_found"
    res = client.put(
        "/api/bus/agents/monitor.scan?recreate=true",
        json=_body("monitor.scan", message_ttl_ms=600_000),
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["applied"] == "recreated"
    assert ("drop", "q.agent.monitor.scan") not in FakeMgmt.writes
    declare = next(c for c in FakeMgmt.writes if c[0] == "declare")
    assert declare[2]["x-message-ttl"] == 600_000


def test_put_recreate_partial_failure_returns_broker_error_200(fake_broker, tmp_config):
    """重建做到一半失败（补绑定 405，kind=other）：回执 200 + applied=broker_error，**配置照样落盘**。

    这条测的是「谁负责保持一致」：队列一旦按新参数重建，broker 现值就改了，
    配置文件必须跟着走 —— 不然下一次启动 ``declare_topology`` 拿旧 TTL 去声明新队列，
    撞 406 PRECONDITION_FAILED，编排层直接起不来（实测踩过：补绑定 405 之后重启失败）。
    少一条绑定的后果是消息进不去那条队列，能看到；配置与 broker 长期不一致的后果是
    整个服务起不来，而且报错点离原因很远。所以这里宁可留一条"已落盘但未收尾"的状态，
    并在 notes 里点名要人工补绑定。
    """
    FakeMgmt.fail_on = "add_binding"
    res = client.put(
        "/api/bus/agents/monitor.scan?recreate=true",
        json=_body("monitor.scan", message_ttl_ms=7_200_000),
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["applied"] == "broker_error"
    assert "405" in body["broker_error"]
    assert FakeMgmt.writes[0] == ("drop", "q.agent.monitor.scan")
    assert FakeMgmt.writes[1][0] == "declare", "删与声明已经发生，挂在补绑定"
    assert tmp_config.exists(), "队列已重建 → 配置必须落盘，否则下次启动撞 406"
    saved = json.loads(tmp_config.read_text(encoding="utf-8"))
    assert saved["modes"]["monitor.scan"]["message_ttl_ms"] == 7_200_000
    assert "配置文件已同步写入" in "；".join(body["notes"])
    assert "补回来" in "；".join(body["notes"]), "要当场告诉操作者还欠一步收尾"


def test_put_recreate_declare_conflict_returns_409(fake_broker, tmp_config):
    """声明撞 406 PRECONDITION_FAILED（kind=conflict）→ 409，配置同样不落盘。"""
    FakeMgmt.fail_on = "declare_queue"
    res = client.put(
        "/api/bus/agents/monitor.scan?recreate=true",
        json=_body("monitor.scan", message_ttl_ms=7_200_000),
    )
    assert res.status_code == 409, res.text
    detail = res.json()["detail"]
    assert "冲突" in detail and "406" in detail
    assert not tmp_config.exists()
    assert all(c[0] != "declare" for c in FakeMgmt.writes)


def test_put_no_change_is_a_noop(fake_broker, tmp_config):
    """整表单原样回显（含四个冻结字段的现值）：不改任何东西。"""
    res = client.put("/api/bus/agents/monitor.scan", json=_body("monitor.scan"))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["changed"] == []
    assert body["restart_required"] is False
    assert "没有字段变化" in "；".join(body["notes"])
    assert not tmp_config.exists()
    assert FakeMgmt.writes == []


# --------------------------------------------------------------------------- GET /api/bus/queues
def test_queues_endpoint_covers_39_queues(fake_broker, tmp_config):
    """运行状态页要能看全 39 条（对外 37 + 审计镜像 2），agent 队列排最前。"""
    body = client.get("/api/bus/queues").json()
    names = [i["name"] for i in body["items"]]
    assert len(names) == 39
    assert set(names) == set(bus_config.all_queue_names())
    assert names[0] == "q.agent.monitor.scan"
    assert names[:12] == sorted(names[:12]) and all(n.startswith("q.agent.") for n in names[:12])
    mon = body["items"][0]
    assert mon["prefetch"] == 7
    assert mon["consumer_users"] == ["ci_agent_monitor_scan"]
    assert {"exchange": "ci.cmd", "routing_key": "ci.cmd.monitor.scan"} in mon["bindings"]
    assert mon["deliver"] == 3 and mon["ack"] == 3

    # prefix 过滤：q.reply. 恰是 12 条回程
    reply = client.get("/api/bus/queues", params={"prefix": "q.reply."}).json()
    assert len(reply["items"]) == 12
    assert all(i["name"].startswith("q.reply.") for i in reply["items"])


# --------------------------------------------------------------------------- GET /api/bus/changes
def test_changes_degrades_without_db(fake_broker, tmp_config):
    """RT.db 为 None（没连 PG）时不炸，返回空列表并说明原因。"""
    body = client.get("/api/bus/changes").json()
    assert body["items"] == []
    assert body["storage"] == "none"
