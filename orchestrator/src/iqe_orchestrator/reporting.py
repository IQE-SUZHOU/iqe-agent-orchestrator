"""日报触发（编排层 → Reporting Agent，走同一条命令通道）。

方案 A（12 agent，严格对照原图 9 Reporting 框）：reporting 只 1 个 agent 进程，
case 与 daily 是同进程的两种触发。daily 不再走独立 mode（原 13 agent 拆出的
reporting_daily 已合并回 reporting），改以 mode=case + payload.kind="daily" 走
q.agent.reporting.case 队列，reporting/playbook.py 按 kind 分发 case/daily 两种报告。
"""

from __future__ import annotations

import logging

from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.common.logs import log_with

from .dispatch import BusGateway

log = logging.getLogger("orchestrator.reporting")


async def trigger_daily(gw: BusGateway, db, *, day: str | None = None) -> dict:
    from iqe_orchestrator.common.dates import today_str

    day = day or today_str()
    run_id = ulid()
    # daily 复用 case 命令通道：mode="case"（路由到 q.agent.reporting.case），
    # 编排层 stage_run 记为 case；payload.kind="daily" 让 playbook 走日报分支。
    # 注意：编排层 stage_runs.mode 列存 "case"（非 "daily"），日报事实看 daily_reports 表。
    res = await gw.dispatch(
        stage="reporting",
        mode="case",
        payload={"case_id": None, "day": day, "kind": "daily"},
        run_id=run_id,
        step_id="daily1",
        attempt=1,
        case_id=None,
        timeout_s=60,
    )
    if res.status == "ok" and res.output:
        metrics = res.output.get("metrics") or {}
        await db.save_daily_report(
            day=res.output.get("day") or day,
            report_md=res.output.get("report_md") or "",
            metrics=metrics,
            cases=metrics.get("cases") or [],
        )
    log_with(log, "info", "daily_report_dispatched", day=day, status=res.status, key=res.key)
    return {
        "day": day,
        "status": res.status,
        "output": res.output,
        "error": res.error,
        "key": res.key,
    }
