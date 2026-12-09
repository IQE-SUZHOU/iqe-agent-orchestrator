"""runtime._handle 的线路唯一档：headers 重建信封，body = 两段式业务内容。

覆盖：v4 命令（headers + 两段式 body）→ handler 看到扁平业务字段、回执照常两段式；
缺 ``x-ci-schema=v4`` 标记或必备头 = 毒消息 → nack 进死信，**没有 body 信封回退**
（旧格式整封信封 body 的消息同样死信 —— 切换要求队列清空 + 双侧同时上线）；
坏 input（非 dict）→ 仍被契约硬拒进死信（L3 演练语义保留）。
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
        # handler 视角：payload.input 应已是扁平业务区（两段式拆包止步于运行时）
        captured["handler_input"] = ctx.env["payload"]["input"]
        captured["task_id"] = ctx.env.get("task_id")
        return {"rca": "driver", "path": "external", "component": "driver", "confidence": 0.9}

    monkeypatch.setattr(cfg, "mock_delay_ms", "0:0")
    rt = AgentRuntime("triage", handler, mode="classify")

    async def fake_publish(command, result):  # 不连 broker：截获回执信封
        captured.setdefault("results", []).append(result)

    rt._publish = fake_publish  # type: ignore[method-assign]
    return rt


def test_v4_command_flows_through(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    rt = _runtime(monkeypatch, captured)
    cmd = _command()
    msg = FakeMessage(
        json.dumps(wire_command_body(cmd)).encode(),
        pack_command_headers(cmd),
    )
    asyncio.run(rt._handle(msg))
    assert msg.acked and not msg.nacked
    assert captured["handler_input"] == BUSINESS  # 两段式拆包后的扁平业务区
    assert captured["task_id"] == "task-1"  # headers 重建出的追踪字段
    result = captured["results"][0]
    assert result["payload"]["status"] == "ok"
    assert result["payload"]["output"]["agent"]["rca"] == "driver"
    assert result["payload"]["output"]["orchestrator"]["task_id"] == "task-1"
    assert result["idempotency_key"] == cmd["idempotency_key"]


def test_no_v4_marker_is_nacked(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有 v4 标记（含旧格式整封信封 body）：毒消息 nack 进死信，不走 body 回退。"""
    captured: dict = {}
    rt = _runtime(monkeypatch, captured)
    cmd = _command()
    for headers in (None, {}):
        msg = FakeMessage(json.dumps(cmd).encode(), headers)
        asyncio.run(rt._handle(msg))
        assert msg.nacked and not msg.acked
    assert "results" not in captured


def test_missing_required_header_is_nacked(monkeypatch: pytest.MonkeyPatch) -> None:
    """声明了 v4 却缺必填头 = 毒消息：nack 进死信，不跑剧本、不发回执。"""
    captured: dict = {}
    rt = _runtime(monkeypatch, captured)
    cmd = _command()
    hdrs = pack_command_headers(cmd)
    del hdrs["idempotency_key"]
    msg = FakeMessage(json.dumps(wire_command_body(cmd)).encode(), hdrs)
    asyncio.run(rt._handle(msg))
    assert msg.nacked and not msg.acked
    assert "results" not in captured


def test_bad_input_rejected_to_dlq(monkeypatch: pytest.MonkeyPatch) -> None:
    """坏 input（非 dict）：重建后仍被 _validate_input 硬拒 → nack（L3 语义保留）。"""
    captured: dict = {}
    rt = _runtime(monkeypatch, captured)
    cmd = make_command(
        stage="triage", action="classify", mode="classify", task_id="task-1",
        run_id="run-1", step_id="t1", attempt=1,
        payload={"mode": "classify", "input": "broken"},
    )
    assert cmd["payload"]["input"] == "broken"
    msg = FakeMessage(
        json.dumps(wire_command_body(cmd)).encode(),
        pack_command_headers(cmd),
    )
    assert msg.body == b'"broken"' and msg.headers[WIRE_SCHEMA_HEADER] == "v4"
    asyncio.run(rt._handle(msg))
    assert msg.nacked and not msg.acked
    assert "results" not in captured
