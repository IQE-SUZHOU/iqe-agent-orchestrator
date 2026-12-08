#!/usr/bin/env python3
"""P0 安全网：把「解释层今天怎么做决定」冻结成 golden fixture。

节点元数据化（09 方案 P3）会把 graph.py 里的 6 张硬编码表换成 nodes.json 驱动。
等价性的证据不能靠人读代码，要靠这份 fixture：**同一个输入快照，切换前后必须产出完全相同的
状态、动词、路由、入参字段与落库 writer 序列**。

做法：从运行中的编排层取真实 task 的 plan / trace / evidence，重建成 TaskState 快照，
然后用 **P3 之前的对手实现**（`legacy_step_semantics.build_input` / `verb_for` /
`STATUS_AFTER` / `store_artifacts`，加上仍是内核的 `TaskEngine._route_for`）求值，把结果写盘。
新实现（node_registry 驱动）的等价性由 `tests/contract/test_nodes_parity.py` 对着这份 fixture 校验。

    python tools/capture_golden_traces.py --live http://172.31.0.3:30099
    python tools/capture_golden_traces.py --live … --tasks 01ABC…,01DEF…

已知边界（写在这里，别把它当成全链路回归）：
* 执行序列取自 stage_runs（含分支跳过与回炉重跑），jump 的作废范围按 plan 顺序推断；
  图控制流本身（cursor 推进、recursion_limit）仍由集成测试覆盖。
* 时间戳、evidence_count 之类的动态值会被归一化掉。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "orchestrator" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from iqe_orchestrator.common.config import cfg  # noqa: E402
from iqe_orchestrator.graph import TaskEngine  # noqa: E402

# P3 之后 graph 不再硬编码 stage/mode 语义，golden 的「对手」搬到这份快照里，
# 否则就是拿新代码量新代码（见该文件开头的说明）。
import legacy_step_semantics as legacy  # noqa: E402

OUT_DIR = ROOT / "tests" / "fixtures" / "golden"

#: 默认取样的 workflow：内部路径、外部路径、只观察、带回炉各一条。
PICK_WORKFLOWS = ("s1_observe_only", "s2_full", "s3_test_no_repro")

_TS = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")


def fetch(base: str, path: str) -> Any:
    with urllib.request.urlopen(base.rstrip("/") + path, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def normalize(obj: Any, today: str) -> Any:
    """抹掉运行期才定的值，留下结构与决策。"""
    if isinstance(obj, dict):
        return {k: normalize(v, today) for k, v in obj.items()}
    if isinstance(obj, list):
        return [normalize(v, today) for v in obj]
    if isinstance(obj, str):
        if obj == today:
            return "<TODAY>"
        return _TS.sub("<TS>", obj)
    return obj


class _RecordingDB:
    """只实现解释层会碰的那几个 DB 方法，把调用记成可比对的序列。"""

    def __init__(self, evidence_rows: int) -> None:
        self._evidence_rows = evidence_rows
        self.calls: list[tuple[str, dict]] = []

    async def evidence(self, task_id: str) -> list[dict]:
        return [{} for _ in range(self._evidence_rows)]

    async def save_review(self, **kw: Any) -> None:
        self.calls.append(("save_review", {"gate": kw.get("gate"), "loop_seq": kw.get("loop_seq")}))

    async def save_remediation(self, **kw: Any) -> None:
        self.calls.append(("save_remediation", {}))

    async def save_verification(self, **kw: Any) -> None:
        self.calls.append(("save_verification", {}))

    async def save_regression(self, **kw: Any) -> None:
        self.calls.append(("save_regression", {}))

    async def save_ticket(self, **kw: Any) -> None:
        self.calls.append(("save_ticket", {"backend": kw.get("backend")}))

    async def save_daily_report(self, **kw: Any) -> None:
        self.calls.append(
            ("save_daily_report", {"day": "<TODAY>" if not kw.get("day") else kw["day"]})
        )

    async def kb_write(self, item: dict) -> None:
        self.calls.append(("kb_write", {"kind": item.get("kind")}))

    async def set_task_status(self, task_id: str, status: str, **kw: Any) -> None:
        if "task_report" in kw:
            rep = kw["task_report"] or {}
            self.calls.append(("task_report", {"chars": len(rep.get("report_md") or "")}))


def pick_tasks(base: str, wanted: tuple[str, ...], explicit: list[str]) -> list[dict]:
    """挑样本：优先显式指定；否则每个 workflow 各挑一条走得最远的（stage_count 最大）。"""
    if explicit:
        # 显式指定时按 task 短前缀命名，避免和自动 pick 的同 workflow 文件互相覆盖
        return [{"task_id": c, "workflow_key": f"task-{c[-8:]}"} for c in explicit]
    items = fetch(base, "/api/tasks?limit=400")["items"]
    picked: list[dict] = []
    for wf in wanted:
        rows = [x for x in items if x.get("workflow_key") == wf and x.get("status") != "blocked"]
        if not rows:
            print(f"  跳过 {wf}：线上没有可用样本")
            continue
        rows.sort(key=lambda x: (-int(x.get("stage_count") or 0), x["task_id"]))
        picked.append({"task_id": rows[0]["task_id"], "workflow_key": wf})
        # 带回炉的样本单独加一条（loops 非空 = 真的跳过 jump）
        jumped = [
            x
            for x in items
            if x.get("workflow_key") == wf
            and isinstance(x.get("progress"), dict)
            and (x["progress"] or {}).get("loops")
        ]
        if jumped:
            picked.append({"task_id": jumped[0]["task_id"], "workflow_key": f"{wf}:jumped"})
    return picked


async def run_legacy_step(
    db: _RecordingDB,
    state: dict,
    step_id: str,
    stage: str,
    mode: str,
    output: dict,
    evidence_count: int,
) -> tuple[dict, str, dict | None, str]:
    """用 P3 之前的对手实现走一遍这一步，返回 (入参, 动词, 路由, 之后的状态)。"""

    def latest(st: str, md: str | None = None) -> dict:
        return TaskEngine._latest(state, st, md)

    async def count() -> int:
        return evidence_count

    built = await legacy.build_input(
        state,
        {"id": step_id, "stage": stage, "mode": mode},
        latest=latest,
        evidence_count=count,
        today=_today,
    )
    verb = legacy.verb_for(stage, mode, output)
    route = TaskEngine._route_for(state["plan"]["steps"][state["cursor"]], verb)
    status_after = (
        (route or {}).get("set_status") or legacy.STATUS_AFTER.get((stage, mode)) or state["status"]
    )
    await legacy.store_artifacts(
        db,
        state,
        step_id,
        stage,
        mode,
        output,
        status_after,
        ticket_backend=cfg.ticket_backend,
        today=_today,
    )
    return built, verb, route, status_after


async def freeze(base: str, task_id: str, label: str) -> dict:
    detail = fetch(base, f"/api/tasks/{task_id}/detail")
    task, plan, trace = detail["task"], detail.get("plan") or {}, detail.get("trace") or []
    evidence_count = len(detail.get("evidence") or [])

    # 每个 step 取最后一次成功的 output（回炉后重跑的就是最后一次）
    last_out: dict[str, dict] = {}
    for row in trace:
        if row.get("status") == "done" and row.get("step_id"):
            last_out[row["step_id"]] = row.get("output") or {}

    steps = plan.get("steps") or []
    plan_idx = {st["id"]: n for n, st in enumerate(steps)}
    records: list[dict] = []
    completed: list[str] = []
    outputs: dict[str, dict] = {}
    jumps = 0

    # 以 trace 的真实执行序列为准（分支会跳过计划里的 step，回炉会重复执行同一个 step）。
    for row in trace:
        if row.get("status") != "done" or row.get("step_id") not in plan_idx:
            continue
        step_id = row["step_id"]
        raw = steps[plan_idx[step_id]]
        stage, mode = raw["stage"], raw["mode"]
        replayed = step_id in completed
        if replayed:
            # jump 的作废语义：目标及其之后的产出全部丢弃（graph.py advance 分支）
            jumps += 1
            for st in steps[plan_idx[step_id] :]:
                outputs.pop(st["id"], None)
                if st["id"] in completed:
                    completed.remove(st["id"])
        state = {
            "task_id": task_id,
            "run_id": task["run_id"],
            "scan_id": task.get("scan_id"),
            "job": task["job"],
            "build": task.get("build"),
            "signal": task["signal"],
            "signature": task.get("signature"),
            "scenario_hint": task.get("scenario_hint"),
            "payload": (task.get("payload") or {}).get("observation") or {},
            "plan": plan,
            "cursor": plan_idx[step_id],
            "completed": list(completed),
            "outputs": dict(outputs),
            "review_loop_seq": len(
                [c for c in completed if steps_lookup(steps, c)[1] == "gate1"]
            ),
            "status": task.get("status") or "created",
            "gen": 1,
        }
        output = row.get("output") or {}

        # —— P3 之前的代码怎么走这一步（对手实现，见 legacy_step_semantics）——
        db = _RecordingDB(evidence_count)
        built, verb, route, status_after = await run_legacy_step(
            db, state, step_id, stage, mode, output, evidence_count
        )

        records.append(
            {
                "index": len(records),
                "plan_index": plan_idx[step_id],
                "step_id": step_id,
                "stage": stage,
                "mode": mode,
                "replay": replayed,
                "verb": verb,
                "route": route,
                "status_after": status_after,
                "status_from_route_only": bool((route or {}).get("set_status")),
                "input_fields": sorted(built),
                "input": normalize(built, _today()),
                "output_keys": sorted(output),
                # 类型而非值：modes_detail 的 output schema 要靠它对账，值里有可变文本
                "output_types": {k: _jtype(v) for k, v in sorted(output.items())},
                "artifact_calls": [[w, p] for w, p in db.calls],
            }
        )
        outputs[step_id] = output
        completed.append(step_id)

    return {
        "task_id": task_id,
        "label": label,
        "workflow_key": task.get("workflow_key"),
        "final_status": task.get("status"),
        "signal": task["signal"],
        "job": task["job"],
        "plan_source": plan.get("source"),
        "evidence_count": evidence_count,
        "jump_replays": jumps,
        "capture_note": "按 trace 真实执行序列重建；jump 按 plan 顺序作废目标及其之后产出",
        "steps": records,
    }


def steps_lookup(steps: list[dict], step_id: str) -> tuple[str, str]:
    for st in steps:
        if st["id"] == step_id:
            return st["stage"], st["mode"]
    return "", ""


def _jtype(v: object) -> str:
    """JSON Schema 类型名；空数组/空对象看不出元素类型，标 array/object 即可。"""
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
    if isinstance(v, dict):
        return "object"
    return type(v).__name__


def _today() -> str:
    from iqe_orchestrator.common.dates import today_str

    return today_str()


def main() -> int:
    ap = argparse.ArgumentParser(description="冻结解释层行为为 golden fixture")
    ap.add_argument("--live", required=True, help="编排层地址，如 http://172.31.0.3:30099")
    ap.add_argument("--tasks", default="", help="逗号分隔的 task_id，指定后忽略 --pick")
    ap.add_argument("--out", default=str(OUT_DIR))
    args = ap.parse_args()

    explicit = [c.strip() for c in args.tasks.split(",") if c.strip()]
    picks = pick_tasks(args.live, PICK_WORKFLOWS, explicit)
    if not picks:
        print("没有可用样本", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for p in picks:
        doc = asyncio.run(freeze(args.live, p["task_id"], p["workflow_key"]))
        if not doc["steps"]:
            print(f"  跳过 {p['task_id']}：trace 里没有可对齐的 step")
            continue
        path = out / f"{p['workflow_key']}.json"
        path.write_text(
            json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        n_input = {len(r["input_fields"]) for r in doc["steps"]}
        print(
            f"  ✓ {path.name:34s} steps={len(doc['steps']):2d} "
            f"status={doc['final_status']:16s} 入参字段数={sorted(n_input)}"
        )
    print(f"\n共写入 {out}（{len(list(out.glob('*.json')))} 份）")
    print("下一步：tests/contract/test_nodes_parity.py 用它比对 registry 路径")
    return 0


if __name__ == "__main__":
    sys.exit(main())
