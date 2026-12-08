"""契约测试：``modes_detail`` 必须覆盖全部 mode，且与真实运行样本（golden）互证。

三件事：
1. **全覆盖**：``x-mode-authority`` 里每个 mode 都要有 modes_detail 条目，
   否则等于该 mode 又退回「按 stage 并集松校验」。
2. **与运行事实一致**：golden 里真实发生过的每一次 step，其入参必须过
   ``validate_stage_contract(stage, "input", mode)`` 的信封校验，其出参键必须落在
   per-mode 的 required/properties 里。契约收紧但不失真，靠这里保证。
3. **生成物不漂移**：``modes_detail`` 是 ``tools/gen_modes_detail.py`` 的产物，
   手改 JSON 会被这条拦下（同 ``make sync-common`` 的思路）。

顺带锁住「per-mode 比 stage 级更严」这个语义：verify 必须带 remediation、
bisect 必须带 change_window、gate2 必须带 reproduction —— 这几条正是顶层并集
看不出来、doc 09 §1.1 点名的洞。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tests/fixtures/golden"
GEN = ROOT / "tools/gen_modes_detail.py"

from iqe_orchestrator.common.contracts import (  # noqa: E402
    mode_authority,
    mode_detail,
    validate_stage_contract,
)


def _files() -> list[Path]:
    return sorted(GOLDEN.glob("*.json"))


def _steps() -> list[tuple[str, dict]]:
    return [
        (p.name, st)
        for p in _files()
        for st in (json.loads(p.read_text(encoding="utf-8")).get("steps") or [])
    ]


# ------------------------------------------------------------------ 结构与来源
def test_every_mode_has_a_detail_entry():
    authority = mode_authority()
    missing = [
        f"{stage}.{mode}"
        for stage, modes in authority.items()
        for mode in modes
        if mode_detail(stage, mode) is None
    ]
    assert not missing, f"这些 mode 没有 modes_detail 条目：{missing}"
    assert (
        sum(len(m) for m in authority.values()) == 12
    ), "mode 总数应为 12（reporting.daily 已下线），多了/少了都要先看契约"


def test_modes_detail_is_the_generated_one():
    """committed 的 JSON 必须等于 tools/gen_modes_detail.py 的输出（不许手改）。"""
    r = subprocess.run(
        [sys.executable, str(GEN), "--check"], capture_output=True, text=True, cwd=ROOT, timeout=120
    )
    assert r.returncode == 0, f"modes_detail 已漂移，重跑 tools/gen_modes_detail.py：\n{r.stderr}"


def test_modes_detail_does_not_lose_stage_level_fields():
    """mode 级字段是 stage 级的子集来源，不能凭空造出 stage 级没有的键。"""
    doc = json.loads(
        (
            ROOT / "orchestrator/src/iqe_orchestrator/common/data/schemas/stage-contracts.json"
        ).read_text(encoding="utf-8")
    )
    problems: list[str] = []
    for stage, modes in (doc.get("modes_detail") or {}).items():
        stage_props = set((doc["stages"][stage].get("output") or {}).get("properties") or {})
        for mode, body in modes.items():
            if not body.get("x-observed"):
                continue
            unknown = set((body.get("output") or {}).get("properties") or {}) - stage_props
            if unknown:
                problems.append(f"{stage}.{mode}: 出参出现 stage 级未声明字段 {sorted(unknown)}")
    assert not problems, "；".join(problems)


# ------------------------------------------------------------------ 与 golden 互证
@pytest.mark.parametrize(
    "fixture_name,step",
    _steps(),
    ids=[f"{Path(f).stem}:{st['stage']}.{st['mode']}" for f, st in _steps()],
)
def test_golden_input_passes_mode_schema(fixture_name: str, step: dict):
    stage, mode = step["stage"], step["mode"]
    schema = validate_stage_contract(stage, "input", mode)
    # 校验前先确认这不是"mode 参数没生效"——单 mode 的 enum 必须收紧到本 mode
    assert schema["properties"]["mode"] == {"enum": [mode]}
    jsonschema.validate(instance={"mode": mode, "input": step.get("input") or {}}, schema=schema)


@pytest.mark.parametrize(
    "fixture_name,step",
    _steps(),
    ids=[f"{Path(f).stem}:{st['stage']}.{st['mode']}" for f, st in _steps()],
)
def test_golden_output_matches_mode_schema(fixture_name: str, step: dict):
    """golden 只冻结了出参的键与类型（值里有可变文本），因此按 required + type 对账。"""
    stage, mode = step["stage"], step["mode"]
    schema = validate_stage_contract(stage, "output", mode)
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    keys = set(step.get("output_keys") or [])
    types = step.get("output_types") or {}

    missing = required - keys
    assert not missing, f"{stage}.{mode} 出参缺 required 字段 {sorted(missing)}（{fixture_name}）"

    for key, observed in types.items():
        spec = props.get(key)
        if not isinstance(spec, dict) or "type" not in spec:
            continue
        allowed = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        if observed == "number":
            assert (
                "number" in allowed or "integer" in allowed
            ), f"{stage}.{mode}.{key} 类型 {observed} 不在 {allowed}"
        else:
            assert observed in allowed, f"{stage}.{mode}.{key} 类型 {observed} 不在 {allowed}"


# ------------------------------------------------------------------ 收紧语义不许退回去
@pytest.mark.parametrize(
    "stage,mode,field",
    [
        ("reproduction", "verify", "remediation"),
        ("reviewer", "gate2", "remediation"),
        ("reviewer", "gate2", "reproduction"),
        ("reviewer", "gate3", "regression"),
        ("reviewer", "gate3", "ticketing"),
        ("regression", "bisect", "change_window"),
        ("regression", "bisect", "baseline"),
    ],
)
def test_upstream_dependency_is_declared(stage: str, mode: str, field: str):
    """这些字段是单 mode 的真实依赖，顶层并集里看不出来，必须在 modes_detail 里是 required。"""
    detail = mode_detail(stage, mode) or {}
    assert field in (
        (detail.get("input") or {}).get("required") or []
    ), f"{stage}.{mode} 应把 {field} 列为 required 入参"


@pytest.mark.parametrize(
    "stage,mode,field",
    [("reproduction", "evidence", "remediation"), ("regression", "check", "change_window")],
)
def test_dependency_not_claimed_where_absent(stage: str, mode: str, field: str):
    """反过来：没用到依赖的 mode 不许声称它必需，否则 plan 校验会误报。"""
    detail = mode_detail(stage, mode) or {}
    assert field not in ((detail.get("input") or {}).get("required") or [])


def test_missing_dependency_is_rejected():
    """负例：verify 少了 remediation，按 mode 校验必须拒；按 stage 并集则放过（这正是要修的洞）。"""
    step = next(
        st
        for p in _files()
        for st in json.loads(p.read_text(encoding="utf-8"))["steps"]
        if st["mode"] == "verify"
    )
    payload = dict(step["input"])
    payload.pop("remediation", None)
    envelope = {"mode": "verify", "input": payload}

    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            instance=envelope, schema=validate_stage_contract("reproduction", "input", "verify")
        )
    # 不带 mode 时仍是历史行为（放行），说明两种口径的差异真实存在
    jsonschema.validate(instance=envelope, schema=validate_stage_contract("reproduction", "input"))


def test_mode_none_keeps_legacy_behaviour():
    """不传 mode 的行为必须与改造前一致，否则老调用方会被莫名收紧。"""
    for stage in mode_authority():
        for which in ("input", "output"):
            assert validate_stage_contract(stage, which) == validate_stage_contract(
                stage, which, None
            )
