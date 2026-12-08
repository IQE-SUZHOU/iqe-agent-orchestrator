"""agent 设置页的输入/输出 JSON 样例（包内 mode_samples/）在 v3 架构下的钉子测试。

样例的定位（v3 样例口径反转后）：``input.json`` / ``output.json`` 就是**完整 MQ 报文**——
两段式 ``{"orchestrator": {...}, "agent": {业务字段}}``，页面上所见即线上真实形状。
本测试钉住四道关，防止样例漂移成「页面上好看、真投进 DLQ」或「壳完整、业务区烂掉」：

1. input 样例本身就是合法 wire：过 ``wire_input_schema``（不必再包壳）；
2. ``input.agent`` 业务区过 ``agent_input_schema``：advisory 口径下也必须**零告警**
   （样例是示范数据，自己踩 advisory 就是坏示范）；
3. ``output.agent`` 业务区过 ``validate_stage_contract(stage, "output", mode)``：
   出参契约继续硬，样例没有告警的资格；
4. 回显区完整：output 的 orchestrator 区带 task_id（与 input 样例同链）+ produced_by
   （等于 agent stage）+ duration_ms（正整数）——样例顺带教学 v3 的回显硬校验。
"""

from __future__ import annotations

import json

import jsonschema
import pytest

from iqe_orchestrator import agents_catalog
from iqe_orchestrator.common.contracts import agent_input_schema, validate_stage_contract, wire_input_schema

pytestmark = pytest.mark.contract


def _sample_pairs() -> list[tuple[str, dict, dict]]:
    out = []
    for mode_key, spec in agents_catalog.SPEC_BY_KEY.items():
        in_dir = agents_catalog._samples_dir() / spec["source"]
        try:
            inp = json.loads((in_dir / "input.json").read_text(encoding="utf-8"))
            outp = json.loads((in_dir / "output.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            pytest.fail(f"{mode_key}: mode_samples 样例缺失或非法 JSON：{exc}")
        assert isinstance(inp, dict) and isinstance(outp, dict), f"{mode_key}: 样例必须是对象"
        assert "orchestrator" in inp and "agent" in inp, f"{mode_key}: input 样例必须是两段式（完整 MQ 报文口径）"
        assert "orchestrator" in outp and "agent" in outp, f"{mode_key}: output 样例必须是两段式"
        out.append((mode_key, inp, outp))
    assert len(out) == 12, "12 个 mode 都该有样例对"
    return out


def _pair(mode_key: str) -> tuple[str, dict, dict]:
    return next(p for p in _sample_pairs() if p[0] == mode_key)


@pytest.mark.parametrize("mode_key", sorted(agents_catalog.SPEC_BY_KEY))
def test_input_sample_is_valid_wire_as_is(mode_key: str) -> None:
    """关卡 1：样例本身就是合法的两段式 input——照样例真投在 MQ 形状上合法。"""
    stage, mode = mode_key.split(".")
    inp = _pair(mode_key)[1]
    payload = {"mode": mode, "input": inp}
    jsonschema.Draft202012Validator(wire_input_schema(stage, mode)).validate(payload)


@pytest.mark.parametrize("mode_key", sorted(agents_catalog.SPEC_BY_KEY))
def test_input_business_zone_is_advisory_clean(mode_key: str) -> None:
    """关卡 2：agent 区业务字段自己不能触发 advisory（agent 侧同一条 schema）。"""
    stage, mode = mode_key.split(".")
    business = _pair(mode_key)[1]["agent"]
    errors = list(
        jsonschema.Draft202012Validator(agent_input_schema(stage, mode)).iter_errors(business)
    )
    problems = "; ".join(f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in errors[:5])
    assert not errors, f"{mode_key} agent 区触发 advisory：{problems}"


@pytest.mark.parametrize("mode_key", sorted(agents_catalog.SPEC_BY_KEY))
def test_output_business_zone_satisfies_hard_contract(mode_key: str) -> None:
    """关卡 3：出参契约不放宽，agent 区必须过 validate_stage_contract。"""
    stage, mode = mode_key.split(".")
    business = _pair(mode_key)[2]["agent"]
    jsonschema.Draft202012Validator(validate_stage_contract(stage, "output", mode)).validate(business)


@pytest.mark.parametrize("mode_key", sorted(agents_catalog.SPEC_BY_KEY))
def test_output_echo_zone_is_complete_and_chained(mode_key: str) -> None:
    """关卡 4：output 回显区完整且与 input 同链（task_id 一致、produced_by=stage、duration_ms>0）。"""
    stage = agents_catalog.SPEC_BY_KEY[mode_key]["agent"]
    _, inp, outp = _pair(mode_key)
    in_orch, out_orch = inp["orchestrator"], outp["orchestrator"]
    tid = in_orch.get("task_id")
    assert isinstance(tid, str) and tid, f"{mode_key} input 回显区缺 task_id"
    assert out_orch.get("task_id") == tid, f"{mode_key} 回显 task_id 与 input 样例不同链"
    assert out_orch.get("produced_by") == stage, f"{mode_key} produced_by 应为 {stage}"
    duration = out_orch.get("duration_ms")
    assert isinstance(duration, int) and not isinstance(duration, bool) and duration > 0, f"{mode_key} duration_ms 应为正整数"
    # input 壳只放 task_id（run_id/step_id/attempt 是运行时注入的上下文，样例不演示）
    assert set(in_orch) == {"task_id"}, f"{mode_key} input orchestrator 区应只含 task_id"
