"""reviewer gate3 Agent 入口（Mock）。运行方式：ci-agent-reviewer-gate3（console script）或 python -m iqe_agents.reviewer_gate3.main"""

from __future__ import annotations

import asyncio
import logging

from iqe_agents.common.config import cfg
from iqe_agents.runtime import AgentRuntime

from ..reviewer.playbook import handler

log = logging.getLogger("agent.reviewer")


def main() -> int:
    cfg.svc = cfg.svc if cfg.svc != "unknown" else "agent-reviewer-gate3"
    log.info("agent_main stage=reviewer mode=gate3 svc=" + cfg.svc)
    asyncio.run(AgentRuntime("reviewer", handler, modes=["gate3"]).run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
