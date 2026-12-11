"""定时触发：巡检计划到点下发 + 每日日报。只发命令，不越权替 Agent 决策。

巡检由每条计划自己的 next_run_at 驱动，tick 只是去库里问一句「有没有到点的」。
旧 MONITOR_SCAN_INTERVAL_S 的全局 mock 扫描已随统一下发型退役（v1.5：url 必填、
编排层无 mock 兜底），该配置不再启动任何循环。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.logs import log_with

from .inspection import InspectionRunner
from .scan import ScanRunner

log = logging.getLogger("orchestrator.scheduler")


class Scheduler:
    def __init__(self, runner: ScanRunner, db, inspections: InspectionRunner | None = None):
        self.runner = runner
        self.db = db
        self.inspections = inspections
        self.tasks: list[asyncio.Task] = []
        self.stop = asyncio.Event()

    async def start(self) -> None:
        if cfg.scheduler_enabled and self.inspections is not None:
            self.tasks.append(asyncio.create_task(self._inspection_loop()))
        self.tasks.append(asyncio.create_task(self._daily_loop()))
        log_with(
            log,
            "info",
            "scheduler_started",
            scheduler_enabled=cfg.scheduler_enabled,
            inspection_tick_s=cfg.inspection_tick_s,
            report_at=cfg.report_at,
        )

    async def _inspection_loop(self) -> None:
        # 给 Agent 侧留宽限期：编排层先起来时队列消费者往往还没挂上。
        await asyncio.sleep(cfg.scan_startup_delay_s)
        while not self.stop.is_set():
            try:
                await self.inspections.tick(limit=cfg.inspection_max_per_tick)
            except Exception as exc:
                log_with(log, "error", "inspection_tick_failed", err=repr(exc)[:300])
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=cfg.inspection_tick_s)
            except TimeoutError:
                pass

    async def _daily_loop(self) -> None:
        while not self.stop.is_set():
            from iqe_orchestrator.common.dates import tz

            now = datetime.now(tz())  # 日报触发时刻按 REPORT_TZ 判定
            hh, mm = (int(x) for x in cfg.report_at.split(":"))
            nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if nxt <= now:
                nxt += timedelta(days=1)
            delay = (nxt - now).total_seconds()
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=delay)
                break
            except TimeoutError:
                pass
            try:
                from .reporting import trigger_daily

                # 参数顺序修正：trigger_daily(gw, db, …)——原来传反了（db 占了 gw 位，
                # gw 占了 db 位），定时日报其实一直在 except 里静默失败
                await trigger_daily(self.runner.gw, self.db, day=now.strftime("%Y-%m-%d"))
            except Exception as exc:
                log_with(log, "error", "daily_report_failed", err=repr(exc)[:300])

    async def stop_all(self) -> None:
        self.stop.set()
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
