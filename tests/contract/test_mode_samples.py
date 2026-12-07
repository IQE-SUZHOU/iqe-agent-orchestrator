"""agent 设置页的输入/输出 JSON 样例（包内 mode_samples/）在 v3 架构下的钉子测试。

样例的定位（agents_catalog.sample 的口径）：``input.json`` / ``output.json`` 就是
**agent 区业务字段**的示范数据——两段式外壳只存在于 MQ，样例本身保持扁平是正确的
迁移形态。本测试钉住三道关，防止契约换代后样例悄悄漂移成"页面上好看、真投进 DLQ"：

1. input 样例过 ``agent_input_schema``：advisory 口径下也必须**零告警**
   （样例是示范数据，自己踩 advisory 就是坏示范）；
2. 样例经 ``wrap_input`` 包成 wire 两段式后过 ``wire_input_schema``：
   即「照页面样例去真投」在 MQ 形状上合法；
3. output 样例过 ``validate_stage_contract(stage, "output", mode)``：出参契约继续硬，
   样例必须干净（agent 侧运行时违反只告警不阻断，但样例没有告警的资格）。
"""

from __future__ import annotations

import json

import jsonschema
import pytest

from iqe_orchestrator import agents_catalog
from iqe_orchestrator.common.contracts import agent_input_schema, validate_stage_contract, wire_input_schema
from iqe_orchestrator.common.envelope import wrap_input

pytestmark = pytest.mark.contract

TASK_ID = "task_20261207000000000000000000000000_0123456789abcdef_0"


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
        out.append((mode_key, inp, outp))
    assert len(out) == 12, "12 个 mode 都该有样例对"
    return out


@pytest.mark.parametrize("mode_key", sorted(agents_catalog.SPEC_BY_KEY))
def test_input_sample_is_advisory_clean(mode_key: str) -> None:
    """关卡 1：样例自己不能触发 advisory（agent 侧同一条 schema）。"""
    stage, mode = mode_key.split(".")
    pair = next(p for p in _sample_pairs() if p[0] == mode_key)
    errors = list(
        jsonschema.Draft202012Validator(agent_input_schema(stage, mode)).iter_errors(pair[1])
    )
    problems = "; ".join(f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in errors[:5])
    assert not errors, f"{mode_key} input 样例触发 advisory：{problems}"


@pytest.mark.parametrize("mode_key", sorted(agents_catalog.SPEC_BY_KEY))
def test_input_sample_wraps_into_valid_wire(mode_key: str) -> None:
    """关卡 2：照样例真投——包成两段式后必须过 wire schema。"""
    stage, mode = mode_key.split(".")
    pair = next(p for p in _sample_pairs() if p[0] == mode_key)
    wire = wrap_input(pair[1], task_id=TASK_ID, run_id=None, step_id="s1", attempt=1)
    assert wire.get("orchestrator", {}).get("task_id") == TASK_ID, "orchestrator 区必须带上信封 task_id"
    payload = {"mode": mode, "input": wire}
    jsonschema.Draft202012Validator(wire_input_schema(stage, mode)).validate(payload)


@pytest.mark.parametrize("mode_key", sorted(agents_catalog.SPEC_BY_KEY))
def test_output_sample_satisfies_hard_contract(mode_key: str) -> None:
    """关卡 3：出参契约不放宽，样例必须过 validate_stage_contract。"""
    stage, mode = mode_key.split(".")
    pair = next(p for p in _sample_pairs() if p[0] == mode_key)
    jsonschema.Draft202012Validator(validate_stage_contract(stage, "output", mode)).validate(pair[2])
