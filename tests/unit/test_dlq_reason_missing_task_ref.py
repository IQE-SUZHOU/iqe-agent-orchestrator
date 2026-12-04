"""缺任务标识的回执在死信台账里的定性（与 Agent 的追踪约定）。

v2 口径只有一把尺：``task_id``。缺了它，编排层收 result 时判 ``missing_task_ref``；
只带旧字段名（``subtask_id``）的 v1 形状同样算缺 —— 这是防止「老写法偷偷还能跑」的钉子。
"""

from __future__ import annotations

import pytest

from iqe_orchestrator.dispatch import _dlq_reason

pytestmark = pytest.mark.unit

TASK_ID = "task_20260101120000123456000000_abcd1234ef567890_0"


def _result_env(**extra) -> dict:
    env = {
        "msg_id": "01M8X00000000000000000000A",
        "msg_type": "result",
        "schema": "v2",
        "produced_at": "2026-12-03T00:00:00.000Z",
        "produced_by": "monitor",
        "correlation_id": "run-1",
        "run_id": "run-1",
        "stage": "monitor",
        "step_id": "scan0",
        "attempt": 1,
        "idempotency_key": "run-1:scan0:1",
        "payload": {"stage": "monitor", "status": "ok"},
    }
    env.update(extra)
    return env


def test_missing_task_id_is_missing_task_ref():
    reason = _dlq_reason(_result_env(task_id=None), {}, "ci.result.monitor.ok")
    assert reason.startswith("missing_task_ref")


def test_blank_task_id_is_missing_task_ref():
    """空白字符串不算任务标识：台账必须说「没带」，不能假装带过了。"""
    reason = _dlq_reason(_result_env(task_id="   "), {}, "ci.result.triage.classify")
    assert reason.startswith("missing_task_ref")


def test_legacy_subtask_id_alone_is_still_missing_task_ref():
    """旧信封只有 subtask_id：v2 起不再算任务标识，照样进死信并定性成缺标识。"""
    reason = _dlq_reason(
        _result_env(subtask_id="01M8DT1NQ7MCFPS4DAMSQS26J0"), {}, "ci.result.triage.classify"
    )
    assert reason.startswith("missing_task_ref")


def test_task_id_present_is_not_missing_task_ref():
    reason = _dlq_reason(_result_env(task_id=TASK_ID), {}, "ci.result.monitor.ok")
    assert not reason.startswith("missing_task_ref")
