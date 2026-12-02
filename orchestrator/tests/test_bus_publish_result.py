"""回传发布 ``Bus.publish_result`` 与交换机解析（拆分后最容易悄悄断的两处）。

现网第一次跑端到端时，agent 把剧本跑完了、日志也打了 ``monitor_scan``，编排层那边却
一路 ``timeout``：``Bus.publish`` 里对交换机做了**非被动**声明，而 agent 账号按 L2 权限
矩阵故意没有 ``ci.result`` 的 ``configure`` 权限 —— broker 直接
``ACCESS_REFUSED - configure access to exchange 'ci.result'``，异常又被 aio-pika 的
consumer 回调吞成一段截断的 channel 关闭栈，日志里连权限两个字都看不见。
修法是交换机在 ``connect()`` 就**被动**解析好（passive declare 不查 configure 权限），
发布路径不再声明拓扑：拓扑归编排层拥有。

另一个容易踩的点是 header：``idempotency_key`` / ``attempt`` 是**命令**信封的东西，
即使 result 信封里恰好也带着同名字段（``make_result`` 会抄一份），取值仍以命令为准。

这类故障的共性：**发送侧不报错，接收侧一直等**。所以这里用假 channel/bus 把
「交换机怎么来的、发到哪个交换机、路由键、header」逐字钉住，不连 broker。
"""

from __future__ import annotations

import asyncio
from typing import Any, ClassVar

import pytest

from iqe_orchestrator.common import bus as bus_mod
from iqe_orchestrator.common.bus_config import BusConfigError
from iqe_orchestrator.common.envelope import make_command, make_result


class RecordingBus(bus_mod.Bus):
    """只记账的 Bus：``publish`` 不发网络，把参数原样留下。"""

    calls: ClassVar[list[dict[str, Any]]] = []

    def __init__(self) -> None:  # 不需要真连接
        super().__init__(conn=None, channel=None, exchanges={})  # type: ignore[arg-type]

    async def publish(
        self,
        exchange: str,
        routing_key: str,
        body: dict,
        *,
        message_id: str | None = None,
        correlation_id: str | None = None,
        headers: dict | None = None,
        priority: int | None = None,
        mandatory: bool = True,
    ) -> Any:
        RecordingBus.calls.append(
            {
                "exchange": exchange,
                "routing_key": routing_key,
                "body": body,
                "message_id": message_id,
                "correlation_id": correlation_id,
                "headers": headers or {},
                "mandatory": mandatory,
            }
        )
        return "acked"


def command(stage: str = "monitor", mode: str = "scan") -> dict:
    return make_command(
        stage=stage,
        action=mode,
        payload={"mode": mode, "input": {"lookback": "24h"}},
        subtask_id="case-1",
        run_id="run-1",
        step_id="scan",
        attempt=1,
        scenario_hint="default",
    )


@pytest.fixture(autouse=True)
def _reset() -> None:
    RecordingBus.calls = []


def test_result_headers_come_from_command_envelope() -> None:
    """幂等键与 attempt 归命令信封：result 里那份（``make_result`` 抄的）不算数。"""
    cmd = command()
    result = make_result(command=cmd, status="ok", output={"cases": []})
    # 故意污染 result 上的同名字段：真实事故里出问题的就是「两份不一致」时的取值来源。
    result["idempotency_key"] = "case-9:bogus:9"
    result["attempt"] = 9
    bus = RecordingBus()

    async def go() -> None:
        await bus.publish_result(cmd, result)

    asyncio.run(go())
    assert len(RecordingBus.calls) == 1
    sent = RecordingBus.calls[0]
    assert sent["headers"]["idempotency_key"] == cmd["idempotency_key"]
    assert sent["headers"]["attempt"] == cmd["attempt"]
    assert sent["headers"]["subtask_id"] == "case-1"


def test_result_headers_survive_envelope_without_idempotency_fields() -> None:
    """手工拼的 result（没有幂等字段）也要带上正确的 header，不许 KeyError。"""
    cmd = command()
    result = make_result(command=cmd, status="ok", output={})
    for key in ("idempotency_key", "attempt", "step_id"):
        result.pop(key, None)
    bus = RecordingBus()

    asyncio.run(bus.publish_result(cmd, result))
    sent = RecordingBus.calls[0]
    assert sent["headers"]["idempotency_key"] == cmd["idempotency_key"]
    assert sent["headers"]["attempt"] == 1


def test_result_routing_key_and_reply_queue_exact_to_mode() -> None:
    bus = RecordingBus()
    cmd = command("reviewer", "gate2")

    asyncio.run(bus.publish_result(cmd, make_result(command=cmd, status="ok", output={})))
    sent = RecordingBus.calls[0]
    assert sent["exchange"] == "ci.result"
    assert sent["routing_key"] == "ci.result.reviewer.gate2"
    assert sent["headers"]["reply_queue"] == "q.reply.reviewer.gate2"
    assert sent["mandatory"] is True  # 回程也要 L1：投错 mode 要有回音，不能静静消失


def test_unknown_mode_refuses_instead_of_falling_back_to_stage_key() -> None:
    """mode 认不出时绝不能退回 ``ci.result.<stage>``：那条键在 broker 上没有任何队列。"""
    bus = RecordingBus()
    cmd = command("reviewer", "gate9")

    with pytest.raises(BusConfigError):
        asyncio.run(bus.publish_result(cmd, make_result(command=cmd, status="ok", output={})))
    assert RecordingBus.calls == []


# --------------------------------------------------------------------------- 交换机解析


class FakeChannel:
    """记录 declare_exchange 的调用形态（是不是 passive），不做网络。"""

    def __init__(self, *, known: set[str] | None = None) -> None:
        self.calls: list[tuple[str, bool]] = []
        self.known = known

    async def declare_exchange(
        self, name: str, kind: Any, *, durable: bool = True, passive: bool = False
    ):
        self.calls.append((name, passive))
        if self.known is not None and name not in self.known:
            raise bus_mod.aiormq.exceptions.ChannelNotFoundEntity("404 NOT_FOUND")
        return FakeExchange()


class FakeExchange:
    def __init__(self) -> None:
        self.published: list[tuple[str, bool]] = []

    async def publish(self, msg: Any, *, routing_key: str, mandatory: bool) -> str:
        self.published.append((routing_key, mandatory))
        return "acked"


def test_agent_side_exchange_resolution_is_passive() -> None:
    """agent 侧（declare=False）必须被动解析：非被动声明要 configure，agent 故意没有。"""
    ch = FakeChannel()
    exchanges = asyncio.run(bus_mod.resolve_exchanges(ch, declare=False))
    assert sorted(exchanges) == ["ci.cmd", "ci.dlx", "ci.event", "ci.result"]
    assert all(passive for _name, passive in ch.calls), ch.calls


def test_orchestrator_side_exchange_resolution_declares() -> None:
    ch = FakeChannel()
    asyncio.run(bus_mod.resolve_exchanges(ch, declare=True))
    assert all(not passive for _name, passive in ch.calls), ch.calls


def test_missing_exchange_fails_fast_with_owning_hint() -> None:
    """拓扑还没建：启动时就抛人话，而不是等第一次 publish 时被 broker 拒。"""
    ch = FakeChannel(known={"ci.cmd"})
    with pytest.raises(RuntimeError, match="编排层"):
        asyncio.run(bus_mod.resolve_exchanges(ch, declare=False))


def test_publish_reuses_resolved_exchange_and_never_declares() -> None:
    """发布路径不再声明拓扑（这条就是 ACCESS_REFUSED 事故的回归锁）。"""
    ex = FakeExchange()
    ch = FakeChannel()
    bus = bus_mod.Bus(conn=None, channel=ch, exchanges={"ci.result": ex})  # type: ignore[arg-type]

    asyncio.run(bus.publish("ci.result", "ci.result.monitor.scan", {"x": 1}))
    assert ch.calls == []
    assert ex.published == [("ci.result.monitor.scan", True)]


def test_publish_fallback_declares_passively() -> None:
    """万一发布路径拿到没解析过的交换机名，也只能被动声明（拿不到就报错，不能重建拓扑）。"""
    ch = FakeChannel(known={"ci.result"})
    bus = bus_mod.Bus(conn=None, channel=ch, exchanges={})  # type: ignore[arg-type]

    asyncio.run(bus.publish("ci.result", "ci.result.monitor.scan", {"x": 1}))
    assert ch.calls == [("ci.result", True)]

    ch2 = FakeChannel(known=set())
    bus2 = bus_mod.Bus(conn=None, channel=ch2, exchanges={})  # type: ignore[arg-type]
    with pytest.raises(bus_mod.aiormq.exceptions.ChannelNotFoundEntity):
        asyncio.run(bus2.publish("ci.result", "ci.result.monitor.scan", {"x": 1}))
