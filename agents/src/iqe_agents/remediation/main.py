"""remediation Agent 入口（Mock）。

**一个 mode 一个进程**：``AGENT_MODE=fix python -m iqe_agents.remediation.main``。
队列名、绑定键、账号、端口都按 ``common/data/bus-queues.json`` 的 modes 表走，
不在这里写死（docs/architecture/12-队列按mode拆分与跨团队强制边界.md）。
"""

from __future__ import annotations

from iqe_agents.runtime import run_agent

from .playbook import handler


def main() -> int:
    return run_agent("remediation", handler)


if __name__ == "__main__":
    raise SystemExit(main())
