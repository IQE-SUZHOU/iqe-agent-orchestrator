"""日报生成（编排层自汇总，不再经消息总线派单）。

原来 ``trigger_daily`` 把日报作为 ``reporting.daily`` mode 派给 Reporting Agent；
队列按 mode 拆分后该 mode 没有对应命令队列，且日报本质是「读库 → 渲染 Markdown → 落库」，
没有需要 Agent 推理的部分，于是收编进编排层（用户决策：废掉 daily agent mode）。
Markdown 汇总逻辑逐段移植自原 ``iqe_agents/reporting/playbook.py`` 的 ``_daily_report``，
产物（daily_reports 行 + report_md 证据）与原来保持一致。
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from typing import Any

from iqe_orchestrator.common.logs import log_with

# gw 参数保留签名兼容（app.py / scheduler.py 仍传入），当前实现不再经总线派单
from .dispatch import BusGateway

log = logging.getLogger("orchestrator.reporting")

#: 未闭环状态（日报「未闭环案例」一节用），与原 Reporting Agent 保持一致。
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


def _render(template: str, mapping: dict[str, str]) -> str:
    out = template
    for key, val in mapping.items():
        out = out.replace("{{" + key + "}}", val)
    return out


def _metrics_jsonable(metrics: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in metrics.items():
        try:
            json.dumps(v, ensure_ascii=False)
            out[k] = v
        except TypeError:
            out[k] = str(v)
    return out


def _build_report_md(day: str, metrics: dict[str, Any], subtasks: list[dict]) -> str:
    """渲染日报 Markdown（模板 + 变量表，模板缺段落时自动追加，行为与原 Agent 一致）。"""
    from iqe_orchestrator.common.mock import Fixtures

    rca_dist = dict(metrics.get("rca_distribution") or {})
    rca_table = (
        (
            "| 根因 | 案例数 |\n| --- | --- |"
            + "\n".join(
                f"| {k} | {v} |" for k, v in sorted(rca_dist.items(), key=lambda kv: -kv[1])
            )
        )
        if rca_dist
        else "| 根因 | 案例数 |\n| --- | --- |\n| （当日无分诊记录） | 0 |"
    )

    status_dist = dict(metrics.get("status_distribution") or {})
    status_table = (
        (
            "| 终态 | 数量 |\n| --- | --- |"
            + "\n".join(
                f"| {k} | {v} |" for k, v in sorted(status_dist.items(), key=lambda kv: -kv[1])
            )
        )
        if status_dist
        else "| 终态 | 数量 |\n| --- | --- |\n| （无） | 0 |"
    )

    sig_counts: dict[str, int] = {}
    for c in subtasks:
        sig = c.get("signature")
        if sig:
            sig_counts[sig] = sig_counts.get(sig, 0) + 1
    top_signatures = sorted(sig_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
    sig_table = (
        (
            "| 签名 | 出现次数 |\n| --- | --- |"
            + "\n".join(f"| `{s}` | {n} |" for s, n in top_signatures)
        )
        if top_signatures
        else "| 签名 | 出现次数 |\n| --- | --- |\n| （无） | 0 |"
    )

    open_subtasks = [c for c in subtasks if (c.get("status") or "") in OPEN_STATUSES]
    if open_subtasks:
        open_md = "\n".join(
            f"- `{c.get('subtask_id')}` {c.get('job')}#{c.get('build')} "
            f"状态 {c.get('status')}（签名 {c.get('signature') or '—'}）"
            for c in open_subtasks[:20]
        )
    else:
        open_md = "无未闭环案例。"

    overview = (
        "| 指标 | 数值 |\n| --- | --- |\n"
        f"| 案例总数 | {metrics.get('cases_total', 0)} |\n"
        f"| error 信号 | {metrics.get('errors', 0)} |\n"
        f"| 仅观测（无新失败） | {metrics.get('observed_only', 0)} |\n"
        f"| 被抑制的已知噪声 | {metrics.get('suppressed', 0)} |\n"
        f"| 扫描次数 | {metrics.get('scans', 0)} |\n"
        f"| 平均端到端用时 | {metrics.get('tat_ms_avg', 0)} ms |\n"
        f"| 计划来源 | {json.dumps(metrics.get('plan_source_distribution') or {}, ensure_ascii=False)} |"
    )

    fx = Fixtures()
    template = ""
    if fx.exists("reporting", "template.md"):
        template = fx.text("reporting", "template.md")
    mapping = {
        "day": day,
        "metrics": overview,
        "rca_table": rca_table,
        "open_subtasks": open_md,
        "status_table": status_table,
        "top_signatures": sig_table,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    if template:
        report_md = _render(template, mapping)
        for key in ("status_table", "top_signatures"):
            if "{{" + key + "}}" not in template:
                report_md += f"\n## {('终态分布' if key == 'status_table' else '高频签名')}\n{mapping[key]}\n"
    else:
        report_md = (
            f"# Staging-CI 日报 {day}\n\n## 总览\n{overview}\n\n## 根因分布\n{rca_table}\n\n"
            f"## 未闭环案例\n{open_md}\n"
        )
    return report_md


async def trigger_daily(gw: BusGateway, db, *, day: str | None = None) -> dict:
    """生成（或重算）某天的日报并落库。

    ``gw`` 参数已不再使用，仅为兼容 ``app.py`` / ``scheduler.py`` 的调用形状而保留。
    返回的 ``key`` 不再是 broker 幂等键，而是合成值 ``orch-daily:{day}``：
    日报是「按天幂等」的 upsert（daily_reports 以 day 为主键），不再需要消息级去重。
    """
    from iqe_orchestrator.common.dates import date_of, today_str

    day = day or today_str()
    metrics = dict(await db.daily_metrics(day) or {})
    cases_all = list(await db.list_subtasks(limit=200) or [])
    subtasks = [c for c in cases_all if date_of(c.get("created_at")) == day] or cases_all

    report_md = _build_report_md(day, metrics, subtasks)
    metrics = _metrics_jsonable({**metrics, "subtasks": [c.get("subtask_id") for c in subtasks]})

    await db.save_daily_report(
        day=day,
        report_md=report_md[:20000],
        metrics=metrics,
        subtasks=metrics.get("subtasks") or [],
    )
    # 原来 Agent 通过 ctx.evidence("report_md", ...) 留一份证据；编排层用同一个
    # save_evidence 落库（subtask_id=None，日报不挂在具体 Case 上）。
    await db.save_evidence(
        subtask_id=None,
        stage="reporting",
        kind="report_md",
        meta={"day": day, "note": f"日报（{len(report_md)} 字，编排层自汇总）"},
        body=report_md[:20000],
    )

    key = f"orch-daily:{day}"
    output: dict[str, Any] = {
        "subtask_id": None,
        "day": day,
        "report_md": report_md[:20000],
        "metrics": metrics,
        "kb_writes": [],
    }
    log_with(log, "info", "daily_report_generated", day=day, subtasks=len(subtasks), key=key)
    return {
        "day": day,
        "status": "ok",
        "output": output,
        "error": None,
        "key": key,
    }
