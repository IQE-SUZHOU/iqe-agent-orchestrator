"""总线封装（RabbitMQ / aio_pika）：拓扑声明、发布（publisher confirm + mandatory）、消费。

拓扑与 docs/architecture/12 一致：exchange ``ci.cmd|ci.result|ci.event|ci.cfg|ci.dlx``；
队列 ``q.agent.<stage>.<mode>``（收）/ ``q.reply.<stage>.<mode>``（回）/
``q.cfg.<stage>.<mode>``（配置推送，只留最新一条）/ ``q.audit.results`` /
``q.audit.events`` / ``q.dlq``。**一个 mode 一套队列，绑定键精确到 mode，没有 ``#``。**

**为什么要拆到 mode**（改前是一个 stage 一条队列 + ``ci.cmd.<stage>.#``）：跨团队交付时
「按 payload.mode 字段分派」是软约束 —— 投错 mode 只有对方消费端解析代码才知道，队列层面
什么都看不见，消息安静地躺在别人队列里被按错的剧本跑掉。现在投错 mode 的命令在 broker 上
就换不到任何队列：``publish`` 用 ``mandatory=True``，broker 换不到队列会回 Basic.Return，
:func:`is_unroutable` 认得出这个信号，编排层记账 + 落死信台账（L1 强制层）。

**队列参数不在本文件里写死**：队列名、绑定键、prefetch、队列 TTL、死信交换机与路由键
全部读 :mod:`common.bus_config`（``bus-queues.json`` 的 ``modes`` 表），所以 Event Bus
配置页改了参数、重启这个进程就真的生效（见该模块文档字符串）。本文件不提供任何
「按 stage 拼队列名」的捷径 —— 那种函数正是拆分前软约束的源头。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import aio_pika
import aiormq
from aio_pika import DeliveryMode, ExchangeType, Message

from . import bus_config
from .config import cfg
from .envelope import dump, pack_result_headers, wire_result_body

log = logging.getLogger("ci_triage.common.bus")

CMD_EXCHANGE = "ci.cmd"
RESULT_EXCHANGE = "ci.result"
EVENT_EXCHANGE = "ci.event"
DLX_EXCHANGE = "ci.dlx"
#: 配置推送（编排层 → agent）：目前只有 LLM 配置世代，见 common/llm_config.py
CFG_EXCHANGE = "ci.cfg"

#: 共享队列（不属于任何单个 mode，全 broker 各一条）
DLQ_QUEUE = "q.dlq"
AUDIT_RESULT_QUEUE = "q.audit.results"
AUDIT_EVENT_QUEUE = "q.audit.events"


@dataclass
class Bus:
    conn: aio_pika.abc.AbstractRobustConnection
    channel: aio_pika.abc.AbstractChannel
    exchanges: dict[str, aio_pika.abc.AbstractExchange]

    async def open_channel(self, *, prefetch: int = 1) -> aio_pika.abc.AbstractChannel:
        """另开一个消费 channel（QoS 是 channel 级的）。

        编排层要同时消费 12 条回程队列 + 死信队列，各自的 prefetch 不同；都塞在
        :attr:`channel` 上会互相牵制（一个慢 handler 吃满整条 channel 的配额）。
        """
        ch = await self.conn.channel(publisher_confirms=True)
        await ch.set_qos(prefetch_count=prefetch)
        return ch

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
        mandatory: bool = True,
    ) -> Any:
        """发布一条消息，返回 broker 的确认。

        ``mandatory`` 默认 ``True``：这条消息换不到任何队列时 broker 会原路退回
        （返回值是 :class:`aiormq.abc.DeliveredMessage` 而不是 ``Basic.Ack``），
        调用方用 :func:`is_unroutable` 判断。改前这里是 ``False`` —— 投错的命令
        连「被丢弃」这个事实都不发生，是最难查的一类故障。

        publisher confirm：aio_pika 的 publish 会等待 confirm（channel 已开 publisher_confirms）。
        """
        msg = Message(
            dump(body),
            delivery_mode=DeliveryMode.PERSISTENT,
            message_id=message_id,
            correlation_id=correlation_id,
            priority=priority,
            headers=headers or {},
            content_type="application/json",
        )
        exch = self.exchanges.get(exchange)
        if exch is None:
            # 走到这里说明这个名字没在 connect() 里解析过。**必须被动声明**：
            # 非被动声明要 configure 权限，而 agent 账号故意没有（见 setup_broker 的权限矩阵），
            # 旧代码在这里用非被动声明，等于要求每个 agent 能重建/删除别人拥有的交换机，
            # 真实故障是 publish_result 抛 ACCESS_REFUSED，playbook 跑完但结果永远回不来。
            exch = await self.channel.declare_exchange(
                exchange, ExchangeType.TOPIC, durable=True, passive=True
            )
            self.exchanges[exchange] = exch
        return await exch.publish(msg, routing_key=routing_key, mandatory=mandatory)

    async def publish_result(self, command: dict, body: dict) -> Any:
        """把 result 发回编排层，路由键精确到 mode：``ci.result.<stage>.<mode>``。

        mode 取自**命令**信封（result 信封里没有 mode 字段，这正是拆分后最容易投错的地方）。
        取不到就抛错，绝不退回 stage 级键 ``ci.result.<stage>``：那等于把刚拆掉的软约束
        原样装回来，而且 broker 上没有任何一条队列会收到它，表现是「agent 明明回了、
        编排层一直 timeout」。
        """
        stage = str(command.get("stage") or "")
        mode = str((command.get("payload") or {}).get("mode") or "")
        mode_key = f"{stage}.{mode}"
        cfg_row = bus_config.mode(mode_key)
        if not cfg_row:
            raise bus_config.BusConfigError(
                f"无法确定回传路由键：命令信封里的 stage={stage!r} mode={mode!r} 不在配置里"
                f"（一个 mode 一条回程队列，请先确认 bus-queues.json 的 modes 表）"
            )
        _rq, reply_key = bus_config.mode_reply(mode_key)
        headers = {
            # 幂等键与 attempt 来自**命令**信封：result 信封里根本没有这两个字段
            # （envelope.schema.json 里它们只有命令才带）。写成 body[...] 会 KeyError，
            # 而 KeyError 发生在 consumer 回调里，表面现象是「agent 跑完了、日志也打了，
            # 编排层却一直 timeout」—— 现网第一次跑端到端就是这么栽的。
            "idempotency_key": str(command.get("idempotency_key") or ""),
            "task_id": body.get("task_id") or command.get("task_id") or "",
            "attempt": command.get("attempt", 1),
            # 队列名进 header：排查时一眼看出这条 result 该落哪条回程队列，
            # 不用再去反推 mode（broker 的 management 页面上也只有队列名）
            "reply_queue": str(cfg_row.get("reply_queue") or ""),
        }
        # wire v4：全量传输元数据头（x-ci-schema=v4 标记 + 回执信封字段）。
        # 幂等三件套**以命令为准**再钉一遍：result 信封里那份是 make_result 抄的，
        # 真实事故里出问题的正是「两份不一致」时的取值来源（见 test_bus_publish_result）。
        headers.update(pack_result_headers(body, command))
        headers["idempotency_key"] = str(command.get("idempotency_key") or "")
        headers["attempt"] = command.get("attempt", 1)
        # body 唯一档：payload.output 原样（两段式，含 orchestrator 回显），与命令 body 同构；
        # status/error/evidence_refs/duration_ms 走 headers（x-ci-*），信封不再进 body。
        wire_body = wire_result_body(body)
        return await self.publish(
            RESULT_EXCHANGE,
            reply_key,
            wire_body,
            message_id=body["msg_id"],
            correlation_id=body["correlation_id"],
            headers=headers,
        )

    async def publish_config(self, mode_key: str, body: dict) -> Any:
        """把一个配置世代推给**某一个** agent（``ci.cfg.llm.<mode_key>``）。

        逐 mode 单发而不是一条广播全收：mandatory=True 下「这个 agent 的配置队列在不在」
        是每次投递各自的答案，发布方因此能对 12 个 agent 逐个报送达结果 ——
        广播做不到的正是这件必须做到的事（谁没收到要能点名）。
        """
        _q, bind = bus_config.mode_cfg(mode_key)
        return await self.publish(CFG_EXCHANGE, bind, body, message_id=body["msg_id"])

    async def close(self) -> None:
        try:
            await self.conn.close()
        except Exception:
            pass


def is_unroutable(result: Any) -> bool:
    """``publish`` 的返回值是否表示「broker 换不到任何队列」（L1 强制层）。

    aio-pika 在 ``mandatory=True`` 且无队列匹配时返回 Basic.Return 对应的
    :class:`aiormq.abc.DeliveredMessage`；匹配到时返回 ``Basic.Ack``。
    只认这个类型，不要用「返回值非空」判断 —— 测试里的假 broker 返回的是 MagicMock。
    """
    return isinstance(result, aiormq.abc.DeliveredMessage)


def queue_args(queue: str) -> dict:
    """队列声明参数（TTL / 死信 / 长度上限），值来自 bus-queues.json。

    公开函数：编排层在 passive 声明 ``q.dlq`` 时也要用同一份参数，
    参数和现值不一致会撞 406，所以「谁声明谁随手拼一份」是不行的。
    """
    return bus_config.queue_arguments(queue)


async def resolve_exchanges(
    channel: aio_pika.abc.AbstractChannel, *, declare: bool
) -> dict[str, aio_pika.abc.AbstractExchange]:
    """解析本进程要用的四个交换机。

    ``declare=True``（只有编排层）：真正声明交换机，需要 ``configure`` 权限。
    ``declare=False``（agent）：**被动解析**。RabbitMQ 的 passive declare 不检查
    configure 权限，所以 agent 既能拿到发布句柄，又不会拥有重建拓扑的能力 ——
    这正是 L2 想要的边界：agent 只能配置自己那一条命令队列，对 ``ci.result`` 只有写权限。

    被动解析失败说明拓扑还不存在（编排层没起来或没跑过 setup_broker），这里直接抛错
    把话说清楚，比等到第一次发布结果时 broker 甩一个 ACCESS_REFUSED 好懂得多。
    """
    out: dict[str, aio_pika.abc.AbstractExchange] = {}
    for name in (CMD_EXCHANGE, RESULT_EXCHANGE, EVENT_EXCHANGE, DLX_EXCHANGE):
        try:
            out[name] = await channel.declare_exchange(
                name, ExchangeType.TOPIC, durable=True, passive=not declare
            )
        except aiormq.exceptions.ChannelPreconditionFailed as exc:
            raise RuntimeError(
                f"交换机 {name} 已存在但形状不符（应为 durable topic）。"
                f"拓扑归编排层拥有：请核对 broker 与 bus-queues.json。"
            ) from exc
        except aiormq.exceptions.ChannelNotFoundEntity as exc:
            if declare:  # 不该发生：非被动声明会创建
                raise
            raise RuntimeError(
                f"交换机 {name} 不存在：交换机与队列的声明是编排层的职责，"
                f"agent 只做被动解析。请先启动编排层（或跑 tools/setup_broker.py）。"
            ) from exc
    return out


async def connect(*, declare: bool = False, prefetch: int = 1) -> Bus:
    conn = await aio_pika.connect_robust(
        cfg.amqp_url, heartbeat=60, connection_name=f"{cfg.svc}-{cfg.mock_scenario}"
    )
    channel = await conn.channel(publisher_confirms=True)  # aio-pika 10：publish 会等待 confirm
    await channel.set_qos(prefetch_count=prefetch)
    exchanges: dict = {}
    if declare:
        # 只有编排层有权限声明全套拓扑（见 tools/setup_broker.py 的权限矩阵）
        await declare_topology(channel)
    exchanges = await resolve_exchanges(channel, declare=declare)
    return Bus(conn=conn, channel=channel, exchanges=exchanges)


async def declare_topology(channel: aio_pika.abc.AbstractChannel) -> None:
    for name, kind in (
        (CMD_EXCHANGE, ExchangeType.TOPIC),
        (RESULT_EXCHANGE, ExchangeType.TOPIC),
        (EVENT_EXCHANGE, ExchangeType.TOPIC),
        (CFG_EXCHANGE, ExchangeType.TOPIC),
        (DLX_EXCHANGE, ExchangeType.TOPIC),
    ):
        await channel.declare_exchange(name, kind, durable=True)

    # 队列 -> (绑到哪个交换机, 绑定键列表, 是否必须精确键)：全部来自 bus-queues.json
    queues: dict[str, tuple[str, list[str], bool]] = {}
    for mode_key, cfg_row in bus_config.modes().items():
        cmd_q, cmd_bind, _prefetch = bus_config.mode_queue(mode_key)
        queues[cmd_q] = (str(cfg_row.get("cmd_exchange") or CMD_EXCHANGE), [cmd_bind], True)
        reply_q, reply_bind = bus_config.mode_reply(mode_key)
        queues[reply_q] = (
            str(cfg_row.get("reply_exchange") or RESULT_EXCHANGE),
            [reply_bind],
            True,
        )
        # 配置队列与命令队列同构（一个 mode 一条、精确键），只是参数不同：
        # x-max-length=1 只留最新一条，见 bus_config.mode_cfg_arguments。
        cfg_q, cfg_bind = bus_config.mode_cfg(mode_key)
        queues[cfg_q] = (CFG_EXCHANGE, [cfg_bind], True)
    for row in bus_config.shared_queues():
        name = str(row.get("name") or "")
        if not name:
            continue
        keys = row.get("binding_keys") or (
            [str(row["binding_key"])] if row.get("binding_key") else []
        )
        # 共享队列（死信 + 两条审计镜像）是**扇出汇聚点**，不是命令通道：
        # ci.dlq.# / ci.result.# 才是它们的正确写法，写精确键等于漏收死信与镜像。
        # 「不许通配」约束的是跨团队边界（ci.cmd / 每条 q.agent.*），不是采集镜像。
        queues[name] = (str(row.get("bound_to") or EVENT_EXCHANGE), list(keys), False)

    declared: dict[str, aio_pika.abc.AbstractExchange] = {}
    for queue, (target, keys, exact) in queues.items():
        try:
            q = await channel.declare_queue(queue, durable=True, arguments=queue_args(queue))
        except aio_pika.exceptions.ChannelPreconditionFailed as exc:
            # 队列参数不可变：改了 TTL / 死信参数又没重建队列，就会撞在这里。
            # 宁可在启动日志里说清「怎么解」，也不要让运维去猜一句 406 PRECONDITION_FAILED。
            raise RuntimeError(
                f"队列 {queue} 的声明参数与 broker 现值冲突（RabbitMQ 队列参数不可变）。"
                f"要么把 bus-queues.json 改回现值，要么在 Event Bus 页用 "
                f"PUT /api/bus/agents/<stage|stage.mode>?recreate=true 重建该队列。原始错误：{exc}"
            ) from exc
        exchange = declared.setdefault(
            target, await channel.declare_exchange(target, ExchangeType.TOPIC, durable=True)
        )
        for key in keys:
            # 命令/回传队列的绑定键必须精确：这里出现 "#" 就是有人在配置里把强制层又拆了。
            # 镜像队列（exact=False）不在此列 —— 它们的职责就是收全量。
            if exact and ("#" in key or key.endswith(".*")):
                raise RuntimeError(
                    f"队列 {queue} 的绑定键 {key!r} 是通配的，拆分后不允许（见 docs/architecture/12）"
                )
            await q.bind(exchange, routing_key=key)
    mode_count = len(bus_config.modes())
    log.info("topology declared: %d queues (%d modes x 3 + shared)", len(queues), mode_count)


async def consume_mode(bus: Bus, mode_key: str, handler) -> aio_pika.abc.AbstractConsumer:
    """消费一个 mode 的命令队列。

    **一个进程一个 mode**（docs/architecture/12 D2）：prefetch 是 channel 级参数，
    一进程多队列时慢 mode 会把快 mode 饿死，broker 账号权限也没法按 mode 收窄。
    """
    queue_name, _bind, prefetch = bus_config.mode_queue(mode_key)
    await bus.channel.set_qos(prefetch_count=prefetch)
    return await consume(bus.channel, queue_name, handler)


async def consume(
    channel: aio_pika.abc.AbstractChannel, queue_name: str, handler
) -> aio_pika.abc.AbstractConsumer:
    """在给定 channel 上消费一条已存在的队列（passive：不存在立刻报错，不悄悄建）。"""
    queue = await channel.declare_queue(
        queue_name, durable=True, arguments=queue_args(queue_name), passive=True
    )
    return await queue.consume(handler, no_ack=False)


async def consume_cfg(bus: Bus, mode_key: str, handler):
    """消费本 mode 的配置队列（独立 channel：prefetch=1，不占命令通道的配额）。

    用 ``get_queue`` 而不是 passive 声明：passive declare 要 configure 权限，
    而 ``basic.consume`` 只要 read —— 少绑一个权限维度，也让「升级后账号还没重跑
    setup_broker」的老 broker 能给出可辨认的错误（403/404 都在这里被接住，
    调用方降级为 HTTP 周期拉取，而不是让整个 agent 起不来）。

    返回 consumer；队列不可用时返回 ``None`` 并把原因写进日志 —— 配置通道是增益，
    不是启动依赖。
    """
    queue_name, _bind = bus_config.mode_cfg(mode_key)
    channel = await bus.open_channel(prefetch=1)
    try:
        queue = await channel.get_queue(queue_name)
        return await queue.consume(handler, no_ack=False)
    except Exception as exc:
        log.warning(
            "cfg_queue_unavailable mode=%s queue=%s err=%s（降级：只靠 HTTP 拉取收敛）",
            mode_key,
            queue_name,
            str(exc)[:200],
        )
        try:
            await channel.close()
        except Exception:
            pass
        return None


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
