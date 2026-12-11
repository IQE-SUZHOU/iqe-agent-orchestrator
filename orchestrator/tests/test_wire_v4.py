"""wire v4（唯一档）：信封全量走 AMQP headers，body 双向同构 = 两段式业务内容。

钉住四件事：
1. body 形状：命令 = ``payload.input`` 原样、回执 = ``payload.output`` 原样，
   两边都是 ``{"agent": …, "orchestrator": …}``，与契约样例逐字段一致；
   回执的控制字段（status/duration_ms/error/evidence_refs）在 headers 不在 body；
2. 编解码往返无损：pack headers + body → env_from_wire 重建，回显/幂等/追踪字段齐全，
   下游（graph / 台账 / echo 硬比对）拿到的信封形状与 headers 化之前一致；
3. 没有兼容档：缺 ``x-ci-schema=v4`` 标记或缺必备头 = 毒消息（ValueError →
   消费侧 nack 进 DLQ），不存在 body 信封回退路径；
4. L3 演练的坏 input（非 dict）原样透传，拒收语义不丢。
"""

from __future__ import annotations

import asyncio
from typing import Any, ClassVar

import pytest

from iqe_orchestrator.common import bus as bus_mod
from iqe_orchestrator.common.envelope import (
    WIRE_REQUIRED_COMMAND,
    WIRE_REQUIRED_RESULT,
    WIRE_SCHEMA_HEADER,
    env_from_wire,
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


def test_command_body_is_two_part_input_verbatim() -> None:
    """body 唯一形状 = payload.input 原样（两段式），没有任何信封键。"""
    env = command()
    body = wire_command_body(env)
    assert body == env["payload"]["input"]
    assert set(body) == {"agent", "orchestrator"}
    assert body["agent"] == BUSINESS
    assert body["orchestrator"]["task_id"] == "task-1"


def test_command_roundtrip_is_lossless() -> None:
    env = command()
    hdrs = pack_command_headers(env)
    env2 = env_from_wire(hdrs, wire_command_body(env), msg_type="command")
    for key in (
        "msg_type", "task_id", "run_id", "stage", "step_id", "attempt",
        "idempotency_key", "ttl_ms", "produced_at", "correlation_id", "scenario_hint",
    ):
        assert env2[key] == env[key], f"重建后 {key} 变了"
    # 两段式原样回到 payload.input（agent 侧一致性硬比对的入口）
    assert env2["payload"] == env["payload"]


def test_missing_v4_marker_is_poison() -> None:
    """没有 x-ci-schema=v4 标记（如旧格式消息）= 毒消息，不再有 body 信封回退。"""
    env = command()
    hdrs = pack_command_headers(env)
    del hdrs[WIRE_SCHEMA_HEADER]
    with pytest.raises(ValueError, match=WIRE_SCHEMA_HEADER):
        env_from_wire(hdrs, wire_command_body(env), msg_type="command")


def test_missing_required_header_is_poison() -> None:
    env = command()
    hdrs = pack_command_headers(env)
    del hdrs["idempotency_key"]
    with pytest.raises(ValueError, match="idempotency_key"):
        env_from_wire(hdrs, dict(BUSINESS), msg_type="command")


def test_bad_input_passes_through() -> None:
    """L3 演练：非 dict 的坏 input 原样到消费端，由契约硬拒收（不能被 headers 重建洗白）。"""
    env = make_command(
        stage="triage", action="classify", mode="classify",
        task_id="task-1", run_id="run-1", step_id="t1", attempt=1,
        payload={"mode": "classify", "input": "broken"},
    )
    body = wire_command_body(env)
    assert body == "broken"
    env2 = env_from_wire(pack_command_headers(env), body, msg_type="command")
    assert env2["payload"]["input"] == "broken"


# --------------------------------------------------------------------------- 回执编解码
def _result() -> tuple[dict, dict]:
    cmd = command()
    out = wrap_output({"rca": "driver", "confidence": 0.9}, command=cmd)
    return cmd, make_result(command=cmd, status="ok", output=out, produced_by="triage")


def test_result_body_is_two_part_output_verbatim() -> None:
    """回执 body 与命令 body 同构：payload.output 原样（含回显），控制字段全在 headers。"""
    cmd, res = _result()
    body = wire_result_body(res)
    assert body == res["payload"]["output"]
    assert set(body) == {"agent", "orchestrator"}
    hdrs = pack_result_headers(res, cmd)
    for key in WIRE_REQUIRED_RESULT:
        assert hdrs.get(key) not in (None, ""), f"回执必填头 {key} 缺失"
    assert hdrs["mode"] == "classify"  # 命令侧 mode：回执信封里没有，重建归属要用
    assert hdrs["x-ci-status"] == "ok"
    assert isinstance(hdrs["x-ci-duration-ms"], int)


def test_result_roundtrip_restores_echo() -> None:
    cmd, res = _result()
    hdrs = pack_result_headers(res, cmd)
    env2 = env_from_wire(hdrs, wire_result_body(res), msg_type="result")
    assert env2["payload"]["status"] == "ok"
    assert env2["payload"]["stage"] == "triage" and env2["payload"]["attempt"] == 1
    assert env2["idempotency_key"] == cmd["idempotency_key"]
    # 回显两段式原样重建：echo.task_id 与信封一致（编排层 echo 硬比对的入口）
    out = env2["payload"]["output"]
    assert out["orchestrator"]["task_id"] == "task-1"
    assert out["agent"] == {"rca": "driver", "confidence": 0.9}


def test_result_error_travels_in_headers() -> None:
    """错误回执没有 output：body 为空对象，error/status 从 headers 拼回。"""
    cmd = command()
    res = make_result(command=cmd, status="blocked", error={"code": "no_evidence", "detail": "d"})
    assert wire_result_body(res) == {}
    hdrs = pack_result_headers(res, cmd)
    assert hdrs["x-ci-status"] == "blocked"
    assert hdrs["x-ci-error-code"] == "no_evidence"
    assert hdrs["x-ci-error-detail"] == "d"
    env2 = env_from_wire(hdrs, wire_result_body(res), msg_type="result")
    assert env2["payload"]["error"] == {"code": "no_evidence", "detail": "d"}
    assert env2["payload"]["status"] == "blocked"


def test_result_evidence_refs_roundtrip() -> None:
    cmd = command()
    out = wrap_output({"rca": "driver"}, command=cmd)
    res = make_result(command=cmd, status="ok", output=out, evidence_refs=["evid-1", "evid-2"])
    hdrs = pack_result_headers(res, cmd)
    assert list(hdrs["x-ci-evidence-refs"]) == ["evid-1", "evid-2"]
    env2 = env_from_wire(hdrs, wire_result_body(res), msg_type="result")
    assert env2["payload"]["evidence_refs"] == ["evid-1", "evid-2"]
    assert env2["evidence_refs"] == ["evid-1", "evid-2"]


def test_result_missing_status_header_is_poison() -> None:
    cmd, res = _result()
    hdrs = pack_result_headers(res, cmd)
    del hdrs["x-ci-status"]
    with pytest.raises(ValueError, match="x-ci-status"):
        env_from_wire(hdrs, wire_result_body(res), msg_type="result")


# --------------------------------------------------------------------------- 发送形状（publish_result）
def test_publish_result_shape() -> None:
    cmd, res = _result()
    bus = RecordingBus()
    asyncio.run(bus.publish_result(cmd, res))
    sent = RecordingBus.calls[0]
    assert sent["routing_key"] == "ci.result.triage.classify"
    # body = 两段式 output 原样，信封键与控制字段都不在 body
    assert sent["body"] == res["payload"]["output"]
    assert "status" not in sent["body"] and "msg_type" not in sent["body"]
    hdrs = sent["headers"]
    assert hdrs[WIRE_SCHEMA_HEADER] == "v4"
    assert hdrs["mode"] == "classify"
    assert hdrs["idempotency_key"] == cmd["idempotency_key"]
    assert hdrs["reply_queue"] == "q.reply.triage.classify"
    assert hdrs["x-ci-status"] == "ok"
