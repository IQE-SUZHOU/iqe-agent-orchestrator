"""单元测试：结果发布失败时的降级路径（回归 2026-12-01 巡检「无回音」故障）。

故障形状：结果信封不合格（``error.code`` 不在枚举里）→ ``publish_result`` 抛异常 →
消费回调被打死 → 既不回结果也不 ack，编排层只能等到超时，把一轮真实巡检写成 ``timeout``。
现在要求：第一次发布失败后必须补发一条合格的 ``blocked / schema_invalid``，
并把原始 code 留在 detail 里，好让排查看得出真正的原因。
"""

from __future__ import annotations

import asyncio

import pytest

from iqe_agents.runtime import AgentRuntime
from iqe_orchestrator.common.envelope import make_command, make_result, ulid, validate


def _command() -> dict:
    return make_command(
        stage="monitor",
        action="scan",
        payload={"mode": "scan", "input": {"jobs_filter": ["不存在的项目"]}},
        run_id=ulid(),
        step_id="scan",
        attempt=1,
        task_id=ulid(),
    )


class FakeBus:
    """``fail_first`` 时第一次发布抛异常（模拟信封校验拒绝），之后记录收到的结果。"""

    def __init__(self, fail_first: bool):
        self.fail_first = fail_first
        self.sent: list[dict] = []

    async def publish_result(self, command: dict, body: dict) -> None:
        if self.fail_first:
            self.fail_first = False
            raise RuntimeError(
                "'jenkins_no_pipeline_readable' is not one of ['timeout', 'mock_fault']"
            )
        self.sent.append({"command": command, "body": body})


def _runtime(bus: FakeBus) -> AgentRuntime:
    rt = AgentRuntime("monitor", handler=None, mode="scan")  # type: ignore[arg-type]
    rt.bus = bus  # type: ignore[assignment]
    return rt


@pytest.mark.unit
def test_rejected_envelope_falls_back_to_publishable_blocked() -> None:
    bus = FakeBus(fail_first=True)
    rt = _runtime(bus)
    command = _command()
    result = make_result(
        command=command,
        status="blocked",
        error={"code": "jenkins_no_pipeline_readable", "detail": "计划里的 pipeline 读不到"},
        produced_by="monitor",
    )
    asyncio.run(rt._publish(command, result))

    assert len(bus.sent) == 1, "降级结果必须发出去，否则编排层只能等超时"
    payload = bus.sent[0]["body"]["payload"]
    assert payload["status"] == "blocked"
    assert payload["error"]["code"] == "schema_invalid"
    # 真实原因不能丢：原始 code 要能在 detail 里读到
    assert "jenkins_no_pipeline_readable" in payload["error"]["detail"]
    validate(bus.sent[0]["body"])  # 降级信封本身必须合格


@pytest.mark.unit
def test_happy_path_publishes_once_unchanged() -> None:
    bus = FakeBus(fail_first=False)
    rt = _runtime(bus)
    command = _command()
    result = make_result(
        command=command,
        status="ok",
        output={"observed": 3},
        produced_by="monitor",
    )
    asyncio.run(rt._publish(command, result))
    assert len(bus.sent) == 1
    assert bus.sent[0]["body"]["payload"]["status"] == "ok"
