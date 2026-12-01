"""契约版本单测：时间戳版本、变更分级、pin 校验与 V11/V12（全部离线）。

口径（docs/architecture/10 §2/§4.3）：
- 版本号系统生成，默认 UTC 时间戳 ``YYYY.MM.DD.HHMMSS``，严格递增；
- 变更说明必填，没有说明就不许发版；
- 指纹只看有效字段契约，改 description 不算新版本；
- pin = 完整版本 + 指纹：内容不变放行、MINOR 落后只告警、breaking 变更阻断。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from iqe_orchestrator.common import contract_versions as cv
from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.plan import builtin_plan, plan_from_dict, validate_plan

pytestmark = pytest.mark.unit

SRC = (
    Path(__file__).resolve().parents[1]
    / "src/iqe_orchestrator/common/data/schemas/stage-contracts.json"
)


# ------------------------------------------------------------------ 夹具
def _spec(*, output: dict | None = None, required: list[str] | None = None) -> dict:
    fields = output or {}
    return {
        "input": {"fields": {}, "required": []},
        "output": {
            "fields": fields,
            "required": required if required is not None else sorted(fields),
        },
    }


@pytest.fixture()
def schemas(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把整套 schemas 复制到临时目录，并让 cfg.schemas_dir 指过去（不污染仓库）。"""
    shutil.copytree(SRC.parent, tmp_path, dirs_exist_ok=True)
    monkeypatch.setattr(cfg, "schemas_dir", str(tmp_path))
    return tmp_path


def _doc(path: Path) -> dict:
    return json.loads((path / "stage-contracts.json").read_text(encoding="utf-8"))


def _doc_with(prop: dict) -> dict:
    """最小契约文档：只用来验证「指纹只看有效字段」 。"""
    body = {"type": "object", "properties": prop, "required": []}
    return {
        "$defs": {},
        "stages": {"reviewer": {"input": body, "output": body}},
        "modes_detail": {
            "reviewer": {"gate1": {"input": {"properties": {}}, "output": {"properties": prop}}}
        },
    }


# ------------------------------------------------------------------ 版本号 / 指纹
def test_version_is_timestamp_and_strictly_increasing():
    v = cv.now_version()
    assert cv.VERSION_RE.match(v), v
    # floor 在未来时也必须严格大于 floor（同秒发布不会撞号）
    assert cv.now_version("2099.01.01.000000") == "2099.01.01.000001"


def test_fingerprint_ignores_description_but_not_type():
    def fingerprint(prop: dict) -> str:
        return cv.spec_digest(cv.mode_spec("reviewer", "gate1", doc=_doc_with(prop)))

    same_kind = fingerprint({"decision": {"type": "string", "description": "改个说法"}})
    assert fingerprint({"decision": {"type": "string", "description": "换个说法"}}) == same_kind
    assert fingerprint({"decision": {"type": "integer", "description": "改个说法"}}) != same_kind


# ------------------------------------------------------------------ 变更分级
def test_classify_breaking_cases():
    prev = _spec(
        output={
            "decision": {"type": "string", "enum": ["internal", "external"]},
            "confidence": {"type": "number"},
        }
    )
    cur = _spec(
        output={
            "decision": {"type": "string", "enum": ["internal"]},  # 收窄枚举
            "confidence": {"type": "string"},  # 改类型
            "owner": {"type": "string"},  # 新增必填
        }
    )
    level, changes = cv.classify(prev, cur)
    kinds = {c["kind"] for c in changes}
    assert level == cv.LEVEL_BREAKING
    assert {"enum_narrowed", "type_changed", "field_added"} <= kinds


def test_classify_field_removed_is_breaking():
    level, changes = cv.classify(
        _spec(output={"decision": {"type": "string"}, "notes": {"type": "string"}}),
        _spec(output={"notes": {"type": "string"}}),
    )
    assert level == cv.LEVEL_BREAKING
    assert {c["field"] for c in changes} == {"output.decision"}
    assert "field_removed" in {c["kind"] for c in changes}


def test_classify_compatible_cases():
    prev = _spec(output={"decision": {"type": "string", "enum": ["internal", "external"]}})
    cur = _spec(
        output={
            "decision": {"type": "string", "enum": ["internal", "external", "none"]},
            "owner": {"type": "string"},  # 新增可选
        },
        required=["decision"],
    )
    level, changes = cv.classify(prev, cur)
    assert level == cv.LEVEL_COMPATIBLE, changes
    assert {c["kind"] for c in changes} == {"enum_widened", "field_added"}


# ------------------------------------------------------------------ 发布（stamp）
def test_stamp_requires_change_note(schemas: Path):
    for note in ("", "  ", "fix"):
        with pytest.raises(ValueError):
            cv.plan_stamp(_doc(schemas), None, note=note)


def test_stamp_initial_then_compatible_then_breaking(schemas: Path):
    doc = _doc(schemas)
    ledger, report = cv.plan_stamp(doc, None, note="初始基线", at="2026-01-01T00:00:00.000Z")
    assert len(report) == 12 and {r["level"] for r in report} == {cv.LEVEL_INITIAL}
    cv.write_ledger(ledger, schemas)

    pin = cv.pin_for("triage", "classify")
    assert pin and cv.check_pin(pin, "triage", "classify")["status"] == cv.PIN_OK

    # 1) 加一个可选字段 + 改 description：只发 compatible 版本，老 pin 只告警
    doc["modes_detail"]["triage"]["classify"]["output"]["properties"]["os_stage"][
        "description"
    ] = "换个说法"
    doc["modes_detail"]["triage"]["classify"]["output"]["properties"]["owner_team"] = {
        "type": "string",
        "description": "新增可选字段",
    }
    ledger2, report2 = cv.plan_stamp(doc, ledger, note="triage 增加 owner_team 可选字段")
    assert [r["mode"] for r in report2] == ["triage.classify"], report2
    assert report2[0]["level"] == cv.LEVEL_COMPATIBLE
    assert report2[0]["version"] > pin["version"]
    cv.write_ledger(ledger2, schemas)
    behind = cv.check_pin(pin, "triage", "classify")
    assert behind["status"] == cv.PIN_MINOR_BEHIND
    assert behind["changes"], "落后也要说清差在哪"

    # 2) 删掉 gate1 的 decision：breaking，钉旧版的会阻断
    gate1_pin = cv.pin_for("reviewer", "gate1")
    # 有效契约 = stage 级 ∪ mode 级，所以「删字段」两处都要删（agent 侧就是这么删的）
    for props in (
        doc["modes_detail"]["reviewer"]["gate1"]["output"]["properties"],
        doc["stages"]["reviewer"]["output"]["properties"],
    ):
        props.pop("decision", None)
    ledger3, report3 = cv.plan_stamp(doc, ledger2, note="gate1 删除 decision 字段")
    assert report3[0]["mode"] == "reviewer.gate1"
    assert report3[0]["level"] == cv.LEVEL_BREAKING
    cv.write_ledger(ledger3, schemas)
    drift = cv.check_pin(gate1_pin, "reviewer", "gate1")
    assert drift["status"] == cv.PIN_DRIFT
    assert "decision" in drift["detail"]

    # 3) pin 的版本已查不到 → fail-closed
    ghost = cv.check_pin({"version": "2000.01.01.000000", "digest": "0" * 12}, "triage", "classify")
    assert ghost["status"] == cv.PIN_DRIFT and ghost["reason"] == "pinned_version_unknown"


def test_stamp_is_idempotent_when_nothing_changed(schemas: Path):
    doc = _doc(schemas)
    ledger, _ = cv.plan_stamp(doc, None, note="初始基线")
    again, report = cv.plan_stamp(doc, ledger, note="只改了说明")
    assert report == []
    assert (
        again["modes"]["triage.classify"]["version"]
        == ledger["modes"]["triage.classify"]["version"]
    )


# ------------------------------------------------------------------ pin 与计划
def test_pin_plan_and_validate_plan(schemas: Path):
    doc = _doc(schemas)
    ledger, _ = cv.plan_stamp(doc, None, note="初始基线")
    cv.write_ledger(ledger, schemas)

    raw = builtin_plan("s2_full", "error").to_dict()
    pinned, missing = cv.pin_plan(raw)
    assert missing == []
    assert all("contract_pin" in s for s in pinned["steps"])
    assert validate_plan(pinned) == []
    # pin 落进 Plan 对象再出来不丢
    assert plan_from_dict(pinned).steps[0].contract_pin.keys() == {"version", "digest"}


def test_validate_rejects_bad_pin_and_drift(schemas: Path):
    doc = _doc(schemas)
    ledger, _ = cv.plan_stamp(doc, None, note="初始基线")
    cv.write_ledger(ledger, schemas)

    raw = builtin_plan("s2_full", "error").to_dict()
    raw["steps"][0]["contract_pin"] = {"version": "1.0", "digest": "0" * 12}
    # 格式非法在 V0（JSON Schema）就被拦下；V11 是兜底（跳过 schema 的调用方）
    assert any("contract_pin" in x for x in validate_plan(raw)), validate_plan(raw)

    # 正确格式但 pin 的版本不在账本里 → V12 阻断（fail-closed）
    raw["steps"][0]["contract_pin"] = {"version": "2000.01.01.000000", "digest": "0" * 12}
    v = validate_plan(raw)
    assert any(x.startswith("V12") for x in v), v


def test_step_roundtrip_keeps_pin(schemas: Path):
    ledger, _ = cv.plan_stamp(_doc(schemas), None, note="初始基线")
    cv.write_ledger(ledger, schemas)

    plan = plan_from_dict(cv.pin_plan(builtin_plan("s2_full", "error").to_dict())[0])
    pin = plan.steps[0].contract_pin
    assert plan.to_dict()["steps"][0]["contract_pin"] == pin
    # 没有 pin 的步骤不写出空对象（保持内置 YAML 原样）
    assert "contract_pin" not in plan.to_dict()["steps"][0].get("on", {})


# ------------------------------------------------------------------ 出参漂移（agent 侧实现漂了）
def test_check_output_catches_agent_drift(schemas: Path):
    ledger, _ = cv.plan_stamp(_doc(schemas), None, note="初始基线")
    cv.write_ledger(ledger, schemas)
    pin = cv.pin_for("reviewer", "gate1")
    good = {
        "case_id": "c1",
        "gate": "gate1",
        "verdict": "approve",
        "checks": [],
        "decision": "internal",
        "notes": "n",
        "quality_scores": {},
        "reason_code": "ok",
        "requested_info": [],
    }
    assert cv.check_output(pin, "reviewer", "gate1", good) == []

    # 1) agent 删掉路由字段
    missing = {k: v for k, v in good.items() if k != "decision"}
    assert [b["kind"] for b in cv.check_output(pin, "reviewer", "gate1", missing)] == ["missing"]

    # 2) 类型漂了（数组变字符串）
    typed = dict(good, requested_info="需要补充")
    assert "type" in {b["kind"] for b in cv.check_output(pin, "reviewer", "gate1", typed)}

    # 3) 枚举越界（路由认不出的新值）
    beyond = dict(good, verdict="lgtm")
    assert "enum" in {b["kind"] for b in cv.check_output(pin, "reviewer", "gate1", beyond)}

    # 4) agent 新增字段不拦
    assert cv.check_output(pin, "reviewer", "gate1", dict(good, brand_new=1)) == []
