"""runtime._handle 对 wire v4 的双读：headers 优先重建信封，legacy body 信封兜底。

覆盖：纯内容档命令（body 只有业务区）→ handler 看到扁平业务字段、回执照常两段式；
双写档命令（headers+完整信封）→ 与纯内容档等价的消费；
缺必填头的 v4 消息 → 按毒消息 nack 进死信；无 v4 标记的旧消息 → 原路照跑；
纯内容档坏 input（非 dict）→ 仍被契约硬拒进死信（L3 演练语义保留）。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from iqe_agents.common.config import cfg
from iqe_agents.common.envelope import (
    WIRE_SCHEMA_HEADER,
    make_command,
    pack_command_headers,
    wire_command_body,
)
from iqe_agents.runtime import AgentRuntime

pytestmark = pytest.mark.unit

BUSINESS = {"task_id": "task-1", "source": "mock", "job": "j", "signal": "error", "signature": "j:x:1"}


class FakeMessage:
    def __init__(self, body: bytes, headers: dict | None) -> None:
        self.body = body
        self.headers = headers
        self.acked = False
        self.nacked = False

    async def ack(self) -> None:
        self.acked = True

    async def nack(self, requeue: bool = True) -> None:
        self.nacked = True


def _command() -> dict:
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


def _runtime(monkeypatch: pytest.MonkeyPatch, captured: dict) -> AgentRuntime:
    async def handler(ctx):
        # handler 视角：payload.input 应已是扁平业务区（两段式/headers 重建都止步于运行时）
        captured["handler_input"] = ctx.env["payload"]["input"]
        captured["task_id"] = ctx.env.get("task_id")
        return {"rca": "driver", "path": "external", "component": "driver", "confidence": 0.9}

    monkeypatch.setattr(cfg, "mock_delay_ms", "0:0")
    rt = AgentRuntime("triage", handler, mode="classify")

    async def fake_publish(command, result):  # 不连 broker：截获回执信封
        captured.setdefault("results", []).append(result)

    rt._publish = fake_publish  # type: ignore[method-assign]
    return rt


def test_content_mode_command_flows_through(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    rt = _runtime(monkeypatch, captured)
    cmd = _command()
    msg = FakeMessage(
        json.dumps(wire_command_body(cmd, body_envelope=False)).encode(),
        pack_command_headers(cmd),
    )
    asyncio.run(rt._handle(msg))
    assert msg.acked and not msg.nacked
    assert captured["handler_input"] == BUSINESS  # 扁平业务区
    assert captured["task_id"] == "task-1"  # headers 重建出的追踪字段
    result = captured["results"][0]
    assert result["payload"]["status"] == "ok"
    assert result["payload"]["output"]["agent"]["rca"] == "driver"
    assert result["payload"]["output"]["orchestrator"]["task_id"] == "task-1"
    assert result["idempotency_key"] == cmd["idempotency_key"]


def test_dual_write_command_equivalent(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    rt = _runtime(monkeypatch, captured)
    cmd = _command()
    msg = FakeMessage(json.dumps(cmd).encode(), pack_command_headers(cmd))
    asyncio.run(rt._handle(msg))
    assert msg.acked
    # 双写档 body 是完整两段式信封：拆包后 handler 同样只见扁平业务区
    assert captured["handler_input"] == BUSINESS


def test_legacy_message_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    """无 v4 标记（旧编排实例在途消息）：走 load(body) 老路，行为不变。"""
    captured: dict = {}
    rt = _runtime(monkeypatch, captured)
    cmd = _command()
    msg = FakeMessage(json.dumps(cmd).encode(), None)
    asyncio.run(rt._handle(msg))
    assert msg.acked
    assert captured["handler_input"] == BUSINESS


def test_v4_missing_required_header_is_nacked(monkeypatch: pytest.MonkeyPatch) -> None:
    """声明了 v4 却缺必填头 = 毒消息：nack 进死信，不跑剧本、不发回执。"""
    captured: dict = {}
    rt = _runtime(monkeypatch, captured)
    cmd = _command()
    hdrs = pack_command_headers(cmd)
    del hdrs["idempotency_key"]
    msg = FakeMessage(json.dumps(wire_command_body(cmd, body_envelope=False)).encode(), hdrs)
    asyncio.run(rt._handle(msg))
    assert msg.nacked and not msg.acked
    assert "results" not in captured


def test_v4_bad_input_rejected_to_dlq(monkeypatch: pytest.MonkeyPatch) -> None:
    """纯内容档的坏 input（非 dict）：重建后仍被 _validate_input 硬拒 → nack（L3 语义保留）。"""
    captured: dict = {}
    rt = _runtime(monkeypatch, captured)
    cmd = make_command(
        stage="triage", action="classify", mode="classify", task_id="task-1",
        run_id="run-1", step_id="t1", attempt=1,
        payload={"mode": "classify", "input": "broken"},
    )
    assert cmd["payload"]["input"] == "broken"
    msg = FakeMessage(
        json.dumps(wire_command_body(cmd, body_envelope=False)).encode(),
        pack_command_headers(cmd),
    )
    assert msg.body == b'"broken"' and msg.headers[WIRE_SCHEMA_HEADER] == "v4"
    asyncio.run(rt._handle(msg))
    assert msg.nacked and not msg.acked
    assert "results" not in captured
