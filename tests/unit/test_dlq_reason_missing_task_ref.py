"""缺 task_id/subtask_id 的回执在死信台账里的定性（与 Agent 的追踪约定）。"""

from __future__ import annotations

import pytest

from iqe_orchestrator.dispatch import _dlq_reason

pytestmark = pytest.mark.unit


def _result_env(**ids) -> dict:
    return {
        "msg_id": "01M8X00000000000000000000A",
        "msg_type": "result",
        "schema": "v1",
        "produced_at": "2026-12-03T00:00:00.000Z",
        "produced_by": "monitor",
        "correlation_id": "run-1",
        "run_id": "run-1",
        "stage": "monitor",
        "step_id": "scan0",
        "attempt": 1,
        "idempotency_key": "run-1:scan0:1",
        "payload": {"stage": "monitor", "status": "ok"},
        **ids,
    }


def test_missing_both_ids_is_missing_task_ref():
    reason = _dlq_reason(_result_env(task_id=None, subtask_id=None), {}, "ci.result.monitor.scan")
    assert reason.startswith("missing_task_ref")


def test_task_id_alone_is_legal():
    reason = _dlq_reason(_result_env(task_id="t-1", subtask_id=None), {}, "ci.result.monitor.scan")
    assert not reason.startswith("missing_task_ref")


def test_subtask_id_alone_is_legal():
    reason = _dlq_reason(
        _result_env(task_id=None, subtask_id="s-1"), {}, "ci.result.triage.classify"
    )
    assert not reason.startswith("missing_task_ref")
