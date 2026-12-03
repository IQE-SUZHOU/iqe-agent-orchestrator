"""workflow 编译器与画布校验的单测（离线，不连库、不连总线）。

钉住三件事：
  1. 种子画布编译出的执行计划与今天的 workflows/s2_full.yaml **语义等价**（11 步、三闸门、两处回炉）；
  2. 画布校验把「画布合法但计划非法」的坑堵在前端（不可达、悬空目标、去向二义、字段不存在）；
  3. 回炉（jump_to）不是环——禁环只约束前向，否则「闸门 2 打回修复」根本画不出来。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from iqe_orchestrator import workflow_compile as wc
from iqe_orchestrator.plan import normalize_steps, validate_plan

SEED_CANVAS = Path(wc.__file__).parent / "workflows" / "orchestration.canvas.json"
S2_FULL = Path(wc.__file__).parent / "common/data/workflows/s2_full.yaml"


def _canvas(nodes: list[dict], edges: list[dict] | None = None) -> dict:
    return {
        "key": wc.WORKFLOW_KEY,
        "title": "测试画布",
        "nodes": nodes,
        "edges": edges or [],
    }


def _node(nid: str, mode: str, branches: list[dict], seq: int | None = None) -> dict:
    node = {"id": nid, "mode": mode, "x": 0, "y": 0, "branches": branches}
    if seq is not None:
        node["seq"] = seq
    return node


def _branch(bid: str, *, verb: str = "", **kw: object) -> dict:
    out: dict = {"id": bid}
    if verb:
        out["verb"] = verb
    out.update(kw)
    return out


def _plan_doc(steps: list[dict]) -> dict:
    return {
        "plan_id": "0" * 26,
        "version": 1,
        "source": "workflow",
        "workflow_key": wc.WORKFLOW_KEY,
        "signal": "error",
        "scope": "subtask",
        "degraded": False,
        "created_at": "2026-01-01T00:00:00+00:00",
        "steps": steps,
        "validator": "plan-validator/v1",
    }


# --------------------------------------------------------------------------- 种子画布


def test_seed_canvas_compiles_clean() -> None:
    canvas = json_load(SEED_CANVAS)
    result = wc.compile_canvas(canvas)
    assert result["canvas_violations"] == [], result["canvas_violations"]
    assert result["violations"] == [], result["violations"]
    assert result["ok"] is True
    # monitor.scan 是伪入口，不产生 step：12 节点 → 11 步（与线上 s2_full 同宽）
    assert result["step_count"] == 11


def json_load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_seed_canvas_matches_s2_full_semantics() -> None:
    """种子画布必须复刻今天线上跑的那条流程，否则切「唯一 workflow」就是行为变更。"""
    original = normalize_steps(yaml.safe_load(S2_FULL.read_text(encoding="utf-8"))["steps"])
    compiled = wc.steps_from_canvas(json_load(SEED_CANVAS))
    assert [s["id"] for s in compiled] == [s["id"] for s in original], "编译顺序必须与原 steps 一致"
    for want, got in zip(original, compiled, strict=True):
        # 原 steps 的每条显式路由都必须原样存在（含 set_status / max_loops / jump）
        for verb, route in (want.get("on") or {}).items():
            assert got.get("on", {}).get(verb) == route, f"{want['id']}.{verb} 路由被编译改了"
        # 没有显式路由的节点：画布上是一条前向边 → 编译成 done 兜底，执行语义等价（顺序下一步）
        if not want.get("on"):
            assert set(got.get("on", {})) == {"done"}, f"{want['id']} 多出路由：{got.get('on')}"
        assert float(got.get("timeout_s", 0.0)) == float(want.get("timeout_s", 0.0))


def test_seed_canvas_branch_map_carries_jump_and_status() -> None:
    branch_map = wc.branch_map_from_canvas(json_load(SEED_CANVAS))
    g2 = {b["id"]: b for b in branch_map["g2"]}
    rework = next(b for b in g2.values() if b.get("jump_to"))
    assert rework["verb"] == "rework"
    assert rework["jump_to"] == "r1"
    assert rework["max_loops"] == 2
    assert rework["set_status"] == "remediated"
    # 每个分支都带 when：字段驱动的执行形态（P4 起执行层按它判断，不再只按动词查表）
    for step_id, branches in branch_map.items():
        for br in branches:
            assert br.get("when"), f"{step_id} 的分支 {br['id']} 缺 when 条件"


# --------------------------------------------------------------------------- 画布校验


def test_jump_edges_are_not_cycles_in_the_seed_canvas() -> None:
    """禁环只禁前向：线上那条流程有三处回炉，画布必须画得出来。

    今天的草稿校验（validate_draft 禁一切有向环）表达不了 s2_full 的 rework/needs_info，
    这条用例钉住「回炉不是环」的编译语义，并确认编译产物仍过今天的 validate_plan。
    """
    canvas = json_load(SEED_CANVAS)
    errors = wc.validate_canvas(canvas)
    assert errors == [], errors
    jumps = sorted(
        (step_id, br["jump_to"])
        for step_id, branches in wc.branch_map_from_canvas(canvas).items()
        for br in branches
        if br.get("jump_to")
    )
    assert jumps == [("g1", "t1"), ("g2", "r1"), ("g3", "k1")], jumps
    steps = {s["id"]: s for s in wc.steps_from_canvas(canvas)}
    assert steps["g2"]["on"]["rework"] == {"jump": "r1", "max_loops": 2, "set_status": "remediated"}
    assert steps["g1"]["on"]["needs_info"]["jump"] == "t1"
    assert validate_plan(_plan_doc(list(steps.values()))) == []


def test_forward_cycle_is_rejected() -> None:
    canvas = _canvas(
        [
            _node("m1", "monitor.scan", [_branch("bm", verb="done", to="t1")]),
            _node("t1", "triage.classify", [_branch("bt", verb="done", to="g2")]),
            _node("g2", "reviewer.gate2", [_branch("bga", verb="approve", to="t1")]),
            _node("p1", "reporting.subtask", [_branch("bp", verb="done", end=True)]),
        ]
    )
    errors = wc.validate_canvas(canvas)
    assert any("前向存在环" in e["message"] for e in errors), errors


def test_unreachable_node_and_missing_target_are_reported() -> None:
    canvas = _canvas(
        [
            _node("m1", "monitor.scan", [_branch("bm", verb="done", to="t1")]),
            _node("t1", "triage.classify", [_branch("bt", verb="done", to="ghost")]),
            _node("orphan", "remediation.fix", [_branch("bo", verb="done", to="p1")]),
            _node("p1", "reporting.subtask", [_branch("bp", verb="done", end=True)]),
        ]
    )
    errors = {e["path"]: e["message"] for e in wc.validate_canvas(canvas)}
    assert any("目标节点不存在" in m for m in errors.values()), errors
    assert any("不可达" in m for m in errors.values()), errors


def test_branch_without_target_is_a_dead_end() -> None:
    canvas = _canvas(
        [
            _node("m1", "monitor.scan", [_branch("bm", verb="done", to="t1")]),
            _node("t1", "triage.classify", [_branch("bt", verb="done")]),  # 没有 to / jump_to / end
            _node("p1", "reporting.subtask", [_branch("bp", verb="done", end=True)]),
        ]
    )
    errors = wc.validate_canvas(canvas)
    assert any("三选一" in e["message"] for e in errors), errors


def test_branch_field_must_exist_in_contract_output() -> None:
    """字段驱动分支的字段必须是该 mode 契约里的输出字段，否则分支永远不会命中。"""
    canvas = _canvas(
        [
            _node("m1", "monitor.scan", [_branch("bm", verb="done", to="t1")]),
            _node(
                "t1",
                "triage.classify",
                [_branch("bt", when={"field": "not_a_field", "op": "==", "value": "x"}, to="p1")],
            ),
            _node("p1", "reporting.subtask", [_branch("bp", verb="done", end=True)]),
        ]
    )
    errors = wc.validate_canvas(canvas)
    assert any("没有输出字段 not_a_field" in e["message"] for e in errors), errors
    assert any("$" in e["path"] and "when.field" in e["path"] for e in errors), errors


def test_field_driven_branch_compiles_into_branch_map_with_when() -> None:
    """同一个 mode 的不同字段值走不同分支：画布 → branch_map 的 when 必须原样保留。"""
    canvas = _canvas(
        [
            _node("m1", "monitor.scan", [_branch("bm", verb="done", to="t1")]),
            _node(
                "t1",
                "triage.classify",
                [
                    _branch("b_int", verb="done", when={"field": "path", "op": "==", "value": "internal"}, to="r1"),
                    _branch("b_ext", verb="done", when={"field": "path", "op": "==", "value": "external"}, to="p1"),
                ],
            ),
            _node("r1", "remediation.fix", [_branch("br", verb="done", to="p1")]),
            _node("p1", "reporting.subtask", [_branch("bp", verb="done", end=True)]),
        ]
    )
    assert wc.validate_canvas(canvas) == []
    branch_map = wc.branch_map_from_canvas(canvas)
    whens = {b["when"]["value"]: b for b in branch_map["t1"]}
    assert whens["internal"]["to"] == "r1"
    assert whens["external"]["to"] == "p1"


def test_canvas_that_compiles_to_illegal_plan_is_blocked() -> None:
    """画布级合法 ≠ 计划合法：编译产物必须再过一遍 validate_plan（V0–V12）。"""
    canvas = _canvas(
        [
            _node("m1", "monitor.scan", [_branch("bm", verb="done", to="r1")]),
            # 缺 triage 开头、缺 gate1：signal=error 的 V4 会判死
            _node("r1", "remediation.fix", [_branch("br", verb="done", to="p1")]),
            _node("p1", "reporting.subtask", [_branch("bp", verb="done", end=True)]),
        ]
    )
    result = wc.compile_canvas(canvas)
    assert result["ok"] is False
    assert result["violations"], "必须把计划违规带出来，不能只报画布通过"


def test_unknown_mode_is_rejected() -> None:
    canvas = _canvas(
        [
            _node("m1", "monitor.scan", [_branch("bm", verb="done", to="x1")]),
            _node("x1", "reviewer.gate9", [_branch("bx", verb="done", to="p1")]),
            _node("p1", "reporting.subtask", [_branch("bp", verb="done", end=True)]),
        ]
    )
    errors = wc.validate_canvas(canvas)
    assert any("未知 mode" in e["message"] for e in errors), errors


def test_jump_with_non_jump_verb_is_rejected() -> None:
    canvas = _canvas(
        [
            _node("m1", "monitor.scan", [_branch("bm", verb="done", to="t1")]),
            _node("t1", "triage.classify", [_branch("bt", verb="done", to="g2")]),
            _node(
                "g2",
                "reviewer.gate2",
                [
                    _branch("bga", verb="approve", to="p1"),
                    _branch("brw", verb="approve", jump_to="t1"),  # approve 不能回炉
                ],
            ),
            _node("p1", "reporting.subtask", [_branch("bp", verb="done", end=True)]),
        ]
    )
    errors = wc.validate_canvas(canvas)
    assert any("回炉分支的动词" in e["message"] for e in errors), errors


@pytest.mark.parametrize("mode_key", ["monitor.scan", "reporting.subtask"])
def test_monitor_never_becomes_a_step(mode_key: str) -> None:
    """monitor 只能由 Scheduler 触发（V2）；reporting.subtask 必须是终态。"""
    canvas = _canvas(
        [
            _node("m1", "monitor.scan", [_branch("bm", verb="done", to="p1")]),
            _node("p1", mode_key, [_branch("bp", verb="done", end=True)]),
        ]
    )
    steps = wc.steps_from_canvas(canvas)
    # monitor 只能由 Scheduler 触发（V2）：伪入口不产生 step
    assert all(s["stage"] != "monitor" for s in steps)
    if mode_key.startswith("monitor"):
        assert steps == []
    else:
        assert [s["stage"] for s in steps] == ["reporting"]
