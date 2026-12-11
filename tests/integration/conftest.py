"""L3/L4 负向端到端 fixture 装配（进程生命周期管理见 _l3l4_helpers.py 的说明）。"""

from __future__ import annotations

import pytest

from _l3l4_helpers import FakeJenkins, Stack


@pytest.fixture(scope="session")
def stack() -> Stack:
    """session 级自管栈：dev infra（幂等）+ 12 个 Agent + 可反复杀起的编排层。

    **刻意不 autouse**：tests/integration 下还有依赖外部栈的既有用例
    （test_e2e_monitor_scenarios 等），不能让它们也被迫起这套 fixture——
    只有 L3/L4 负向用例模块自己声明 autouse 的清理 fixture 来挂上它。
    """
    st = Stack()
    # 编排层先起一次：全套交换机/队列拓扑由编排层启动时 declare_topology 幂等落地
    # （setup_broker 只建账号权限；agent 只做被动解析，拓扑不存在就起不来）。
    st.start_orch()
    st.start_agents()
    st.kill_orchestrators()  # 拓扑已就绪；后续编排层由每条用例按自己的 env 起
    yield st
    st.shutdown()


@pytest.fixture()
def clean_orchestrators(stack: Stack):
    """函数级清理：负向用例模块用本地 autouse fixture 包一层来启用（见 stack 注释）。"""
    stack.kill_orchestrators()
    yield
    stack.kill_orchestrators()


@pytest.fixture(scope="session")
def fake_jenkins():
    """session 级假 Jenkins：v1.5 扫描走真 Jenkins REST，monitor 只读
    api/json / consoleText 两个端点（fixture 提供固定失败 build 42 + 成功 build 41）。"""
    fj = FakeJenkins()
    yield fj
    fj.shutdown()
