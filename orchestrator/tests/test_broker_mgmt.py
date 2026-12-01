"""管理 API 客户端的 URL 契约（这几条只能靠钉住，错了要等线上重建队列才发现）。

RabbitMQ 管理接口的路径在 3.x → 4.x 之间变过：``POST /api/queues/<vhost>/<queue>/bindings``
在 4.0.5 上是 ``405``，而它看起来完全像个合理的路径 —— 本机联调时「重建队列」就是栽在这里：
队列删了、按新参数声明了，补绑定 405 失败，于是得到一个**没有绑定的队列**，该 agent 从此收不到命令。

所以这里不打真 broker，只把「我们准备发出去的 method + path + body」钉死。
"""

from __future__ import annotations

import asyncio
from typing import ClassVar

import pytest

from iqe_orchestrator.broker_mgmt import MgmtClient, _classify


class Recording(MgmtClient):
    """只记账不发请求的客户端：用来断言路径拼装。"""

    calls: ClassVar[list[tuple]] = []

    def __init__(self, base_url: str | None = None, vhost: str | None = None) -> None:
        super().__init__(base_url or "http://mgmt:15672", vhost)

    def _call(self, method: str, path: str, body: dict | None = None):
        Recording.calls.append((method, path, body))


@pytest.fixture(autouse=True)
def _clear(monkeypatch):
    Recording.calls = []
    monkeypatch.delenv("MQ_MGMT_USER", raising=False)
    monkeypatch.delenv("MQ_MGMT_PASS", raising=False)
    yield


def test_add_binding_uses_bindings_route_not_queue_scoped_post():
    """建绑定走 ``/api/bindings/<vhost>/e/<ex>/q/<queue>``（mgmt 页面同款）。"""
    c = Recording()
    # 队列按 mode 拆分之后，agent 侧绑定键精确到 mode（``ci.cmd.<stage>.<mode>``），
    # 不再用 ``ci.cmd.<stage>.#`` 那种 stage 级通配 —— 样本名跟着新拓扑走。
    asyncio.run(c.add_binding("q.agent.monitor.scan", "ci.cmd", "ci.cmd.monitor.scan"))
    method, path, body = Recording.calls[0]
    assert (method, path) == ("POST", "/api/bindings/ci/e/ci.cmd/q/q.agent.monitor.scan")
    assert body == {
        "routing_key": "ci.cmd.monitor.scan",
        "arguments": {},
        "destination_mode": "consumer",
    }
    assert not path.startswith("/api/queues/"), "队列作用域的 POST 在 4.x 是 405"


def test_delete_binding_is_symmetric():
    c = Recording()
    asyncio.run(c.delete_binding("q.agent.monitor.scan", "ci.cmd", "ci.cmd.monitor.%23"))
    method, path, _ = Recording.calls[0]
    assert method == "DELETE"
    assert path.startswith("/api/bindings/ci/e/ci.cmd/q/q.agent.monitor.scan/")
    assert path.endswith("/ci.cmd.monitor.%2523"), "properties_key 本身含 %23，上线还要再编码一次"


def test_queue_paths_and_arguments():
    c = Recording()
    asyncio.run(c.declare_queue("q.agent.triage.classify", {"x-message-ttl": 60}))
    asyncio.run(c.delete_queue("q.agent.triage.classify"))
    (m1, p1, b1), (m2, p2, _) = Recording.calls
    assert (m1, p1) == ("PUT", "/api/queues/ci/q.agent.triage.classify")
    assert b1 == {"durable": True, "arguments": {"x-message-ttl": 60}, "auto_delete": False}
    assert (m2, p2) == ("DELETE", "/api/queues/ci/q.agent.triage.classify")


def test_vhost_name_containing_slash_is_encoded_whole():
    """vhost 名叫 ``/ci`` 时整段要编码成 ``%2Fci``，否则会被当成两层路径查不到东西。"""
    c = Recording(vhost="/ci")
    asyncio.run(c.queues())
    assert Recording.calls[0][1] == "/api/queues/%2Fci"


def test_405_is_not_reported_as_conflict():
    """405 是「路径不存在」，不是「参数冲突」：分类错了会让人去改队列参数白忙一场。"""
    assert _classify(405) == "other"
    assert _classify(406) == "conflict"
    assert _classify(401) == "unauthorized"
