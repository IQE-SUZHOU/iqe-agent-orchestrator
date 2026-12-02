"""总线封装（RabbitMQ / aio_pika）：拓扑声明、发布（publisher confirm）、消费。

拓扑与 docs/architecture/02 一致：exchange ci.cmd|ci.result|ci.event|ci.dlx；
队列 q.agent.<stage>（8 个）/ q.orch.results / q.orch.events / q.audit.* / q.dlq。

**队列参数不在本文件里写死**：队列名、绑定键、prefetch、队列 TTL、死信交换机与路由键
全部读 :mod:`common.bus_config`（``bus-queues.json``），所以 Event Bus 配置页改了参数、
重启这个进程就真的生效（见该模块文档字符串）。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message

from . import bus_config
from .config import cfg
from .envelope import dump

log = logging.getLogger("ci_triage.common.bus")

CMD_EXCHANGE = "ci.cmd"
RESULT_EXCHANGE = "ci.result"
EVENT_EXCHANGE = "ci.event"
DLX_EXCHANGE = "ci.dlx"

#: stage -> (queue, binding key, prefetch)。值来自 :mod:`common.bus_config`
#: （``common/data/bus-queues.json``），**不再是写死在代码里的常量** —— 页面上改了队列参数，
#: 重启这个进程就得逞其效；以前它是常量，「改了不生效」查半天。
#: 这里保留模块级快照只为兼容旧写法（``AGENT_QUEUES[stage]``）；
#: 想在运行期读到最新值，调 ``bus_config.agent_queue(stage)``。
#:
#: 绑定键统一用 ``#``：一个 Agent 有多个 mode（reviewer 三道闸门、reproduction 取证/验证、
#: regression 判定/二分），由 payload.mode 决定走哪段剧本，交换机层不再为每个 mode 建队列。
#: prefetch = 该 Agent 的并发度：aio-pika 会为每条消息起一个 handler 协程，
#: prefetch>1 时一个慢任务（例如 reproduction 的 45s 剧本）不会把队列里其他 subtask 卡住。
AGENT_QUEUES: dict[str, tuple[str, str, int]] = bus_config.agent_queues()

ORCH_RESULT_QUEUE = "q.orch.results"
ORCH_EVENT_QUEUE = "q.orch.events"
DLQ_QUEUE = "q.dlq"
AUDIT_RESULT_QUEUE = "q.audit.results"
AUDIT_EVENT_QUEUE = "q.audit.events"


@dataclass
class Bus:
    conn: aio_pika.abc.AbstractRobustConnection
    channel: aio_pika.abc.AbstractChannel
    exchanges: dict[str, aio_pika.abc.AbstractExchange]

    async def publish(
        self,
        exchange: str,
        routing_key: str,
        body: dict,
        *,
        message_id: str | None = None,
        correlation_id: str | None = None,
        headers: dict | None = None,
        priority: int | None = None,
    ) -> None:
        msg = Message(
            dump(body),
            delivery_mode=DeliveryMode.PERSISTENT,
            message_id=message_id,
            correlation_id=correlation_id,
            priority=priority,
            headers=headers or {},
            content_type="application/json",
        )
        # 懒声明：每个单元只对它真正发布的 exchange 需要 configure 权限
        exch = self.exchanges.get(exchange)
        if exch is None:
            exch = await self.channel.declare_exchange(exchange, ExchangeType.TOPIC, durable=True)
            self.exchanges[exchange] = exch
        # publisher confirm：aio_pika 的 publish 会等待 confirm（channel 已开 publisher_confirms）
        await exch.publish(msg, routing_key=routing_key)

    async def publish_result(self, command: dict, body: dict) -> None:
        await self.publish(
            RESULT_EXCHANGE,
            f"ci.result.{command['stage']}",
            body,
            message_id=body["msg_id"],
            correlation_id=body["correlation_id"],
            headers={
                "idempotency_key": body["idempotency_key"],
                "subtask_id": body.get("subtask_id") or "",
                "attempt": body.get("attempt", 1),
            },
        )

    async def close(self) -> None:
        try:
            await self.conn.close()
        except Exception:
            pass


def _queue_args(queue: str) -> dict:
    """队列声明参数（TTL / 死信 / 长度上限），值来自 bus-queues.json。"""
    return bus_config.queue_arguments(queue)


async def connect(*, declare: bool = False, prefetch: int = 1) -> Bus:
    conn = await aio_pika.connect_robust(
        cfg.amqp_url, heartbeat=60, connection_name=f"{cfg.svc}-{cfg.mock_scenario}"
    )
    channel = await conn.channel(publisher_confirms=True)  # aio-pika 10：publish 会等待 confirm
    await channel.set_qos(prefetch_count=prefetch)
    exchanges: dict = {}
    if declare:
        # 只有编排层有权限声明全套拓扑（见 deploy/setup_broker.py 的权限矩阵）
        await declare_topology(channel)
        for name in (CMD_EXCHANGE, RESULT_EXCHANGE, EVENT_EXCHANGE, DLX_EXCHANGE):
            exchanges[name] = await channel.declare_exchange(name, ExchangeType.TOPIC, durable=True)
    return Bus(conn=conn, channel=channel, exchanges=exchanges)


async def declare_topology(channel: aio_pika.abc.AbstractChannel) -> None:
    for name, kind in (
        (CMD_EXCHANGE, ExchangeType.TOPIC),
        (RESULT_EXCHANGE, ExchangeType.TOPIC),
        (EVENT_EXCHANGE, ExchangeType.TOPIC),
        (DLX_EXCHANGE, ExchangeType.TOPIC),
    ):
        await channel.declare_exchange(name, kind, durable=True)

    # 队列 -> (绑到哪个交换机, 绑定键列表)：两张表都在 bus-queues.json 里
    queues: dict[str, tuple[str, list[str]]] = {}
    for stage, cfg_row in bus_config.agents().items():
        queue = str(cfg_row.get("queue") or f"q.agent.{stage}")
        queues[queue] = (
            str(cfg_row.get("exchange") or CMD_EXCHANGE),
            [str(cfg_row.get("binding_key") or f"ci.cmd.{stage}.#")],
        )
    for row in bus_config.shared_queues():
        name = str(row.get("name") or "")
        if name:
            queues[name] = (str(row.get("bound_to") or EVENT_EXCHANGE), [str(row.get("binding_key") or "#")])

    declared: dict[str, aio_pika.abc.AbstractExchange] = {}
    for queue, (target, keys) in queues.items():
        try:
            q = await channel.declare_queue(queue, durable=True, arguments=_queue_args(queue))
        except aio_pika.exceptions.ChannelPreconditionFailed as exc:
            # 队列参数不可变：改了 TTL / 死信参数又没重建队列，就会撞在这里。
            # 宁可在启动日志里说清「怎么解」，也不要让运维去猜一句 406 PRECONDITION_FAILED。
            raise RuntimeError(
                f"队列 {queue} 的声明参数与 broker 现值冲突（RabbitMQ 队列参数不可变）。"
                f"要么把 bus-queues.json 改回现值，要么在 Event Bus 页用 "
                f"PUT /api/bus/agents/<stage>?recreate=true 重建该队列。原始错误：{exc}"
            ) from exc
        exchange = declared.setdefault(
            target, await channel.declare_exchange(target, ExchangeType.TOPIC, durable=True)
        )
        for key in keys:
            await q.bind(exchange, routing_key=key)
    log.info("topology declared: %d queues", len(queues))


async def consume_agent(bus: Bus, stage: str, handler) -> aio_pika.abc.AbstractConsumer:
    queue_name, _bind, prefetch = bus_config.agent_queue(stage)
    await bus.channel.set_qos(prefetch_count=prefetch)
    queue = await bus.channel.declare_queue(
        queue_name, durable=True, arguments=_queue_args(queue_name), passive=True
    )
    return await queue.consume(handler, no_ack=False)


async def consume_results(bus: Bus, handler) -> aio_pika.abc.AbstractConsumer:
    queue = await bus.channel.declare_queue(
        ORCH_RESULT_QUEUE, durable=True, arguments={"x-message-ttl": 3_600_000}, passive=True
    )
    return await queue.consume(handler, no_ack=False)


async def nack_to_dlq(message: aio_pika.abc.AbstractIncomingMessage) -> None:
    await message.nack(requeue=False)


async def wait_ready(timeout: float = 30) -> bool:
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        try:
            conn = await aio_pika.connect_robust(cfg.amqp_url, timeout=3)
            await conn.close()
            return True
        except Exception as exc:
            log.warning("broker not ready: %s", exc)
            await asyncio.sleep(2)
    return False
