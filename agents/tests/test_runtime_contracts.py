"""Agent 运行时与契约单测：stage 契约加载、mode 归属、fixtures 可读。"""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from iqe_agents.common.config import cfg
from iqe_agents.common.contracts import STAGES, is_valid_mode, mode_authority
from iqe_agents.common.mock import Fixtures
from iqe_agents.runtime import validate_stage_contract

pytestmark = pytest.mark.unit

#: 8 个部署单元（monitor 只由 Scheduler 触发，但契约同样要能编译）。
ALL_STAGES = list(STAGES)


def test_stage_contract_is_loaded_from_common_data():
    schema = validate_stage_contract("triage", "output")
    assert schema["type"] == "object"
    assert "rca" in schema.get("properties", {})


@pytest.mark.parametrize("stage", ALL_STAGES)
def test_every_stage_contract_compiles(stage):
    for which in ("input", "output"):
        jsonschema.Draft202012Validator.check_schema(validate_stage_contract(stage, which))


@pytest.mark.parametrize("stage", ALL_STAGES)
def test_stage_declares_its_modes(stage):
    """8 个 Agent × mode：每个 stage 至少一个 mode，且都能在 x-mode-authority 里查到。"""
    authority = mode_authority()
    assert authority[stage], f"{stage} 没有声明 mode"
    schema = validate_stage_contract(stage, "input")
    modes = schema["properties"]["mode"]
    if "const" in modes:
        assert authority[stage] == (modes["const"],)
    else:
        assert set(modes["enum"]) == set(authority[stage])


def test_mode_authority_is_consistent_with_is_valid_mode():
    for stage, modes in mode_authority().items():
        for mode in modes:
            assert is_valid_mode(stage, mode)
        assert not is_valid_mode(stage, "nope")


def test_fixtures_are_readable():
    fx = Fixtures(cfg.fixtures_dir)
    assert fx.json("ci_feed", "default.json")


def test_all_ci_feed_fixtures_are_valid_json():
    root = Path(cfg.fixtures_dir) / "ci_feed"
    files = sorted(root.glob("*.json"))
    assert len(files) >= 19
    for f in files:
        json.loads(f.read_text(encoding="utf-8"))


def test_mode_contract_rejects_unknown_mode():
    schema = validate_stage_contract("triage", "input")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance={"mode": "nope"}, schema=schema)


@pytest.mark.parametrize(
    ("stage", "mode"),
    [("reviewer", "gate2"), ("reproduction", "evidence"), ("regression", "bisect")],
)
def test_multi_mode_stage_rejects_a_mode_from_another_stage(stage, mode):
    """reviewer/reproduction/regression 是多 mode 单元：不属于自己的 mode 必须被拒。"""
    schema = validate_stage_contract(stage, "input")
    foreign = {"reviewer": "fix", "reproduction": "check", "regression": "verify"}[stage]
    assert is_valid_mode(stage, mode)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance={"mode": foreign, "input": {}}, schema=schema)


# --------------------------------------------------------------------------- v3 入参校验（硬/advisory）


def _runtime(stage: str, mode: str):
    from iqe_agents.runtime import AgentRuntime

    rt = AgentRuntime.__new__(AgentRuntime)  # 只测校验逻辑，不起进程
    rt.stage, rt.mode = stage, mode
    return rt


def _command(stage: str, mode: str, input_part, task_id: str = "task-1") -> dict:
    from iqe_agents.common.envelope import make_command

    env = make_command(
        stage=stage,
        action=mode,
        task_id=task_id,
        run_id="run-1",
        step_id="s2",
        attempt=1,
        payload={"mode": mode, "input": input_part},
        mode=mode,
    )
    return env


def test_orchestrator_task_mismatch_is_hard_reject():
    """回显与信封不一致 = 串线：硬拒（nack 进 DLQ 的入口就是这条 ValueError）。"""
    rt = _runtime("triage", "classify")
    env = _command("triage", "classify", {"orchestrator": {"task_id": "other-task"}, "agent": {}})
    with pytest.raises(ValueError, match="不一致"):
        rt._validate_input(env, "classify")


def test_non_dict_input_is_hard_reject():
    rt = _runtime("triage", "classify")
    env = _command("triage", "classify", "not-an-object")
    with pytest.raises(ValueError, match="对象"):
        rt._validate_input(env, "classify")


def test_missing_business_fields_are_advisory_not_reject():
    """v3：缺 hint 必填只计 advisory，_validate_input 正常返回拆好的业务区。"""
    rt = _runtime("triage", "classify")
    env = _command("triage", "classify", {"job": "j"})  # 缺 task_id/source/signal 等 hint 必填
    business = rt._validate_input(env, "classify")
    assert business == {"job": "j"}


def test_wire_roundtrip_returns_business_layer():
    from iqe_agents.common.contracts import agent_input_schema
    import jsonschema

    rt = _runtime("triage", "classify")
    good = {"task_id": "task-1", "source": "mock", "job": "j", "signal": "error", "signature": "j:x:1"}
    env = _command("triage", "classify", {"orchestrator": {"task_id": "task-1"}, "agent": good})
    business = rt._validate_input(env, "classify")
    assert business == good
    # 业务区正是 agent_input_schema 的形状：完整数据应零 advisory
    assert not list(
        jsonschema.Draft202012Validator(agent_input_schema("triage", "classify")).iter_errors(business)
    )


def test_legacy_flat_input_is_accepted_with_count():
    """旧形状（切换窗口在途消息）：整包当业务区，不做一致性比对。"""
    rt = _runtime("triage", "classify")
    env = _command("triage", "classify", {"job": "j"})
    env["payload"]["input"] = {"task_id": "task-1", "source": "mock", "job": "j", "signal": "error"}
    business = rt._validate_input(env, "classify")
    assert business["job"] == "j"
