"""大屏实时中枢：编排链路上的三个事件 + broker/PG 读数，汇成 `/ws/bigscreen` 的帧。

契约见 ``docs/architecture/13-3D大屏后端接口实现与差异裁决.md``，前端调用方：
``web-ui/bigscreen/src/live.ts``（2D，已实装）与 ``bigscreen3d/js/live.js``（3D，待前端补）。

三条设计约定，改这个文件前先读：

1. **埋点不许把编排带崩**。:meth:`on_command` / :meth:`on_result` / :meth:`on_dlq` 是同步方法，
   从 :mod:`dispatch` 的热路径上调用：只做内存操作、整体 ``try/except``、失败降级成一条 debug 日志。
   宁可大屏少一帧，不能让一次投递失败。
2. **不造第二套计数**。队列积压只认 RabbitMQ 管理口，累计量只认进程内 ``counters``，
   阶段读数只认 PG；中枢自己只持有「事件流 + 节点状态机 + 60s 速率环」这三样
   ——它们本来就是内存里的事，落库反而多一份会失同步的真相。
3. **读不到就说读不到**。broker 挂了的队列字段给 ``null``，不是 0：
   大屏拿 0 会画一个空的仪表，拿 null 才显示「未接入」。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from iqe_orchestrator.common import bus_config
from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.ids import dispatch_id_of
from iqe_orchestrator.common.logs import counters

from . import workflow_compile as wc

log = logging.getLogger("orchestrator.bigscreen")


def _dispatch_of(task_id: Any) -> str | None:
    """这条 task 是哪一次下发（monitor 触发）派生出来的：直接砍掉 taskid 第三段。

    取消 subtask 之后没有「这条 job 属于哪条 pipeline 任务」这一层需要回查 PG ——
    归属写在 id 里（``task_<ts32>_<rand16>_<0|rand16>``，见 common/ids.py），
    所以帧里的 ``dispatch_task_id`` 是纯计算，legacy 形状给 ``None``（不是空串）。
    """
    return dispatch_id_of(str(task_id)) if task_id else None

# 保留字：这两个不是 mode_key，表示「编排层塔」和「死信井」两个画面落点。
# 不能给 null —— live.ts:349 见到 from/to 缺一个就把整条 flow 丢掉。
ORCH = "orchestrator"
DLQ_NODE = "q.dlq"

DEFAULT_TOPICS = ("topology", "agent_metrics", "flow", "node_status", "dlq")

# result.status → 这一跳的下场（flow.outcome）。
# ``rejected`` / ``timeout`` 不是信封里的值，是「点我试试」调试投递（send_probe）自己造的状态：
# 前者等价于「消息被 agent 拒收、已经进死信井」，后者等价于 expired（契约里的超时态）。
RESULT_TO_OUTCOME = {
    "ok": "ok",
    "blocked": "blocked",
    "retryable": "retryable",
    "expired": "expired",
    "timeout": "expired",
    "rejected": "dlq",
}
# flow.outcome → 办公室状态灯（node_status.status）：两套枚举刻意不合并，见文档 D5
OUTCOME_TO_NODE = {
    "ok": "idle",
    "blocked": "blocked",
    "retryable": "idle",
    "expired": "error",
    "dlq": "error",
}

MAX_FLOW_BUFFER = 200  # 攒批上限：积压超过 4 帧（50×4）就丢最老的，宁缺不迟
FLOW_BATCH = 50
MAX_CLIENT_QUEUE = 200
PEEK_KEEP = 50
PENDING_TTL_S = 120.0  # 结果一直没回来（超时/丢失）就丢掉这条登记，别无限攒
TASK_KEEP = 500
RATE_WINDOW_S = 60.0
BROKER_TTL_S = 1.5
# broker 身份（节点名/版本）几乎不变，但管理口每 1.5s 已经在读队列了，就别再跟着每 tick 打一次 overview
IDENTITY_TTL_S = 60.0
PG_TTL_S = 3.0
TOPO_TTL_S = 60.0
PING_EVERY_S = 15.0


def _now_ms() -> int:
    return int(time.time() * 1000)


def _counter(name: str, **labels: str) -> int:
    """按 label 组合读进程内计数器。

    ``counters`` 只给了 ``inc`` / ``render``，没有取值口（渲染成 Prometheus 文本是它的本职），
    这里直接查它的内部字典而不是去反解文本：反解要再写一个解析器，还得猜 label 顺序。
    """
    key = (name, tuple(sorted(labels.items())))
    return int(counters.c.get(key, 0) or 0)


def _decision_text(branch: dict | None) -> str | None:
    """把画布上的分支条件写成门牌下一行小字，例如 ``decision == internal``。

    运行时（plan 的 steps）里没有 ``field/op/value``，那三样只活在编排画布的 edges 上；
    大屏要的是「这个闸门刚做出什么判定」，所以取**刚走过的那条边**的条件。
    """
    if not branch:
        return None
    field_name = str(branch.get("field") or "")
    if not field_name:
        return None
    op = str(branch.get("op") or "exists")
    value = str(branch.get("value") or "")
    if op == "exists":
        return f"{field_name} 有值"
    return f"{field_name} {op} {value}"


@dataclass
class Client:
    """一个 WS 连接：订阅了哪些 topics、要多快的周期、待发送队列。"""

    ws: Any
    topics: frozenset[str] = field(default_factory=lambda: frozenset(DEFAULT_TOPICS))
    interval_ms: int = 2000
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=MAX_CLIENT_QUEUE))

    def wants(self, topic: str) -> bool:
        return topic in self.topics


class BigscreenHub:
    """事件进、帧出。所有 ``on_*`` 方法在事件循环线程里被同步调用。"""

    def __init__(self) -> None:
        self.clients: list[Client] = []
        self.dropped_frames = 0
        self._flow: list[dict] = []
        self._nodes: dict[str, dict] = {}
        self._task_mode: dict[str, str] = {}
        self._task_meta: dict[str, dict] = {}
        self._pending: dict[str, dict] = {}
        self._peek: dict[str, deque] = {}
        self._cmd_ts: dict[str, deque] = {}
        # —— 只读缓存 ——
        self._topo: dict = {}
        self._topo_at = 0.0
        self._broker: dict[str, dict] = {}
        self._broker_at = 0.0
        self._broker_ok = True
        self._broker_meta: dict[str, Any] = {}  # 读的是哪个 broker + 队列该有几条
        self._broker_meta_at = 0.0
        self._pg: dict = {}
        self._pg_at = 0.0
        self._wf: dict | None = None
        self._wf_at = 0.0
        self._task: asyncio.Task | None = None
        self._tick = 0
        self._last_ping = 0.0

    # ------------------------------------------------------------------ 埋点
    def on_command(
        self,
        *,
        stage: str,
        mode: str,
        key: str,
        task_id: str | None = None,
        routing_key: str = "",
        queue: str = "",
        signal: str | None = None,
        scenario_hint: str | None = None,
    ) -> None:
        """命令已投递（publisher confirm 回来之后才调，所以这一帧代表「真的发出去了」）。"""
        try:
            mode_key = f"{stage}.{mode}"
            self._remember_task(task_id, mode_key, signal, scenario_hint)
            from_mode = self._task_mode.get(task_id or "") or ORCH
            edge = self._edge(from_mode, mode_key)
            self._pending[key] = {
                "mode_key": mode_key,
                "stage": stage,
                "task_id": task_id,
                "at": time.monotonic(),
            }
            self._prune_pending()
            if task_id:
                self._task_mode[task_id] = mode_key
            self._node(mode_key)["status"] = "processing"
            self._node(mode_key)["started_at"] = _now_ms()
            self._node(mode_key)["task_id"] = task_id
            self._node(mode_key)["dispatch_task_id"] = _dispatch_of(task_id)
            # 上一个闸门走过的边，就是它刚做出的判定 —— 挂在那个闸门的门牌下面
            if from_mode != ORCH:
                text = _decision_text(edge.get("branch"))
                if text:
                    self._node(from_mode)["last_decision"] = text
            self._rate_touch(mode_key)
            self._flow_append(
                {
                    "ts": _now_ms(),
                    "edge_id": edge.get("id") or "",
                    "from_mode": from_mode,
                    "to_mode": mode_key,
                    "kind": "command",
                    "task_id": task_id,
                    "dispatch_task_id": _dispatch_of(task_id),
                    "count": 1,
                    "latency_ms": None,
                    "queue": queue or None,
                    "routing_key": routing_key or None,
                    "signal": signal,
                    "scenario_hint": scenario_hint,
                    "outcome": None,
                    "status": None,
                }
            )
            self._peek_add(
                queue,
                {
                    "ts": _now_ms(),
                    "task_id": task_id,
                    "dispatch_task_id": _dispatch_of(task_id),
                    "mode": mode_key,
                    "routing_key": routing_key or None,
                    "kind": "command",
                },
            )
        except Exception:
            log.debug("bigscreen_on_command_failed", exc_info=True)

    def on_result(
        self,
        *,
        stage: str,
        status: str,
        key: str = "",
        task_id: str | None = None,
        latency_ms: int | None = None,
        mode: str = "",
        queue: str = "",
        routing_key: str = "",
    ) -> None:
        """结果回传：这一跳到此结束，灯变色 + 一条 self→编排层 的 flow。

        ``mode`` 由消费侧给出：队列按 mode 拆开之后，**哪条回程队列收到的**就是答案
        （见 dispatch._handle_result），不用再靠 ``idempotency_key`` 反查上一个命令登记。
        反查仍保留当兜底 —— 老进程还没重启完、或消息是第三方直接投到回程队列时，
        ``key`` 不在登记里就退回 ``<stage>.?``，宁可标成未知也不要猜一个。
        """
        try:
            info = self._pending.pop(key, None) or {}
            mode_key = f"{stage}.{mode}" if mode else (info.get("mode_key") or f"{stage}.?")
            task_id = task_id or info.get("task_id")
            outcome = RESULT_TO_OUTCOME.get(status, "ok")
            node = self._node(mode_key)
            node["status"] = OUTCOME_TO_NODE.get(outcome, "idle")
            node["started_at"] = None
            if outcome in ("ok", "blocked"):
                node["task_id"] = None
            meta = self._task_meta.get(task_id or "") or {}
            self._flow_append(
                {
                    "ts": _now_ms(),
                    "edge_id": "",
                    "from_mode": mode_key,
                    "to_mode": ORCH,
                    "kind": "result",
                    "task_id": task_id,
                    "dispatch_task_id": _dispatch_of(task_id),
                    "count": 1,
                    "latency_ms": latency_ms,
                    "queue": queue or f"q.reply.{mode_key}",
                    "routing_key": routing_key or f"ci.result.{mode_key}",
                    "signal": meta.get("signal"),
                    "scenario_hint": meta.get("scenario_hint"),
                    "outcome": outcome,
                    "status": status,
                }
            )
        except Exception:
            log.debug("bigscreen_on_result_failed", exc_info=True)

    def on_dlq(
        self,
        *,
        stage: str,
        reason: str,
        task_id: str | None = None,
        original_routing_key: str | None = None,
    ) -> None:
        """死信归档：dlq 帧（死信井涨一格）+ 一条 flow（驿使改道）。"""
        try:
            parts = (original_routing_key or "").split(".")
            mode = parts[3] if len(parts) == 4 and parts[0] == "ci" and parts[1] == "cmd" else None
            mode_key = f"{stage}.{mode}" if mode else None
            if mode_key:
                node = self._node(mode_key)
                node["status"] = "error"
                node["started_at"] = None
            frame = {
                "ts": _now_ms(),
                "queue": "q.dlq",
                "stage": stage,
                "task_id": task_id,
                "dispatch_task_id": _dispatch_of(task_id),
                "reason": reason[:160],
            }
            self._broadcast("dlq", {"type": "dlq", "items": [frame]})
            meta = self._task_meta.get(task_id or "") or {}
            self._flow_append(
                {
                    "ts": frame["ts"],
                    "edge_id": "",
                    "from_mode": mode_key or stage,
                    "to_mode": DLQ_NODE,
                    "kind": "event",
                    "task_id": task_id,
                    "dispatch_task_id": _dispatch_of(task_id),
                    "count": 1,
                    "latency_ms": None,
                    "queue": "q.dlq",
                    "routing_key": original_routing_key,
                    "signal": meta.get("signal"),
                    "scenario_hint": meta.get("scenario_hint"),
                    "outcome": "dlq",
                    "status": None,
                }
            )
        except Exception:
            log.debug("bigscreen_on_dlq_failed", exc_info=True)

    def prime_processing(self, rows: list[dict]) -> None:
        """冷启动：把库里还挂在 ``dispatched`` 的 step 认成「正在处理」，别等下一个事件才亮灯。"""
        try:
            for row in rows:
                task_id = row.get("task_id")
                stage, mode = row.get("stage"), row.get("mode")
                if not stage or not mode:
                    continue
                mode_key = f"{stage}.{mode}"
                started = row.get("started_at")
                self._node(mode_key)["status"] = "processing"
                self._node(mode_key)["task_id"] = task_id
                self._node(mode_key)["dispatch_task_id"] = _dispatch_of(
                    row.get("dispatch_task_id") or task_id
                )
                if started is not None and hasattr(started, "timestamp"):
                    self._node(mode_key)["started_at"] = int(started.timestamp() * 1000)
                if task_id:
                    self._task_mode[task_id] = mode_key
        except Exception:
            log.debug("bigscreen_prime_failed", exc_info=True)

    # ------------------------------------------------------------------ 内部账本
    def _node(self, mode_key: str) -> dict:
        return self._nodes.setdefault(
            mode_key,
            {
                "status": "idle",
                "progress": None,
                "started_at": None,
                "task_id": None,
                "dispatch_task_id": None,
                "last_decision": None,
            },
        )

    def _remember_task(
        self, task_id: str | None, mode_key: str, signal: str | None, hint: str | None
    ) -> None:
        if not task_id:
            return
        if signal or hint:
            meta = self._task_meta.setdefault(task_id, {})
            if signal:
                meta["signal"] = signal
            if hint:
                meta["scenario_hint"] = hint
            while len(self._task_meta) > TASK_KEEP:
                self._task_meta.pop(next(iter(self._task_meta)))

    def _prune_pending(self) -> None:
        now = time.monotonic()
        for key in [k for k, v in self._pending.items() if now - v["at"] > PENDING_TTL_S]:
            self._pending.pop(key, None)

    def _rate_touch(self, mode_key: str) -> None:
        ring = self._cmd_ts.setdefault(mode_key, deque(maxlen=5000))
        ring.append(time.monotonic())

    def _rate_per_min(self, mode_key: str) -> float:
        ring = self._cmd_ts.get(mode_key)
        if not ring:
            return 0.0
        cutoff = time.monotonic() - RATE_WINDOW_S
        return float(sum(1 for t in ring if t >= cutoff))

    def _flow_append(self, item: dict) -> None:
        self._flow.append(item)
        if len(self._flow) > MAX_FLOW_BUFFER:
            drop = len(self._flow) - MAX_FLOW_BUFFER
            del self._flow[:drop]
            self.dropped_frames += drop

    def _peek_add(self, queue: str, item: dict) -> None:
        if not queue:
            return
        self._peek.setdefault(queue, deque(maxlen=PEEK_KEEP)).appendleft(item)

    def peek(self, queue: str, limit: int = 10) -> list[dict]:
        return list(self._peek.get(queue) or [])[:limit]

    def peek_known(self) -> set[str]:
        return set(self._peek)

    def broker_reachable(self) -> bool:
        return self._broker_ok

    async def queue_exists(self, queue: str) -> bool | None:
        """这条队列存在吗。``None`` = broker 读不到、判不了——别把「判不了」报成「不存在」。"""
        ok = await self._refresh_broker()
        if queue in self._peek or queue in self._broker:
            return True
        return False if ok else None

    # ------------------------------------------------------------------ 只读缓存
    def _topology(self) -> dict:
        """12 个 mode 的展示字段 + 画布 edges（拓扑变了 1 分钟内生效，不用重启）。"""
        now = time.monotonic()
        if self._topo and now - self._topo_at < TOPO_TTL_S:
            return self._topo
        from . import agents_catalog

        doc = agents_catalog.modes_payload()
        flow = doc.get("default_flow") or {}
        nodes = flow.get("nodes") or []
        by_id = {n.get("id"): n.get("mode") for n in nodes}
        branches: dict[str, dict] = {}
        for n in nodes:
            for b in n.get("branches") or []:
                branches[str(b.get("id"))] = b
        edges: dict[tuple[str, str], dict] = {}
        for e in flow.get("edges") or []:
            f, t = by_id.get(e.get("from")), by_id.get(e.get("to"))
            if f and t:
                edges[(str(f), str(t))] = {
                    "id": e.get("id"),
                    "branch": branches.get(str(e.get("branch"))) or {},
                }
        items = [
            {k: it.get(k) for k in ("mode_key", "agent", "mode", "label", "order", "lane")}
            for it in doc.get("items") or []
        ]
        self._topo = {"version": doc.get("version"), "items": items, "edges": edges}
        self._topo_at = now
        return self._topo

    def _edge(self, from_mode: str, to_mode: str) -> dict:
        return (self._topology().get("edges") or {}).get((from_mode, to_mode)) or {}

    async def _refresh_broker(self, *, force: bool = False) -> bool:
        """队列积压：只取 ``/api/queues`` 一次（列表里就带 ``consumers`` 即时计数）。"""
        now = time.monotonic()
        if not force and self._broker and now - self._broker_at < BROKER_TTL_S:
            return self._broker_ok
        from .broker_mgmt import BrokerError, MgmtClient, amqp_host_only, summarize_queues

        client = None
        try:
            client = MgmtClient()
            rows = await client.queues()
            self._broker = {
                str(r.get("name")): {
                    "queue_depth": r.get("messages_ready"),
                    "unacked": r.get("messages_unacknowledged"),
                    "consumers": r.get("consumers"),
                }
                for r in rows
                if r.get("name")
            }
            self._broker_ok = True
            self._broker_meta = {
                **(self._broker_meta or {}),
                "mgmt_url": client.base,
                "vhost": client.vhost,
                "account": client.account,
                "amqp_host": amqp_host_only(),
                "reachable": True,
                # 队列条数按拓扑表定性：39 还是 27 不重要，「该有 27 条、多出 12 条遗留」才重要
                "counts": summarize_queues(list(self._broker)),
            }
            if now - self._broker_meta_at > IDENTITY_TTL_S:
                try:
                    ident = await client.identity()
                    # 地址做不了身份（三个 broker 都可能显示成 127.0.0.1），认的是节点名；
                    # 账号只有 management 标签时读不到 /api/nodes，退到 cluster_name（见 identity_source）
                    self._broker_meta = {**self._broker_meta, **ident}
                    self._broker_meta_at = now
                except Exception:  # 身份只是解释字段，拿不到不影响积压主体
                    log.debug("bigscreen_broker_identity_failed", exc_info=True)
        except BrokerError as exc:
            self._broker_ok = False
            self._broker_meta = {
                "mgmt_url": (client.base if client else None),
                "amqp_host": amqp_host_only(),
                "reachable": False,
                "error": f"{exc.kind}: {str(exc)[:160]}",
            }
            log.debug("bigscreen_broker_unreachable kind=%s", exc.kind)
        except Exception:
            self._broker_ok = False
            log.debug("bigscreen_broker_failed", exc_info=True)
        self._broker_at = now
        return self._broker_ok

    async def _refresh_pg(self, *, force: bool = False) -> dict:
        """阶段读数与 KPI：库里就是按 stage 聚合的，同 stage 多 mode 共用一份（文档 §6.3）。"""
        now = time.monotonic()
        if not force and self._pg and now - self._pg_at < PG_TTL_S:
            return self._pg
        out: dict[str, Any] = {"stages": {}, "totals": None, "e2e_avg_ms": None, "e2e_n": None}
        try:
            from .app import RT

            if RT.db is not None:
                async with RT.db.pool.acquire() as conn:
                    rows = await conn.fetch(
                        "select stage, status, count(*) n, avg(latency_ms) avg_ms from stage_runs group by 1,2"
                    )
                    stages: dict[str, dict] = {}
                    for r in rows:
                        acc = stages.setdefault(
                            str(r["stage"]),
                            {"done_n": 0, "late_n": 0, "blocked_n": 0, "avg_ms": None},
                        )
                        status, n = str(r["status"]), int(r["n"])
                        if status == "done":
                            acc["done_n"] = n
                            acc["avg_ms"] = (
                                round(float(r["avg_ms"]), 2) if r["avg_ms"] is not None else None
                            )
                        elif status == "late":
                            acc["late_n"] = n
                        elif status == "blocked":
                            acc["blocked_n"] = n
                    totals = await conn.fetchrow(
                        # cases 这个键名是 3D 大屏的 wire 契约（改名要连着前端一起动），
                        # 数据源早已是 tasks 表：所以这里 cases/tasks 同值双出，
                        # 新读者用 tasks/tasks，老前端继续读 cases，不必二选一。
                        "select (select count(*) from tasks) cases,"
                        " (select count(*) from tasks) tasks,"
                        " (select count(*) from tasks) tasks,"
                        " (select count(*) from stage_runs) stage_runs,"
                        " (select count(*) from plans) plans,"
                        " (select count(*) from evidence) evidence,"
                        " (select count(*) from dlq) dlq"
                    )
                    e2e = await conn.fetchrow(
                        "select round(avg(extract(epoch from (updated_at - created_at)) * 1000)) avg_ms,"
                        " count(*) n from tasks where status in ('closed','closed_rejected')"
                    )
                out = {
                    "stages": stages,
                    "totals": dict(totals or {}),
                    "e2e_avg_ms": int(e2e["avg_ms"]) if e2e and e2e["avg_ms"] is not None else None,
                    "e2e_n": int(e2e["n"]) if e2e else None,
                }
        except Exception:
            log.debug("bigscreen_pg_failed", exc_info=True)
        self._pg = out
        self._pg_at = now
        return out

    # ------------------------------------------------------------------ 帧构造
    def agent_rows(self) -> list[dict]:
        """``snapshot.agents`` / ``agent_metrics.agents``：12 条，``mode_key`` 与画布逐字一致。

        取不到的数给 null：队列字段 null=broker 不可达，``avg_ms`` null=库里没有 done 行。
        """
        topo = self._topology()
        pg = self._pg or {"stages": {}, "totals": None}
        rows = []
        for it in topo.get("items") or []:
            mode_key = str(it.get("mode_key") or "")
            stage = str(it.get("agent") or mode_key.split(".")[0])
            mode = str(it.get("mode") or mode_key.split(".")[-1])
            # 队列名从 bus 配置取，不在这儿拼字符串：一个 mode 一条收队列 + 一条回程队列，
            # 名字变了（迁移、改名）只需要改 bus-queues.json，大屏跟着动。
            mcfg = bus_config.mode(mode_key)
            qname = str(mcfg.get("cmd_queue") or f"q.agent.{mode_key}")
            rname = str(mcfg.get("reply_queue") or f"q.reply.{mode_key}")
            live = self._broker.get(qname) or {}
            rlive = self._broker.get(rname) or {}
            stats = (pg.get("stages") or {}).get(stage) or {}
            node = self._nodes.get(mode_key) or {}
            rows.append(
                {
                    "mode_key": mode_key,
                    "agent": stage,
                    "mode": mode,
                    "label": it.get("label"),
                    "order": it.get("order"),
                    "lane": it.get("lane"),
                    # 拆分后一个节点 = 两条队列，两条都给：前端现在只用 queue，
                    # 回程积压（编排层没及时收）以前是完全看不见的。
                    "queue": qname,
                    "queue_depth": live.get("queue_depth"),
                    "unacked": live.get("unacked"),
                    "consumers": live.get("consumers"),
                    "reply_queue": rname,
                    "reply_depth": rlive.get("queue_depth"),
                    "reply_consumers": rlive.get("consumers"),
                    "dispatch_total": _counter("ci_dispatch_total", stage=stage, mode=mode),
                    "rate_per_min": self._rate_per_min(mode_key),
                    "avg_ms": stats.get("avg_ms"),
                    "done_n": stats.get("done_n", 0),
                    "late_n": stats.get("late_n", 0),
                    "blocked_n": stats.get("blocked_n", 0),
                    "dlq_total": _counter("ci_dlq_total", stage=stage),
                    "status": node.get("status") or "idle",
                    "progress": node.get("progress"),
                    "started_at": node.get("started_at"),
                    "task_id": node.get("task_id"),
                    "dispatch_task_id": node.get("dispatch_task_id"),
                    "last_decision": node.get("last_decision"),
                }
            )
        return rows

    def node_status_rows(self) -> list[dict]:
        """12 条办公室状态灯。``progress`` 无真值时给 null（不是 0，也别给数字）。"""
        rows = []
        for it in self._topology().get("items") or []:
            mode_key = str(it.get("mode_key") or "")
            node = self._nodes.get(mode_key) or {}
            rows.append(
                {
                    "mode_key": mode_key,
                    "status": node.get("status") or "idle",
                    "progress": node.get("progress"),
                    "started_at": node.get("started_at"),
                    "task_id": node.get("task_id"),
                    "dispatch_task_id": node.get("dispatch_task_id"),
                    "last_decision": node.get("last_decision"),
                }
            )
        return rows

    async def _refresh_workflow(self, *, force: bool = False) -> dict | None:
        """画布联动帧（doc 03）：当前生效发布版本的节点拓扑 + 每 mode 近 24h 流转计数。

        None = 没有 active 画布版本 / 库不可用——前端据此回落内置拓扑视图，不硬造数据。
        口径：done/blocked/late 按 ``stage_runs.status``；inflight 只算 10 分钟内 dispatched
        （僵尸 dispatched 不算在跑）；running_tasks 是未终态任务数，整屏一个数，不分节点。
        """
        now = time.monotonic()
        if not force and now - self._wf_at < PG_TTL_S:
            return self._wf
        out: dict[str, Any] | None = None
        try:
            from .app import RT

            if RT.db is not None:
                active = await RT.db.workflow_active(wc.WORKFLOW_KEY)
                if active and active.get("canvas"):
                    async with RT.db.pool.acquire() as conn:
                        rows = await conn.fetch(
                            "select stage, mode,"
                            " count(*) filter (where status='done'"
                            "   and started_at > now() - interval '24 hours') as done24,"
                            " count(*) filter (where status='blocked'"
                            "   and started_at > now() - interval '24 hours') as blocked24,"
                            " count(*) filter (where status in ('late','timeout','retryable')"
                            "   and started_at > now() - interval '24 hours') as late24,"
                            " count(*) filter (where status='dispatched'"
                            "   and started_at > now() - interval '10 minutes') as inflight,"
                            " avg(latency_ms) as avg_ms"
                            " from stage_runs where started_at > now() - interval '24 hours'"
                            " group by 1, 2"
                        )
                        running = await conn.fetchrow(
                            "select count(*) n from tasks"
                            " where status not in ('closed', 'closed_rejected', 'blocked')"
                        )
                    per_mode: dict[str, dict[str, Any]] = {}
                    for r in rows:
                        key = str(r["mode"] or r["stage"] or "")
                        per_mode[key] = {
                            "done24": int(r["done24"]),
                            "blocked24": int(r["blocked24"]),
                            "late24": int(r["late24"]),
                            "inflight": int(r["inflight"]),
                            "avg_ms": round(float(r["avg_ms"]), 1) if r["avg_ms"] is not None else None,
                        }
                    nodes: list[dict[str, Any]] = []
                    for n in active["canvas"].get("nodes") or []:
                        mode_key = str(n.get("mode") or "")
                        stats = (
                            per_mode.get(mode_key)
                            or per_mode.get(mode_key.split(".")[-1])
                            or {}
                        )
                        nodes.append(
                            {
                                "id": str(n.get("id") or ""),
                                "mode": mode_key,
                                "x": n.get("x"),
                                "y": n.get("y"),
                                "done24": stats.get("done24", 0),
                                "blocked24": stats.get("blocked24", 0),
                                "late24": stats.get("late24", 0),
                                "inflight": stats.get("inflight", 0),
                                "avg_ms": stats.get("avg_ms"),
                            }
                        )
                    edges: list[dict[str, Any]] = []
                    for n in active["canvas"].get("nodes") or []:
                        for b in n.get("branches") or []:
                            if b.get("to"):
                                edges.append(
                                    {"from": str(n["id"]), "to": str(b["to"]), "kind": "forward", "branch": b.get("id")}
                                )
                            elif b.get("jump_to"):
                                edges.append(
                                    {"from": str(n["id"]), "to": str(b["jump_to"]), "kind": "jump", "branch": b.get("id")}
                                )
                    published = active.get("published_at")
                    out = {
                        "version": active.get("version"),
                        "title": active.get("title"),
                        "sha": str(active.get("sha256") or "")[:12],
                        "published_at": published.isoformat() if hasattr(published, "isoformat") else published,
                        "takeover": bool(cfg.canvas_takeover),
                        "running_tasks": int(running["n"]) if running else 0,
                        "nodes": nodes,
                        "edges": edges,
                    }
        except Exception:
            log.debug("bigscreen_workflow_frame_failed", exc_info=True)
        self._wf = out
        self._wf_at = now
        return out

    async def snapshot_payload(self) -> dict:
        """``snapshot`` 帧 = ``GET /api/bigscreen/snapshot``（同一份聚合，别写两遍）。

        ``totals`` 用库里的计数（``tasks``/``tasks`` 是新键，``cases`` 是同值别名）；
        ``broker`` 是管理口身份与队列定性，见 :meth:`_refresh_broker`。
        ``e2e_avg_ms`` / ``e2e_n`` 是顶栏的端到端时延，
        口径与 ``GET /api/totals`` 完全一致（只算 closed / closed_rejected，见 :meth:`_refresh_pg`）。
        """
        await self._refresh_broker()
        await self._refresh_pg()
        pg = self._pg or {}
        return {
            "type": "snapshot",
            "ts": _now_ms(),
            "topology_version": self._topology().get("version"),
            "agents": self.agent_rows(),
            "totals": pg.get("totals"),
            "e2e_avg_ms": pg.get("e2e_avg_ms"),
            "e2e_n": pg.get("e2e_n"),
            "broker_reachable": self._broker_ok,
            # 「这台机器读的是哪个 broker、队列该有几条」：两台大屏数字不同时，
            # 先比这个块里的 node/counts，而不是各自猜对方连了哪台。
            "broker": dict(self._broker_meta or {"reachable": self._broker_ok}),
            # 画布联动（doc 03）：active 发布版本 + 每节点近 24h 流转；没有生效画布时是 null。
            "workflow": await self._refresh_workflow(),
        }

    # ------------------------------------------------------------------ 连接与广播
    def attach(self, ws: Any) -> Client:
        client = Client(ws=ws)
        self.clients.append(client)
        self.ensure_loop()
        return client

    def detach(self, client: Client) -> None:
        if client in self.clients:
            self.clients.remove(client)

    def subscribe(self, client: Client, topics: Any, interval_ms: Any) -> None:
        """订阅帧：``topics`` 缺省＝全开；未知 topic 忽略（2D 只订 4 个，3D 会订 5 个）。

        ``interval_ms`` 只记录、不改变节奏：服务端周期固定（flow 1s、agent_metrics/node_status 2s），
        快于 2s 的请求并没有对应的更细数据源，装作支持只会让前端以为拿到了更实时的值。
        """
        if isinstance(topics, list) and topics:
            picked = {str(t) for t in topics} & set(DEFAULT_TOPICS)
            if picked:
                client.topics = frozenset(picked)
        try:
            iv = int(interval_ms)
        except (TypeError, ValueError):
            iv = client.interval_ms
        client.interval_ms = min(max(iv, 500), 60_000)

    def _broadcast(self, topic: str, frame: dict) -> None:
        for c in self.clients:
            if not c.wants(topic):
                continue
            try:
                c.queue.put_nowait(frame)
            except asyncio.QueueFull:
                # 慢客户端不能把内存吃光：丢最旧的一帧，给对方腾位置
                try:
                    c.queue.get_nowait()
                except asyncio.QueueEmpty:  # pragma: no cover - 只在竞态下走到
                    pass
                self.dropped_frames += 1
                try:
                    c.queue.put_nowait(frame)
                except asyncio.QueueFull:  # pragma: no cover
                    self.dropped_frames += 1

    def ensure_loop(self) -> None:
        if self._task is None or self._task.done():
            try:
                self._task = asyncio.get_event_loop().create_task(self._loop())
            except RuntimeError:  # 没有运行中的循环（纯单测里直接调 on_*）
                self._task = None

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def _flush_flow(self) -> None:
        """把攒下的 flow 事件按 ≤50 一批推出去（一帧装不下就下一 tick 再发一帧）。"""
        if not self._flow:
            return
        batch, self._flow = self._flow[:FLOW_BATCH], self._flow[FLOW_BATCH:]
        self._broadcast("flow", {"type": "flow", "ts": _now_ms(), "items": batch})

    async def _loop(self) -> None:
        """周期帧：flow 每 1s 一批、agent_metrics / node_status 每 2s、ping 15s。

        周期是服务端定死的，比客户端的 ``interval_ms`` 更慢时也不会变快。
        没有连接就自己退出，等下一个 :meth:`attach` 再起来 —— 不开大屏时不占 CPU。
        """
        error_reported = False
        while self.clients:
            try:
                await asyncio.sleep(1.0)
                self._tick += 1
                ok = await self._refresh_broker()
                if not ok and not error_reported:
                    error_reported = True
                    self._broadcast(
                        "agent_metrics",
                        {
                            "type": "error",
                            "code": "broker_unreachable",
                            "detail": "读不到 RabbitMQ 管理口",
                        },
                    )
                elif ok and error_reported:
                    error_reported = False

                await self._flush_flow()

                if self._tick % 2 == 0:
                    await self._refresh_pg()
                    frame = {"type": "agent_metrics", "ts": _now_ms(), "agents": self.agent_rows()}
                    self._broadcast("agent_metrics", frame)
                    self._broadcast(
                        "node_status",
                        {"type": "node_status", "ts": _now_ms(), "items": self.node_status_rows()},
                    )

                if time.monotonic() - self._last_ping >= PING_EVERY_S:
                    self._last_ping = time.monotonic()
                    self._broadcast("agent_metrics", {"type": "ping"})
            except asyncio.CancelledError:
                raise
            except Exception:
                log.debug("bigscreen_loop_tick_failed", exc_info=True)


HUB = BigscreenHub()
