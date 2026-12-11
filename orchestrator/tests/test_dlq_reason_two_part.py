"""死信台账定性在唯一档线路下的口径（feature/jsd_wire_2p 上线发现）。

毒消息的 body 是两段式（信封在 headers），``load(body)`` 必然失败；
``_on_dlq`` 要用 ``env_from_wire`` 重建后再交给 ``_dlq_reason`` 定性，
否则所有死信都退化成泛化的 ``envelope_invalid``，台账失去可定位性。
"""

from __future__ import annotations

import pytest

from iqe_orchestrator.common.envelope import (
    make_command,
    pack_command_headers,
    wire_command_body,
)
from iqe_orchestrator.dispatch import _dlq_reason

pytestmark = pytest.mark.unit


def test_mismatch_poison_reason_survives_two_part_body() -> None:
    """inject bad_payload 同款：两段式 body 里 orchestrator.task_id 与信封不一致。"""
    env = make_command(
        stage="triage", action="classify", mode="classify",
        task_id="inject-ABC", run_id="r1", step_id="x1", attempt=1,
        payload={"mode": "classify", "input": {"agent": {"job": "j"}, "orchestrator": {"task_id": "mismatch-ABC"}}},
    )
    headers = pack_command_headers(env)
    body = wire_command_body(env)
    # 新线下毒消息的样子：body 不是信封（load 失败），headers 是全的
    assert "payload" not in body and body["orchestrator"]["task_id"] == "mismatch-ABC"
    # _on_dlq 的重建路径：headers + 两段式 → 定性 env
    from iqe_orchestrator.common.envelope import env_from_wire

    rebuilt = env_from_wire(headers, body, msg_type="command")
    reason = _dlq_reason(rebuilt, headers, "ci.cmd.triage.classify")
    assert reason.startswith("orchestrator_task_mismatch")


def test_true_poison_stays_envelope_invalid() -> None:
    """headers 也烂掉的重度毒消息：重建失败，台账仍回落 envelope_invalid（不误定性）。"""
    reason = _dlq_reason(None, {"idempotency_key": "k"}, "ci.cmd.triage.classify")
    assert reason == "envelope_invalid"
