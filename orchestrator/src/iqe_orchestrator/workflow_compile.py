"""Workflow 编译器：画布（canvas）→ 可执行 steps，以及反向导出与校验。

背景（PLAN-workflow-single-versioning.md）：编排层要收敛成「唯一 workflow + 版本」，
唯一的可编辑源就是画布；执行层吃的 steps 由本模块编译产出，不再手写 YAML。

画布形状（与 agents_catalog.normalize_draft 一致，分支上多了路由语义）：

    {
      "key": "orchestration", "title": ..., "nodes": [...], "edges": [...]
    }
    节点：{"id": "g1", "mode": "reviewer.gate1", "x": 560, "y": 270, "branches": [分支...]}
    分支：{"id": "ba3i",                       # 画布端口 id，节点内唯一
           "verb": "internal",                # 兼容今天执行层的路由动词（可空，P4 后由 when 决定）
           "when": {"field": "decision", "op": "==", "value": "internal"},   # 字段驱动分支
           # 去向三选一：
           "to": "a4a",                       # 前向目标节点
           "jump_to": "a2",                   # 回炉（指回更早的节点）
           "end": true,                       # 直接终止
           "set_status": "routed_internal",   # 可选：命中后写入 task 状态
           "max_loops": 2}                    # 仅 jump 有效
    连线：{"id": "e3", "from": "g1", "branch": "ba3i", "to": "a4a", "kind": "forward|jump"}

    边只是分支去向的可视化投影：有 `to`/`jump_to` 的分支会自动生成一条边；
    `end` 分支不连线（画布上留空端口 = 这里要人工介入）。
    校验环时 **jump 边不参与**——回炉本来就该指回更早的节点，禁环只约束前向。

编译顺序（拓扑序）决定 steps 顺序：从入口节点起按前向边广度优先，monitor.scan 是
「调度器入口」伪节点，不产生 step（V2：monitor 只能由 Scheduler 触发）。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, UTC
from typing import Any

from .agents_catalog import SPEC_BY_KEY, fields_of
from .plan import JUMP_VERBS, ROUTE_VERBS, STEP_ID, normalize_steps, validate_plan

__all__ = [
    "CANVAS_OP",
    "WORKFLOW_KEY",
    "canvas_from_steps",
    "compile_canvas",
    "steps_from_canvas",
    "validate_canvas",
]

#: 唯一 workflow 的 key（表结构支持多 key，V1 只 seed 这一条，UI 也只开一个入口）。
WORKFLOW_KEY = "orchestration"

#: 分支条件支持的比较符。`__verb` 是保留字段名：取今天 resolve_verb 折出来的动词。
CANVAS_OP = {"==", "!=", "in", "not_in", "exists", "not_exists", ">=", "<=", "regex"}
VERB_FIELD = "__verb"

_FORWARD = "to"
_JUMP = "jump_to"
_END = "end"


# --------------------------------------------------------------------------- 工具


def _split_mode(mode_key: str) -> tuple[str, str]:
    stage, _, mode = mode_key.partition(".")
    return stage, mode


def _branch_view(branch: dict[str, Any]) -> dict[str, Any]:
    """归一一条分支：补齐缺省、剥掉多余键。"""
    out: dict[str, Any] = {
        "id": branch.get("id"),
        "verb": branch.get("verb") or "",
    }
    when = branch.get("when")
    if isinstance(when, dict) and (when.get("field") or when.get("op")):
        out["when"] = {
            "field": when.get("field") or "",
            "op": when.get("op") or "exists",
            **({"value": when.get("value")} if "value" in when else {}),
        }
    elif branch.get("verb") and not branch.get("fallback"):
        # 只写了 verb 的分支：when 补成 `__verb == <verb>`，执行层就一套判断。
        # fallback 分支不补——兜底必须无条件命中（对齐 YAML ``default:``）。画布链路的 verb
        # 多是 canvas_from_draft 为满足校验合成的，拿它当兜底条件会把「default」变成
        # 「verb 恰好等于 done 才走」，实测把 decision=none 的 gate1 卡成 blocked。
        out["when"] = {"field": VERB_FIELD, "op": "==", "value": branch["verb"]}
    for key in (_FORWARD, _JUMP):
        if branch.get(key):
            out[key] = branch[key]
    if branch.get(_END):
        out[_END] = True
    if branch.get("set_status"):
        out["set_status"] = branch["set_status"]
    if branch.get("max_loops") is not None:
        out["max_loops"] = int(branch["max_loops"])
    if branch.get("fallback"):
        out["fallback"] = True
    return out


def _targets(branch: dict[str, Any]) -> list[str]:
    return [b for b in (_FORWARD, _JUMP) if branch.get(b)]


# --------------------------------------------------------------------------- 校验


def validate_canvas(canvas: dict[str, Any]) -> list[dict[str, str]]:
    """画布级校验：形状 + 分支去向唯一 + 前向无环 + 可达性 + 终态唯一。

    返回 ``[{"path","message"}]``（与 agents_catalog.validate_draft 同形状，前端直接标在节点上）。
    """
    errors: list[dict[str, str]] = []
    if not isinstance(canvas, dict):
        return [{"path": "$", "message": "workflow 必须是 JSON 对象"}]
    nodes = canvas.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        return [{"path": "$.nodes", "message": "至少要有 1 个节点"}]

    by_id: dict[str, dict[str, Any]] = {}
    for idx, node in enumerate(nodes):
        path = f"$.nodes[{idx}]"
        if not isinstance(node, dict):
            errors.append({"path": path, "message": "节点必须是对象"})
            continue
        nid = node.get("id")
        mode = node.get("mode")
        if not isinstance(nid, str) or not nid:
            errors.append({"path": f"{path}.id", "message": "节点缺少 id"})
            continue
        if nid in by_id:
            errors.append({"path": f"{path}.id", "message": f"节点 id 重复：{nid}"})
            continue
        if mode not in SPEC_BY_KEY:
            errors.append({"path": f"{path}.mode", "message": f"未知 mode：{mode}"})
            continue
        by_id[nid] = node
        branches = node.get("branches")
        if not isinstance(branches, list) or not branches:
            errors.append({"path": f"{path}.branches", "message": "每个节点至少 1 个分支"})
            continue
        seen_branch: set[str] = set()
        for bidx, raw in enumerate(branches):
            bp = f"{path}.branches[{bidx}]"
            if not isinstance(raw, dict):
                errors.append({"path": bp, "message": "分支必须是对象"})
                continue
            bid = raw.get("id")
            if not isinstance(bid, str) or not bid:
                errors.append({"path": f"{bp}.id", "message": "分支缺少 id"})
                continue
            if bid in seen_branch:
                errors.append({"path": bp, "message": f"分支 id 重复：{bid}"})
                continue
            seen_branch.add(bid)

            verb = raw.get("verb") or ""
            if verb and verb not in ROUTE_VERBS:
                errors.append({"path": f"{bp}.verb", "message": f"非法路由动词：{verb}"})
            when = raw.get("when")
            if isinstance(when, dict) and when.get("field"):
                op = when.get("op") or "exists"
                if op not in CANVAS_OP:
                    errors.append({"path": f"{bp}.when.op", "message": f"非法比较符：{op}"})
                field = when["field"]
                if field != VERB_FIELD:
                    outs = {f["name"] for f in fields_of(mode, "output")}
                    if field not in outs:
                        errors.append(
                            {
                                "path": f"{bp}.when.field",
                                "message": f"{mode} 没有输出字段 {field}，分支永远不会命中",
                            }
                        )
            elif not verb:
                errors.append(
                    {"path": bp, "message": "分支要么带 verb，要么带 when 字段条件"}
                )

            got = _targets(raw)
            if len(got) + (1 if raw.get(_END) else 0) != 1:
                errors.append(
                    {
                        "path": bp,
                        "message": "分支去向必须是 to / jump_to / end 三选一"
                        f"（实际 {got or []}{' + end' if raw.get(_END) else ''}）",
                    }
                )
            if raw.get(_JUMP):
                if raw[_JUMP] not in by_id and raw[_JUMP] not in {n.get("id") for n in nodes}:
                    errors.append(
                        {"path": f"{bp}.jump_to", "message": f"回炉目标不存在：{raw[_JUMP]}"}
                    )
                if verb and verb not in JUMP_VERBS:
                    errors.append(
                        {
                            "path": f"{bp}.verb",
                            "message": f"回炉分支的动词必须是 {sorted(JUMP_VERBS)}，实际 {verb}",
                        }
                    )
            if raw.get(_FORWARD) and raw[_FORWARD] == nid:
                errors.append({"path": f"{bp}.to", "message": "分支不能指向自己"})

    # ---- 前向无环（jump 边不参与禁环）+ 目标存在 + 可达性 ----
    forward: dict[str, list[str]] = {}
    for nid, node in by_id.items():
        for bidx, raw in enumerate(node.get("branches") or []):
            tgt = raw.get(_FORWARD)
            if not tgt:
                continue
            if tgt not in by_id:
                errors.append(
                    {"path": f"$.nodes[{nid}].branches[{bidx}].to", "message": f"目标节点不存在：{tgt}"}
                )
                continue
            forward.setdefault(nid, []).append(tgt)

    cycle = _first_cycle(forward)
    if cycle:
        errors.append(
            {"path": "$.edges", "message": f"前向存在环：{' → '.join([*cycle, cycle[0]])}（回炉请用 jump_to）"}
        )

    monitors = [nid for nid, n in by_id.items() if n.get("mode") == "monitor.scan"]
    indeg0 = [nid for nid in by_id if nid not in {t for ts in forward.values() for t in ts}]
    starts = monitors or indeg0
    if not starts:
        errors.append({"path": "$.nodes", "message": "找不到入口节点（没有任何前向入边）"})
    elif not monitors and len(indeg0) > 1:
        # 执行层只有一个游标（cursor），入口多了就没有「第 0 步」可言
        errors.append(
            {
                "path": "$.nodes",
                "message": f"入口节点必须唯一，实际有 {len(indeg0)} 个：{indeg0}（加一个 monitor.scan 入口）",
            }
        )
    else:
        reachable = _reachable(starts, forward)
        for nid in by_id:
            if nid not in reachable:
                errors.append(
                    {"path": f"$.nodes[{by_id[nid]['id']}]", "message": f"节点 {nid} 从入口不可达"}
                )

    # ---- 终态唯一：reporting.subtask 必须存在且没有前向出边 ----
    reports = [nid for nid, n in by_id.items() if n.get("mode") == "reporting.subtask"]
    if len(reports) != 1:
        errors.append(
            {
                "path": "$.nodes",
                "message": f"必须恰好有 1 个 reporting.subtask 节点（实际 {len(reports)}）",
            }
        )
    else:
        if forward.get(reports[0]):
            errors.append(
                {"path": f"$.nodes[{reports[0]}].branches", "message": "报告节点必须是终态，不能有前向出边"}
            )
    return errors


def _first_cycle(graph: dict[str, list[str]]) -> list[str]:
    """返回第一条前向环的节点序列（jump 边不在 graph 里）。"""
    state: dict[str, int] = {}
    trail: list[str] = []

    def walk(node: str) -> list[str]:
        state[node] = 1
        trail.append(node)
        for nxt in graph.get(node) or []:
            if state.get(nxt) == 1:
                return [*trail[trail.index(nxt):], nxt]
            if state.get(nxt) != 2:
                found = walk(nxt)
                if found:
                    return found
        state[node] = 2
        trail.pop()
        return []

    for start in list(graph):
        if state.get(start, 0) == 0:  # 没访问过：state 里根本没这个键时也算 0
            found = walk(start)
            if found:
                return found
    return []


def _reachable(starts: list[str], graph: dict[str, list[str]]) -> set[str]:
    seen = set(starts)
    queue = list(starts)
    while queue:
        node = queue.pop(0)
        for nxt in graph.get(node) or []:
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


# --------------------------------------------------------------------------- 编译


def _order(canvas: dict[str, Any]) -> list[str]:
    """前向 BFS 拓扑序（monitor.scan 排最前但不产生 step）。"""
    nodes = {n["id"]: n for n in canvas.get("nodes") or []}
    forward: dict[str, list[str]] = {}
    indeg: dict[str, int] = dict.fromkeys(nodes, 0)
    for nid, node in nodes.items():
        for raw in node.get("branches") or []:
            tgt = raw.get(_FORWARD)
            if tgt in nodes:
                forward.setdefault(nid, []).append(tgt)
                indeg[tgt] += 1
    entry = [nid for nid in nodes if nodes[nid].get("mode") == "monitor.scan"] or [
        nid for nid, d in indeg.items() if d == 0
    ]
    queue = list(entry)
    order: list[str] = []
    seen: set[str] = set()
    while queue:
        node = queue.pop(0)
        if node in seen:
            continue
        seen.add(node)
        order.append(node)
        queue.extend(forward.get(node) or [])
    order += [nid for nid in nodes if nid not in seen]  # 不可达节点也进 steps（校验器已报错）
    return order


def steps_from_canvas(canvas: dict[str, Any]) -> list[dict[str, Any]]:
    """画布 → 执行层 steps（只产出今天认得的形状：id/stage/mode/on/…）。

    注意：``plan.schema.json`` 的 step 是 ``additionalProperties: false``，多出键会被 V0 判死。
    所以字段驱动分支（when）不进 steps，而是由 :func:`branch_map_from_canvas` 单独产出、
    随版本存进 ``workflow_versions.canvas``；P4 给 step 契约加 ``branches`` 键（schema 换代）
    之后，才把它搬进 steps 供执行层直接用。
    """
    pos = {nid: i for i, nid in enumerate(_order(canvas))}
    steps: list[dict[str, Any]] = []
    for nid, node in {n["id"]: n for n in canvas.get("nodes") or []}.items():
        stage, mode = _split_mode(node["mode"])
        if stage == "monitor":
            continue  # V2：monitor 只能由 Scheduler 触发，不进计划
        step: dict[str, Any] = {"id": nid, "stage": stage, "mode": mode}
        if node.get("max_attempts") is not None:
            step["max_attempts"] = int(node["max_attempts"])
        if node.get("timeout_s") is not None:
            step["timeout_s"] = float(node["timeout_s"])
        if node.get("contract_pin"):
            step["contract_pin"] = node["contract_pin"]

        branches: list[dict[str, Any]] = []
        routes: dict[str, dict[str, Any]] = {}
        for raw in node.get("branches") or []:
            br = _branch_view(raw)
            verb = br.get("verb") or ""
            jump = br.get(_JUMP)
            if jump:
                # 回炉目标在画布上是节点 id，在 steps 里是 step id：monitor 伪节点不算 step
                target = _step_id_of(canvas, jump, pos)
                if target is None:
                    continue
                br[_JUMP] = target
                route: dict[str, Any] = {"jump": target}
                verb = verb or "rework"
            elif br.get(_END):
                route = {"end": True}
                verb = verb or "done"
            elif br.get(_FORWARD):
                target = _step_id_of(canvas, br[_FORWARD], pos)
                if target is None:
                    continue
                route = {"next": target}
                verb = verb or "done"
            else:
                continue
            if br.get("set_status"):
                route["set_status"] = br["set_status"]
            if br.get("max_loops") is not None:
                route["max_loops"] = int(br["max_loops"])
            branches.append(br)
            routes[verb] = route
        if branches:
            step["on"] = routes  # 只写 on：steps 的形状受 plan.schema.json 约束（additionalProperties: false）
        steps.append(step)
    # 执行顺序优先按节点声明的 seq（从旧 YAML 迁移时保住原顺序，也便于 UI 显示第几步）；
    # 没声明 seq 的画布按前向 BFS 序——V5 的「next 必须前向 / jump 必须回到更早」都以此为基准。
    seqs = {n["id"]: n.get("seq") for n in canvas.get("nodes") or []}
    if all(isinstance(seqs.get(s["id"]), int) for s in steps):
        steps.sort(key=lambda s: seqs[s["id"]])
    else:
        steps.sort(key=lambda s: pos.get(s["id"], 999))
    return normalize_steps(steps)


def branch_map_from_canvas(canvas: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """``{step_id: [分支...]}``：字段驱动分支的原始声明（``when`` 匹配 agent 出参字段）。

    与 steps 里的 ``on`` 是同一份判断的两种写法——``on`` 按动词查表（今天的执行层
    graph.py:1074-1083），``branch_map`` 按字段条件判断（要落地的形态）。两者都由编译器
    从同一张画布产出，不会出现「画布上一套、跑起来另一套」。存进
    ``workflow_revisions.branch_map``，P4 执行层直接吃它。
    """
    pos = {nid: i for i, nid in enumerate(_order(canvas))}
    out: dict[str, list[dict[str, Any]]] = {}
    for node in canvas.get("nodes") or []:
        if _split_mode(node["mode"])[0] == "monitor":
            continue
        items: list[dict[str, Any]] = []
        for raw in node.get("branches") or []:
            br = _branch_view(raw)
            key = _JUMP if br.get(_JUMP) else _FORWARD
            if br.get(key):
                target = _step_id_of(canvas, br[key], pos)
                if target is None:
                    continue
                br[key] = target
            items.append(br)
        if items:
            out[node["id"]] = items
    return out


def _step_id_of(canvas: dict[str, Any], node_id: str, pos: dict[str, int]) -> str | None:
    node = next((n for n in canvas.get("nodes") or [] if n["id"] == node_id), None)
    if not node:
        return None
    if _split_mode(node["mode"])[0] == "monitor":
        return None  # 伪节点没有 step：回炉到 monitor 入口是非法的
    return node_id if re.match(STEP_ID.pattern, node_id) else None


def canvas_from_steps(steps: list[dict[str, Any]], *, key: str, title: str) -> dict[str, Any]:
    """steps → 画布（一次性迁移用：把手写 YAML 变成可编辑画布，之后 YAML 删除）。"""
    steps = normalize_steps(steps)
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    x = 40
    # monitor 伪入口：让画布上看得见「调度器从这儿进」
    nodes.append(
        {
            "id": "a1",
            "mode": "monitor.scan",
            "seq": 0,  # 伪入口固定排最前，不参与 steps
            "x": x,
            "y": 270,
            "branches": [{"id": "ba1", "verb": "done", "when": {"field": "", "op": "exists"}, "to": steps[0]["id"]}],
        }
    )
    edges.append({"id": "e0", "from": "a1", "branch": "ba1", "to": steps[0]["id"], "kind": "forward"})
    for i, step in enumerate(steps):
        mode_key = f"{step['stage']}.{step['mode']}"
        branches: list[dict[str, Any]] = []
        for bid, (verb, route) in enumerate((step.get("on") or {}).items()):
            branch: dict[str, Any] = {
                "id": f"b{step['id']}{bid + 1}",
                "verb": verb,
                "when": {"field": VERB_FIELD, "op": "==", "value": verb},
            }
            if "jump" in route:
                branch[_JUMP] = route["jump"]
            elif route.get("end"):
                branch[_END] = True
            else:
                branch[_FORWARD] = route.get("next") or steps[i + 1]["id"]
            if route.get("set_status"):
                branch["set_status"] = route["set_status"]
            if route.get("max_loops") is not None:
                branch["max_loops"] = int(route["max_loops"])
            branches.append(branch)
            tgt = branch.get(_FORWARD) or branch.get(_JUMP)
            if tgt:
                edges.append(
                    {
                        "id": f"e{step['id']}{bid + 1}",
                        "from": step["id"],
                        "branch": branch["id"],
                        "to": tgt,
                        "kind": "jump" if _JUMP in branch else "forward",
                    }
                )
        node: dict[str, Any] = {
            "id": step["id"],
            "mode": mode_key,
            "seq": i + 1,  # 保住原 steps 顺序：编译顺序就是执行游标顺序
            "x": x + (i + 1) * 260,
            "y": 60 if _lane(step["mode"]) else 420,
            "branches": branches
            or [{"id": f"b{step['id']}1", "verb": "done", "when": {"field": "", "op": "exists"},
                 "to": steps[i + 1]["id"] if i + 1 < len(steps) else None}
                if i + 1 < len(steps)
                else {"id": f"b{step['id']}1", "verb": "done", "when": {"field": "", "op": "exists"}, "end": True}],
        }
        if step.get("timeout_s") is not None:
            node["timeout_s"] = step["timeout_s"]
        if step.get("max_attempts") is not None:
            node["max_attempts"] = step["max_attempts"]
        if step.get("contract_pin"):
            node["contract_pin"] = step["contract_pin"]
        nodes.append(node)
        x = x  # 布局交给前端画布，编译不关心坐标
    return {"key": key, "title": title, "nodes": nodes, "edges": edges}


def _lane(mode: str) -> bool:
    """上行（内部路）/下行（外部路）两行布局，只为画布好看。"""
    return mode in {"fix", "verify", "gate2"}


def _coerce_value(v: Any) -> Any:
    """草稿分支的 value 是字符串；进编译画布前还原成 JSON 类型（求值器按类型比较）。"""
    if isinstance(v, (bool, int, float, list, dict)) or v is None:
        return v
    s = str(v)
    low = s.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if re.fullmatch(r"-?\d+", s.strip()):
        return int(s.strip())
    try:
        return float(s.strip())
    except ValueError:
        return s


def canvas_from_draft(draft: dict[str, Any]) -> dict[str, Any]:
    """UI 草稿（分支带条件、边带去向）→ 编译画布（分支自带 to/jump_to/end 路由）。

    规则：
    - ``edges[].kind == "jump"`` 的边 → 分支 ``jump_to``（回炉），否则 ``to``（前向）；
    - 没有任何出线的分支 → ``end: true``（终态端口）；
    - 无条件/兜底分支合成路由动词（jump 支 ``rework``，其余 ``done``）——满足
      validate_canvas 的「verb 或 when 至少其一」，且 V5 回炉动词检查自然过；
    - ``value`` 做类型还原（"true"→bool、数字串→number），求值器按 JSON 类型比较。
    """
    fwd: dict[tuple[str, str], str] = {}
    jmp: dict[tuple[str, str], str] = {}
    for e in draft.get("edges") or []:
        if not isinstance(e, dict):
            continue
        key = (e.get("from"), e.get("branch"))
        if e.get("kind") == "jump":
            jmp[key] = e.get("to")
        else:
            fwd[key] = e.get("to")

    nodes_out: list[dict[str, Any]] = []
    for node in draft.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        branches_out: list[dict[str, Any]] = []
        for b in node.get("branches") or []:
            if not isinstance(b, dict):
                continue
            cb: dict[str, Any] = {"id": b.get("id")}
            if b.get("verb"):
                cb["verb"] = b["verb"]
            field = b.get("field") or ""
            if field:
                when: dict[str, Any] = {"field": field, "op": b.get("op") or "exists"}
                if b.get("value") not in (None, ""):
                    when["value"] = _coerce_value(b.get("value"))
                cb["when"] = when
            if b.get("fallback"):
                cb["fallback"] = True
            target = jmp.get((node.get("id"), b.get("id")))
            if target:
                cb["jump_to"] = target
                cb.setdefault("verb", "rework")
            elif (target := fwd.get((node.get("id"), b.get("id")))):
                cb["to"] = target
                cb.setdefault("verb", "done")
            else:
                cb["end"] = True
                cb.setdefault("verb", "done")
            if b.get("set_status"):
                cb["set_status"] = b["set_status"]
            if b.get("max_loops") is not None:
                cb["max_loops"] = int(b["max_loops"])
            branches_out.append(cb)
        node_out: dict[str, Any] = {
            k: node[k]
            for k in ("id", "mode", "max_attempts", "timeout_s", "contract_pin", "seq", "x", "y")
            if node.get(k) is not None
        }
        node_out["branches"] = branches_out
        nodes_out.append(node_out)
    return {
        "key": draft.get("key") or WORKFLOW_KEY,
        "title": draft.get("title") or "canvas",
        "nodes": nodes_out,
    }


def compile_canvas(
    canvas: dict[str, Any], *, key: str | None = None, canvas_exempt: bool = False
) -> dict[str, Any]:
    """一步到位：画布 → {steps, sha256, violations, canvas_violations}。

    ``violations`` 非空即不可发布；两道校验都跑（画布级 + 编译产物的 plan 校验），
    因为 V0–V12 是执行层与 agent 侧共同认得的契约，不能只靠画布校验兜。
    ``canvas_exempt=True``（UI 草稿编译）豁免 plan 侧 V4/V9 设计规则，见
    :func:`plan.validate_plan` 文档；V5/V6（方向与回炉预算）不豁免。
    """
    wf_key = key or canvas.get("key") or WORKFLOW_KEY
    canvas_errors = validate_canvas(canvas)
    steps = steps_from_canvas(canvas)
    # 试算用的计划壳子：字段必须满足 plan.schema.json（validator 是 const "plan-validator/v1"，
    # created_at 是必填）。编译器自身的身份记在 workflow_revisions.validator 列；等 step 契约
    # 加 branches 键、schema 换代之后才换成 workflow-validator/v2。
    plan_doc = {
        "plan_id": "0" * 26,
        "version": 1,
        "source": "workflow",
        "workflow_key": wf_key,
        "signal": "error",
        "scope": "task",
        "degraded": False,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "steps": steps,
        "validator": "plan-validator/v1",
    }
    plan_errors = (
        validate_plan(plan_doc, canvas_exempt=canvas_exempt)
        if steps
        else ["没有可执行的 step（画布只剩 monitor 入口？）"]
    )
    payload = json.dumps({"key": wf_key, "steps": steps}, ensure_ascii=False, sort_keys=True)
    return {
        "key": wf_key,
        "title": canvas.get("title") or wf_key,
        "canvas": canvas,
        "steps": steps,
        "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
        "canvas_violations": canvas_errors,
        "violations": plan_errors,
        "ok": not canvas_errors and not plan_errors,
        "step_count": len(steps),
    }
