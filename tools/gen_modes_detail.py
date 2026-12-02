#!/usr/bin/env python3
"""从 golden fixtures 派生 ``stage-contracts.json`` 的 ``modes_detail`` 段。

为什么要有 modes_detail：``stages.<stage>.input/output`` 是该 stage 全部 mode 的**并集**，
于是「verify 必须带 remediation」「gate2 必须带 reproduction」这类真实依赖在契约里看不出来，
``graph._check_output`` 只能按 stage 级松校验（doc 09 §1.1 的第三个硬编码洞）。
modes_detail 把每个 mode 的输入/输出契约拆开写清，顶层并集保持不动以兼容旧调用方。

派生规则（不靠人记，全部有出处）：
- 字段类型：``tests/fixtures/golden/*.json`` 里真实跑出来的值（``input`` 与 ``output_types``）。
- 子 schema：stage 级已有的同名字段**原样复用**，保住 maxLength / maxItems / $ref 等既有约束。
- input.required = stage 级内层 required ∪（该 mode 观测恒出现 ∩ 上游依赖字段）。
  上游依赖字段只认「来自前序 stage 出参或 subtask 上下文」的那些（见 UPSTREAM_DEPS）；
  纯可选上下文（requested_focus / day 等）不进 required，避免误伤。
- output.required = stage 级 required ∪（该 mode 观测恒出现 ∩ stage 级已声明字段）。
  只收已声明字段，不给契约凭空加长。
- 没有 golden 覆盖的 mode（monitor.scan / reporting.daily 由调度触发，不在 subtask 计划内）
  标记 ``x-observed: false``，其 required 沿用 stage 级，不做无据收紧。

用法::

    ../.venv/bin/python tools/gen_modes_detail.py            # 写回 JSON
    ../.venv/bin/python tools/gen_modes_detail.py --check     # 只比对，不一致退出 1
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS = ROOT / "orchestrator/src/iqe_orchestrator/common/data/schemas/stage-contracts.json"
GOLDEN = ROOT / "tests/fixtures/golden"

#: 上游依赖字段：值来自前序 stage 出参或 subtask 上下文，某 mode 用到就说明该 mode 依赖它。
#: 只有这批字段允许因为「观测恒出现」而进 required，其余字段保持 stage 级 required。
UPSTREAM_DEPS = {
    "signal",
    "path",
    "rca",
    "component",
    "signature",
    "key_frames",
    "confidence",
    "evidence_count",
    "reproduction",
    "remediation",
    "regression",
    "ticketing",
    "kb_fix_refs",
    "baseline",
    "change_window",
    "duplicate_of",
}

#: 观测类型 → JSON Schema type 名（golden 里已归一过一次，这里兜底）。
_TYPE_MAP = {
    "null": "null",
    "boolean": "boolean",
    "number": "number",
    "string": "string",
    "array": "array",
    "object": "object",
}


def _json_type(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "array"
    return "object"


def _merge_types(types: set[str]) -> Any:
    """观测类型集合 → JSON Schema 的 type（单值给字符串，多值给数组）。"""
    norm = sorted({_TYPE_MAP.get(t, t) for t in types})
    # 整数观测成 number 时优先写 integer（golden 里 build 是 int，_jtype 归为 number）
    if norm == ["number"]:
        return ["integer", "number"]
    return norm[0] if len(norm) == 1 else norm


@functools.lru_cache(maxsize=1)
def observe() -> dict:
    """{stage: {mode: {"input": {field: {types,seen}}, "output": {...}}}}"""
    out: dict = {}
    for f in sorted(GOLDEN.glob("*.json")):
        doc = json.loads(f.read_text(encoding="utf-8"))
        for st in doc.get("steps") or []:
            stage, mode = st["stage"], st["mode"]
            slot = out.setdefault(stage, {}).setdefault(
                mode, {"input": {}, "output": {}, "runs": 0, "labels": set()}
            )
            slot["runs"] += 1
            slot["labels"].add(doc.get("label") or f.name)
            for k, v in (st.get("input") or {}).items():
                e = slot["input"].setdefault(k, {"types": set(), "seen": 0})
                e["types"].add(_json_type(v))
                e["seen"] += 1
            for k, tv in (st.get("output_types") or {}).items():
                e = slot["output"].setdefault(k, {"types": set(), "seen": 0})
                e["types"].add(tv)
                e["seen"] += 1
    return out


def _schema_for(field: str, observed: dict[str, Any], stage_schema: dict) -> dict:
    """优先复用 stage 级已声明的子 schema（保住长度/条数等既有约束），否则按观测类型生成。"""
    existing = (stage_schema.get("properties") or {}).get(field)
    if isinstance(existing, dict):
        return json.loads(json.dumps(existing, ensure_ascii=False))
    return {"type": _merge_types(observed["types"])}


def build_mode_detail(
    stage: str, mode: str, slot: dict[str, Any] | None, stage_doc: dict
) -> dict:
    stage_in = stage_doc.get("input") or {}
    stage_out = stage_doc.get("output") or {}
    # 顶层 input 是信封 {mode, input}，业务字段在 input.input 这一层
    inner = (stage_in.get("properties") or {}).get("input") or {}

    if slot is None:
        return {
            "x-observed": False,
            "x-note": "无 golden 覆盖（该 mode 由调度触发，不在 subtask 计划内），沿用 stage 级契约",
            "input": json.loads(json.dumps(inner, ensure_ascii=False)),
            "output": json.loads(json.dumps(stage_out, ensure_ascii=False)),
        }

    in_props: dict[str, Any] = {}
    in_required: list[str] = list(inner.get("required") or [])
    for field, obs in sorted(slot["input"].items()):
        in_props[field] = _schema_for(field, obs, inner)
        if field not in in_required and obs["seen"] == slot["runs"] and field in UPSTREAM_DEPS:
            in_required.append(field)

    out_props: dict[str, Any] = {}
    out_required: list[str] = list(stage_out.get("required") or [])
    for field, obs in sorted(slot["output"].items()):
        out_props[field] = _schema_for(field, obs, stage_out)
        # 只把 stage 级已声明的字段提升为 required，不给契约凭空加字段
        if (
            field not in out_required
            and obs["seen"] == slot["runs"]
            and field in (stage_out.get("properties") or {})
        ):
            out_required.append(field)

    return {
        "x-observed": True,
        "x-observed-runs": slot["runs"],
        "x-source": sorted(slot["labels"]),
        "input": {"type": "object", "properties": in_props, "required": sorted(in_required)},
        "output": {"type": "object", "properties": out_props, "required": sorted(out_required)},
    }


def build(doc: dict) -> dict[str, dict]:
    result: dict[str, dict] = {}
    observed = observe()
    for stage, stage_doc in (doc.get("stages") or {}).items():
        modes = stage_doc.get("modes") or list(
            (doc.get("x-mode-authority") or {}).get(stage, [])
        )
        seen = observed.get(stage, {})
        result[stage] = {
            mode: build_mode_detail(stage, mode, seen.get(mode), stage_doc) for mode in modes
        }
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只比对是否已是最新")
    ns = ap.parse_args()

    doc = json.loads(CONTRACTS.read_text(encoding="utf-8"))
    detail = build(doc)
    old = doc.get("modes_detail")

    if ns.check:
        if old == detail:
            print("modes_detail 已是最新")
            return 0
        print("modes_detail 与 golden/契约不一致，请重跑 tools/gen_modes_detail.py", file=sys.stderr)
        for stage in detail:
            for mode, body in detail[stage].items():
                prev = (old or {}).get(stage, {}).get(mode)
                if prev != body:
                    print(f"  {stage}.{mode}", file=sys.stderr)
        return 1

    # 只替换 modes_detail 这一个 key，其余内容与顺序保持原样
    doc["modes_detail"] = detail
    if "$defs" in doc and "stages" in doc:  # 保持 key 顺序：modes_detail 紧跟 stages 之后
        keys = list(doc)
        keys.remove("modes_detail")
        keys.insert(keys.index("stages") + 1, "modes_detail")
        doc = {k: doc[k] for k in keys}
    CONTRACTS.write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    n = sum(len(v) for v in detail.values())
    covered = sum(1 for v in detail.values() for b in v.values() if b.get("x-observed"))
    print(f"已写入 modes_detail：{n} 个 mode（golden 覆盖 {covered}，其余沿用 stage 级）")
    print(f"文件：{CONTRACTS.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
