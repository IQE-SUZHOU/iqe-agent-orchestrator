"""共享层（common）的离线单测：幂等键、subject、信封 schema。

v2 口径：任务标识只有一把尺 ``task_id``（取消 subtask）。monitor 那一条带的是下发/触发 id
（``task_<ts32>_<rand16>``），其余命令带三段式 task id；回执按命令原样回带同一个 task_id。
"""

from __future__ import annotations

import pytest

from iqe_orchestrator.common import envelope as env

pytestmark = pytest.mark.unit

#: 一条形状正确的下发 id 与它派生的单 job task id（第三段固定 0）。
DISPATCH_ID = "task_20260101120000123456000000_abcd1234ef567890"
TASK_ID = f"{DISPATCH_ID}_0"


def test_idempotency_key_shape():
    cmd = env.make_command(
        stage="triage",
        action="full",
        payload={"mode": "full"},
        run_id="run-1",
        step_id="s1",
        attempt=1,
        task_id=TASK_ID,
    )
    assert cmd["idempotency_key"] == f"{TASK_ID}:s1:1"
    assert cmd["correlation_id"] == TASK_ID
    assert env.subject_of(cmd) == "ci.cmd.triage.full"


def test_monitor_command_carries_dispatch_id():
    """monitor 扫描还没有 task 行，信封带的是下发 id：幂等键与 correlation 都用它。"""
    cmd = env.make_command(
        stage="monitor",
        action="scan",
        payload={"mode": "run"},
        run_id="run-2",
        step_id="scan",
        attempt=1,
        task_id=DISPATCH_ID,
    )
    assert cmd["task_id"] == DISPATCH_ID
    assert cmd["correlation_id"] == DISPATCH_ID
    assert cmd["idempotency_key"] == f"{DISPATCH_ID}:scan:1"
    assert cmd["schema"] == "v2"
    assert env.subject_of(cmd) == "ci.cmd.monitor.run"


def test_command_without_task_id_is_rejected():
    """追踪下限：没有 task_id 的命令在构造期就被拒（调用方据此不投递）。"""
    with pytest.raises(ValueError, match="必须携带 task_id"):
        env.make_command(
            stage="monitor",
            action="scan",
            payload={"mode": "scan"},
            run_id="run-3",
            step_id="scan",
            attempt=1,
        )


def test_result_echoes_task_id():
    """回执必须原样回带命令的 task_id，才能按同一条任务追全链路。"""
    cmd = env.make_command(
        stage="triage",
        action="classify",
        payload={"mode": "classify"},
        run_id="run-4",
        step_id="classify",
        attempt=1,
        task_id=TASK_ID,
    )
    res = env.make_result(command=cmd, status="ok", output={"ok": True})
    assert res["task_id"] == TASK_ID
    assert res["correlation_id"] == cmd["correlation_id"]
    assert res["idempotency_key"] == cmd["idempotency_key"]


def test_has_task_ref_only_accepts_task_id():
    """与 Agent 约定死的口径：只有 ``task_id`` 非空才算可追踪，旧字段名一律不算。"""
    assert env.has_task_ref({"task_id": TASK_ID})
    assert not env.has_task_ref({"task_id": None})
    assert not env.has_task_ref({"task_id": "   "})
    assert not env.has_task_ref({})
    # 老信封（v1 形状）只剩旧字段名：不能被当成「有任务标识」放行
    assert not env.has_task_ref({"subtask_id": "01M8DT1NQ7MCFPS4DAMSQS26J0"})
