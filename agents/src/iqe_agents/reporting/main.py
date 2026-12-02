"""reporting Agent 入口（Mock）。运行方式：ci-agent-reporting-case（console script）或 python -m iqe_agents.reporting.main

方案 A（12 agent，严格对照原图 9 Reporting 框）：reporting 只 1 个 agent，
case 与 daily 是同进程的两种触发（daily 是 case 报告的一种，非独立 agent）。
消费 q.agent.reporting.case 一条队列，payload.mode=case|daily 决定走 case 还是日报。
"""

from __future__ import annotations

import asyncio
import logging

from iqe_agents.common.config import cfg
from iqe_agents.runtime import AgentRuntime

from .playbook import handler

log = logging.getLogger("agent.reporting")


def main() -> int:
    cfg.svc = cfg.svc if cfg.svc != "unknown" else "agent-reporting-case"
    log.info("agent_main stage=reporting modes=[case] (daily 折叠走 input.kind) svc=" + cfg.svc)
    # 方案 A（12 agent）：reporting 只 1 个主 mode=case（1 队列 q.agent.reporting.case + 1 账号），
    # daily 是 case 报告的一种触发，走 case 通道（payload.mode=case + input.kind=daily），
    # 不占独立 mode/队列/账号 —— 见 runtime.AgentRuntime.extra_kinds 与 playbook.handler。
    asyncio.run(AgentRuntime("reporting", handler, modes=["case"]).run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
