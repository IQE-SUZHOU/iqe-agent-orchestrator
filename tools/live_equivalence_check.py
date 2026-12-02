#!/usr/bin/env python3
"""活体等价性验收：真实 subtask × 真实 plan × 真实 Agent 出参（doc 09 P3/P4）。

对每个 subtask 的 trace 执行序列重建 SubtaskState 快照，然后同一份快照跑两遍：
  A) tools/legacy_step_semantics（P3 之前的 graph.py 实现，冻结）
  B) 现在的 graph._store_artifacts / node_registry（注册表驱动）
比对 入参 / 动词 / 路由 / 之后状态 / 落库调用序列。这是 golden 之外的第二重保险：
golden 冻结的是「切换前」的事实，这里量的是**对着一个正在跑的实例**，此刻是否真的等价。
P4 换世代（热更新）前后各跑一次，还能回答「换了配置之后行为变了没」。

    ../.venv/bin/python tools/live_equivalence_check.py --live http://127.0.0.1:8080 [--limit 80]
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path("/home/amd/sut-target-os/python_langraph_os_demo/code")
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "orchestrator" / "src"))

import capture_golden_traces as cap  # noqa: E402
from iqe_orchestrator import graph as graph_mod  # noqa: E402
from iqe_orchestrator.common import node_registry as nr  # noqa: E402

BASE = "http://127.0.0.1:8080"
#: 两边都覆盖到的节点 / 状态，用来确认样本真的走全了。
COVERED_NODES: set[str] = set()
COVERED_STATUS: set[str] = set()
#: monitor.scan 不在 subtask 计划里（Scheduler 触发），永远不该出现在这里。
CAPTURE_UNREACHABLE = "monitor.scan"


async def check_subtask(subtask_id: str) -> tuple[int, list[str]]:
    detail = cap.fetch(BASE, f"/api/subtasks/{subtask_id}/detail")
    subtask, plan, trace = detail["subtask"], detail.get("plan") or {}, detail.get("trace") or []
    evidence_count = len(detail.get("evidence") or [])
    steps = plan.get("steps") or []
    plan_idx = {st["id"]: n for n, st in enumerate(steps)}
    last_out: dict[str, dict] = {}
    for row in trace:
        if row.get("status") == "done" and row.get("step_id"):
            last_out[row["step_id"]] = row.get("output") or {}

    snap = nr.current()
    eng = graph_mod.SubtaskEngine.__new__(graph_mod.SubtaskEngine)
    diffs: list[str] = []
    n = 0
    completed: list[str] = []
    outputs: dict[str, dict] = {}

    for row in trace:
        if row.get("status") != "done" or row.get("step_id") not in plan_idx:
            continue
        step_id = row["step_id"]
        raw = steps[plan_idx[step_id]]
        stage, mode = raw["stage"], raw["mode"]
        node = snap.nodes.get(f"{stage}.{mode}")
        if node is None:
            continue
        if step_id in completed:  # jump 作废（与 capture 同一口径）
            for st in steps[plan_idx[step_id] :]:
                outputs.pop(st["id"], None)
                if st["id"] in completed:
                    completed.remove(st["id"])
        output = last_out.get(step_id) or {}
        state = {
            "subtask_id": subtask_id,
            "run_id": subtask["run_id"],
            "scan_id": subtask.get("scan_id"),
            "job": subtask["job"],
            "build": subtask.get("build"),
            "signal": subtask["signal"],
            "signature": subtask.get("signature"),
            "scenario_hint": subtask.get("scenario_hint"),
            "payload": (subtask.get("payload") or {}).get("observation") or {},
            "plan": plan,
            "cursor": plan_idx[step_id],
            "completed": list(completed),
            "outputs": dict(outputs),
            "review_loop_seq": len([c for c in completed if cap.steps_lookup(steps, c)[1] == "gate1"]),
            "status": subtask.get("status") or "created",
            "gen": 1,
        }
        n += 1

        db_a = cap._RecordingDB(evidence_count)
        built_a, verb_a, route_a, status_a = await cap.run_legacy_step(
            db_a, state, step_id, stage, mode, output, evidence_count
        )
        db_b = cap._RecordingDB(evidence_count)
        eng.db = db_b
        built_b = await nr.resolve_input(node, eng._resolve_ctx(state))
        verb_b = nr.resolve_verb(node, output)
        route_b = graph_mod.SubtaskEngine._route_for(raw, verb_b)
        status_b = (route_b or {}).get("set_status") or node["status_on_success"] or state["status"]
        await eng._store_artifacts(state, node, output, status_b)

        COVERED_NODES.add(f"{stage}.{mode}")
        COVERED_STATUS.add(status_b)
        tag = f"{subtask_id[-6:]}/{step_id}({stage}.{mode})"
        if cap.normalize(built_a, cap._today()) != cap.normalize(built_b, cap._today()):
            only_a = {k: v for k, v in built_a.items() if k not in built_b}
            only_b = {k: v for k, v in built_b.items() if k not in built_a}
            changed = {
                k: (built_a[k], built_b[k])
                for k in built_a.keys() & built_b.keys()
                if built_a[k] != built_b[k]
            }
            diffs.append(f"{tag} 入参: 只旧 {only_a} 只新 {only_b} 值不同 {changed}")
        if verb_a != verb_b:
            diffs.append(f"{tag} 动词: 旧 {verb_a!r} 新 {verb_b!r}")
        if route_a != route_b:
            diffs.append(f"{tag} 路由: 旧 {route_a} 新 {route_b}")
        if status_a != status_b:
            diffs.append(f"{tag} 状态: 旧 {status_a!r} 新 {status_b!r}")
        if db_a.calls != db_b.calls:
            diffs.append(
                f"{tag} 落库: 旧 {[c[0] for c in db_a.calls]} 新 {[c[0] for c in db_b.calls]}"
            )

        outputs[step_id] = output
        completed.append(step_id)
    return n, diffs


def main() -> int:
    global BASE
    ap = argparse.ArgumentParser(description="对着运行中的实例做新旧解释器等价比对")
    ap.add_argument("--live", default=BASE, help="编排层地址，如 http://127.0.0.1:8080")
    ap.add_argument("--limit", type=int, default=80, help="取样 subtask 数（按走到的阶段数排序取前 N）")
    ap.add_argument("--subtasks", default="", help="逗号分隔的 subtask_id，指定后忽略 --limit")
    args = ap.parse_args()
    BASE = args.live
    explicit = [c.strip() for c in args.subtasks.split(",") if c.strip()]
    if explicit:
        wanted = explicit
    else:
        items = cap.fetch(BASE, "/api/subtasks?limit=400")["items"]
        items.sort(key=lambda x: (-int(x.get("stage_count") or 0), x["subtask_id"]))
        wanted = [x["subtask_id"] for x in items[: args.limit]]
    total = 0
    all_diffs: list[str] = []
    for cid in wanted:
        n, diffs = asyncio.run(check_subtask(cid))
        total += n
        all_diffs += diffs
    missing = sorted(set(nr.load().nodes) - COVERED_NODES - {CAPTURE_UNREACHABLE})
    print(
        f"比对 {len(wanted)} 个 subtask / {total} 次 step 解释；"
        f"覆盖 {len(COVERED_NODES)}/12 个在计划内的节点、{len(COVERED_STATUS)} 种状态"
        + (f"；样本里没走到：{missing}" if missing else "")
    )
    if all_diffs:
        print(f"\n(!) 差异 {len(all_diffs)} 条：")
        for d in all_diffs[:40]:
            print("   ", d)
        return 1
    print("✓ 旧实现与注册表实现在真实数据上逐条等价")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
