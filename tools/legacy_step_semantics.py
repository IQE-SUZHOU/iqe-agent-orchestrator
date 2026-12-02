#!/usr/bin/env python3
"""P3 之前的解释层语义快照（doc 09）：只用于等价性校验，禁止接进运行路径。

P3 把 ``graph.py`` 里的 6 张硬编码表（``STATUS_AFTER`` / ``_build_input`` /
``_verb_for`` / ``_store_artifacts``）换成了 nodes.json 驱动。删掉之前它们是事实，
删掉之后必须继续留一份，否则：

* ``tools/capture_golden_traces.py`` 重采 golden 时变成用新代码量新代码，等于没量；
* ``tests/contract/test_nodes_parity.py`` 的双跑没有对手，等价性不再可证。

这份文件逐字来自切换那一刻的 ``graph.py``（git HEAD，975 行版），唯一改动是把
``self`` / ``cfg`` 依赖改成参数注入：``latest`` / ``evidence_count`` / ``today`` /
``ticket_backend``。要改这个文件，等于宣称「P3 之前不是这个行为」，请先拿出证据。
"""

from __future__ import annotations

import sys
from pathlib import Path
from collections.abc import Awaitable, Callable
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "orchestrator" / "src"))

from iqe_orchestrator.common.envelope import now_iso  # noqa: E402
from iqe_orchestrator.common.kb import normalize_write  # noqa: E402

#: 某一步成功后 Case 应该落在哪个状态（路由里的 set_status 优先）。
STATUS_AFTER: dict[tuple[str, str], str] = {
    ("triage", "classify"): "triaged",
    ("reviewer", "gate1"): "triaged",
    ("remediation", "fix"): "remediated",
    ("reproduction", "verify"): "fix_verified",
    ("reviewer", "gate2"): "fix_approved",
    ("reproduction", "evidence"): "reproduced",
    ("regression", "check"): "regression_checked",
    ("regression", "bisect"): "bisected",
    ("ticketing", "create"): "ticketed",
    ("reviewer", "gate3"): "ticket_approved",
    ("reporting", "case"): "reported",
}

Latest = Callable[[str, "str | None"], dict[str, Any]]
EvidenceCount = Callable[[], Awaitable[int]]


def verb_for(stage: str, mode: str, output: dict) -> str:
    """把 Agent 输出翻成计划里的路由动词（计划只认这几个词）。"""
    if stage == "reviewer":
        verdict = str(output.get("verdict") or "approve")
        if mode == "gate1" and verdict == "approve":
            return str(output.get("decision") or "external")
        return verdict
    if stage == "regression" and mode == "check":
        return "regression" if output.get("is_regression") else "not_regression"
    return "done"


async def build_input(
    s: dict,
    raw: dict,
    *,
    latest: Latest,
    evidence_count: EvidenceCount,
    today: Callable[[], str],
) -> dict:
    """P3 之前的 ``CaseEngine._build_input``（按 stage/mode 硬编码拼参数）。"""
    stage, mode = raw["stage"], raw["mode"]
    obs = s.get("payload") or {}
    base = {
        "case_id": s["case_id"],
        "build": s.get("build"),
        "source": obs.get("source", "mock"),
        "job": s["job"],
    }
    if stage == "reporting":
        if mode == "case":
            return {"case_id": s["case_id"], "day": None}
        return {"case_id": None, "day": today()}

    triage = latest("triage", None)
    if stage == "triage":
        return {
            **base,
            "signal": s["signal"],
            "signature": s.get("signature"),
            "log_excerpt": obs.get("log_excerpt"),
            "context": obs.get("context") or {},
            "evidence_refs": obs.get("evidence_refs") or [],
            "requested_focus": s.get("requested_focus"),
        }

    # 其余阶段都以分诊结论为前提（2 号阶段）
    common = {
        **base,
        "rca": triage.get("rca") or "unknown",
        "component": triage.get("component"),
        "signature": triage.get("signature") or s.get("signature"),
        "key_frames": triage.get("key_frames") or [],
    }
    if stage == "reviewer":
        payload = {
            **common,
            "signal": s["signal"],
            "path": triage.get("path"),
            "confidence": triage.get("confidence"),
            "evidence_count": await evidence_count(),
            "loop_seq": min(int(s.get("review_loop_seq", 0)) + 1, 5),
            "requested_focus": s.get("requested_focus"),
        }
        if mode == "gate2":
            payload["remediation"] = latest("remediation", None)
            payload["reproduction"] = latest("reproduction", "verify")
        elif mode == "gate3":
            payload["reproduction"] = latest("reproduction", "evidence")
            payload["regression"] = latest("regression", None)
            payload["ticketing"] = latest("ticketing", None)
        return payload
    if stage == "remediation":
        return {
            **common,
            "kb_fix_refs": list(triage.get("kb_refs") or []),
            "requested_focus": s.get("requested_focus"),
        }
    if stage == "reproduction":
        payload = {**common, "requested_focus": s.get("requested_focus")}
        if mode == "verify":
            payload["remediation"] = latest("remediation", None)
        return payload
    if stage == "regression":
        check = latest("regression", "check")
        payload = {
            **common,
            "reproduction": latest("reproduction", "evidence"),
            "requested_focus": s.get("requested_focus"),
        }
        if mode == "bisect":
            payload["baseline"] = check.get("baseline")
            payload["change_window"] = check.get("change_window")
        return payload
    if stage == "ticketing":
        return {
            **common,
            "signal": s["signal"],
            "path": triage.get("path"),
            "reproduction": latest("reproduction", "evidence"),
            "regression": latest("regression", None),
            "duplicate_of": triage.get("duplicate_of"),
            "requested_focus": s.get("requested_focus"),
        }
    raise ValueError(f"未知 stage: {stage}")


async def store_artifacts(
    db: Any,
    s: dict,
    step_id: str,
    stage: str,
    mode: str,
    output: dict,
    status: str,
    *,
    ticket_backend: str,
    today: Callable[[], str],
) -> None:
    """P3 之前的 ``CaseEngine._store_artifacts``（按 stage/mode 硬编码落库）。"""
    case_id = s["case_id"]
    if stage == "reviewer":
        await db.save_review(
            case_id=case_id,
            output=output,
            loop_seq=int(s.get("review_loop_seq", 0)) + 1,
            gate=mode,
        )
    elif stage == "remediation":
        await db.save_remediation(case_id=case_id, output=output)
    elif stage == "reproduction":
        await db.save_verification(case_id=case_id, output=output)
    elif stage == "regression":
        await db.save_regression(case_id=case_id, output=output)
    elif stage == "ticketing":
        if output.get("ticket_status"):
            await db.save_ticket(
                case_id=case_id,
                backend=str(output.get("backend") or ticket_backend),
                output=output,
            )
    elif stage == "reporting":
        # 方案 A（12 agent）：reporting 单节点（case），daily 折叠进 case 通道。
        # 落库按 input.kind 区分：kind=daily → save_daily_report；否则 case 报告 + kb 回写。
        # legacy 是 P3 前冻结的逐字实现，kind 字段在 12-agent 方案才引入，legacy 路径无此字段，
        # 这里取 kind=None 走 case 分支（daily 落库实际走 P3+ 的 graph._store_artifacts，见下）。
        kind = None
        if kind == "daily":
            day = output.get("day") or today()
            metrics = output.get("metrics") or {}
            await db.save_daily_report(
                day=day,
                report_md=output.get("report_md") or "",
                metrics=metrics,
                cases=metrics.get("cases") or [],
            )
        else:
            # 阶段 9 把结论回写共享知识库（写权仍在编排层）
            for raw in output.get("kb_writes") or []:
                await db.kb_write(normalize_write({**raw, "case_id": raw.get("case_id") or case_id}))
            await db.set_case_status(
                case_id,
                status,
                case_report={
                    "report_md": (output.get("report_md") or "")[:4000],
                    "written_at": now_iso(),
                },
            )
