"""画布分支求值器单元测试（doc 03 画布接管执行）。

覆盖：九个操作符的命中/不命中、字段缺失与类型错配的 note、__verb 保留字段、
fallback 兜底顺序、route_from_branch 的三选一同形输出。
"""

from __future__ import annotations

import pytest

from iqe_orchestrator import workflow_runtime as wr

pytestmark = pytest.mark.unit


def _w(field: str, op: str, value=None) -> dict:
    when = {"field": field, "op": op}
    if value is not None:
        when["value"] = value
    return when


# --------------------------------------------------------------------------- 操作符矩阵


@pytest.mark.parametrize(
    ("when", "output", "hit", "has_note"),
    [
        # == / !=
        (_w("verdict", "==", "approve"), {"verdict": "approve"}, True, False),
        (_w("verdict", "==", "approve"), {"verdict": "reject"}, False, False),
        (_w("verdict", "!=", "approve"), {"verdict": "reject"}, True, False),
        (_w("verdict", "==", 3), {"verdict": "3"}, False, False),  # 类型不同不命中
        # in / not_in
        (_w("decision", "in", ["internal", "external"]), {"decision": "internal"}, True, False),
        (_w("decision", "in", ["internal"]), {"decision": "none"}, False, False),
        (_w("decision", "not_in", ["internal"]), {"decision": "external"}, True, False),
        (_w("decision", "in", "internal"), {"decision": "internal"}, False, True),  # value 不是数组
        (_w("decision", "not_in", ["x"]), {"decision": "y"}, True, False),
        # exists / not_exists（唯一认字段缺失的两个）
        (_w("requested_info", "exists"), {"requested_info": []}, True, False),
        (_w("requested_info", "exists"), {}, False, False),
        (_w("requested_info", "not_exists"), {}, True, False),
        (_w("verdict", "==", "approve"), {}, False, True),  # 缺字段：note
        (_w("verdict", "in", ["a"]), {}, False, True),
        # >= / <=（数值限定；bool 不算数值）
        (_w("confidence", ">=", 0.8), {"confidence": 0.9}, True, False),
        (_w("confidence", ">=", 0.8), {"confidence": 0.7}, False, False),
        (_w("evidence_count", "<=", 3), {"evidence_count": 3}, True, False),
        (_w("confidence", ">=", 0.8), {"confidence": "high"}, False, True),  # 类型错配 note
        (_w("confidence", ">=", 0.8), {"confidence": True}, False, True),  # bool 不算数值
        (_w("confidence", ">=", "x"), {"confidence": 1}, False, True),  # 期望值非数值
        # regex
        (_w("signature", "regex", r"timeout-\d+"), {"signature": "timeout-42"}, True, False),
        (_w("signature", "regex", r"^ok"), {"signature": "nope"}, False, False),
        (_w("signature", "regex", r"[("), {"signature": "x"}, False, True),  # 非法正则防御
        (_w("signature", "regex", 5), {"signature": "x"}, False, True),  # 期望值非字符串
        # 非法 op（validate_canvas 把门后不该出现，运行期防御）
        (_w("verdict", "~=", "a"), {"verdict": "a"}, False, True),
    ],
)
def test_operators(when: dict, output: dict, hit: bool, has_note: bool) -> None:
    got, note = wr._match_when(when, output, verb=None)
    assert got is hit
    assert bool(note) is has_note


# --------------------------------------------------------------------------- __verb 保留字段


def test_verb_field_match() -> None:
    hit, note = wr._match_when(_w("__verb", "==", "approve"), {"verdict": "approve"}, verb="approve")
    assert hit and note is None


def test_verb_field_mismatch() -> None:
    hit, _ = wr._match_when(_w("__verb", "==", "approve"), {"verdict": "reject"}, verb="needs_info")
    assert not hit


def test_verb_none_only_not_exists_hits() -> None:
    assert wr._match_when(_w("__verb", "exists"), {}, verb=None) == (False, None)
    assert wr._match_when(_w("__verb", "not_exists"), {}, verb=None) == (True, None)
    assert wr._match_when(_w("__verb", "==", "approve"), {}, verb=None) == (False, None)


# --------------------------------------------------------------------------- pick_branch 顺序与 fallback


def _br(bid: str, **kw) -> dict:
    out = {"id": bid}
    out.update(kw)
    return out


def test_first_match_wins_declaration_order() -> None:
    out = {"decision": "external"}
    brs = [
        _br("a", when=_w("decision", "==", "internal"), to="x"),
        _br("b", when=_w("decision", "==", "external"), to="y"),
        _br("c", when=_w("decision", "==", "external"), to="z"),
    ]
    picked, notes = wr.pick_branch(brs, out, verb=None)
    assert picked is brs[1]
    assert notes == []


def test_fallback_moves_to_back() -> None:
    out = {"decision": "external"}
    brs = [
        _br("fb", fallback=True, to="fallback"),
        _br("hit", when=_w("decision", "==", "external"), to="real"),
    ]
    picked, _ = wr.pick_branch(brs, out, verb=None)
    assert picked is brs[1]  # fallback 声明在前也要排最后


def test_fallback_when_nothing_matches() -> None:
    brs = [
        _br("a", when=_w("decision", "==", "internal"), to="x"),
        _br("fb", fallback=True, to="y"),
    ]
    picked, notes = wr.pick_branch(brs, {"decision": "none"}, verb=None)
    assert picked is brs[1]
    assert notes == []  # 条件不中本身不产生 note（note 只记缺字段/类型错配）


def test_all_miss_returns_none_with_notes() -> None:
    brs = [
        _br("a", when=_w("missing_field", "==", 1), to="x"),
        _br("b", when=_w("confidence", ">=", 0.5), to="y"),
    ]
    picked, notes = wr.pick_branch(brs, {"confidence": "high"}, verb=None)
    assert picked is None
    assert [n["note"] for n in notes] == ["field_missing:missing_field", "type_mismatch:>= 需要数值对数值"]


def test_unconditional_branch_defensive_accept() -> None:
    picked, _ = wr.pick_branch([_br("u", to="x")], {}, verb=None)
    assert picked is not None


# --------------------------------------------------------------------------- route_from_branch


def test_route_jump_shape() -> None:
    br = _br("b", jump_to="f1", max_loops=2, set_status="triaged")
    assert wr.route_from_branch(br) == {"jump": "f1", "max_loops": 2, "set_status": "triaged"}


def test_route_end_shape() -> None:
    br = _br("b", end=True, set_status="closed_rejected")
    assert wr.route_from_branch(br) == {"end": True, "set_status": "closed_rejected"}


def test_route_next_shape() -> None:
    br = _br("b", to="tk")
    assert wr.route_from_branch(br) == {"next": "tk"}


def test_route_jump_wins_over_others() -> None:
    br = _br("b", jump_to="f1", to="x", end=True)
    assert wr.route_from_branch(br) == {"jump": "f1"}


def test_route_no_target_none() -> None:
    assert wr.route_from_branch(_br("b", when=_w("v", "exists"))) is None
