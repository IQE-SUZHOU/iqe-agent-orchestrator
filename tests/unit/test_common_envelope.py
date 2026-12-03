"""共享层（common）的离线单测：幂等键、subject、信封 schema。"""

from __future__ import annotations

import pytest

from iqe_orchestrator.common import envelope as env

pytestmark = pytest.mark.unit


def test_idempotency_key_shape():
    cmd = env.make_command(
        stage="triage",
        action="full",
        payload={"mode": "full"},
        run_id="run-1",
        step_id="s1",
        attempt=1,
        subtask_id="subtask-1",
    )
    assert cmd["idempotency_key"] == "subtask-1:s1:1"
    assert env.subject_of(cmd) == "ci.cmd.triage.full"


def test_scan_command_uses_run_id_when_no_case():
    # monitor 扫描没有 subtask_id，必须用 task_id 定位（一个 pipeline 一个 task）
    cmd = env.make_command(
        stage="monitor",
        action="scan",
        payload={"mode": "run"},
        run_id="run-2",
        step_id="scan",
        attempt=1,
        subtask_id=None,
        task_id="task-2",
    )
    assert cmd["idempotency_key"] == "run-2:scan:1"
    assert cmd["subtask_id"] is None and cmd["task_id"] == "task-2"
    assert env.subject_of(cmd) == "ci.cmd.monitor.run"


def test_command_without_any_task_marker_is_rejected():
    # 追踪下限：既没有 task_id 也没有 subtask_id 的命令一律拒绝
    with pytest.raises(ValueError, match="subtask_id 或 task_id"):
        env.make_command(
            stage="monitor",
            action="scan",
            payload={"mode": "scan"},
            run_id="run-3",
            step_id="scan",
            attempt=1,
        )


def test_result_echoes_task_and_subtask_ids():
    # 回执必须原样回带命令的 task_id / subtask_id，才能按任务追全链路
    cmd = env.make_command(
        stage="triage",
        action="classify",
        payload={"mode": "classify"},
        run_id="run-4",
        step_id="classify",
        attempt=1,
        subtask_id="subtask-4",
        task_id="task-4",
    )
    res = env.make_result(command=cmd, status="ok", output={"ok": True})
    assert res["subtask_id"] == "subtask-4"
    assert res["task_id"] == "task-4"
    assert res["idempotency_key"] == cmd["idempotency_key"]


def test_has_task_ref_covers_task_and_subtask():
    # 与 Agent 的约定：task_id / subtask_id 至少一个非空才算可追踪
    assert env.has_task_ref({"task_id": "t-1", "subtask_id": None})
    assert env.has_task_ref({"task_id": None, "subtask_id": "s-1"})
    assert env.has_task_ref({"task_id": "t-1", "subtask_id": "s-1"})
    assert not env.has_task_ref({"task_id": None, "subtask_id": None})
    assert not env.has_task_ref({"task_id": "  ", "subtask_id": ""})


def test_command_must_pass_schema():
    # 缺字段的 ValidationError 被包成 ValueError（调用方据此决定 nack）
    with pytest.raises(ValueError, match="required"):
        env.validate({"kind": "command"}, "envelope.schema.json")
