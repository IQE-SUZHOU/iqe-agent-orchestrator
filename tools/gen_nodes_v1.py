#!/usr/bin/env python3
"""生成编排层节点注册表 ``nodes.json`` v1（doc 09 §3 / §7）。

**这是生成物，不要手改**：文件头带 ``请勿手改``，``--check`` 与
``tests/contract/test_nodes_parity.py`` 会把手改抓出来。

事实来源分两类，尽量零手抄：

- 客观事实直接从代码 import：``TERMINAL_STATUSES`` / ``SubtaskState``（graph.py）与
  ``STATUS_ENUM`` / ``ROUTE_VERBS`` / ``JUMP_VERBS``（plan.py），mode 名单来自契约
  JSON 的 ``x-mode-authority``；``status_on_success`` 取自 ``legacy_step_semantics.STATUS_AFTER``
  ——P3 之后 graph.py 里已经没有这张表，运行期读的是本文件产出的 nodes.json。
- 旧的 ``graph._build_input`` 是分支代码，没法反射出一张表；它的语义在这里以**显式映射表**
  （``INPUT_BINDINGS``）重写一遍，等价性由 ``test_nodes_parity.py`` 拿 golden 与
  ``legacy_step_semantics`` 双跑（注册表解释器 vs P3 之前的实现）逐字段比对来证明，不靠人记。

字段语义（provider 的 ``default`` / ``or_default`` / ``fallback`` 区别，别混用）：

- ``default``：等价 ``dict.get(key, default)`` —— 只在**键缺失**时生效（``obs.get("source","mock")``）。
- ``or_default``：等价 ``x or default`` —— 键存在但值为 falsy 时也生效（``triage.get("rca") or "unknown"``）。
- ``fallback``：等价 ``x or <另一个 provider>``（``triage.get("signature") or s.get("signature")``）。

用法::

    ../.venv/bin/python tools/gen_nodes_v1.py            # 写回 nodes.json
    ../.venv/bin/python tools/gen_nodes_v1.py --check     # 只比对，不一致退出 1
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from types import UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator/src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import legacy_step_semantics as legacy  # noqa: E402
from iqe_orchestrator.common.contracts import mode_authority  # noqa: E402
from iqe_orchestrator.common.node_registry import doc_sha, next_version  # noqa: E402
from iqe_orchestrator.graph import TERMINAL_STATUSES, SubtaskState  # noqa: E402
from iqe_orchestrator.plan import BANNED, JUMP_VERBS, ROUTE_VERBS, STATUS_ENUM  # noqa: E402

SCHEMAS = ROOT / "orchestrator/src/iqe_orchestrator/common/data/schemas"

#: meta.source 里**不带 git rev**：否则每次提交后 --check 都会因为版本号字符串而报漂移。
GEN_SOURCE = "gen:tools/gen_nodes_v1.py"
NODES = SCHEMAS / "nodes.json"

#: 输出顺序 = 流程图顺序（monitor 排最后：它不在 subtask 计划内）。
NODE_ORDER = [
    "triage.classify",
    "reviewer.gate1",
    "remediation.fix",
    "reproduction.evidence",
    "reproduction.verify",
    "regression.check",
    "regression.bisect",
    "ticketing.create",
    "reviewer.gate2",
    "reviewer.gate3",
    "reporting.subtask",
    "reporting.daily",
    "monitor.scan",
]

# ---------------------------------------------------------------- provider 速记
def state(key: str, *, required: bool = False, **kw: Any) -> dict:
    out: dict[str, Any] = {"from": "state", "key": key}
    if required:
        out["required"] = True
    out.update(kw)
    return out


def observation(key: str, **kw: Any) -> dict:
    return {"from": "observation", "key": key, **kw}


def last(stage: str, key: str | None = None, mode: str | None = None, **kw: Any) -> dict:
    out: dict[str, Any] = {"from": "latest_output", "stage": stage}
    if mode:
        out["mode"] = mode
    if key:
        out["key"] = key
    out.update(kw)
    return out


def const(value: Any) -> dict:
    return {"from": "const", "value": value}


#: graph.py:884-889 —— 除 reporting 外所有阶段的基底。
BASE: dict[str, Any] = {
    "subtask_id": state("subtask_id", required=True),
    "build": state("build"),
    "source": observation("source", default="mock"),
    "job": state("job", required=True),
}

#: graph.py:908-914 —— 分诊之后各阶段共享的前提（graph 里变量名就叫 common）。
COMMON: dict[str, Any] = {
    **BASE,
    "rca": last("triage", "rca", or_default="unknown"),
    "component": last("triage", "component"),
    "signature": last("triage", "signature", fallback=state("signature")),
    "key_frames": last("triage", "key_frames", or_default=[]),
}


def _merge(*parts: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p in parts:
        out.update(copy.deepcopy(p))
    return out


#: reviewer 三道闸门共享的字段（graph.py:915-924），gate2/gate3 在其上追加。
REVIEWER_SHARED: dict[str, Any] = _merge(
    COMMON,
    {
        "signal": state("signal"),
        "path": last("triage", "path"),
        "confidence": last("triage", "confidence"),
        "evidence_count": {"from": "db_evidence_count"},
        "loop_seq": state("review_loop_seq", op="add_clamp", add=1, max=5),
        "requested_focus": state("requested_focus"),
    },
)

#: 13 个节点的输入绑定，逐条对照 graph._build_input（graph.py:881-965）。
INPUT_BINDINGS: dict[str, dict[str, Any]] = {
    # graph.py:896-905
    "triage.classify": _merge(
        BASE,
        {
            "signal": state("signal"),
            "signature": state("signature"),
            "log_excerpt": observation("log_excerpt"),
            "context": observation("context", or_default={}),
            "evidence_refs": observation("evidence_refs", or_default=[]),
            "requested_focus": state("requested_focus"),
        },
    ),
    # graph.py:915-924
    "reviewer.gate1": copy.deepcopy(REVIEWER_SHARED),
    # graph.py:925-927
    "reviewer.gate2": _merge(
        REVIEWER_SHARED,
        {
            "remediation": last("remediation"),
            "reproduction": last("reproduction", mode="verify"),
        },
    ),
    # graph.py:928-931
    "reviewer.gate3": _merge(
        REVIEWER_SHARED,
        {
            "reproduction": last("reproduction", mode="evidence"),
            "regression": last("regression"),
            "ticketing": last("ticketing"),
        },
    ),
    # graph.py:933-938
    "remediation.fix": _merge(
        COMMON,
        {
            "kb_fix_refs": last("triage", "kb_refs", or_default=[]),
            "requested_focus": state("requested_focus"),
        },
    ),
    # graph.py:939-943（evidence 分支）
    "reproduction.evidence": _merge(
        COMMON,
        {"requested_focus": state("requested_focus")},
    ),
    # graph.py:939-943（verify 分支多带整改结论）
    "reproduction.verify": _merge(
        COMMON,
        {
            "requested_focus": state("requested_focus"),
            "remediation": last("remediation"),
        },
    ),
    # graph.py:944-950
    "regression.check": _merge(
        COMMON,
        {
            "reproduction": last("reproduction", mode="evidence"),
            "requested_focus": state("requested_focus"),
        },
    ),
    # graph.py:944-953（bisect 分支多带 check 的基线）
    "regression.bisect": _merge(
        COMMON,
        {
            "reproduction": last("reproduction", mode="evidence"),
            "requested_focus": state("requested_focus"),
            "baseline": last("regression", "baseline", mode="check"),
            "change_window": last("regression", "change_window", mode="check"),
        },
    ),
    # graph.py:955-964
    "ticketing.create": _merge(
        COMMON,
        {
            "signal": state("signal"),
            "path": last("triage", "path"),
            "reproduction": last("reproduction", mode="evidence"),
            "regression": last("regression"),
            "duplicate_of": last("triage", "duplicate_of"),
            "requested_focus": state("requested_focus"),
        },
    ),
    # graph.py:890-892 —— reporting.subtask 不合并基底，直接给两个字段
    "reporting.subtask": {
        "subtask_id": state("subtask_id", required=True),
        "day": const(None),
    },
    # graph.py:893
    "reporting.daily": {
        "subtask_id": const(None),
        "day": {"from": "builtin_today"},
    },
    # monitor.scan 不在 subtask 计划内（scan.py 自己驱动），无输入绑定
    "monitor.scan": {},
}

#: 13 个节点的裁决策略，逐条对照 graph._verb_for（graph.py:829-852）。
VERB_BINDINGS: dict[str, dict[str, Any]] = {
    "triage.classify": {"policy": "const", "value": "done"},
    "reviewer.gate1": {
        "policy": "field",
        "source": "output.verdict",
        "default": "approve",
        "overrides": [
            {
                "when": {"verdict": "approve"},
                "policy": "gate1_decision",
                "source": "output.decision",
                "default": "external",
            }
        ],
    },
    "reviewer.gate2": {"policy": "field", "source": "output.verdict", "default": "approve"},
    "reviewer.gate3": {"policy": "field", "source": "output.verdict", "default": "approve"},
    "regression.check": {
        "policy": "bool_map",
        "source": "output.is_regression",
        "map": {"true": "regression", "false": "not_regression"},
    },
    "remediation.fix": {"policy": "const", "value": "done"},
    "reproduction.evidence": {"policy": "const", "value": "done"},
    "reproduction.verify": {"policy": "const", "value": "done"},
    "regression.bisect": {"policy": "const", "value": "done"},
    "ticketing.create": {"policy": "const", "value": "done"},
    "reporting.subtask": {"policy": "const", "value": "done"},
    "reporting.daily": {"policy": "const", "value": "done"},
    "monitor.scan": {"policy": "const", "value": "done"},
}

#: 13 个节点的落库动作，逐条对照 graph._store_artifacts（graph.py:757-805）。
#: evidence 不在列：Agent 自己写 evidence 表（graph.py:760 注释），编排层不碰。
ARTIFACT_BINDINGS: dict[str, list[dict[str, Any]]] = {
    "triage.classify": [],
    "reviewer.gate1": [
        {
            "writer": "review",
            "args": {
                "gate": "node.mode",
                "loop_seq": state("review_loop_seq", op="add", add=1),
            },
        }
    ],
    "reviewer.gate2": [
        {
            "writer": "review",
            "args": {
                "gate": "node.mode",
                "loop_seq": state("review_loop_seq", op="add", add=1),
            },
        }
    ],
    "reviewer.gate3": [
        {
            "writer": "review",
            "args": {
                "gate": "node.mode",
                "loop_seq": state("review_loop_seq", op="add", add=1),
            },
        }
    ],
    "remediation.fix": [{"writer": "remediation"}],
    "reproduction.evidence": [{"writer": "verification"}],
    "reproduction.verify": [{"writer": "verification"}],
    "regression.check": [{"writer": "regression"}],
    "regression.bisect": [{"writer": "regression"}],
    "ticketing.create": [
        {"writer": "ticket", "when": {"field": "ticket_status", "present": True}}
    ],
    "reporting.subtask": [
        {"writer": "kb_write"},
        {"writer": "subtask_report", "args": {"truncate": 4000, "also_set_subtask_status": True}},
    ],
    "reporting.daily": [{"writer": "daily_report"}],
    "monitor.scan": [],
}

#: graph.py:133-158 / 180-206 初始化时显式给出的零值；其余键运行时注入。
STATE_DEFAULTS: dict[str, Any] = {
    "cursor": 0,
    "step_status": {},
    "attempts": {},
    "outputs": {},
    "completed": [],
    "loops": {},
    "loop_count": 0,
    "review_loop_seq": 0,
    "jump_count": 0,
    "evidence_count": 0,
    "status": "created",
    "terminated": False,
    "trace": [],
    "gen": 1,
    "plan_violations": [],
    "nodes_version": None,
}

#: graph.py:629-633 —— 回炉时清空的三样。
INVALIDATE_ON_JUMP = ["outputs", "step_status", "completed"]

ADVANCE = {"on_missing_route": "block", "invalidate_on_jump": list(INVALIDATE_ON_JUMP)}


def _jtype(hint: Any) -> str:
    """把 SubtaskState 的类型标注塌缩成 schema 里的类型名。

    先看容器（``dict[...]`` → object，``list[...]`` → array），再脱 ``Optional``：
    顺序反了会把 ``list[dict]`` 读成 object。
    """
    for _ in range(8):
        origin = get_origin(hint)
        if origin is Union or origin is UnionType:
            real = [a for a in get_args(hint) if a is not type(None)]
            hint = real[0] if len(real) == 1 else Any
            continue
        if origin is dict:
            return "object"
        if origin in (list, tuple, set, frozenset):
            return "array"
        break
    if hint is bool:
        return "boolean"
    if hint is int:
        return "integer"
    if hint is float:
        return "number"
    if hint is str:
        return "string"
    if get_origin(hint) is list or hint is list:
        return "array"
    if get_origin(hint) is dict or hint is dict:
        return "object"
    return "any"


def build_state() -> dict[str, Any]:
    """SubtaskState 元数据：类型靠反射，默认值按**键名**查 STATE_DEFAULTS，不按类型猜。"""
    hints = get_type_hints(SubtaskState)
    out: dict[str, Any] = {}
    for key, hint in hints.items():
        out[key] = {
            "type": _jtype(hint),
            "default": copy.deepcopy(STATE_DEFAULTS[key]) if key in STATE_DEFAULTS else None,
            "persist": True,
        }
    out["nodes_version"] = {"type": "string", "default": None, "persist": True}
    for key in INVALIDATE_ON_JUMP:
        out[key]["invalidate_on_jump"] = True
    return out


def build_node(node_key: str) -> dict[str, Any]:
    stage, mode = node_key.split(".", 1)
    status = legacy.STATUS_AFTER.get((stage, mode))
    return {
        "kind": "agent_step",
        "stage": stage,
        "mode": mode,
        "enabled": stage != "monitor",
        "contract": {
            "input": f"stage-contracts#/modes_detail/{stage}/{mode}/input",
            "output": f"stage-contracts#/modes_detail/{stage}/{mode}/output",
            "input_check": "hard",
            "output_check": "warn",
        },
        "dispatch": {"action": "mode", "timeout_s": None, "max_attempts": None},
        "input": {"allow_extra": False, "fields": INPUT_BINDINGS[node_key]},
        "verb": copy.deepcopy(VERB_BINDINGS[node_key]),
        "status_on_success": status,
        "artifacts": copy.deepcopy(ARTIFACT_BINDINGS[node_key]),
        "advance": copy.deepcopy(ADVANCE),
        "observability": {"trace_prefix": f"{stage}:{mode}"},
    }


def build_doc(old: dict[str, Any] | None) -> dict[str, Any]:
    authority = mode_authority()
    known = {f"{s}.{m}" for s, modes in authority.items() for m in modes}
    missing = known - set(NODE_ORDER)
    extra = set(NODE_ORDER) - known
    if missing or extra:
        raise SystemExit(
            f"节点表与契约 mode 名单不一致：缺 {sorted(missing)}，多 {sorted(extra)}"
        )

    doc: dict[str, Any] = {
        "$schema": "./nodes.schema.json",
        "meta": {},
        "kernel": {"name": "orch-kernel", "version": 1},
        "state": build_state(),
        "verbs": sorted(ROUTE_VERBS),
        "jump_verbs": sorted(JUMP_VERBS),
        "statuses": sorted(STATUS_ENUM),
        "terminal_statuses": list(TERMINAL_STATUSES),
        "providers": [
            "const",
            "state",
            "observation",
            "latest_output",
            "db_evidence_count",
            "builtin_today",
        ],
        "verb_policies": ["const", "field", "gate1_decision", "bool_map"],
        "artifact_writers": [
            "review",
            "remediation",
            "verification",
            "regression",
            "ticket",
            "daily_report",
            "kb_write",
            "subtask_report",
        ],
        "nodes": {k: build_node(k) for k in NODE_ORDER},
    }
    sha = doc_sha(doc)
    old_meta = (old or {}).get("meta") or {}
    doc["meta"] = {
        # 版本号与指纹的算法在 node_registry 里，发布（P4/P5）走的是同一套
        "version": next_version(old_meta.get("version"), old_meta.get("sha"), sha),
        "source": GEN_SOURCE,
        "sha": sha,
    }
    scan_for_banned(doc)
    return doc


def scan_for_banned(doc: dict[str, Any]) -> None:
    """节点元数据里不许出现 topic / queue / URL（plan.py:62 的黑名单）。"""
    hits: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif isinstance(node, str) and BANNED.search(node):
            hits.append(f"{path} = {node!r}")

    walk({k: v for k, v in doc.items() if k != "meta"}, "")
    if hits:
        raise SystemExit("节点元数据含被禁字符串（topic/queue/URL）：\n  " + "\n  ".join(hits))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只比对不写文件")
    ns = ap.parse_args()

    old: dict[str, Any] | None = None
    if NODES.exists():
        old = json.loads(NODES.read_text(encoding="utf-8"))
    doc = build_doc(old)

    if ns.check:
        if old is None:
            print("nodes.json 不存在，请先运行 tools/gen_nodes_v1.py", file=sys.stderr)
            return 1
        if old == doc:
            print(f"nodes.json 与代码一致（version {doc['meta']['version']}）")
            return 0
        print("nodes.json 与代码不一致，请重新生成：", file=sys.stderr)
        diff_keys = [k for k in set(old) | set(doc) if old.get(k) != doc.get(k)]
        print(f"  差异段：{sorted(diff_keys)}", file=sys.stderr)
        return 1

    text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    NODES.write_text(text, encoding="utf-8")
    print(
        f"已写入 {NODES.relative_to(ROOT)}"
        f"（version {doc['meta']['version']}，{len(doc['nodes'])} 个节点，sha {doc['meta']['sha'][:12]}）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
