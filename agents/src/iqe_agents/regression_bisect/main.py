"""regression bisect Agent 入口（Mock）。运行方式：ci-agent-regression-bisect（console script）或 python -m iqe_agents.regression_bisect.main"""

from __future__ import annotations

import asyncio
import logging

from iqe_agents.common.config import cfg
from iqe_agents.runtime import AgentRuntime

from ..regression.playbook import handler

log = logging.getLogger("agent.regression")


def main() -> int:
    cfg.svc = cfg.svc if cfg.svc != "unknown" else "agent-regression-bisect"
    log.info("agent_main stage=regression mode=bisect svc=" + cfg.svc)
    asyncio.run(AgentRuntime("regression", handler, modes=["bisect"]).run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
