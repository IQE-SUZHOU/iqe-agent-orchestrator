"""v3 wire 两段式（orchestrator_agent.v1）的边界归一化单测。

约定（.plans/contract_format_v3_plan.md §0/§6）：两段式只存在于 MQ 消息上；
包装点 = make_command / agent runtime 发结果前；拆包点 = agent 消费 / dispatch 消费。
本文件守住的就是这四点 + 旧形状兼容。
"""

from __future__ import annotations

import pytest

from iqe_orchestrator.common.contracts import (
    PAYLOAD_FORMAT,
    agent_input_schema,
    is_wire_input,
    orchestrator_input_schema,
    wire_input_schema,
)
from iqe_orchestrator.common.envelope import (
    make_command,
    make_result,
    unwrap_input,
    unwrap_output,
    wrap_input,
    wrap_output,
)

pytestmark = pytest.mark.unit


def _cmd(**kw) -> dict:
    return make_command(
        stage=kw.get("stage", "triage"),
        action=kw.get("mode", "classify"),
        task_id=kw.get("task_id", "task-1"),
        run_id=kw.get("run_id", "run-1"),
        step_id=kw.get("step_id", "s2"),
        attempt=kw.get("attempt", 1),
        payload=kw.get("payload", {"mode": "classify", "input": {"job": "j"}}),
        mode=kw.get("mode", "classify"),
        scenario_hint="new_failure",
    )


# --------------------------------------------------------------------------- input 方向


def test_make_command_wraps_flat_input_with_orchestrator_echo():
    env = _cmd(payload={"mode": "classify", "input": {"job": "j", "signal": "error"}})
    wire = env["payload"]["input"]
    assert is_wire_input(wire)
    assert wire["agent"] == {"job": "j", "signal": "error"}
    assert wire["orchestrator"] == {
        "task_id": "task-1",
        "run_id": "run-1",
        "step_id": "s2",
        "attempt": 1,
        "scenario_hint": "new_failure",
    }


def test_make_command_passes_through_explicit_wire_input():
    """inject 演练硬拒收靠这条：显式两段式（orchestrator 故意不一致）原样透传。"""
    wire_in = {"orchestrator": {"task_id": "wrong"}, "agent": {}}
    env = _cmd(payload={"mode": "classify", "input": wire_in})
    assert env["payload"]["input"] is wire_in or env["payload"]["input"] == wire_in
    assert env["payload"]["input"]["orchestrator"]["task_id"] == "wrong"


def test_make_command_keeps_non_dict_input_for_agent_hard_reject():
    """坏 input（非对象）不包，留给 agent 侧硬拒收（L3 演练语义保留）。"""
    env = _cmd(payload={"mode": "classify", "input": "not-an-object"})
    assert env["payload"]["input"] == "not-an-object"


def test_make_command_missing_input_still_gets_orchestrator():
    env = _cmd(payload={"mode": "classify"})
    wire = env["payload"]["input"]
    assert wire["agent"] == {}
    assert wire["orchestrator"]["task_id"] == "task-1"


def test_unwrap_input_roundtrip_and_legacy():
    wire = wrap_input({"job": "j"}, task_id="t", run_id="r", step_id="s1", attempt=2)
    business, orch = unwrap_input(wire)
    assert business == {"job": "j"}
    assert orch["task_id"] == "t" and orch["attempt"] == 2
    # 旧形状（切换窗口在途消息）：整包当业务区，orchestrator 为 None
    business, orch = unwrap_input({"job": "j", "signal": "error"})
    assert business == {"job": "j", "signal": "error"} and orch is None
    # wire 但缺 agent 区：业务区为空 dict
    business, orch = unwrap_input({"orchestrator": {"task_id": "t"}})
    assert business == {} and orch["task_id"] == "t"


# --------------------------------------------------------------------------- output 方向


def test_wrap_output_echoes_command_identity():
    cmd = _cmd()
    wrapped = wrap_output({"verdict": "approve", "confidence": 0.9}, command=cmd)
    assert wrapped["agent"] == {"verdict": "approve", "confidence": 0.9}
    echo = wrapped["orchestrator"]
    assert echo["task_id"] == "task-1"
    assert echo["step_id"] == "s2"
    assert echo["attempt"] == 1
    assert echo["produced_by"] == "triage"  # 结论产出者 = stage，不是命令信封的投递方
    assert isinstance(echo["duration_ms"], int)


def test_make_result_carries_wire_output_verbatim():
    cmd = _cmd()
    result = make_result(command=cmd, status="ok", output=wrap_output({"rca": {"category": "flaky"}}, command=cmd))
    out = result["payload"]["output"]
    agent, echo = unwrap_output(out)
    assert agent == {"rca": {"category": "flaky"}}
    assert echo["task_id"] == cmd["task_id"]


def test_unwrap_output_none_and_legacy_passthrough():
    assert unwrap_output(None) == (None, None)
    out, echo = unwrap_output({"verdict": "approve"})  # 旧形状
    assert out == {"verdict": "approve"} and echo is None


# --------------------------------------------------------------------------- 契约 schema


def test_wire_input_schema_compiles_and_pins_mode():
    import jsonschema

    schema = wire_input_schema("triage", "classify")
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(
        instance={
            "mode": "classify",
            "input": {
                "orchestrator": {"task_id": "task-1"},
                # triage.classify 的 hint required（mode 级合并后）= task_id/source/job/signal/signature
                "agent": {
                    "task_id": "task-1",
                    "source": "mock",
                    "job": "j",
                    "signal": "error",
                    "signature": "j:crash:1",
                },
            },
        },
        schema=schema,
    )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance={"mode": "gate1", "input": {}}, schema=schema)
    with pytest.raises(jsonschema.ValidationError):
        # orchestrator 区缺 task_id = 硬类
        jsonschema.validate(instance={"mode": "classify", "input": {"agent": {}}}, schema=schema)


def test_agent_input_schema_is_business_layer_only():
    import jsonschema

    schema = agent_input_schema("triage", "classify")
    # 业务层 required 原样保留（v3 起它是 advisory，不再是硬拦）
    assert "task_id" in schema.get("required", [])
    jsonschema.Draft202012Validator.check_schema(schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance={"job": "j"}, schema=schema)
    # $defs 引用可独立解析（required 里含 mode 级合并进来的 signature）
    jsonschema.validate(
        instance={
            "task_id": "t",
            "source": "s",
            "job": "j",
            "signal": "error",
            "signature": "j:crash:1",
        },
        schema=schema,
    )


def test_orchestrator_schema_only_task_id_is_required():
    import jsonschema

    jsonschema.Draft202012Validator.check_schema(orchestrator_input_schema())
    jsonschema.validate(instance={"task_id": "t"}, schema=orchestrator_input_schema())
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance={"run_id": "r"}, schema=orchestrator_input_schema())


def test_payload_format_marker_in_contracts_doc():
    from iqe_orchestrator.common.contracts import contracts_doc

    marker = contracts_doc().get("x-payload-format")
    assert marker and marker["version"] == PAYLOAD_FORMAT
