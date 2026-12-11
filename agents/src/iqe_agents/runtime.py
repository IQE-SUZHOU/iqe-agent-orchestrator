"""Agent 运行时骨架：订阅**一个 mode** 的命令队列 → 校验 → 幂等 → 执行剧本 → 发布 result → ack。

顺序遵循 design/02 §10：先发布 result（等 publisher confirm）再 ack；
发布失败则不 ack，由 broker redeliver，幂等层吸收重复。
毒消息（schema 不合法 / mode 不属于本队列）nack(requeue=False) 进 DLQ。

**一个进程 = 一个 mode = 一条命令队列 + 一条回程队列**（docs/architecture/12 D2）。
mode 由 ``AGENT_MODE`` 环境变量指定（``AGENT_MODE=gate1 python -m iqe_agents.reviewer.main``），
没给就直接起不来：宁可启动失败，也不要起来一个「什么 mode 都收一点」的进程，
那正是拆分要消灭的形状。运行期收到别的 mode 的消息（配置改错、手工往队列里塞过消息）
一律 nack 进死信，理由 ``queue_mode_mismatch``。

mode 与 IO 契约的唯一权威是 ``common/data/schemas/stage-contracts.json``（见 common.contracts），
本文件不再维护任何 stage/mode 的白名单副本。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from dataclasses import dataclass, field

import aio_pika

from .common import bus as bus_mod
from .common import bus_config
from .common import llm_config as llmc
from .common.config import cfg
from .common.contracts import agent_input_schema, is_valid_mode, stage_modes, validate_stage_contract
from .common.db import DB
from .common.envelope import (
    age_ms,
    env_from_wire,
    has_task_ref,
    # q.cfg.<mode> 上是普通信封（msg_type=control），不走 v4 的两段式线路，
    # 所以这一路仍用 envelope.load 直接解 body。
    load,
    make_result,
    unwrap_input,
    wrap_output,
)
from .common.logs import counters, log_io, log_with, setup_logging
from .common.mock import Fixtures, jitter, pick_scenario, should_fail

log = logging.getLogger("iqe_agents.runtime")

#: 消息进了这个进程，但 payload.mode 不是这个进程认领的 mode
MODE_MISMATCH = "queue_mode_mismatch"
MISSING_TASK_REF = "missing_task_ref"


class MockRetry(Exception):
    """剧本主动返回 retryable。"""

    def __init__(self, code: str = "mock_fault", detail: str = ""):
        super().__init__(detail or code)
        self.code, self.detail = code, detail


class Blocked(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code, self.detail = code, detail


@dataclass
class Ctx:
    stage: str
    env: dict
    scenario: str
    db: DB | None
    fixtures: Fixtures
    refs: list[dict] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    @property
    def mode(self) -> str:
        return str((self.env.get("payload") or {}).get("mode") or "")

    async def evidence(self, kind: str, body: str, meta: dict | None = None) -> str:
        if self.db is None:
            # AGENT_NO_DB 模式（默认，2026-12-08 裁决）：不落库。正文（≤16KB）随
            # evidence_refs 内联回传——只连 MQ 的口径；编排层不消费 body，
            # evidence 表对纯 MQ agent 断供（已知代价，见知识草稿 74392bf5）。
            uri = f"inline:{kind}"
            self.refs.append(
                {
                    "kind": kind,
                    "uri": uri,
                    "body": body[:16384],
                    "truncated": len(body) > 16384,
                    "scan_id": ((self.env.get("payload") or {}).get("input") or {}).get("scan_id"),
                    "note": (meta or {}).get("note", "")[:200],
                }
            )
            return uri
        uri = await self.db.save_evidence(
            task_id=self.env.get("task_id"),
            stage=self.stage,
            kind=kind,
            meta=meta or {},
            body=body,
            scan_id=((self.env.get("payload") or {}).get("input") or {}).get("scan_id"),
        )
        self.refs.append({"kind": kind, "uri": uri, "note": (meta or {}).get("note", "")[:200]})
        return uri

    async def sleep(self) -> None:
        await asyncio.sleep(jitter())

    def fail_if_injected(self) -> None:
        if should_fail():
            raise MockRetry("mock_fault", f"injected failure (rate={cfg.mock_failure_rate})")


class AgentRuntime:
    """一个进程只认领一个 mode。

    :param stage: 部署单元名（8 个之一）
    :param handler: 剧本函数，签名 ``async def handler(ctx) -> dict``
    :param mode: 认领的 mode；不传则读环境变量 ``AGENT_MODE``；再没有就起不来。
    """

    def __init__(self, stage: str, handler, *, mode: str | None = None):
        self.stage = stage
        self.handler = handler
        self.mode = str(mode or os.environ.get("AGENT_MODE") or "").strip()
        self.mode_key = f"{stage}.{self.mode}" if self.mode else ""
        self.bus: bus_mod.Bus | None = None
        self.db: DB | None = None
        self.fixtures = Fixtures()
        self.stopped = asyncio.Event()
        # 本进程正在执行的幂等键（C4：区分"真在跑"与"死账"）
        self._inflight: set[str] = set()
        #: run() 里传给健康页的那个 dict（同一个引用：应用新配置后原地更新版本）
        self._probes: dict = {}
        self._llm_task: asyncio.Task | None = None

    # ---------------- 入口 ----------------
    async def run(self) -> None:
        setup_logging()
        mode_key = self._resolve_mode_key()
        # 队列名 / 绑定键 / 并发度读 bus-queues.json 的 modes 表（与编排层同一份配置）
        qname, bind, prefetch = bus_config.mode_queue(mode_key)
        await bus_mod.wait_ready(timeout=60)
        # AGENT_NO_DB（默认开，2026-12-08 裁决）：mock agent 只连 MQ，不起 DB 连接池
        self.db = None if cfg.agent_no_db else await DB.create()
        self.bus = await bus_mod.connect(declare=False, prefetch=prefetch)
        # passive 声明只为在启动时校验队列已存在（不存在会立刻抛错）
        await self.bus.channel.declare_queue(qname, durable=True, passive=True)
        from .common.health import build_app, serve

        # 配置世代先按「上次应用到的那版」开机（落盘恢复），推送/拉取到达后原地更新。
        # probes 传的是同一个 dict 引用：健康页上的版本永远跟着实际生效的那版走。
        probes = {
            "stage": self.stage,
            "mode": self.mode,
            "queue": qname,
            "reply_queue": bus_config.mode_reply(mode_key)[0],
            "binding": bind,
            "prefetch": prefetch,
            "modes": [self.mode],
            "llm_config_version": self._llm_version(),
        }
        self._probes = probes
        await serve(build_app(title=f"ci-agent-{self.mode_key}", probes=probes))
        log_with(
            log,
            "info",
            "agent_ready",
            stage=self.stage,
            mode=self.mode,
            queue=qname,
            binding=bind,
            prefetch=prefetch,
            amqp_host=cfg.amqp_url.split("@")[-1],
        )
        counters.inc("ci_agent_ready_total", stage=self.stage, mode=self.mode)
        await bus_mod.consume_mode(self.bus, mode_key, self._handle)
        await self._start_llm_channels()
        await self.stopped.wait()

    def _resolve_mode_key(self) -> str:
        """把「这个进程跑哪个 mode」定下来，定不下来就别启动。"""
        allowed = stage_modes(self.stage)
        if not self.mode:
            raise bus_config.BusConfigError(
                f"{self.stage} 进程没有指定 mode：请设 AGENT_MODE=<mode>（本 stage 提供 {allowed}）。"
                f"一个进程一套队列，见 docs/architecture/12"
            )
        if self.stage not in bus_config.agents() or self.mode not in allowed:
            raise bus_config.BusConfigError(
                f"mode {self.stage}.{self.mode} 不存在：{self.stage} 只认 {allowed}"
            )
        if not bus_config.mode(self.mode_key):
            raise bus_config.BusConfigError(
                f"mode {self.mode_key} 有契约但没有队列配置：bus-queues.json 的 modes 表缺这一格"
            )
        return self.mode_key

    async def stop(self) -> None:
        self.stopped.set()
        if self._llm_task:
            self._llm_task.cancel()
        if self.bus:
            await self.bus.close()
        if self.db:
            await self.db.close()

    # ---------------- LLM 配置通道（推送 + 拉取，两条腿收敛到最新一代） ----------------
    #
    # 结构上「每个 agent 独立消费」：q.cfg.<mode_key> 是本进程独占的队列
    # （broker 权限只发给本 mode 的账号），在独立 channel 上消费，不占命令通道的 prefetch。
    # 「拿到的是最新」不靠消息顺序：按**内容指纹**收敛 —— sha 等于已应用版就跳过，
    # 不等就应用；HTTP 拉取（启动 + 周期）与总线推送谁先到都一样，最终一致。
    # 两条腿全哑时沿用自己的环境变量：配置推送是增益，不是启动依赖。

    def _llm_version(self) -> str | None:
        applied = llmc.get_applied(self.mode_key)
        return str(applied["version"]) if applied else None

    async def _start_llm_channels(self) -> None:
        if self.bus is None:  # pragma: no cover — run() 里必先 connect
            return
        cfg_q, _bind = bus_config.mode_cfg(self.mode_key)
        consumer = await bus_mod.consume_cfg(self.bus, self.mode_key, self._handle_cfg)
        if consumer is not None:
            log_with(log, "info", "llm_config_subscribed", mode=self.mode, queue=cfg_q)
        if cfg.orch_api_url:
            await self._pull_llm()
            self._llm_task = asyncio.create_task(self._llm_pull_loop())
        else:
            log_with(log, "info", "llm_config_pull_disabled", mode=self.mode, why="未配 ORCH_API_URL")

    async def _pull_llm(self) -> None:
        """HTTP 拉最新发布代并应用。失败是常态分支（编排层可能在重启），只记账不抛。"""
        status, body = await asyncio.to_thread(
            llmc.pull_latest_blocking, cfg.orch_api_url, self.mode_key
        )
        if status != "ok":
            counters.inc("ci_llm_config_pull_failed_total", mode=self.mode, status=status)
            log_with(log, "warn", "llm_config_pull_failed", mode=self.mode, status=status,
                     err=str(body)[:150])
            return
        if not body.get("published"):
            return  # 库里一代都没发布过：保持现状，等真发布再说
        try:
            self._apply_llm(
                str(body.get("version") or ""),
                str(body.get("sha") or ""),
                body.get("doc") or {},
                via="pull",
            )
        except llmc.LlmConfigError as exc:
            # 拉回来的理论上是过了发布门禁的那版；真坏了要喊出来，绝不静默应用坏代
            counters.inc("ci_llm_config_rejected_total", mode=self.mode, via="pull")
            log_with(log, "error", "llm_config_rejected", mode=self.mode, via="pull",
                     err=str(exc)[:250])

    async def _llm_pull_loop(self) -> None:
        while not self.stopped.is_set():
            try:
                await asyncio.wait_for(self.stopped.wait(), timeout=max(30, cfg.llm_pull_interval_s))
            except TimeoutError:
                pass
            else:
                return
            await self._pull_llm()

    def _apply_llm(self, version: str, sha: str, doc: dict, *, via: str) -> str:
        """应用一代 LLM 配置；不合法抛 :class:`llmc.LlmConfigError`，返回 applied/noop。

        ``sha`` 校验是消息完整性这一环：发布方算的指纹与消费侧重算必须一致，
        半截/被改过的文档到不了「生效」这一步。
        """
        body = llmc.validate_doc(doc)
        actual = llmc.doc_sha(body)
        if sha and actual != sha:
            raise llmc.LlmConfigError(f"sha 不符：消息 {sha[:12]}，内容算出 {actual[:12]}")
        applied = llmc.get_applied(self.mode_key)
        if applied and applied.get("sha") == actual:
            return "noop"
        stamped = dict(body)
        stamped["meta"] = {"version": version, "sha": actual}
        llmc.set_applied(self.mode_key, version=version, sha=actual, doc=stamped)
        self._probes["llm_config_version"] = version
        counters.inc("ci_llm_config_applied_total", mode=self.mode, via=via)
        log_with(log, "info", "llm_config_applied", mode=self.mode, version=version,
                 sha=actual[:12], via=via)
        return "applied"

    async def _handle_cfg(self, message) -> None:
        """总线配置消息：坏的进死信（q.cfg 的 DLX → q.dlq），新的应用，重复的幂等跳过。"""
        try:
            env = load(message.body)
        except Exception as exc:
            counters.inc("ci_llm_config_dlq_total", mode=self.mode, reason="envelope_invalid")
            log_with(log, "error", "cfg_envelope_invalid", mode=self.mode, err=str(exc)[:250])
            await bus_mod.nack_to_dlq(message)
            return
        try:
            kind, version, sha, doc = llmc.parse_config_message(env)
        except llmc.LlmConfigError as exc:
            counters.inc("ci_llm_config_dlq_total", mode=self.mode, reason="payload_invalid")
            log_with(log, "error", "cfg_payload_invalid", mode=self.mode, err=str(exc)[:250])
            await bus_mod.nack_to_dlq(message)
            return
        if kind != llmc.KIND_LLM:
            # 这个队列只该收 llm_config；别的 kind ack 掉 —— 队列只留最新一条，
            # 把不认识的消息留在原地等于挡真正要来的一代。
            log_with(log, "warn", "cfg_kind_unknown", mode=self.mode, got=kind)
            await message.ack()
            return
        try:
            self._apply_llm(version, sha, doc, via="mq")
        except llmc.LlmConfigError as exc:
            counters.inc("ci_llm_config_dlq_total", mode=self.mode, reason="doc_invalid")
            log_with(log, "error", "cfg_doc_invalid", mode=self.mode, version=version,
                     err=str(exc)[:250])
            await bus_mod.nack_to_dlq(message)
            return
        await message.ack()

    # ---------------- 消息处理 ----------------
    async def _handle(self, message: aio_pika.abc.AbstractIncomingMessage) -> None:
        t0 = asyncio.get_event_loop().time()
        # wire v4 唯一档：信封全在 headers，body 只有两段式业务内容。
        # 缺 v4 标记或必备头 = 毒消息，nack 死信留证，没有 body 信封回退路径。
        headers = dict(message.headers or {})
        try:
            env = env_from_wire(
                headers, json.loads(message.body.decode("utf-8")), msg_type="command"
            )
            counters.inc("ci_wire_total", direction="cmd", stage=self.stage)
        except Exception as exc:
            counters.inc("ci_wire_rejected_total", direction="cmd")
            counters.inc("ci_stage_results_total", stage=self.stage, status="rejected")
            log_with(log, "error", "envelope_invalid", stage=self.stage, err=str(exc)[:300])
            await bus_mod.nack_to_dlq(message)
            return

        if env["msg_type"] != "command":
            await message.ack()
            return

        # 追踪契约：命令必须带 task_id（与编排层的约定，v2 起只有一把尺），缺了这条命令
        # 跑到哪一步都没法追任务，直接进死信让投递方看见，而不是产出没人认领的结果。
        if not has_task_ref(env):
            counters.inc(
                "ci_stage_results_total", stage=self.stage, mode=self.mode, status="rejected"
            )
            log_with(
                log,
                "error",
                MISSING_TASK_REF,
                stage=self.stage,
                mode=self.mode,
                key=env.get("idempotency_key"),
                queue=bus_config.mode_queue(self.mode_key)[0],
            )
            await bus_mod.nack_to_dlq(message)
            return

        task_id, key = env.get("task_id"), env["idempotency_key"]
        attempt = env.get("attempt", 1)
        mode = str((env.get("payload") or {}).get("mode") or "")
        scenario = pick_scenario(env)
        log_with(
            log,
            "info",
            "cmd_consumed",
            stage=self.stage,
            mode=mode,
            task_id=task_id,
            attempt=attempt,
            key=key,
            scenario=scenario,
            age_ms=age_ms(env),
        )
        log_io(
            log,
            "io_cmd_in",
            {"mode": mode, "attempt": attempt, "input": (env.get("payload") or {}).get("input")},
        )

        # 队列归属校验（L3 的 agent 侧）：消息既然落在本进程的队列里，stage 与 mode
        # 就必须和这个进程认领的一致。不一致说明配置或投递方错了，跑下去只会产出一条
        # 没人等的 result（编排层等 timeout），所以直接进死信让双方都看得见。
        if env["stage"] != self.stage or mode != self.mode:
            counters.inc(
                "ci_stage_results_total", stage=self.stage, mode=self.mode, status="rejected"
            )
            log_with(
                log,
                "error",
                MODE_MISMATCH,
                stage=self.stage,
                mode=self.mode,
                got_stage=env["stage"],
                got_mode=mode,
                key=key,
                queue=bus_config.mode_queue(self.mode_key)[0],
            )
            await bus_mod.nack_to_dlq(message)
            return

        # ttl 过期：直接回 expired（不重跑）
        if age_ms(env) > env.get("ttl_ms", 30000):
            await self._publish(
                env,
                make_result(
                    command=env,
                    status="expired",
                    error={"code": "timeout", "detail": "ttl expired"},
                ),
            )
            await message.ack()
            return

        # 库内幂等只在 DB 模式生效。AGENT_NO_DB 模式（默认）没有库内 claim/has_result：
        # 迟到/重复结果由编排层兜底（dispatch.stage_run_mark_late）；
        # 真实团队多消费者同队列消费时请 AGENT_NO_DB=0 恢复库内抢锁。
        if self.db is not None:
            # 幂等层 2：本地缓存或编排层 done 行命中 → 重发结果再 ack（B3 修复）
            cached = await self.db.cached_result(key)
            if cached is not None or await self.db.has_result(key):
                if cached is None:
                    # 迁移前旧数据兜底：用 stage_runs 的 output 重建 result
                    output = await self.db.stage_output_by_key(key)
                    cached = make_result(
                        command=env, status="ok", output=output or {}, produced_by=self.stage
                    )
                counters.inc("ci_dedup_skip_total", stage=self.stage, layer="result")
                log_with(log, "info", "dedup_replay", stage=self.stage, key=key, layer="result")
                await self._publish(env, cached)
                await message.ack()
                return
            # 幂等层 1：抢锁；失败且本进程在飞 → 只 ack；死账（C4）落入下方同键重执行
            if not await self.db.claim(key, self.stage):
                if key in self._inflight:
                    counters.inc("ci_dedup_skip_total", stage=self.stage, layer="claim")
                    log_with(log, "info", "dedup_skip", stage=self.stage, key=key, layer="claim")
                    await message.ack()
                    return
                log_with(log, "warn", "dedup_stale_reexec", stage=self.stage, key=key)

        # 入参契约校验（v3：mode 归属 + input 形状 + orchestrator 一致性为硬，业务字段 advisory）
        try:
            business = self._validate_input(env, mode)
        except ValueError as exc:
            counters.inc("ci_stage_results_total", stage=self.stage, status="rejected")
            log_with(
                log,
                "error",
                "input_contract_violation",
                stage=self.stage,
                mode=mode,
                key=key,
                err=str(exc)[:300],
            )
            await bus_mod.nack_to_dlq(message)
            return
        # 边界归一化：拆包之后 Ctx/handler/剧本只看到扁平业务区（两段式止步于 MQ）
        env["payload"]["input"] = business

        self._inflight.add(key)
        try:
            ctx = Ctx(
                stage=self.stage,
                env=env,
                scenario=scenario,
                db=self.db,
                fixtures=self.fixtures,
            )
            try:
                await ctx.sleep()
                ctx.fail_if_injected()
                output = await self.handler(ctx)
                if output is None:
                    output = {}
                # 出参契约继续硬校验：校验对象是扁平结论（包装前的形状），闸门/路由全靠它
                self._check_output(output, task_id, mode)
                result = make_result(
                    command=env,
                    status="ok",
                    output=wrap_output(output, command=env),
                    evidence_refs=ctx.refs,
                    produced_by=self.stage,
                )
            except Blocked as exc:
                counters.inc("ci_stage_results_total", stage=self.stage, status="blocked")
                result = make_result(
                    command=env,
                    status="blocked",
                    error={"code": exc.code, "detail": exc.detail},
                    evidence_refs=ctx.refs,
                    produced_by=self.stage,
                )
            except MockRetry as exc:
                counters.inc("ci_stage_results_total", stage=self.stage, status="retryable")
                result = make_result(
                    command=env,
                    status="retryable",
                    error={"code": exc.code, "detail": exc.detail},
                    evidence_refs=ctx.refs,
                    produced_by=self.stage,
                )
            except Exception as exc:  # 剧本异常 → retryable，交给编排层重试
                counters.inc("ci_stage_results_total", stage=self.stage, status="retryable")
                log_with(
                    log, "error", "handler_crash", stage=self.stage, key=key, err=repr(exc)[:400]
                )
                result = make_result(
                    command=env,
                    status="retryable",
                    error={"code": "mock_fault", "detail": repr(exc)[:300]},
                    evidence_refs=ctx.refs,
                    produced_by=self.stage,
                )

            # 先落结果缓存再 publish：崩溃窗口内重投凭缓存重发（migrations/002）
            if self.db is not None:
                await self.db.remember_result(key, result)
            dur = (asyncio.get_event_loop().time() - t0) * 1000
            counters.observe("ci_stage_duration_seconds", dur / 1000)
            counters.inc(
                "ci_stage_results_total", stage=self.stage, status=result["payload"]["status"]
            )
            log_io(
                log,
                "io_result_out",
                {
                    "mode": mode,
                    "status": result["payload"]["status"],
                    "output": result["payload"].get("output"),
                    "error": result["payload"].get("error"),
                },
            )
            await self._publish(env, result)
            await message.ack()
            log_with(
                log,
                "info",
                "result_published",
                stage=self.stage,
                mode=mode,
                task_id=task_id,
                key=key,
                status=result["payload"]["status"],
                dur_ms=int(dur),
            )
        finally:
            self._inflight.discard(key)

    async def _publish(self, command: dict, result: dict) -> None:
        """把 result 发回编排层；**发不出去也必须给个交代**。

        ``publish_result`` 里会做信封校验。原先这里不加保护：一旦结果本身不合格
        （真实故障：新增的 blocked 码 ``jenkins_no_pipeline_readable`` 忘了进
        ``envelope.schema.json`` 的枚举），异常直接冲出消费回调 —— 结果没发出去、
        消息也不 ack，编排层只能干等到 ``stage_timeout_s`` 超时，把一轮巡检降级成
        ``timeout``；更糟的是幂等位已经占了，redeliver 会被去重层吞掉，等于
        「这条命令永远没有回音」。
        现在降级成一条一定合格的 ``blocked / schema_invalid``，把原始 code 与
        detail 留在里面，编排层和人都还能看出真正的原因。
        """
        if self.bus is None:
            raise RuntimeError("AgentRuntime 还没 connect() 就想着发结果")
        try:
            await self.bus.publish_result(command, result)
            return
        except Exception as exc:  # 校验失败 / broker 拒绝，都不能让回调裸奔
            payload = result.get("payload", {}) if isinstance(result, dict) else {}
            err = payload.get("error") or {}
            raw_code = str(err.get("code") or "")
            raw_detail = str(err.get("detail") or payload.get("output") or "")
            log_with(
                log,
                "error",
                "result_envelope_rejected",
                stage=self.stage,
                mode=payload.get("mode") or command.get("payload", {}).get("mode"),
                code=raw_code,
                err=repr(exc)[:300],
            )
            counters.inc("ci_stage_results_total", stage=self.stage, status="envelope_rejected")
            fallback = make_result(
                command=command,
                status="blocked",
                error={
                    "code": "schema_invalid",
                    "detail": (
                        f"结果信封不合格，原始 code={raw_code or '未知'}："
                        f"{raw_detail[:200] or repr(exc)[:200]}"
                    ),
                },
                evidence_refs=payload.get("evidence_refs") or None,
                produced_by=self.stage,
            )
            await self.bus.publish_result(command, fallback)

    def _check_output(self, output: dict, task_id: str | None, mode: str | None = None) -> None:
        """出参契约软校验：违反只告警（便于观察 Mock 与契约漂移），不阻断链路。"""
        import jsonschema

        try:
            jsonschema.validate(
                instance=output, schema=validate_stage_contract(self.stage, "output", mode)
            )
        except jsonschema.ValidationError as exc:
            counters.inc("ci_output_contract_violations_total", stage=self.stage)
            log_with(
                log,
                "warn",
                "output_contract_violation",
                stage=self.stage,
                task_id=task_id,
                err=str(exc.message)[:300],
            )

    def _validate_input(self, env: dict, mode: str) -> dict:
        """入参校验（v3 两段式）：硬校验只剩信封类 + orchestrator 一致性，业务字段 advisory。

        返回拆好的**业务区**；调用方把它写回 ``payload["input"]``——Ctx/handler 对两段式
        完全无感（方案 §6.2 边界归一化）。旧形状（无 orchestrator/agent 区）的在途消息
        宽松接受并计数——切换窗口兼容。
        """
        if not is_valid_mode(self.stage, mode):
            raise ValueError(
                f"stage={self.stage} 不接受 mode={mode!r}（允许 {list(stage_modes(self.stage))}）"
            )
        raw = (env.get("payload") or {}).get("input")
        if raw is not None and not isinstance(raw, dict):
            raise ValueError(
                f"stage={self.stage} mode={mode}: input 必须是对象（实际是 {type(raw).__name__}）"
            )
        business, orch = unwrap_input(raw)
        if isinstance(raw, dict) and ("orchestrator" in raw or "agent" in raw):
            expected = env.get("task_id")
            got = (orch or {}).get("task_id")
            if orch is None or got != expected:
                raise ValueError(
                    f"stage={self.stage} mode={mode}: orchestrator.task_id={got!r} "
                    f"与信封 task_id={expected!r} 不一致（防串线，方案 §6.3）"
                )
        else:
            counters.inc("ci_payload_legacy_input_total", stage=self.stage, mode=mode)

        # hint/advisory：业务区按原 stage/mode input 契约对照——只计数与告警，不再拒收。
        try:
            import jsonschema

            errors = sorted(
                jsonschema.Draft202012Validator(agent_input_schema(self.stage, mode)).iter_errors(business),
                key=lambda e: list(e.absolute_path),
            )[:3]
        except Exception:  # 契约文档本身出问题不拦主流程（硬校验不受它牵连）
            errors = []
        if errors:
            counters.inc("ci_input_contract_advisories_total", stage=self.stage, mode=mode)
            log_with(
                log,
                "warn",
                "input_contract_advisory",
                stage=self.stage,
                mode=mode,
                key=env.get("idempotency_key"),
                task_id=env.get("task_id"),
                problems="; ".join(
                    f"{'/'.join(map(str, e.absolute_path)) or '$'}: {e.message[:120]}" for e in errors
                ),
            )
        return business

    def __repr__(self) -> str:  # pragma: no cover
        return f"<AgentRuntime mode_key={self.mode_key or self.stage + '.<未指定>'}>"


__all__ = [
    "AgentRuntime",
    "Blocked",
    "Ctx",
    "MockRetry",
    "is_valid_mode",
    "stage_modes",
    "validate_stage_contract",
]


def run_agent(stage: str, handler) -> int:
    """``iqe_agents/<stage>/main.py`` 共用的入口：一个进程 = 一个 mode。

    三件事在这里一次做完，八个 main.py 里就不各写一遍、各错一遍：

    * **mode**：单 mode 的 stage 允许不设 ``AGENT_MODE``（配置里就一个，猜也不会错）；
      多 mode 的 stage（reviewer / reproduction / regression）必须显式给。
      默认挑第一个的后果是三个进程全挤在 ``gate1`` 上 —— 表现为「起了三个 reviewer，
      只有一个在干活」，这种问题最难查，所以让它起不来。
    * **SVC**：日志与指标上的服务名带上 mode，否则 12 个进程的日志全叫 ``agent-reviewer``。
    * **端口**：没给 ``HTTP_PORT`` 就用 modes 表里这个 mode 的 ``http_port``（8101–8112），
      同机 12 个进程各占一个，Event Bus 页上「哪个进程活着」才对得上号。
    """
    modes = stage_modes(stage)
    if len(modes) == 1:
        os.environ.setdefault("AGENT_MODE", modes[0])
    mode = os.environ.get("AGENT_MODE", "").strip()
    mcfg = bus_config.mode(f"{stage}.{mode}")
    if cfg.svc == "unknown":
        cfg.svc = f"agent-{stage}" if len(modes) < 2 else f"agent-{stage}-{mode}"
    if not os.environ.get("HTTP_PORT") and mcfg.get("http_port"):
        cfg.http_port = int(mcfg["http_port"])
    log_with(
        log,
        "info",
        "agent_main",
        stage=stage,
        mode=mode or "(未指定)",
        svc=cfg.svc,
        http_port=cfg.http_port,
    )
    try:
        asyncio.run(AgentRuntime(stage, handler).run())
    except bus_config.BusConfigError as exc:
        # 起不来基本都是「启动方式不对」，不是代码 bug：把话直接说给人看，别丢栈。
        print(f"[agent-{stage}] 启动失败：{exc}", file=sys.stderr)
        return 2
    return 0
