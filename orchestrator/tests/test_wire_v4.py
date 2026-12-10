"""wire v4：AMQP headers 承载信封、body 可只留业务内容（见 common/envelope.py wire v4 段）。

钉住四件事：
1. 编解码往返无损：make_command/make_result → pack headers +（纯内容）body →
   env_from_wire 重建，与逐字段等价的信封形状一致，内部两段式照旧（防串线兜得住）；
2. 必填 header 缺失 = 毒消息（ValueError → 消费侧 nack 进 DLQ 的入口），不静默兼容；
3. L3 演练的坏 input（非 dict）在纯内容档原样透传，拒收语义不丢；
4. ``Bus.publish_result`` 的 body/headers 形状随 ``bus-queues.json`` 的 wire 开关：
   默认双写（body=完整信封，旧编排层无感），置 false 后 body 只剩最小业务载荷。
"""

from __future__ import annotations

from typing import Any, ClassVar

import pytest

from iqe_orchestrator.common import bus as bus_mod
from iqe_orchestrator.common import bus_config
from iqe_orchestrator.common.envelope import (
    WIRE_REQUIRED_COMMAND,
    WIRE_REQUIRED_RESULT,
    WIRE_SCHEMA_HEADER,
    env_from_wire,
    is_wire_v4,
    make_command,
    make_result,
    pack_command_headers,
    pack_result_headers,
    wire_command_body,
    wire_result_body,
    wrap_output,
)

pytestmark = pytest.mark.unit

BUSINESS = {"task_id": "task-1", "source": "mock", "job": "j", "signal": "error", "signature": "j:x:1"}


def command() -> dict:
    return make_command(
        stage="triage",
        action="classify",
        mode="classify",
        task_id="task-1",
        run_id="run-1",
        step_id="t1",
        attempt=1,
        payload={"mode": "classify", "input": dict(BUSINESS)},
        scenario_hint="default",
    )


class RecordingBus(bus_mod.Bus):
    """只记账的 Bus：publish 不发网络，把参数原样留下（同 test_bus_publish_result 手法）。"""

    calls: ClassVar[list[dict[str, Any]]] = []

    def __init__(self) -> None:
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
            }
        )
        return "acked"


@pytest.fixture(autouse=True)
def _reset() -> None:
    RecordingBus.calls = []


# --------------------------------------------------------------------------- 命令编解码
def test_pack_command_headers_cover_all_required() -> None:
    hdrs = pack_command_headers(command())
    assert hdrs[WIRE_SCHEMA_HEADER] == "v4"
    for key in WIRE_REQUIRED_COMMAND:
        assert hdrs.get(key) not in (None, ""), f"必填头 {key} 没进 headers"


def test_command_content_roundtrip_is_lossless() -> None:
    env = command()
    hdrs = pack_command_headers(env)
    body = wire_command_body(env, body_envelope=False)
    # 纯内容档：body 就是业务区，没有信封键
    assert body == BUSINESS
    env2 = env_from_wire(hdrs, body, msg_type="command")
    for key in (
        "msg_type", "task_id", "run_id", "stage", "step_id", "attempt",
        "idempotency_key", "ttl_ms", "produced_at", "correlation_id", "scenario_hint",
    ):
        assert env2[key] == env[key], f"重建后 {key} 变了"
    # 内部两段式被重新包好，orchestrator 区与信封一致（agent 侧一致性硬比对的入口）
    inp = env2["payload"]["input"]
    assert inp["orchestrator"]["task_id"] == "task-1"
    assert inp["agent"] == BUSINESS


def test_command_dual_write_body_is_still_the_envelope() -> None:
    env = command()
    body = wire_command_body(env, body_envelope=True)
    assert body["msg_type"] == "command"
    env2 = env_from_wire(pack_command_headers(env), body, msg_type="command")
    assert env2["payload"]["input"] == env["payload"]["input"]


def test_missing_required_header_is_poison() -> None:
    env = command()
    hdrs = pack_command_headers(env)
    del hdrs["idempotency_key"]
    with pytest.raises(ValueError, match="idempotency_key"):
        env_from_wire(hdrs, dict(BUSINESS), msg_type="command")


def test_bad_input_passes_through_in_content_mode() -> None:
    """L3 演练：非 dict 的坏 input 原样到消费端，由契约硬拒收（不能被 headers 重建洗白）。"""
    env = make_command(
        stage="triage", action="classify", mode="classify",
        task_id="task-1", run_id="run-1", step_id="t1", attempt=1,
        payload={"mode": "classify", "input": "broken"},
    )
    body = wire_command_body(env, body_envelope=False)
    assert body == "broken"
    env2 = env_from_wire(pack_command_headers(env), body, msg_type="command")
    assert env2["payload"]["input"] == "broken"


# --------------------------------------------------------------------------- 回执编解码
def _result() -> tuple[dict, dict]:
    cmd = command()
    out = wrap_output({"rca": "driver", "confidence": 0.9}, command=cmd)
    return cmd, make_result(command=cmd, status="ok", output=out, produced_by="triage")


def test_result_content_roundtrip_restores_echo() -> None:
    cmd, res = _result()
    hdrs = pack_result_headers(res, cmd)
    for key in WIRE_REQUIRED_RESULT:
        assert hdrs.get(key) not in (None, ""), f"回执必填头 {key} 缺失"
    assert hdrs["mode"] == "classify"  # 命令侧 mode：回执信封里没有，重建归属要用
    body = wire_result_body(res, body_envelope=False)
    assert "msg_type" not in body and body["status"] == "ok"
    assert body["output"] == {"rca": "driver", "confidence": 0.9}  # 只留业务结论
    env2 = env_from_wire(hdrs, body, msg_type="result")
    assert env2["payload"]["status"] == "ok"
    assert env2["payload"]["stage"] == "triage" and env2["payload"]["attempt"] == 1
    assert env2["idempotency_key"] == cmd["idempotency_key"]
    # 回显两段式被重建：echo.task_id 与信封一致（编排层 echo 硬比对的入口）
    out = env2["payload"]["output"]
    assert out["orchestrator"]["task_id"] == "task-1"
    assert out["agent"] == {"rca": "driver", "confidence": 0.9}


def test_result_error_body_keeps_error() -> None:
    cmd = command()
    res = make_result(command=cmd, status="blocked", error={"code": "no_evidence", "detail": "d"})
    body = wire_result_body(res, body_envelope=False)
    assert body["status"] == "blocked" and body["error"]["code"] == "no_evidence"
    env2 = env_from_wire(pack_result_headers(res, cmd), body, msg_type="result")
    assert env2["payload"]["error"]["code"] == "no_evidence"


# --------------------------------------------------------------------------- 发送形状（publish_result）
def test_publish_result_default_dual_write() -> None:
    import asyncio

    cmd, res = _result()
    bus = RecordingBus()
    asyncio.run(bus.publish_result(cmd, res))
    sent = RecordingBus.calls[0]
    assert sent["routing_key"] == "ci.result.triage.classify"
    # 默认双写：body 仍是完整信封；headers 恒带 v4 标记与全量元数据
    assert sent["body"]["msg_type"] == "result"
    hdrs = sent["headers"]
    assert hdrs[WIRE_SCHEMA_HEADER] == "v4"
    assert hdrs["mode"] == "classify"
    assert hdrs["idempotency_key"] == cmd["idempotency_key"]
    assert hdrs["reply_queue"] == "q.reply.triage.classify"


def test_publish_result_content_mode_body(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    monkeypatch.setattr(
        bus_config,
        "wire",
        lambda: {"headers_version": "v4", "command_body_envelope": False, "result_body_envelope": False},
    )
    cmd, res = _result()
    bus = RecordingBus()
    asyncio.run(bus.publish_result(cmd, res))
    sent = RecordingBus.calls[0]
    body = sent["body"]
    # 纯内容档：body 只剩最小载荷，信封键全部消失，交给编排层从 headers 重建
    assert "msg_type" not in body and "payload" not in body
    assert body["status"] == "ok"
    assert body["output"] == {"rca": "driver", "confidence": 0.9}
    assert sent["headers"][WIRE_SCHEMA_HEADER] == "v4"


def test_repo_default_wire_is_dual_write() -> None:
    w = bus_config.wire()
    assert w["command_body_envelope"] is True and w["result_body_envelope"] is True
    assert w["headers_version"] == "v4"


def test_is_wire_v4() -> None:
    assert not is_wire_v4(None)
    assert not is_wire_v4({})
    assert is_wire_v4({WIRE_SCHEMA_HEADER: "v4"})
    assert not is_wire_v4({WIRE_SCHEMA_HEADER: "v3"})
