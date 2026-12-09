"""Dispatch–Await：编排层唯一的总线写入者。

编排层发命令 → 就地等 in-process Future（按 idempotency_key 配对）→ 超时判 retryable。
所有单元只部署一个编排实例（V1），因此 Future 不需要跨进程路由。

**回程按 mode 分队列**（docs/architecture/12）：一个 mode 一条 ``q.reply.<stage>.<mode>``，
这里为 12 个 mode 各起一个 consumer，并把 mode_key 闭包进 handler —— AMQP 不会告诉消费者
消息来自哪条队列，「队列名 ↔ 信封 stage/mode」的核对（L3）只能靠这个闭包做。
命令侧的强制层在 :meth:`_publish_command`：绑定键精确到 mode，broker 换不到队列时
（mandatory 回 Basic.Return）直接记死信台账，不再让 case 干等 30s 超时。
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from functools import partial

import aio_pika

from iqe_orchestrator.common import bus as bus_mod
from iqe_orchestrator.common import bus_config
from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.db import DB
from iqe_orchestrator.common.envelope import (
    age_ms,
    env_from_wire,
    has_task_ref,
    load,
    make_command,
    now_iso,
    pack_command_headers,
    unwrap_output,
    wire_command_body,
)
from iqe_orchestrator.common.logs import counters, log_io, log_with

# 大屏实时中枢的三个埋点（命令投递 / 结果回传 / 死信归档）。三个 ``on_*`` 都是同步、
# 纯内存、内部整体吞异常的方法（见 bigscreen_hub.py 头部约定）：大屏少一帧是显示问题，
# 投递被埋点带崩是事故。
from .bigscreen_hub import HUB

log = logging.getLogger("orchestrator.dispatch")

RESULT_STATUS_TO_RUN = {
    "ok": "done",
    "blocked": "blocked",
    "retryable": "failed",
    "expired": "expired",
}


class UnroutableCommand(Exception):
    """命令在 broker 上换不到任何队列（L1 强制层）。

    典型原因：投了一个没开通的 mode，或者配置里那条命令队列被删了。以前这种情况
    broker 会静默吞掉消息（``mandatory=False``），编排层等满 ``stage_timeout_s`` 才回一个
    ``timeout``，运维从超时倒推半天才知道是路由写错。现在当场抛出 + 落死信台账。
    """

    def __init__(self, routing_key: str, mode_key: str):
        super().__init__(
            f"路由键 {routing_key} 在 {bus_mod.CMD_EXCHANGE} 上换不到任何队列（mode={mode_key}）"
        )
        self.routing_key = routing_key
        self.mode_key = mode_key


@dataclass
class StepResult:
    stage: str
    step_id: str
    attempt: int
    key: str
    status: str  # ok | retryable | blocked | expired | timeout
    output: dict
    error: dict | None
    latency_ms: int


def _dlq_reason(env: dict | None, headers: dict, original_rk: str) -> str:
    """DLQ 归档时判定「为什么进死信」：编排层自己再判一次（不依赖 Agent 权限，也不依赖
    basic.nack 里并不存在的 reason 字段）。"""
    from iqe_orchestrator.common.envelope import age_ms, has_task_ref

    if env is None:
        return "envelope_invalid"
    if not has_task_ref(env):
        return "missing_task_ref: 消息未携带 task_id（违反与 Agent 的追踪约定）"
    if age_ms(env) > cfg.ttl_ms:
        return "expired"
    # 队列归属（L3）：死信路由键 ci.dlq.<stage>.<mode> 说清了这条消息死在**哪个 mode 的队列**，
    # 信封里的 stage/mode 对不上就是跨边界投递。拆分之前只有 stage 段可比，现在 mode 也可比 ——
    # 少了这一半，gate1 的队列里投了 gate2 的信封会被下面那条 contract 检查抢走定性，
    # 台账写成「input 契约违规」，而真正的原因是「投错了队列」，两边看日志的人都会被带偏。
    owner_stage, owner_mode = _stage_mode_from_rk(original_rk)
    env_stage = str(env.get("stage") or "")
    env_mode = str((env.get("payload") or {}).get("mode") or env.get("mode") or "")
    stage_mismatch = owner_stage != "unknown" and env_stage != owner_stage
    mode_mismatch = bool(owner_mode) and bool(env_mode) and env_mode != owner_mode
    if stage_mismatch or mode_mismatch:
        return (
            f"queue_mode_mismatch: 队列（{original_rk}）属于 {owner_stage}.{owner_mode or '?'}，"
            f"信封 stage={env_stage!r} mode={env_mode!r}"
        )[:200]
    payload = env.get("payload") or {}
    input_part = payload.get("input")
    if isinstance(input_part, dict) and ("orchestrator" in input_part or "agent" in input_part):
        # v3 wire 形状：不能再用旧的扁平 input 契约做整体定性（业务字段已是 advisory，
        # 按旧形状比会把所有 wire 消息冤枉成 contract_violation）。硬类只有这几条：
        orch = input_part.get("orchestrator")
        if not isinstance(orch, dict) or not str(orch.get("task_id") or "").strip():
            return "missing_orchestrator: 下发 input 缺 orchestrator 区或其 task_id 为空"
        if orch.get("task_id") != env.get("task_id"):
            return (
                f"orchestrator_task_mismatch: 下发回显 task_id={orch.get('task_id')!r} "
                f"与信封 task_id={env.get('task_id')!r} 不一致"
            )[:200]
    elif isinstance(input_part, dict):
        # 旧形状的在途消息（切换窗口）：沿用旧的契约定性，台账口径不变
        try:
            import jsonschema

            from iqe_orchestrator.common.contracts import validate_stage_contract

            jsonschema.validate(
                instance=payload,
                schema=validate_stage_contract(env.get("stage") or "", "input", env.get("mode")),
            )
        except Exception as exc:
            return f"contract_violation: {str(exc)[:160]}"
    elif input_part is not None:
        return f"contract_violation: input 必须是对象（实际是 {type(input_part).__name__}）"
    xdeath = headers.get("x-death")
    base = ""
    if isinstance(xdeath, list) and xdeath:
        base = str(xdeath[0].get("reason") or "")
    return base or "consumer_rejected"


def _stage_mode_from_rk(*keys: str) -> tuple[str, str | None]:
    """从路由键里认出 ``(stage, mode)``。

    三个形状：命令 ``ci.cmd.<stage>.<mode>``、结果 ``ci.result.<stage>.<mode>``、
    死信 ``ci.dlq.<stage>.<mode>``。按参数顺序取第一个认得出的。

    改前这里是 ``parts[2]`` + 「认不出就 ``split(".")[-1]``」的兜底：路由键一旦带上 mode 段，
    兜底那一下会把 **mode 当成 stage** 记进死信台账，大屏的死信灯也跟着点错格子。
    """
    for key in keys:
        parts = str(key or "").split(".")
        if len(parts) >= 3 and parts[0] == "ci" and parts[1] in ("cmd", "result", "dlq"):
            stage = parts[2]
            if stage in bus_config.agents():
                return stage, (parts[3] if len(parts) >= 4 else None)
    return "unknown", None


class BusGateway:
    def __init__(self, bus: bus_mod.Bus, db: DB):
        self.bus = bus
        self.db = db
        self.pending: dict[str, asyncio.Future] = {}
        self.consumers: list = []
        #: 回程队列各自的 channel（QoS 独立），stop() 时一并关掉
        self._reply_channels: list = []

    async def start(self) -> None:
        """挂上全部入站消费者：12 条回程队列（每个 mode 一个）+ 1 条死信队列。

        每条回程队列单独一个 channel：``basic.qos`` 是 channel 级参数，塞在同一个
        channel 上会让 reviewer 的三道闸门共用一份 prefetch，慢的把快的卡住。
        """
        for mode_key in bus_config.mode_keys():
            reply_queue, _bind = bus_config.mode_reply(mode_key)
            channel = await self.bus.open_channel(
                prefetch=int(bus_config.mode(mode_key).get("prefetch") or 4)
            )
            self._reply_channels.append(channel)
            # mode_key 闭包进 handler：这条队列就是那个 mode 的边界，信封对不上就是投错了
            self.consumers.append(
                await bus_mod.consume(channel, reply_queue, partial(self._on_reply, mode_key))
            )
        dlq = await self.bus.channel.declare_queue(
            bus_mod.DLQ_QUEUE,
            durable=True,
            arguments=bus_mod.queue_args(bus_mod.DLQ_QUEUE),
            passive=True,
        )
        self.consumers.append(await dlq.consume(self._on_dlq, no_ack=False))
        log_with(
            log,
            "info",
            "gateway_listening",
            reply_queues=len(self.consumers) - 1,
            dlq=bus_mod.DLQ_QUEUE,
        )

    # ---------------- 发命令并等结果 ----------------
    async def dispatch(
        self,
        *,
        stage: str,
        mode: str,
        payload: dict,
        run_id: str,
        step_id: str,
        attempt: int,
        task_id: str | None = None,
        scan_id: str | None = None,
        scenario_hint: str | None = None,
        signal: str | None = None,
        timeout_s: float | None = None,
        occupies_ledger: bool = True,
    ) -> StepResult:
        # routing key 与目标队列都查 bus-queues.json 的 modes 表（精确到 mode，无通配），
        # 见 :meth:`_publish_command`。这里不再自己拼 ``ci.cmd.<stage>.<mode>``。
        # 契约形状（schemas/stage-contracts.json 为权威）：payload = {mode, input:{...}}
        #
        # ``task_id`` 与「占不占 tasks 台账」是两件事，必须分开表达：
        #   - 信封里的 task_id 是这条命令的身份——巡检下发阶段就是触发 id
        #     ``task_<ts32>_<rand16>``，agent 回执、幂等键、之后派生出的 job 级 task 都靠它对齐；
        #   - tasks 台账只装 job 级 task（``<dispatch>_0`` / ``<dispatch>_<rand16>``）。
        # 下发按设计不占 tasks 行（归档在 scans.dispatch_task_ids），所以这一类 stage_runs 行的
        # task_id 必须留空：否则外键 stage_runs_task_id_fkey 把整轮扫描打死——现象是
        # POST /api/scan 500 + inspection_tick_failed 一直刷。这一行的可追溯性由
        # scan_id 加 idempotency_key（里面就带触发 id）保证，不靠台账外键。
        ledger_task_id = task_id if occupies_ledger else None
        envelope_payload = {"mode": mode, "input": payload}
        env = make_command(
            stage=stage,
            action=mode,
            task_id=task_id,
            run_id=run_id,
            step_id=step_id,
            attempt=attempt,
            payload=envelope_payload,
            mode=mode,
            scenario_hint=scenario_hint,
        )
        key = env["idempotency_key"]
        timeout = timeout_s or cfg.stage_timeout_s
        closed = False
        counters.inc(
            "ci_dispatch_total", stage=stage, mode=mode
        )  # 超时/异常分支已经落库，成功分支再补一次
        await self.db.stage_run_open(
            key=key,
            task_id=ledger_task_id,
            run_id=run_id,
            scan_id=scan_id,
            stage=stage,
            step_id=step_id,
            mode=mode,
            attempt=attempt,
        )
        loop = asyncio.get_event_loop()
        fut: asyncio.Future = loop.create_future()
        self.pending[key] = fut
        t0 = loop.time()
        try:
            routing_key, cmd_queue = await self._publish_command(
                env, stage=stage, mode=mode, key=key, task_id=task_id
            )
            log_with(
                log,
                "info",
                "cmd_published",
                stage=stage,
                task_id=env.get("task_id"),
                key=key,
                subject=routing_key,
                mode=mode,
                queue=cmd_queue,
            )
            log_io(
                log,
                "io_cmd_out",
                {"stage": stage, "step_id": step_id, "mode": mode, "input": payload},
            )
            # publish 已返回（publisher confirm），这一帧才敢说「命令真的发出去了」
            HUB.on_command(
                stage=stage,
                mode=mode,
                key=key,
                task_id=task_id,
                routing_key=routing_key,
                queue=cmd_queue,
                signal=signal,
                scenario_hint=scenario_hint,
            )
            result = await asyncio.wait_for(fut, timeout=timeout)
        except UnroutableCommand as exc:
            # 没投递成功，不该再等结果：当场判失败，原因写得比 timeout 明确得多
            counters.inc("ci_cmd_unroutable_total", stage=stage, mode=mode)
            result = {
                "payload": {
                    "status": "retryable",
                    "error": {"code": "unroutable_command", "detail": str(exc)[:300]},
                }
            }
            await self.db.stage_run_close(
                key=key, status="failed", output=None, error=result["payload"]["error"]
            )
            closed = True
        except TimeoutError:
            counters.inc("ci_dispatch_timeouts_total", stage=stage)
            result = {
                "payload": {
                    "status": "retryable",
                    "error": {"code": "timeout", "detail": f"等待 {stage} 结果超过 {timeout}s"},
                }
            }
            await self.db.stage_run_close(
                key=key, status="timeout", output=None, error=result["payload"]["error"]
            )
            closed = True
        except Exception as exc:
            counters.inc("ci_dispatch_errors_total", stage=stage)
            result = {
                "payload": {
                    "status": "retryable",
                    "error": {"code": "mock_fault", "detail": f"dispatch 失败: {exc}"[:300]},
                }
            }
            await self.db.stage_run_close(
                key=key, status="failed", output=None, error=result["payload"]["error"]
            )
            closed = True
        finally:
            self.pending.pop(key, None)

        payload_res = result.get("payload", {})
        status = payload_res.get("status", "retryable")
        dur = int((loop.time() - t0) * 1000)
        if not closed:
            # stage_runs 的终态：ok→done / blocked→blocked / retryable→failed / expired→expired
            await self.db.stage_run_close(
                key=key,
                status=RESULT_STATUS_TO_RUN.get(status, "failed"),
                output=payload_res.get("output"),
                error=payload_res.get("error"),
            )
        counters.observe("ci_dispatch_wait_seconds", dur / 1000)
        # 埋在这里而不是 ``_handle_result``：这里是这一跳的**唯一收尾**（正常回传、超时、
        # 投递异常都会走到），``latency_ms`` 也刚算好；``_handle_result`` 只负责唤醒 Future，
        # 迟到/重复的结果不该再把办公室的灯拨一遍。
        HUB.on_result(
            stage=stage, status=status, key=key, task_id=task_id, latency_ms=dur, mode=mode
        )
        log_with(
            log,
            "info",
            "step_result",
            stage=stage,
            task_id=task_id or env.get("task_id"),
            key=key,
            status=status,
            dur_ms=dur,
            err=(payload_res.get("error") or {}).get("code"),
        )
        return StepResult(
            stage=stage,
            step_id=step_id,
            attempt=attempt,
            key=key,
            status=status,
            output=payload_res.get("output") or {},
            error=payload_res.get("error"),
            latency_ms=dur,
        )

    async def _publish_command(
        self, env: dict, *, stage: str, mode: str, key: str, task_id: str | None
    ) -> tuple[str, str]:
        """把命令投出去，返回 ``(routing_key, 目标队列名)``；换不到队列就抛 :class:`UnroutableCommand`。

        绑定键查 ``bus-queues.json`` 的 modes 表，不再拼字符串：配置里改了绑定键，
        这里必须跟着变 —— 否则页面显示一套、broker 上是另一套，故障要倒着查半天。
        """
        mode_key = f"{stage}.{mode}"
        if not bus_config.mode(mode_key):
            # 配置里没有这个 mode = broker 上不存在它的队列与绑定。按「投不出去」处理，
            # 不要把 BusConfigError 抛给调用方：投不出去有台账行 + 大屏死信灯，
            # 一个异常只会让 /api/ops/inject 这类接口回 500，反而看不出「这条没跑成」。
            fallback_rk = f"ci.cmd.{mode_key}"
            await self._archive_unroutable(
                env, mode_key=mode_key, routing_key=fallback_rk, task_id=task_id
            )
            raise UnroutableCommand(fallback_rk, mode_key)
        cmd_queue, routing_key, _prefetch = bus_config.mode_queue(mode_key)
        # wire v4 唯一档：信封全量走 headers（x-ci-schema=v4 + task_id/step_id/attempt/
        # 幂等键/ttl 等），body 只带 payload.input 两段式业务内容。
        cmd_headers = pack_command_headers(env)
        body = wire_command_body(env)
        counters.inc("ci_wire_total", direction="cmd", stage=stage)
        published = await self.bus.publish(
            bus_mod.CMD_EXCHANGE,
            routing_key,
            body,
            message_id=env["msg_id"],
            correlation_id=env["correlation_id"],
            headers=cmd_headers,
            priority=env.get("priority"),
        )
        if bus_mod.is_unroutable(published):
            await self._archive_unroutable(
                env, mode_key=mode_key, routing_key=routing_key, task_id=task_id
            )
            raise UnroutableCommand(routing_key, mode_key)
        return routing_key, cmd_queue

    async def _archive_unroutable(
        self, env: dict, *, mode_key: str, routing_key: str, task_id: str | None
    ) -> None:
        """L1 落账：被 broker 退回的消息**不会**进 ``q.dlq``（mandatory 是直接回给生产者的），
        所以死信台账由编排层自己补一行，否则「哪些消息没跑成」这个唯一入口就漏了。
        """
        stage = str(env.get("stage") or mode_key.split(".")[0])
        mode = mode_key.split(".")[-1]
        key = str(env.get("idempotency_key") or "unknown")
        counters.inc("ci_cmd_unroutable_total", stage=stage, mode=mode)
        log_with(log, "error", "cmd_unroutable", stage=stage, mode=mode, rk=routing_key, key=key)
        try:
            async with self.db.pool.acquire() as conn:
                await conn.execute(
                    "insert into dlq(stage, idempotency_key, task_id, reason, original_routing_key,"
                    " redelivered, body) values($1,$2,$3,$4,$5,$6,$7)",
                    stage,
                    key,
                    task_id,
                    f"unroutable_command: {routing_key} 没有绑定任何命令队列（mode={mode_key}）"[
                        :200
                    ],
                    routing_key[:200],
                    False,
                    json.dumps(env, ensure_ascii=False, default=str)[:4000],
                )
        except Exception as exc:  # 台账写不进去也不能把投递方带崩：日志里已经记了一次
            log_with(log, "error", "unroutable_ledger_failed", key=key, err=str(exc)[:200])
        HUB.on_dlq(
            stage=stage,
            reason="unroutable_command",
            task_id=task_id,
            original_routing_key=routing_key,
        )

    async def publish_command_only(self, env: dict) -> None:
        """故障注入 / 调试投递：直接往命令 exchange 投一条消息，不等结果。

        mode 取 ``payload.mode``：信封没有顶层 mode 字段，用 ``env.get("mode")`` 会永远
        退化成 "run"，路由键与死信台账里的 ``original_routing_key`` 就丢了分支信息。
        """
        mode = (env.get("payload") or {}).get("mode") or env.get("mode") or "run"
        stage = str(env["stage"])
        routing_key, cmd_queue = await self._publish_command(
            env,
            stage=stage,
            mode=str(mode),
            key=str(env["idempotency_key"]),
            task_id=env.get("task_id"),
        )
        # 「点我试试」和故障注入都走这里，所以大屏也要看得见：调试投递同样是真命令，
        # 落了同一个队列、点了同一盏灯，画面里不该假装它没发生。
        # （换不到队列的情况在上面就抛了：那种时候不该点命令队列的灯，只点死信灯。）
        HUB.on_command(
            stage=stage,
            mode=str(mode),
            key=str(env["idempotency_key"]),
            task_id=env.get("task_id"),
            routing_key=routing_key,
            queue=cmd_queue,
            scenario_hint=env.get("scenario_hint"),
        )

    # ---------------- 调试投递（「点我试试」页专用，不进编排主链路） ----------------
    async def send_probe(self, env: dict, *, timeout_s: float = 20.0, poll_s: float = 0.4) -> dict:
        """投一条命令并就地观察这一次的结果：成功 / 被拒进 DLQ / 超时。

        为什么不复用 :meth:`dispatch`：那个函数是编排主链路的一部分——
        它的唯一出口是该 mode 的回程队列 ``q.reply.<stage>.<mode>`` 上的结果信封，而 agent 校验不过时走的是
        ``basic.nack`` → 死信，**根本不会有结果信封**，dispatch 会干等满 ``stage_timeout_s``
        （30s）才回一个 timeout，调试页等不起；而且它会写 ``plans`` 之外的编排语义由图引擎决定。
        这里只做「一次投递的观察」：照样开/关 ``stage_runs``（台账要看得懂这次点击），
        但没有任何人因此继续往下走。

        关键手法：每 ``poll_s`` 顺手查一次 ``dlq`` 表。消息一旦被 agent 拒收，
        ``_on_dlq`` 会在同一个进程里落一行，我们就立刻按「被拒收」回执，并带上原因原文。
        """
        key = env["idempotency_key"]
        stage = env["stage"]
        mode = (env.get("payload") or {}).get("mode")
        task_id = env.get("task_id")
        # 探针的 task_id 常常是页面上手填的假 id（试契约用的），它不在 tasks 台账里；
        # 台账外键不接受，所以只有真实存在的 task 才挂上去，假 id 留空——
        # 追溯靠 idempotency_key（里面带这个 id）。
        ledger_task_id = None
        if task_id:
            try:
                ledger_task_id = task_id if await self.db.get_task(task_id) else None
            except Exception as exc:  # 探针路径不该因为查库失败而整个失败
                log_with(log, "warn", "probe_task_lookup_failed", err=str(exc)[:160], task_id=task_id)
        counters.inc("ci_dispatch_total", stage=stage, mode=mode or "unknown")
        await self.db.stage_run_open(
            key=key,
            task_id=ledger_task_id,
            run_id=env["run_id"],
            scan_id=None,
            stage=stage,
            step_id=env["step_id"],
            mode=mode,
            attempt=int(env["attempt"]),
        )
        loop = asyncio.get_event_loop()
        fut: asyncio.Future = loop.create_future()
        self.pending[key] = fut
        t0 = loop.time()
        status = "timeout"
        out: dict | None = None
        err: dict | None = None
        dlq_rows = 0
        dlq_reason: str | None = None
        try:
            delivered = True
            try:
                await self.publish_command_only(env)
            except UnroutableCommand as exc:
                # L1：broker 换不到队列，消息已被退回 —— 不会有 agent 回结果，也不该
                # 让调试页干等满 timeout。台账行已在 _archive_unroutable 里写好。
                delivered = False
                status = "rejected"
                err = {"code": "unroutable_command", "detail": str(exc)[:300]}
                dlq_rows, dlq_reason = 1, str(exc)[:200]
                log_with(
                    log,
                    "error",
                    "mock_cmd_unroutable",
                    stage=stage,
                    task_id=task_id,
                    key=key,
                    mode=mode,
                )
            if delivered:
                log_with(
                    log,
                    "info",
                    "mock_cmd_published",
                    stage=stage,
                    task_id=task_id,
                    key=key,
                    mode=mode,
                )
                while True:
                    remain = t0 + timeout_s - loop.time()
                    if remain <= 0:
                        break
                    done, _ = await asyncio.wait({fut}, timeout=min(remain, poll_s))
                    if done:
                        break
                    dlq_rows, dlq_reason = await self._peek_dlq(key)
                    if dlq_rows:
                        status = "rejected"
                        break
                if fut.done():
                    payload_res = (fut.result() or {}).get("payload") or {}
                    status = payload_res.get("status", "retryable")
                    out = payload_res.get("output")
                    err = payload_res.get("error")
        finally:
            self.pending.pop(key, None)
        dur = int((loop.time() - t0) * 1000)
        run_status = RESULT_STATUS_TO_RUN.get(status) or (
            "rejected" if status == "rejected" else "timeout"
        )
        # 被拒收（rejected）在大屏上是 outcome=dlq：消息确实已经躺在 q.dlq 里了。
        # mode 在这里是已知的（投的时候就定了）：回程队列也是按 mode 分的，
        # 显式给出去，中枢就不必靠 idempotency_key 反查这一步是谁做的。
        HUB.on_result(
            stage=stage,
            status=status,
            key=key,
            task_id=task_id,
            latency_ms=dur,
            mode=str(mode or ""),
        )
        await self.db.stage_run_close(
            key=key,
            status=run_status,
            output=out,
            error=err or ({"code": "dlq", "detail": dlq_reason} if dlq_reason else None),
        )
        log_with(
            log,
            "info",
            "mock_step_result",
            stage=stage,
            task_id=task_id,
            key=key,
            status=status,
            dur_ms=dur,
            dlq_rows=dlq_rows,
        )
        return {
            "status": status,
            "run_status": run_status,
            "output": out,
            "error": err,
            "latency_ms": dur,
            "dlq_rows": dlq_rows,
            "dlq_reason": dlq_reason,
        }

    async def _peek_dlq(self, key: str) -> tuple[int, str | None]:
        async with self.db.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select count(*) as n, min(reason) as reason from dlq where idempotency_key=$1", key
            )
        return (int(row["n"]) if row else 0), (row["reason"] if row else None)

    # ---------------- 入站 ----------------
    async def _on_reply(self, mode_key: str, message: aio_pika.abc.AbstractIncomingMessage) -> None:
        """回程队列消费者：正常结果 ack，跨 mode 的错投递 nack 进死信。

        除「跨 mode 错投递」以外的异常一律 ack：每条回程队列的 prefetch 有限，
        未 ack 会把这个 mode 的后续结果全卡住（其它 mode 各有一条队列、一条 channel，
        不受牵连）；而一条坏信封重投多少次都不会变好。
        """
        to_dlq = False
        try:
            to_dlq = await self._handle_result(message, mode_key)
        except Exception as exc:
            log_with(log, "error", "result_handler_failed", mode_key=mode_key, err=str(exc)[:400])
        if to_dlq:
            await bus_mod.nack_to_dlq(message)
        else:
            await message.ack()

    async def _handle_result(
        self, message: aio_pika.abc.AbstractIncomingMessage, mode_key: str
    ) -> bool:
        """处理一条 result。返回 ``True`` 表示这条消息该进死信（调用方负责 nack）。"""
        # wire v4 唯一档：信封与控制字段（x-ci-status 等）全在 headers，
        # body 只有 payload.output 两段式（与命令 body 同构）。
        # 缺 v4 标记或必备头 = 毒消息，走既有 envelope_invalid 路径，无 body 信封回退。
        headers = dict(message.headers or {})
        try:
            env = env_from_wire(
                headers, json.loads(message.body.decode("utf-8", "replace")), msg_type="result"
            )
            counters.inc("ci_wire_total", direction="result", stage="unknown")
        except Exception as exc:
            counters.inc("ci_wire_rejected_total", direction="result")
            log_with(log, "error", "result_envelope_invalid", mode_key=mode_key, err=str(exc)[:300])
            return False
        # 追踪契约：回执必须带回 task_id，否则这条结果无法对号入座到任何任务。
        # 与「迟到/重复」不同，缺 id 不是重投能修好的，直接 nack 进死信留证（reason=missing_task_ref）。
        if not has_task_ref(env):
            counters.inc(
                "ci_results_missing_task_ref_total", stage=str(env.get("stage") or "unknown")
            )
            log_with(
                log,
                "error",
                "result_missing_task_ref",
                mode_key=mode_key,
                stage=env.get("stage"),
                key=env.get("idempotency_key"),
            )
            return True
        # L3 核对：这条消息来自 <mode_key> 的回程队列，信封的 stage 就必须是它的 stage，
        # 路由键的第四段就必须是它的 mode。对不上说明有人往别人的回程队列里发东西
        # （配置写错 / 手工塞消息 / 别的团队改了 mode 没同步）。这种结果即使内容合法，
        # 配对上的也是错的 case，所以 nack 进死信让双方都看得见（见 docs/architecture/12 D5）。
        expected_stage, _, expected_mode = mode_key.partition(".")
        actual_stage = str(env.get("stage") or "")
        rk_parts = (message.routing_key or "").split(".")
        actual_mode = rk_parts[3] if len(rk_parts) >= 4 else ""
        if actual_stage != expected_stage or (actual_mode and actual_mode != expected_mode):
            counters.inc(
                "ci_queue_mode_mismatch_total", stage=actual_stage, mode=actual_mode or "unknown"
            )
            log_with(
                log,
                "error",
                "queue_mode_mismatch",
                expect=mode_key,
                got_stage=actual_stage,
                got_rk=message.routing_key,
                key=env.get("idempotency_key"),
                task_id=env.get("task_id"),
            )
            return True
        key = env["idempotency_key"]
        status = env["payload"]["status"]
        counters.inc("ci_results_inbound_total", stage=env["stage"], status=status)
        # v3 拆包（方案 §6.2/§6.3）：result.output 在 wire 上是两段式；这里拆成扁平业务区，
        # 之后 stage_run 台账、graph state、probe 响应看到的形状与旧版完全一致。
        # 回显比对是硬项：回执声称的 task_id 与信封不一致 = 串线，nack 进死信让双方都看见。
        out_raw = env["payload"].get("output")
        agent_out, echo = unwrap_output(out_raw)
        if isinstance(out_raw, dict):
            if "orchestrator" in out_raw or "agent" in out_raw:
                if echo is None:
                    counters.inc("ci_result_echo_missing_total", stage=env["stage"], mode=expected_mode)
                elif echo.get("task_id") != env.get("task_id"):
                    counters.inc("ci_result_echo_mismatch_total", stage=env["stage"], mode=expected_mode)
                    log_with(
                        log,
                        "error",
                        "result_echo_mismatch",
                        stage=env["stage"],
                        mode=expected_mode,
                        key=key,
                        envelope_task_id=env.get("task_id"),
                        echo_task_id=echo.get("task_id"),
                    )
                    return True
                else:
                    env["payload"]["output"] = agent_out
            else:
                counters.inc("ci_payload_legacy_result_total", stage=env["stage"], mode=expected_mode)
        log_with(
            log,
            "info",
            "result_consumed",
            stage=env["stage"],
            mode=expected_mode,
            task_id=env.get("task_id"),
            key=key,
            status=status,
            age_ms=age_ms(env),
            redelivered=bool(message.redelivered),
        )
        log_io(
            log,
            "io_result_in",
            {
                "stage": env["stage"],
                "status": status,
                "output": env["payload"].get("output"),
                "error": env["payload"].get("error"),
            },
        )
        fut = self.pending.get(key)
        if fut is None:
            counters.inc("ci_late_or_duplicate_results_total", stage=env["stage"], status=status)
            written = await self.db.stage_run_mark_late(
                key, status, env["payload"].get("output"), env["payload"].get("error")
            )
            log_with(
                log,
                "warn",
                "result_without_pending",
                stage=env["stage"],
                mode=expected_mode,
                key=key,
                status=status,
                stage_run_updated=written,
            )
            return False
        if not fut.done():
            fut.set_result(env)
        return False

    async def _on_dlq(self, message: aio_pika.abc.AbstractIncomingMessage) -> None:
        raw = message.body.decode("utf-8", "replace")
        headers = dict(message.headers or {})
        try:
            env = load(message.body)
            key, task_id = env["idempotency_key"], env.get("task_id")
        except Exception:
            # 唯一档线路的死信：body 是两段式业务内容，信封在 headers（RabbitMQ 死信
            # 保留原 headers）。用 env_from_wire 重建出台账定性要的 env —— 只按
            # load(body) 认会把所有毒消息写成泛化的 envelope_invalid，丢掉
            # orchestrator_task_mismatch / contract_violation 这些可定位的口径。
            env = None
            try:
                wire_body = json.loads(message.body.decode("utf-8", "replace"))
            except Exception:
                wire_body = None
            if wire_body is not None:
                for mt in ("command", "result"):
                    try:
                        env = env_from_wire(headers, wire_body, msg_type=mt)
                        break
                    except Exception:
                        continue
            key = (env or {}).get("idempotency_key") or headers.get("idempotency_key") or "unknown"
            task_id = (env or {}).get("task_id")
        # 死信消息自己的 routing key 已经是 ci.dlq.<stage>.<mode>；命令原本的 routing key 在 x-death 头里。
        # 实测（RabbitMQ 4.3.6）：x-death 条目用的是 **routing-keys**（复数、数组），没有 routing-key。
        xdeath = headers.get("x-death")
        original_rk = message.routing_key or ""
        if isinstance(xdeath, list) and xdeath:
            entry = xdeath[0]
            keys = entry.get("routing-keys") or entry.get("routing-key")
            if isinstance(keys, (list, tuple)) and keys:
                original_rk = str(keys[0])
            elif keys:
                original_rk = str(keys)
        # 先按原始 rk 认，认不出再按死信 rk 认（信封无效的毒消息只能靠后者）
        stage, dead_mode = _stage_mode_from_rk(original_rk, message.routing_key or "")
        reason = _dlq_reason(env, headers, original_rk)
        async with self.db.pool.acquire() as conn:
            await conn.execute(
                "insert into dlq(stage, idempotency_key, task_id, reason, original_routing_key,"
                " redelivered, body) values($1,$2,$3,$4,$5,$6,$7)",
                stage,
                key,
                task_id,
                str(reason)[:200],
                str(original_rk)[:200],
                bool(message.redelivered),
                raw[:4000],
            )
        counters.inc("ci_dlq_total", stage=stage)
        # 死信也要上大屏：死信井的计数 + 那盏灯变红 + 驿使改道的动画（原始 rk 里带着 mode）。
        HUB.on_dlq(
            stage=stage, reason=str(reason), task_id=task_id, original_routing_key=str(original_rk)
        )
        log_with(
            log,
            "warn",
            "dlq_message_archived",
            stage=stage,
            mode=dead_mode,
            key=key,
            rk=original_rk,
            dlq_rk=message.routing_key,
            reason=str(reason)[:120],
        )
        await message.ack()

    async def publish_event(self, *, rk: str, correlation_id: str | None, data: dict) -> None:
        """发一条事件（fire-and-forget，谁都不等它）。

        **编排层不再消费 ``q.orch.events``**（docs/architecture/12 D7）：图引擎推进靠的是
        ``_on_reply`` 里的 Future，事件消费者此前只做了一次计数 + 一行日志，等于为了让
        broker 上多一条没人消费的队列。事件照样发到 ``ci.event``，由审计镜像
        ``q.audit.events``（绑 ``ci.event.#``，留 30 天）留存；计数挪到**发布侧**，
        这样「今天发生了多少 case 事件」这件事依然只查一个地方。
        """
        from iqe_orchestrator.common.envelope import make_event

        env = make_event(
            rk=rk, produced_by="orchestrator", correlation_id=correlation_id, data=data
        )
        published = await self.bus.publish(
            bus_mod.EVENT_EXCHANGE,
            rk,
            env,
            message_id=env["msg_id"],
            correlation_id=env["correlation_id"],
        )
        counters.inc("ci_events_published_total", event=str(data.get("event") or rk.split(".")[-1]))
        if bus_mod.is_unroutable(published):
            # 事件没人等，所以不报错；但审计镜像被删了这种事必须留得下痕迹
            counters.inc("ci_events_unroutable_total", event=rk)
            log_with(log, "warn", "event_unroutable", rk=rk, task_id=env.get("task_id"))
        else:
            # 字段名用 rk：log_with 的第三个位置参数就叫 event，再传 event= 会撞成
            # TypeError（这行拆完 mode 之后才第一次真正被执行到，一跑就炸）。
            log_with(
                log, "info", "event_published", rk=rk, task_id=env.get("task_id"), at=now_iso()
            )

    async def stop(self) -> None:
        for c in self.consumers:
            try:
                await c.cancel()
            except Exception:
                pass
        for ch in self._reply_channels:
            try:
                await ch.close()
            except Exception:
                pass
        self._reply_channels.clear()
        for fut in self.pending.values():
            if not fut.done():
                fut.cancel()
        self.pending.clear()
