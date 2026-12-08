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


def amqp_host_only() -> str:
    """``AMQP_URL`` 里的 ``host:port``，不带账号口令：用来和管理口身份做对照。"""
    raw = cfg.amqp_url or ""
    tail = raw.split("@", 1)[-1] if "@" in raw else raw.split("://", 1)[-1]
    return tail.split("/", 1)[0].strip()


def mgmt_credentials() -> tuple[str, str]:
    """管理台账号：默认复用 AMQP_URL 里的 ci_orch（见 config._amqp_part），可用 MQ_MGMT_USER/PASS 覆盖。"""
    return cfg.mq_mgmt_user, cfg.mq_mgmt_pass


def summarize_queues(names: Any) -> dict[str, Any]:
    """把「broker 上实际读到的队列名」按拓扑表归堆：该有的几条、多出的几条、缺的几条。

    这是「不同机器看到的队列数量不一样」的唯一诚实答案：光报一个总数（本机 39、集群 27）
    没有任何信息量，必须说清**多出来的是什么类别**（旧 stage 级 / mode 改名残留 /
    编排层自用 / 别人的队列）、**缺的是哪几条**，以及最要紧的一条判据 ——

    ``consistency``：

    - ``ok`` 表里该有的一条不缺（多出的只是遗留，清理与否不影响链路）
    - ``partial`` 有缺失：某些 mode 的队列还没声明出来，投给它的命令会落到不存在的队列上
    - ``wrong_broker`` 一条都不在：管理口读到的极可能**不是本进程在用的那个 broker**
      （默认端口 15672 被 ``kubectl port-forward`` 占走是最常见的一种翻车）
    - ``unreachable`` 压根没读到

    ``names`` 可以是队列名 iterable，也可以是 mgmt 返回的队列对象列表。
    """
    from iqe_orchestrator.common import bus_config

    collected: list[str] = []
    for n in names or []:
        if isinstance(n, dict):
            n = n.get("name")
        if n:
            collected.append(str(n))

    by_category: dict[str, int] = {}
    unexpected: list[str] = []
    for name in collected:
        info = bus_config.classify_queue(name)
        by_category[info["category"]] = by_category.get(info["category"], 0) + 1
        if not info["expected"]:
            unexpected.append(name)

    want = set(bus_config.all_queue_names())
    have = set(collected)
    missing = sorted(want - have)
    expected_n = len(want & have)
    if not collected:
        consistency = "unreachable"
    elif expected_n == 0:
        consistency = "wrong_broker"
    elif missing:
        consistency = "partial"
    else:
        consistency = "ok"
    return {
        "total": len(collected),
        "expected": expected_n,
        "expected_total": len(want),
        "unexpected": sorted(unexpected),
        "by_category": dict(sorted(by_category.items())),
        "missing": missing,
        "consistency": consistency,
    }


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

    # ---------------- 身份 ----------------
    async def identity(self) -> dict[str, Any]:
        """「我到底在读哪个 broker」：节点名 / 集群名 / 版本 + 管理口地址（不含口令）。

        为什么必须有：环境里同时存在三个 RabbitMQ（本机 dev 容器、集群 allinone 内嵌、
        ``infra-database`` 旁路服务），而 ``MQ_MGMT_URL`` 的默认端口 15672 恰好是
        ``kubectl port-forward`` 最爱占的那个。于是「A 机器看到 39 条队列、B 机器看到 27 条」
        这种问题光看数字根本查不动 —— 必须先回答「你这个数是从哪个 broker 读的」。

        ``amqp_host`` 只带 host:port，不带账号口令：它是「本进程真正在投递的那个 broker」。
        ``same_host_as_amqp`` 只是第一道筛子 —— 本机跑着 ``kubectl port-forward`` 时，
        三个 broker 可能都表现为 ``127.0.0.1``，地址相同也不代表同一个。所以真正定身份的是
        ``node``（``rabbit@主机名``）：管理口报的节点名和预期对不上，就是这个接口在读别人的 broker。
        """
        ov = await self.overview()
        amqp_host = amqp_host_only()
        try:
            mgmt_host = urllib.parse.urlparse(self.base).hostname or ""
        except ValueError:  # 配置里 mgmt url 写坏了：如实报空，不猜
            mgmt_host = ""
        # 实测：RabbitMQ 4.x 的 /api/overview **不再返回 node**，而 /api/nodes 要 monitoring
        # 标签（业务账号只有 management，拿到 401 kind=unauthorized）。这两种都不是故障，
        # 读不到节点名就退到 cluster_name —— 单节点集群里它本身就是 rabbit@主机名。
        # 退到哪一层必须写在 identity_source 里，否则页面上那句身份的可信度就说不清了。
        nodes: list[dict] = []
        nodes_error: str | None = None
        try:
            nodes = await self._acall("GET", "/api/nodes") or []
        except BrokerError as exc:
            nodes_error = exc.kind
        tags: list[str] = []
        try:
            tags = list((await self._acall("GET", "/api/whoami") or {}).get("tags") or [])
        except BrokerError:
            pass
        names = [str(n.get("name")) for n in nodes if n.get("name")]
        node = ov.get("node") or (names[0] if len(names) == 1 else None) or ov.get("cluster_name")
        return {
            "mgmt_url": self.base,
            "mgmt_host": mgmt_host,
            "amqp_host": amqp_host,
            "same_host_as_amqp": bool(mgmt_host)
            and mgmt_host == (amqp_host.rsplit(":", 1)[0] if ":" in amqp_host else amqp_host),
            "vhost": self.vhost,
            "account": self.account,
            "account_tags": tags,
            "node": node,
            "identity_source": (
                "overview.node"
                if ov.get("node")
                else "nodes"
                if len(names) == 1
                else "cluster_name"
                if node
                else "none"
            ),
            "node_names": names,
            "nodes_error": nodes_error,
            "cluster_name": ov.get("cluster_name"),
            "rabbitmq_version": ov.get("rabbitmq_version"),
            "mgmt_listener_ports": sorted(
                {
                    int(lst.get("port"))
                    for src in [ov, *nodes]
                    for lst in (src.get("listeners") or [])
                    if lst.get("port")
                }
            ),
        }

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


__all__ = [
    "BrokerError",
    "MgmtClient",
    "amqp_host_only",
    "mgmt_credentials",
    "summarize_queues",
]
