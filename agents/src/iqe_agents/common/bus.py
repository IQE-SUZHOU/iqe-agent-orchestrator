"""总线封装（RabbitMQ / aio_pika）：拓扑声明、发布（publisher confirm）、消费。

方案 A（12 独立 agent，互不共用队列）：
- 接收面：每个 agent 独占 1 个命令队列 q.agent.<stage>.<mode>（12 个，对应 12 个 mode），
  绑定键精确 ci.cmd.<stage>.<mode>（不再 # 通配），prefetch 全 1。
  多 mode 的 stage（reviewer 3 / reproduction 2 / regression 2 / reporting 2）拆成独立进程，
  各自独立收/发，零竞争。
- 发送面：每个 agent 独占 1 个结果队列 q.orch.<stage>.<mode>（12 个），rk ci.result.<stage>.<mode>。
  编排层 13 消费者（consume_all_results）。审计 q.audit.results 绑 ci.result.# 收全集。
- 死信：统一 1 个 q.dlq（绑 ci.dlx.#）。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message

from .config import cfg
from .envelope import dump

log = logging.getLogger("ci_triage.common.bus")

CMD_EXCHANGE = "ci.cmd"
RESULT_EXCHANGE = "ci.result"
EVENT_EXCHANGE = "ci.event"
DLX_EXCHANGE = "ci.dlx"

#: mode_key -> (queue, binding key, prefetch)。方案 A（12 agent，严格对照原图）：
#: 12 个 agent 各独占 1 命令队列，prefetch 全 1，互不竞争。
#: 注：reporting 只 1 队列（case），daily 折叠进 case 通道（原图 9 Reporting 只 1 框）。
AGENT_QUEUES: dict[str, tuple[str, str, int]] = {
    "monitor.scan": ("q.agent.monitor.scan", "ci.cmd.monitor.scan", 1),
    "triage.classify": ("q.agent.triage.classify", "ci.cmd.triage.classify", 1),
    "reviewer.gate1": ("q.agent.reviewer.gate1", "ci.cmd.reviewer.gate1", 1),
    "reviewer.gate2": ("q.agent.reviewer.gate2", "ci.cmd.reviewer.gate2", 1),
    "reviewer.gate3": ("q.agent.reviewer.gate3", "ci.cmd.reviewer.gate3", 1),
    "remediation.fix": ("q.agent.remediation.fix", "ci.cmd.remediation.fix", 1),
    "reproduction.verify": ("q.agent.reproduction.verify", "ci.cmd.reproduction.verify", 1),
    "reproduction.evidence": ("q.agent.reproduction.evidence", "ci.cmd.reproduction.evidence", 1),
    "regression.check": ("q.agent.regression.check", "ci.cmd.regression.check", 1),
    "regression.bisect": ("q.agent.regression.bisect", "ci.cmd.regression.bisect", 1),
    "ticketing.create": ("q.agent.ticketing.create", "ci.cmd.ticketing.create", 1),
    "reporting.case": ("q.agent.reporting.case", "ci.cmd.reporting.case", 1),
}

#: 每个 agent 独占的结果队列（发送面）。rk = ci.result.<stage>.<mode>。
#: reporting 结果统一回 q.orch.reporting.case（daily 折叠，见 publish_result）。
RESULT_QUEUES: dict[str, str] = {
    "monitor.scan": "q.orch.monitor.scan",
    "triage.classify": "q.orch.triage.classify",
    "reviewer.gate1": "q.orch.reviewer.gate1",
    "reviewer.gate2": "q.orch.reviewer.gate2",
    "reviewer.gate3": "q.orch.reviewer.gate3",
    "remediation.fix": "q.orch.remediation.fix",
    "reproduction.verify": "q.orch.reproduction.verify",
    "reproduction.evidence": "q.orch.reproduction.evidence",
    "regression.check": "q.orch.regression.check",
    "regression.bisect": "q.orch.regression.bisect",
    "ticketing.create": "q.orch.ticketing.create",
    "reporting.case": "q.orch.reporting.case",
}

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
        # 方案 A：rk 精确到 mode（ci.result.<stage>.<mode>），路由到该 agent 独占的结果队列
        # 特殊：reporting 单进程承载 case+daily（原图 9 Reporting 1 框），daily 走 case 通道
        # （command.mode=case + input.kind=daily），结果统一回 q.orch.reporting.case，
        # 故 reporting 阶段 rk 固定 .case。
        stage = command.get("stage", "")
        mode = command.get("mode") or body.get("mode") or command.get("payload", {}).get("mode", "run")
        if stage == "reporting":
            mode = "case"
        await self.publish(
            RESULT_EXCHANGE,
            f"ci.result.{stage}.{mode}",
            body,
            message_id=body["msg_id"],
            correlation_id=body["correlation_id"],
            headers={
                "idempotency_key": body["idempotency_key"],
                "case_id": body.get("case_id") or "",
                "attempt": body.get("attempt", 1),
            },
        )

    async def close(self) -> None:
        try:
            await self.conn.close()
        except Exception:
            pass


def _queue_args(queue: str) -> dict:
    args: dict = {"x-message-ttl": 3_600_000}
    if queue.startswith("q.agent."):
        # 方案 A：队列名形如 q.agent.<stage>.<mode>，死信 rk 用 <stage>.<mode>
        stage_mode = queue[len("q.agent."):]
        args["x-dead-letter-exchange"] = DLX_EXCHANGE
        args["x-dead-letter-routing-key"] = f"ci.dlq.{stage_mode}"
    if queue.startswith("q.audit."):
        args["x-message-ttl"] = 7 * 86_400_000 if "results" in queue else 30 * 86_400_000
        args["x-max-length"] = 50_000
    return args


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

    queues: dict[str, list[str]] = {}
    # 接收面：12 个 agent 命令队列，各绑精确 mode 键
    for queue, bind, _pf in AGENT_QUEUES.values():
        queues[queue] = [bind]
    # 发送面：12 个 agent 独占结果队列，各绑精确 ci.result.<stage>.<mode>
    for mode_key, queue in RESULT_QUEUES.items():
        stage, mode = mode_key.split(".", 1)
        queues[queue] = [f"ci.result.{stage}.{mode}"]
    queues[ORCH_EVENT_QUEUE] = ["ci.event.#"]
    queues[DLQ_QUEUE] = ["ci.dlq.#"]
    queues[AUDIT_RESULT_QUEUE] = ["ci.result.#"]
    queues[AUDIT_EVENT_QUEUE] = ["ci.event.#"]

    def target_exchange(queue: str) -> str:
        if queue.startswith("q.agent."):
            return CMD_EXCHANGE
        if queue == DLQ_QUEUE:
            return DLX_EXCHANGE
        if queue.startswith("q.orch.") or queue == AUDIT_RESULT_QUEUE:
            return RESULT_EXCHANGE
        return EVENT_EXCHANGE

    declared: dict[str, aio_pika.abc.AbstractExchange] = {}
    for queue, keys in queues.items():
        q = await channel.declare_queue(queue, durable=True, arguments=_queue_args(queue))
        target = target_exchange(queue)
        exchange = declared.setdefault(
            target, await channel.declare_exchange(target, ExchangeType.TOPIC, durable=True)
        )
        for key in keys:
            await q.bind(exchange, routing_key=key)
    log.info("topology declared: %d queues", len(queues))


async def consume_agent(bus: Bus, mode_key: str, handler):
    queue_name, _bind, prefetch = AGENT_QUEUES[mode_key]
    await bus.channel.set_qos(prefetch_count=prefetch)
    queue = await bus.channel.declare_queue(
        queue_name, durable=True, arguments=_queue_args(queue_name), passive=True
    )
    return await queue.consume(handler, no_ack=False)


async def consume_all_results(bus: Bus, handler) -> "list[aio_pika.abc.AbstractConsumer]":
    """方案 A：编排层消费 12 个 agent 独占结果队列（各 1 消费者，互不竞争）。"""
    consumers: "list[aio_pika.abc.AbstractConsumer]" = []
    for queue in RESULT_QUEUES.values():
        q = await bus.channel.declare_queue(
            queue, durable=True, arguments={"x-message-ttl": 3_600_000}, passive=True
        )
        consumers.append(await q.consume(handler, no_ack=False))
    return consumers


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
