"""画布字段驱动分支的运行时求值器（doc 03「画布接管执行」P4 落地）。

执行层从此有两种路由模式（graph._step）：

- **内置/registry 计划**：``on: {verb: route}`` 查表，动词来自 nodes.json 的 verb 策略折叠；
- **画布计划**（``plan_source == "canvas"``）：按 ``branch_map[step_id]`` 的 ``when`` 条件
  对本步出参求值，产出与查表模式**完全同形**的 route 字典——jump/回炉/invalidation/
  max_loops 全部复用 ``_advance`` 的既有机制，行为零分叉。

分支形状来自 :func:`workflow_compile._branch_view` 的归一化产物：
``{id, verb, when: {field, op, value?}?, to | jump_to | end?, set_status?, max_loops?, fallback?}``。

语义约定（与 validate_canvas 的编译期把门互为补充）：

- 求值顺序 = 画布声明顺序，但 ``fallback: true`` 的分支永远排到最后兜底；
- ``__verb``（:data:`VERB_FIELD`）是保留字段名：取 ``resolve_verb`` 折出来的动词；
- 字段缺失：``exists`` 不中、``not_exists`` 中，其余操作符一律不命中并记 trace note；
- 类型错配（如 ``>=`` 遇到字符串）不命中并记 note——**不抛异常**，一条分支的坏条件
  不该炸掉整个任务；
- 全不命中且没有 fallback → 调用方按 ``branch_unmatched`` 阻断（出参本身合法，不进 DLQ）。
"""

from __future__ import annotations

import re
from typing import Any

from .workflow_compile import VERB_FIELD

_NUMERIC = (int, float)


def _match_when(
    when: dict[str, Any], output: dict[str, Any], verb: str | None
) -> tuple[bool, str | None]:
    """单条 when 条件求值。返回 ``(命中?, note)``；note 是「为什么不命中」，进 trace。"""
    field = when.get("field") or ""
    op = when.get("op") or "exists"
    expected = when.get("value")

    if field == VERB_FIELD:
        if verb is None:
            return (op == "not_exists"), None
        present, value = True, verb
    else:
        present = field in output
        value = output.get(field)

    if op == "exists":
        return present, None
    if op == "not_exists":
        return not present, None
    if not present:
        return False, f"field_missing:{field}"
    if op == "==":
        return value == expected, None
    if op == "!=":
        return value != expected, None
    if op in ("in", "not_in"):
        if not isinstance(expected, list):
            return False, f"bad_value:{op} 的 value 必须是数组"
        hit = (value in expected) if op == "in" else (value not in expected)
        return hit, None
    if op in (">=", "<="):
        bad = (
            isinstance(value, bool)
            or not isinstance(value, _NUMERIC)
            or isinstance(expected, bool)
            or not isinstance(expected, _NUMERIC)
        )
        if bad:
            return False, f"type_mismatch:{op} 需要数值对数值"
        return (value >= expected) if op == ">=" else (value <= expected), None
    if op == "regex":
        if not isinstance(expected, str):
            return False, "bad_value:regex 的 value 必须是字符串"
        try:
            return bool(re.search(expected, str(value))), None
        except re.error:
            return False, "bad_value:regex 非法正则"
    return False, f"bad_op:{op}"


def pick_branch(
    branches: list[dict[str, Any]], output: dict[str, Any], verb: str | None
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """按序求值分支列表，返回 ``(命中的分支 or None, notes)``。

    notes 是显式不命中的原因列表（缺字段/类型错配等），调用方写进 trace 供排障。
    """
    ordered = [b for b in branches if not b.get("fallback")] + [
        b for b in branches if b.get("fallback")
    ]
    notes: list[dict[str, str]] = []
    for br in ordered:
        if br.get("fallback"):
            # 兜底 = 无条件命中（YAML ``default:`` 语义），不再求值它的 when——
            # 旧版编译曾把合成 verb 变成 ``__verb ==`` 挂在 fallback 上，这里对已发布的旧行同样无条件。
            return br, notes
        when = br.get("when")
        if not when:
            # 归一化后的分支必有 when 或 verb；走到这里说明是无条件兜底（防御式接受）
            return br, notes
        hit, note = _match_when(when, output, verb)
        if hit:
            return br, notes
        if note:
            notes.append({"branch": str(br.get("id") or ""), "note": note})
    return None, notes


def route_from_branch(branch: dict[str, Any]) -> dict[str, Any] | None:
    """把命中的分支翻成 ``_advance`` 认得的 route 字典（jump/end/next 三选一）。"""
    route: dict[str, Any] = {}
    if branch.get("jump_to"):
        route["jump"] = branch["jump_to"]
    elif branch.get("end"):
        route["end"] = True
    elif branch.get("to"):
        route["next"] = branch["to"]
    else:
        return None
    if branch.get("set_status"):
        route["set_status"] = branch["set_status"]
    if branch.get("max_loops") is not None:
        route["max_loops"] = int(branch["max_loops"])
    return route
