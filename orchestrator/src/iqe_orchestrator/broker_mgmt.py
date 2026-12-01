"""RabbitMQ 管理 HTTP API 的薄封装：读现值（拓扑/队列/绑定/消费者）与改绑定。

为什么单独一个模块、而不是在接口里直接 curl：Event Bus 配置页要求「展示 broker 现值」，
而 aio_pika 是 AMQP 客户端，**读不到**「这条队列现在绑了哪些键、队列里压了几条、
消费者是谁、prefetch 多少」——这些只有 management API 有。

三件容易踩的事，都在这里挡住：

1. **账号要有 management 标签**。业务账号 ``ci_orch`` 是 ``policy`` 标签，直接调 ``/api/*``
   会拿到 ``401 {"error":"not_authorised","reason":"Not management user"}``。
   ``tools/setup_broker.py`` 已把 ``ci_orch`` 的标签改成 ``management``（它仍然只在 vhost ``ci``
   里有权，看不到别的 vhost）。默认就用 AMQP_URL 里那套账号，不用额外配。
2. **vhost 名要做 URL 编码**：vhost 叫 ``ci`` 时限定了 ``/api/queues/ci``；万一叫 ``/ci``，
   路径里那个斜杠必须编码成 ``%2Fci``，否则会被当成两段路径 → 404（这个坑我们在 entrypoint 上踩过）。
3. **删除绑定要用 properties_key**，不是路由键：路由键里的 ``.`` 与 ``#`` 在 properties_key
   里被换成了 ``_``（``ci.cmd.monitor.#`` → ``VxpGlYpmeeJdGNlQ`` 这种形式是哈希，旧版才是替换串），
   所以只能拿 API 返回的 ``properties_key`` 原样回填，不能自己拼。

口令一律不回显：错误消息里只带状态码与 broker 给的 reason。
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.parse
from typing import Any

import requests

from iqe_orchestrator.common.config import cfg

log = logging.getLogger("orchestrator.broker_mgmt")

#: 单次管理台请求的超时（秒）。读拓扑要给页面用，卡住不如直接报「读不到 broker」。
TIMEOUT_S = 6.0


class BrokerError(RuntimeError):
    """对 broker 的一次操作失败。

    ``kind`` 决定接口怎么回话：

    - ``unreachable`` 连不上（连接被拒 / DNS / 超时）→ 503「broker 不可达」
    - ``unauthorized`` 账号没有 management 权限或口令错 → 503，并在文案里点名要重跑 setup_broker
    - ``conflict`` 参数冲突（406 PRECONDITION_FAILED，队列参数不可变）→ 409
    - ``not_found`` 队列 / 交换机不存在 → 404
    - ``other`` 其余（含 5xx）
    """

    def __init__(self, kind: str, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status


def _classify(status: int) -> str:
    if status in (401, 403):
        return "unauthorized"
    if status == 404:
        return "not_found"
    if status in (406, 409):
        return "conflict"
    return "other"


def mgmt_credentials() -> tuple[str, str]:
    """管理台账号：默认复用 AMQP_URL 里的 ci_orch（见 config._amqp_part），可用 MQ_MGMT_USER/PASS 覆盖。"""
    return cfg.mq_mgmt_user, cfg.mq_mgmt_pass


class MgmtClient:
    """一个 vhost 的管理台客户端（同步 requests + ``to_thread``，不把事件循环卡死）。"""

    def __init__(self, base_url: str | None = None, vhost: str | None = None) -> None:
        self.base = (base_url or cfg.mq_mgmt_url).rstrip("/")
        self.vhost = vhost or cfg.mq_vhost
        # vhost 名进路径要整段编码：'ci' → 'ci'，'/ci' → '%2Fci'
        self.vq = urllib.parse.quote(self.vhost, safe="")
        user, pw = mgmt_credentials()
        self._auth = (user, pw)
        # 只记账号名，不记口令：日志里出现口令是事故
        self.account = user

    # ---------------- 传输 ----------------
    def _call(self, method: str, path: str, body: dict | None = None) -> Any:
        url = f"{self.base}{path}"
        try:
            res = requests.request(
                method,
                url,
                auth=self._auth,
                json=body,
                timeout=TIMEOUT_S,
                headers={"content-type": "application/json"},
            )
        except requests.RequestException as exc:
            raise BrokerError("unreachable", f"{self.base} 连不上：{type(exc).__name__}") from exc
        if res.status_code in (200, 201, 204):
            if not res.content:
                return None
            try:
                return res.json()
            except json.JSONDecodeError:
                return None
        detail = (res.text or "").strip().replace("\n", " ")[:200]
        kind = _classify(res.status_code)
        # 这里只描述「发生了什么」，怎么修由接口层（bus_api）说：传输层不该写运维指令，
        # 否则同一条建议会在 503 响应、PUT 回执和日志里各出现一遍、措辞还不一样。
        raise BrokerError(
            kind, f"HTTP {res.status_code} {method} {path} {detail}", status=res.status_code
        )

    async def _acall(self, method: str, path: str, body: dict | None = None) -> Any:
        return await asyncio.to_thread(self._call, method, path, body)

    # ---------------- 读 ----------------
    async def overview(self) -> dict:
        return await self._acall("GET", "/api/overview") or {}

    async def queues(self) -> list[dict]:
        return await self._acall("GET", f"/api/queues/{self.vq}") or []

    async def queue(self, name: str) -> dict:
        return (
            await self._acall("GET", f"/api/queues/{self.vq}/{urllib.parse.quote(name, safe='')}")
            or {}
        )

    async def exchanges(self) -> list[dict]:
        return await self._acall("GET", f"/api/exchanges/{self.vq}") or []

    async def bindings(self) -> list[dict]:
        """整个 vhost 的绑定（一次拿全，比逐队列查 13 次便宜得多）。"""
        return await self._acall("GET", f"/api/bindings/{self.vq}") or []

    async def consumers(self) -> list[dict]:
        """整个 vhost 的消费者：``prefetch_count`` 与 ``channel_details.user`` 只能从这里读。"""
        return await self._acall("GET", f"/api/consumers/{self.vq}") or []

    async def users(self) -> list[dict]:
        return await self._acall("GET", "/api/users") or []

    async def queue_bindings(self, name: str) -> list[dict]:
        return (
            await self._acall(
                "GET", f"/api/queues/{self.vq}/{urllib.parse.quote(name, safe='')}/bindings"
            )
            or []
        )

    # ---------------- 写 ----------------
    # 增删绑定是同一个路径族：/api/bindings/<vhost>/e/<交换机>/q/<队列>[/properties_key]
    # （mgmt 页面自己也是走这条）。两条都实测过：本机 RabbitMQ 4.0.5 上
    # POST 回 201、DELETE 回 204；旧文档里的 POST /api/queues/<vhost>/<queue>/bindings
    # 在 4.x 是 405，用它做「重建队列后补绑定」会得到一个没有绑定的队列 —— agent 从此收不到命令。
    def _binding_path(self, queue: str, exchange: str, properties_key: str = "") -> str:
        return (
            f"/api/bindings/{self.vq}/e/{urllib.parse.quote(exchange, safe='')}"
            f"/q/{urllib.parse.quote(queue, safe='')}"
            f"{('/' + urllib.parse.quote(properties_key, safe='')) if properties_key else ''}"
        )

    async def add_binding(self, queue: str, exchange: str, routing_key: str) -> None:
        await self._acall(
            "POST",
            self._binding_path(queue, exchange),
            {"routing_key": routing_key, "arguments": {}, "destination_mode": "consumer"},
        )

    async def delete_binding(self, queue: str, exchange: str, properties_key: str) -> None:
        await self._acall("DELETE", self._binding_path(queue, exchange, properties_key))

    async def delete_queue(self, name: str, *, if_empty: bool = False) -> None:
        q = "?if-empty=true" if if_empty else ""
        await self._acall("DELETE", f"/api/queues/{self.vq}/{urllib.parse.quote(name, safe='')}{q}")

    async def declare_queue(self, name: str, arguments: dict) -> None:
        await self._acall(
            "PUT",
            f"/api/queues/{self.vq}/{urllib.parse.quote(name, safe='')}",
            {"durable": True, "arguments": arguments, "auto_delete": False},
        )

    # ---------------- 便捷读 ----------------
    async def basic_auth_ok(self) -> bool:
        """只管「能不能登录」，供 /readyz 之类的探活使用（不抛异常）。"""

        def _head() -> bool:
            try:
                res = requests.get(f"{self.base}/api/whoami", auth=self._auth, timeout=TIMEOUT_S)
                return res.status_code == 200
            except requests.RequestException:
                return False

        return await asyncio.to_thread(_head)


__all__ = ["BrokerError", "MgmtClient", "mgmt_credentials"]
