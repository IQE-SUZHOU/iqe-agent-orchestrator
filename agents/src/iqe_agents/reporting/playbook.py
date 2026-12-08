"""Reporting 剧本（阶段 9）：结案报告 + 知识库回写清单。

数据来源全部是 Postgres（tasks / stage_runs / evidence / scans），
剧本本身不做推理：
- task：get_task + stage_outputs + evidence → Markdown 结案报告 + kb_writes。

日报（原 daily mode）已下线：由编排层 ``iqe_orchestrator.reporting.trigger_daily``
自汇总落库，不再经消息总线派单到本 Agent。

知识库回写遵循写权分工：Agent 只把条目放进 result 的 ``kb_writes``，
由编排层落到 kb_entries 表（Agent 不直写知识库）。
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from typing import Any

from iqe_agents.runtime import Blocked, Ctx

log = logging.getLogger("agent.reporting.playbook")

STAGE_ORDER = (
    "triage",
    "reviewer",
    "remediation",
    "reproduction",
    "regression",
    "ticketing",
    "reporting",
)
STAGE_LABEL = {
    "monitor": "1 Monitor 失败发现",
    "triage": "2 Triage 分诊",
    "reviewer": "3/6a/8b Reviewer 闸门",
    "remediation": "4a Remediation 修复",
    "reproduction": "4b/5a 复现与验证",
    "regression": "5b/6c 回归判定与定位",
    "ticketing": "7b Ticketing 建单",
    "reporting": "9 Reporting 报告",
}
OPEN_STATUSES = (
    "created",
    "triaged",
    "routed_internal",
    "routed_external",
    "remediated",
    "fix_verified",
    "reproduced",
    "regression_checked",
    "bisected",
    "ticketed",
)
GATE_LABEL = {"gate1": "闸门 1（分流）", "gate2": "闸门 2（修复）", "gate3": "闸门 3（工单）"}


def _today() -> str:
    from iqe_agents.common.dates import today_str

    return today_str()


def _date_of(value: Any) -> str:
    from iqe_agents.common.dates import date_of

    return date_of(value)


def _ms(row: dict) -> int:
    if isinstance(row.get("latency_ms"), int):
        return row["latency_ms"]
    start, end = row.get("started_at"), row.get("finished_at")
    if isinstance(start, dt.datetime) and isinstance(end, dt.datetime):
        return int((end - start).total_seconds() * 1000)
    return 0


def _metrics_jsonable(metrics: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in metrics.items():
        try:
            json.dumps(v, ensure_ascii=False)
            out[k] = v
        except TypeError:
            out[k] = str(v)
    return out


def _by_mode(outputs: dict[str, list[dict]], stage: str) -> dict[str, dict]:
    """stage → {mode: output}（同一 stage 多次执行时按 mode 取最新一次）。"""
    out: dict[str, dict] = {}
    for row in outputs.get(stage) or []:
        out[str(row.get("mode") or "")] = row.get("output") or {}
    return out


def _kb_writes(task: dict, outputs: dict[str, list[dict]], reports: dict[str, dict]) -> list[dict]:
    """把本 Case 的可复用结论整理成知识条目（由编排层落库）。"""
    triage = outputs.get("triage") or []
    triage_out = (triage[-1].get("output") if triage else {}) or {}
    component = str(triage_out.get("component") or "unknown")
    signature = triage_out.get("signature") or task.get("signature")
    task_id = task.get("task_id")
    entries: list[dict] = []

    if triage_out.get("rca") and triage_out.get("rca") != "unknown":
        entries.append(
            {
                "kind": "failure",
                "component": component,
                "signature": signature,
                "summary": (
                    f"rca={triage_out.get('rca')}，路径={triage_out.get('path')}，"
                    f"置信度={triage_out.get('confidence')}；"
                    f"{(triage_out.get('triage_notes') or [''])[0][:160]}"
                ),
                "task_id": task_id,
            }
        )

    fix = reports.get("fix") or {}
    if fix.get("fixed"):
        entries.append(
            {
                "kind": "fix",
                "component": component,
                "signature": signature,
                "summary": f"{fix.get('change_type')} → {fix.get('target')}：{fix.get('diff_summary')}",
                "task_id": task_id,
            }
        )

    patch = reports.get("guilty_patch") or {}
    if patch.get("commit"):
        entries.append(
            {
                "kind": "guilty_patch",
                "component": component,
                "signature": signature,
                "summary": (
                    f"{patch.get('commit')}（{patch.get('pr')} / {patch.get('author')}）："
                    f"{patch.get('rationale') or ''}"
                ),
                "task_id": task_id,
            }
        )

    verdicts = reports.get("verdicts") or {}
    if verdicts.get("gate3") == "approve" or verdicts.get("gate2") == "approve":
        entries.append(
            {
                "kind": "best_practice",
                "component": component,
                "signature": signature,
                "summary": (
                    f"该路径（{reports.get('path') or 'unknown'}）通过闸门复核："
                    f"gate2={verdicts.get('gate2', '—')}，gate3={verdicts.get('gate3', '—')}"
                ),
                "task_id": task_id,
            }
        )
    return entries[:10]


# --------------------------------------------------------------------------- mode=subtask
async def _task_report_no_db(ctx: Ctx, task_id: str) -> dict[str, Any]:
    """AGENT_NO_DB 模式（mock 只连 MQ，2026-12-08 裁决）：读不到台账，出降级但契约完整的报告。

    聚合项（trace/evidence/stage outputs）是台账侧能力；完整结案视图走编排层
    GET /api/tasks/{task_id} 与大屏。这里只保形状与闭环。"""
    src = (ctx.env.get("payload") or {}).get("input") or {}
    day = src.get("day") or _today()
    md = "\n".join(
        [
            f"# Case 结案报告（降级版） {task_id}",
            "",
            "- 生成方：mock agent（AGENT_NO_DB 模式，只连 MQ，不读台账库）",
            "- 历史/trace/证据聚合省略——完整台账见编排层 GET /api/tasks/{task_id} 与大屏快照",
            "- 本报告保持 subtask 契约形状（day/kb_writes/metrics/report_md/task_id），保证链路闭环",
        ]
    )
    await ctx.evidence(
        "report_md",
        md,
        {"task_id": task_id, "mode": "subtask", "note": "降级结案报告（agent_no_db）"},
    )
    return {
        "task_id": task_id,
        "day": day,
        "report_md": md,
        "metrics": {"task_id": task_id, "degraded": "agent_no_db"},
        "kb_writes": [],
    }


async def _task_report(ctx: Ctx, task_id: str) -> dict[str, Any]:
    if ctx.db is None:
        return await _task_report_no_db(ctx, task_id)
    task = await ctx.db.get_task(task_id)
    if task is None:
        raise Blocked("schema_invalid", f"tasks 表里没有 {task_id}，无法出结案报告")
    trace = list(await ctx.db.trace(task_id) or [])
    evidence = list(await ctx.db.evidence(task_id) or [])
    outputs = await ctx.db.stage_outputs(task_id)

    triage_out = (outputs.get("triage") or [{}])[-1].get("output") or {}
    gates = _by_mode(outputs, "reviewer")
    repro = _by_mode(outputs, "reproduction")
    reg = _by_mode(outputs, "regression")
    fix = (outputs.get("remediation") or [{}])[-1].get("output") or {}
    ticket = (outputs.get("ticketing") or [{}])[-1].get("output") or {}

    verdicts = {gate: str((gates.get(gate) or {}).get("verdict")) for gate in GATE_LABEL}
    decisions = {gate: (gates.get(gate) or {}).get("decision") for gate in GATE_LABEL}
    path = decisions.get("gate1") if decisions.get("gate1") in ("internal", "external") else None
    path = path or triage_out.get("path") or "unknown"
    verify = repro.get("verify") or {}
    evidence_mode = repro.get("evidence") or {}
    check_out = reg.get("check") or {}
    bisect_out = reg.get("bisect") or {}
    patch = bisect_out.get("guilty_patch") or {}

    stage_rows = [r for r in trace if r.get("stage") in STAGE_LABEL]
    tat_ms = sum(_ms(r) for r in stage_rows)
    stage_status = {r.get("stage"): r.get("status") for r in stage_rows}

    md: list[str] = [f"# Case 结案报告 {task_id}", ""]
    md += [
        "## 结论摘要",
        f"- 状态：**{task.get('status') or 'unknown'}**（signal={task.get('signal')}，"
        f"job={task.get('job')}#{task.get('build') or '-'}）",
        f"- 签名：`{task.get('signature') or triage_out.get('signature') or '无'}`",
        f"- 根因：**{triage_out.get('rca') or '未分诊'}**（置信度 {triage_out.get('confidence', '—')}，"
        f"组件 {triage_out.get('component') or '—'}，OS 阶段 {triage_out.get('os_stage') or '—'}）",
        f"- 分流：**{path}**（闸门 1 {verdicts.get('gate1') or '未执行'}，"
        f"分诊预判 {triage_out.get('path') or '—'}）",
        f"- 修复：{('已提交改动 ' + str(fix.get('target'))) if fix.get('fixed') else '未走修复路径或修复未成形'}"
        f"（闸门 2 {verdicts.get('gate2') or '未执行'}）",
        f"- 复现取证：{evidence_mode.get('reproducible') or '本计划未做取证'}"
        f"（{evidence_mode.get('attempts') or 0} 次）；验证：fix_verified={verify.get('fix_verified')}",
        f"- 回归：is_regression={check_out.get('is_regression')}"
        f"，guilty patch={patch.get('commit') or '未定位'}",
        f"- 工单：{ticket.get('ticket_status') or '未成单'} "
        f"{ticket.get('external_key') or ticket.get('duplicate_of') or ''}"
        f"（{ticket.get('priority') or '—'} / {ticket.get('assignee_team') or '—'}，"
        f"闸门 3 {verdicts.get('gate3') or '未执行'}）",
        f"- 计划来源：{task.get('plan_source') or '—'} / {task.get('workflow_key') or '—'}",
        "",
    ]

    md += ["## 阶段执行", "| 阶段 | 状态 | 用时 | 尝试 |", "| --- | --- | --- | --- |"]
    for stage in STAGE_ORDER:
        rows = [r for r in stage_rows if r.get("stage") == stage]
        if not rows:
            continue
        attempt = max(int(r.get("attempt") or 1) for r in rows)
        modes = ", ".join(sorted({str(r.get("mode") or "—") for r in rows}))
        md.append(
            f"| {STAGE_LABEL[stage]}（{modes}） | {stage_status.get(stage)} | "
            f"{sum(_ms(r) for r in rows)} ms | {attempt} |"
        )
    md.append(f"\n端到端用时（各阶段累计）：{tat_ms} ms\n")

    md += ["## 证据链"]
    if evidence:
        for row in evidence[:20]:
            excerpt = str(row.get("excerpt") or "").replace("\n", " ⏎ ")[:150]
            md.append(
                f"- `{row.get('kind')}` → {row.get('uri') or 'db://evidence'}（{row.get('stage')}）："
                f"{excerpt}"
            )
    else:
        md.append("- 无证据记录")
    md.append("")

    unresolved: list[str] = [
        f"Case 终态 {task.get('status')}："
        f"{'需要人工收尾' if task.get('status') in OPEN_STATUSES else '已闭环'}"
    ]
    if verify and verify.get("fix_verified") is False:
        unresolved.append("验证未通过：修复无效，闸门 2 已打回或需人工介入")
    if check_out.get("is_regression") and not patch.get("commit"):
        unresolved.append("判定为回归但二分未收敛：需人工继续定位 guilty patch")
    if ticket.get("ticket_status") == "linked_duplicate":
        unresolved.append(f"已关联重复工单 {ticket.get('duplicate_of')}，未另建单")
    for gate, verdict in verdicts.items():
        if verdict in ("needs_info", "rework", "reject"):
            requested = list((gates.get(gate) or {}).get("requested_info") or [])[:2]
            unresolved.append(
                f"{GATE_LABEL[gate]} 结论 {verdict}：{'；'.join(requested) or '见复核记录'}"
            )
    md += ["## 未解决项"] + [f"- {u}" for u in unresolved]
    notes = list(triage_out.get("triage_notes") or [])[:4]
    if notes:
        md += ["", "## 分诊要点"] + [f"- {n}" for n in notes]

    metrics = _metrics_jsonable(
        {
            "task_id": task_id,
            "status": task.get("status"),
            "signal": task.get("signal"),
            "job": task.get("job"),
            "build": task.get("build"),
            "signature": task.get("signature"),
            "plan_source": task.get("plan_source"),
            "workflow_key": task.get("workflow_key"),
            "path": path,
            "rca": triage_out.get("rca"),
            "confidence": triage_out.get("confidence"),
            "verdicts": verdicts,
            "fix_verified": verify.get("fix_verified"),
            "reproducible": evidence_mode.get("reproducible"),
            "is_regression": check_out.get("is_regression"),
            "guilty_patch": patch.get("commit"),
            "ticket_status": ticket.get("ticket_status"),
            "ticket_key": ticket.get("external_key"),
            "ticket_priority": ticket.get("priority"),
            "stages": [
                {
                    "stage": r.get("stage"),
                    "mode": r.get("mode"),
                    "status": r.get("status"),
                    "ms": _ms(r),
                    "attempt": int(r.get("attempt") or 1),
                }
                for r in stage_rows
            ],
            "tat_ms": tat_ms,
            "evidence_count": len(evidence),
            "unresolved_count": len(unresolved),
        }
    )
    reports = {
        "path": path,
        "verdicts": verdicts,
        "fix": fix,
        "guilty_patch": patch,
    }
    kb_writes = _kb_writes(task, outputs, reports)
    if kb_writes:
        md += ["", "## 知识库回写"] + [
            f"- [{e['kind']}] {e['component']}：{e['summary'][:160]}" for e in kb_writes
        ]

    report_md = "\n".join(md)[:20000]
    await ctx.evidence(
        "report_md",
        report_md,
        {"task_id": task_id, "mode": "subtask", "note": f"子任务结案报告（{len(report_md)} 字）"},
    )
    log.info("report_case", extra={"ctx": {"task_id": task_id, "tat_ms": tat_ms}})
    return {
        "task_id": task_id,
        "day": _date_of(task.get("created_at")) or _today(),
        "report_md": report_md,
        "metrics": metrics,
        "kb_writes": kb_writes,
    }


async def handler(ctx: Ctx) -> dict[str, Any]:
    payload = ctx.env.get("payload", {}) or {}
    mode = str(payload.get("mode") or "subtask")
    src = payload.get("input", {}) or {}
    # daily mode 已下线：日报由编排层 reporting.trigger_daily 自汇总，不再派单到本 Agent
    if mode != "subtask":
        raise Blocked("schema_invalid", f"reporting 不支持的 mode={mode}")
    task_id = src.get("task_id") or ctx.env.get("task_id")
    if not task_id:
        raise Blocked("schema_invalid", "reporting(subtask) 输入缺少 task_id")
    return await _task_report(ctx, task_id)
