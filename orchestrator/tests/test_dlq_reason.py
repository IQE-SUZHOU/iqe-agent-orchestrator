"""死信台账的「为什么进死信」判定（L3 的门面）。

``basic.nack`` 不带原因字段，所以死信行里的 ``reason`` 是编排层**重新判**出来的。
拆分之后每个 mode 队列的死信路由键是 ``ci.dlq.<stage>.<mode>``，等于 broker 已经告诉我们
「这条消息死在谁的队列里」—— 判定时就必须连 mode 一起比：

投错队列（gate1 的队列里躺着 gate2 的信封）通常是**输入也缺字段**的，如果只比 stage，
下面那条 input 契约检查会抢先把原因写成 ``contract_violation``，于是台账、大屏、
agent 日志三方各说各话，排查的人会在「剧本参数不对」这条死路上耗掉半小时。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from iqe_orchestrator.common.envelope import make_command
from iqe_orchestrator.dispatch import _dlq_reason


def env_of(stage: str, mode: str, **kw) -> dict:
    return make_command(
        stage=stage,
        action=mode,
        task_id="case-1",
        run_id="run-1",
        step_id="s1",
        attempt=1,
        payload={"mode": mode, "input": kw.get("input", {})},
        mode=mode,
        scenario_hint="default",
    )


def test_cross_mode_inside_same_stage_is_queue_mode_mismatch() -> None:
    """同一家团队、投错 mode 的队列：原因必须是边界，不是「输入不合法」。"""
    env = env_of("reviewer", "gate2")
    reason = _dlq_reason(env, {}, "ci.dlq.reviewer.gate1")
    assert reason.startswith("queue_mode_mismatch")
    assert "reviewer.gate1" in reason  # 队列是谁的
    assert "gate2" in reason  # 信封写的是谁


def test_matching_mode_is_not_a_boundary_violation() -> None:
    env = env_of("reviewer", "gate1")
    env["payload"]["input"] = {}  # 旧扁平形状（切换窗口的在途消息）：沿用契约定性口径
    reason = _dlq_reason(env, {}, "ci.dlq.reviewer.gate1")
    assert not reason.startswith("queue_mode_mismatch")
    # input 是空对象 → 该由契约检查定性
    assert reason.startswith("contract_violation")


def test_cross_stage_still_queue_mode_mismatch() -> None:
    env = env_of("triage", "classify")
    reason = _dlq_reason(env, {}, "ci.dlq.reviewer.gate1")
    assert reason.startswith("queue_mode_mismatch")
    assert "triage" in reason


def test_envelope_without_mode_is_not_judged_by_mode() -> None:
    """信封没写 mode（老消息 / 手工塞的）时不能用「mode 对不上」冤枉它，交给契约检查。"""
    env = env_of("reviewer", "gate1")
    env["payload"] = {"input": {}}
    reason = _dlq_reason(env, {}, "ci.dlq.reviewer.gate1")
    assert not reason.startswith("queue_mode_mismatch")


def test_expired_wins_over_boundary() -> None:
    env = env_of("reviewer", "gate2")
    env["produced_at"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    assert _dlq_reason(env, {}, "ci.dlq.reviewer.gate1") == "expired"


def test_unrecognizable_routing_key_does_not_invent_a_stage() -> None:
    env = env_of("reviewer", "gate1")
    reason = _dlq_reason(env, {}, "some.other.key")
    assert not reason.startswith("queue_mode_mismatch")


@pytest.mark.parametrize(
    "rk", ["ci.dlq.reviewer.gate1", "ci.cmd.reviewer.gate1", "ci.result.reviewer.gate1"]
)
def test_mode_taken_from_every_key_shape(rk: str) -> None:
    """命令 / 回程 / 死信三种键形状都要能认出 mode —— 死信可能来自任何一条边。"""
    assert _dlq_reason(env_of("reviewer", "gate2"), {}, rk).startswith("queue_mode_mismatch")


# --------------------------------------------------------------------------- v3 wire 形状定性


def test_wire_orchestrator_mismatch_is_its_own_reason() -> None:
    """agent 硬拒收「回显与信封不一致」后，台账必须写清是串线，不是冤枉的 contract_violation。"""
    env = env_of("reviewer", "gate1")
    env["payload"]["input"] = {"orchestrator": {"task_id": "someone-else"}, "agent": {}}
    reason = _dlq_reason(env, {}, "ci.dlq.reviewer.gate1")
    assert reason.startswith("orchestrator_task_mismatch")
    assert "someone-else" in reason


def test_wire_missing_orchestrator_is_missing_orchestrator() -> None:
    env = env_of("reviewer", "gate1")
    env["payload"]["input"] = {"agent": {}}
    assert _dlq_reason(env, {}, "ci.dlq.reviewer.gate1").startswith("missing_orchestrator")


def test_wire_shaped_valid_input_is_not_contract_violation() -> None:
    """v3：wire 形状且硬类都过 → 不能再拿旧的扁平业务契约做整体定性（业务字段已是 advisory），
    定性交回 x-death / 默认 consumer_rejected。"""
    env = env_of("reviewer", "gate1")  # make_command 已自动包成 wire（input 空但 orchestrator 正确）
    reason = _dlq_reason(env, {}, "ci.dlq.reviewer.gate1")
    assert not reason.startswith("contract_violation")
    assert not reason.startswith("orchestrator_task_mismatch")
    assert reason == "consumer_rejected"


def test_non_dict_input_is_contract_violation() -> None:
    env = env_of("reviewer", "gate1")
    env["payload"]["input"] = "not-an-object"
    reason = _dlq_reason(env, {}, "ci.dlq.reviewer.gate1")
    assert reason.startswith("contract_violation")
    assert "对象" in reason
