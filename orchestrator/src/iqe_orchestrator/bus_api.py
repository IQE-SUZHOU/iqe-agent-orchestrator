"""Event Bus 配置接口：现值读取 + 单 agent 队列参数下发。

对应在前端契约：``web-ui/docs/event-bus-api.md``（页面 ``/ui/bus`` 已按它写好）。

三条贯穿全文件的原则：

1. **读的是 broker 现值，不是仓库常量**。仓库里那份 ``common/data/bus-queues.json``
   只是「期望值 / 出厂值」，页面显示的每个数字都尽量取自 management API
   （``prefetch`` 与「用哪个账号在消费」只有 ``/api/consumers`` 知道，队列 TTL 只有队列对象知道）。
   broker 读不到就 503 —— 「读不到」和「没有配置」是两件事，混在一起会让人对着一个空页面查半天。
2. **配置文件与 broker 必须同时成立**。所以带队列声明参数（TTL / 死信）的改动
   在没带 ``?recreate=true`` 时**一个字段都不写**：如果先把 ``bus-queues.json`` 改了，
   下一次编排层启动的 ``declare_topology`` 就会撞上 406 PRECONDITION_FAILED
   （RabbitMQ 队列参数不可变），等于「页面上保存成功、系统起不来」。
   宁可让这次请求什么都不做，回执里给出要把哪条命令补上。
3. **删队列要报数**。``?recreate=true`` 前先把 ``messages`` 读出来放进回执，
   让人知道会丢几条在途消息，而不是删完才说。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from iqe_orchestrator.common import bus_config
from iqe_orchestrator.common.contracts import STAGES, stage_modes
from iqe_orchestrator.common.logs import log_with

from .bigscreen_hub import HUB
from .broker_mgmt import BrokerError, MgmtClient

log = logging.getLogger("orchestrator.bus_api")

router = APIRouter(prefix="/api/bus", tags=["bus"])


def _rt():
    """运行态（RT）延迟取：bus_api 被 app.py import，反向 import 会成环。"""
    from .app import RT

    return RT


# --------------------------------------------------------------------------- 校验
class BusAgentPatch(BaseModel):
    """``PUT /api/bus/agents/{stage}`` 的请求体。

    字段故意都写成 ``Any`` 且可缺省：类型/范围的判断放在 :func:`_validate` 里，
    这样非法输入也是**我们**返回 422 + ``contract_errors``（前端按这个形状显示），
    而不是 FastAPI 默认的 ``detail: [{loc, msg, type}]``。
    """

    model_config = ConfigDict(extra="ignore")

    queue: Any = None
    exchange: Any = None
    binding_key: Any = None
    prefetch: Any = None
    message_ttl_ms: Any = None
    dlq_exchange: Any = None
    dlq_binding_key: Any = None
    account: Any = None
    note: str | None = None

    def provided(self) -> dict[str, Any]:
        """调用方真正给出的字段（前端表单会把 8 个字段全发过来，没改的字段值与现值相同）。"""
        return {k: v for k, v in self.model_dump().items() if k in bus_config.EDITABLE_FIELDS and v is not None}


def _err(path: str, message: str) -> dict[str, str]:
    return {"path": path, "message": message}


def _as_int(v: Any) -> int | None:
    """只在「确实是整数」时返回 int：bool 是 int 的子类，这里要拒掉。"""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


def _validate(stage: str, merged: dict, *, known_exchanges: set[str] | None) -> list[dict]:
    """服务端复核（不信任前端）。规则与 ``web-ui/src/utils/busConfig.ts`` 同源。

    与前端唯一的差别是级别：前端把「死信路由前缀」「账号改名」标成 warn 让人看得见，
    服务端把它们也当 error 拦下来 —— 这两件事改错的后果是死信进不了台账 / agent 读不到队列，
    属于「故障现象离原因很远」那一类，值得硬拦。
    """
    errors: list[dict] = []
    perm_configure = f"^(q\\.agent\\.{stage}|ci\\.result)$"

    queue = merged.get("queue")
    if not isinstance(queue, str) or not queue.strip():
        errors.append(_err("queue", "队列名不能为空。"))
    else:
        if queue != f"q.agent.{stage}":
            errors.append(
                _err(
                    "queue",
                    f"队列名必须是 q.agent.{stage}：账号的 configure 权限是 {perm_configure}，"
                    "改成别的名字 agent 声明队列时会被 broker 拒（403）。",
                )
            )
        if not queue.startswith("q."):
            errors.append(_err("queue", "队列名约定以 q. 开头，运行状态页与文档都按这个前缀读。"))

    exchange = merged.get("exchange")
    if exchange != "ci.cmd":
        errors.append(
            _err(
                "exchange",
                "命令只从 ci.cmd 下发；绑到别的交换机等于这个 agent 不再接收命令。",
            )
        )

    prefix = f"ci.cmd.{stage}."
    rk = merged.get("binding_key")
    if not isinstance(rk, str) or not rk:
        errors.append(_err("binding_key", "绑定键不能为空。"))
    elif not rk.startswith(prefix):
        errors.append(
            _err("binding_key", f"命令 routing key 形如 {prefix}<mode>，前缀不是 {prefix} 就一条都收不到。")
        )
    elif not rk.endswith("#"):
        # 与前端一致：只收特定 mode 是合法用法（例如只让它收 gate1），放行但提醒。
        log_with(log, "info", "bus_binding_key_narrow", stage=stage, binding_key=rk)

    pf = _as_int(merged.get("prefetch"))
    if pf is None:
        errors.append(_err("prefetch", "prefetch 必须是整数。"))
    elif pf < 1:
        errors.append(_err("prefetch", "prefetch 至少 1；0 或不合法等于不消费。"))
    elif pf > 64:
        errors.append(
            _err("prefetch", "prefetch 上限 64：并发再高只是把慢剧本同时压给数据库与 broker，演示环境不需要。")
        )

    ttl = _as_int(merged.get("message_ttl_ms"))
    if ttl is None or ttl < 1000:
        errors.append(_err("message_ttl_ms", "队列消息 TTL 必须是毫秒级的正整数（≥1000）。"))

    dlx = merged.get("dlq_exchange")
    if dlx != "ci.dlx":
        errors.append(
            _err(
                "dlq_exchange",
                "死信交换机只能是 ci.dlx：队列声明会引用它，agent 账号无权声明新交换机，"
                "不存在的名字会让队列声明直接失败。",
            )
        )
    elif known_exchanges is not None and "ci.dlx" not in known_exchanges:
        errors.append(
            _err("dlq_exchange", "broker 上现在没有 ci.dlx 这个交换机，先跑 setup_broker 建回来。")
        )

    dlq_rk = merged.get("dlq_binding_key")
    if not isinstance(dlq_rk, str) or not dlq_rk.startswith("ci.dlq."):
        errors.append(
            _err(
                "dlq_binding_key",
                "死信路由键必须以 ci.dlq. 开头：q.dlq 绑的是 ci.dlq.#，换前缀后死信不再进 DLQ 台账。",
            )
        )

    acct = merged.get("account")
    if acct != f"ci_agent_{stage}":
        errors.append(
            _err(
                "account",
                f"账号必须是 ci_agent_{stage}：权限矩阵由 setup_broker 按 stage 生成"
                f"（read 只给了 q.agent.{stage}）。确实要换账号，先改 setup_broker 重跑，再来改这里。",
            )
        )
    return errors


def _norm(v: Any) -> Any:
    """比较新旧值时把 1 与 1.0 当成同一个值（前端数字框过来的是 number，配置文件里是 int）。"""
    i = _as_int(v)
    return i if i is not None else v


# --------------------------------------------------------------------------- broker 快照
async def _snapshot(client: MgmtClient) -> dict:
    """四次 GET 拼出现值：队列 / 交换机 / 绑定 / 消费者。

    消费者有两个来源，两个都不能单独信：

    * ``/api/consumers`` 是唯一能给 ``prefetch_count`` 和「哪个账号在消费」的地方，
      但它是**统计口径**：通道空闲时不及时上报。本机实测编排层重启后 agent 明明都在
      消费，这个接口只返回编排层自己的 3 条 —— 只靠它，页面会显示「消费者 0」，
      prefetch 也就跟着退成配置值，看起来就像「改了没生效」。
    * 队列对象上的 ``consumers`` 是即时计数，但没有 prefetch / 账号，且列表接口不返回
      ``consumer_details``。

    所以：先按 ``/api/consumers`` 归组，再对「队列说有消费者、却没拿到明细」的那些
    补一次单队列 GET（那里的 ``consumer_details`` 是准的）。补查失败只降级不报错。
    """
    queues, exchanges, bindings, consumers = await asyncio.gather(
        client.queues(), client.exchanges(), client.bindings(), client.consumers()
    )
    by_queue: dict[str, list[dict]] = {}
    for c in consumers:
        qname = ((c.get("queue") or {}).get("name")) or ""
        by_queue.setdefault(qname, []).append(c)
    no_detail: list[str] = []
    for q in queues:
        qname = str(q.get("name") or "")
        if qname and qname not in by_queue and (_int_or_none(q.get("consumers")) or 0) > 0:
            no_detail.append(qname)
    if no_detail:
        details = await asyncio.gather(*(client.queue(n) for n in no_detail), return_exceptions=True)
        for name, detail in zip(no_detail, details, strict=True):
            if isinstance(detail, BaseException):
                continue
            for c in detail.get("consumer_details") or []:
                by_queue.setdefault(name, []).append(c)
    routes: dict[tuple[str, str], list[str]] = {}
    for b in bindings:
        if b.get("destination_type") != "queue":
            continue
        routes.setdefault((b.get("source") or "", b.get("destination") or ""), []).append(
            b.get("routing_key") or ""
        )
    return {
        "queues": {q.get("name"): q for q in queues},
        "exchanges": {e.get("name"): e for e in exchanges},
        "routes": routes,
        "consumers": by_queue,
    }


def _broker_http(exc: BrokerError) -> HTTPException:
    """把 broker 的故障翻成接口话术：一律 503，但两种原因的文案不同。

    两种原因必须分开写：「连不上」要去看进程与 ``MQ_MGMT_URL``，「权限不够」要重跑
    setup_broker（management 标签）。都写成「broker 不可达」会让人白查一小时网络。
    """
    if exc.kind == "unauthorized":
        return HTTPException(
            503,
            f"broker 拒绝读取（账号需要 management 标签）：{exc}。"
            "修法：重跑 python -m iqe_orchestrator.tools.setup_broker，"
            "或 rabbitmqctl set_user_tags <账号> management。",
        )
    return HTTPException(503, f"broker 不可达: {exc}。检查 broker 进程与 MQ_MGMT_URL。")


def _int_or_none(v: Any) -> int | None:
    return _as_int(v) if v is not None else None


# --------------------------------------------------------------------------- GET /api/bus/topology
@router.get("/topology")
async def bus_topology() -> dict:
    """8 个 agent + 交换机 + 共享队列的现值（形状 = 前端 ``BusTopologyResponse``）。

    ``prefetch`` 与 ``account`` 取的是**正在消费的那个进程**的值；agent 没起来时
    退回配置文件里的期望值（页面因此不会缺一行，但值可能比 broker 慢一步，
    所以额外回 ``consumers``：0 就说明那行是配置值而不是运行值）。
    """
    try:
        doc = bus_config.load_doc()
    except bus_config.BusConfigError as exc:
        # 配置文件坏了 ≠ 没配置：说清楚是哪个文件，别让人去查 broker
        raise HTTPException(500, f"Event Bus 配置文件有问题：{exc}") from exc
    client = MgmtClient()
    try:
        snap = await _snapshot(client)
    except BrokerError as exc:
        log_with(log, "warn", "bus_topology_broker_failed", err=str(exc)[:200])
        raise _broker_http(exc) from exc

    agents_cfg: dict = doc.get("agents") or {}
    agents_out: list[dict] = []
    missing: list[str] = []
    for stage in STAGES:
        cfg = dict(agents_cfg.get(stage) or {})
        qname = str(cfg.get("queue") or f"q.agent.{stage}")
        exch = str(cfg.get("exchange") or "ci.cmd")
        q = snap["queues"].get(qname)
        if q is None:
            missing.append(qname)
        args = (q or {}).get("arguments") or {}
        cons = snap["consumers"].get(qname) or []
        bound = snap["routes"].get((exch, qname)) or []
        agents_out.append(
            {
                "stage": stage,
                "queue": qname,
                "exchange": exch,
                # broker 上真有的绑定优先（有人手工 add_binding 也能看见）
                "binding_key": bound[0] if bound else str(cfg.get("binding_key") or f"ci.cmd.{stage}.#"),
                "prefetch": _int_or_none(cons[0].get("prefetch_count")) if cons else int(cfg.get("prefetch") or 1),
                "message_ttl_ms": _int_or_none(args.get("x-message-ttl"))
                if args.get("x-message-ttl") is not None
                else int(cfg.get("message_ttl_ms") or 3_600_000),
                "dlq_exchange": str(args.get("x-dead-letter-exchange") or cfg.get("dlq_exchange") or "ci.dlx"),
                "dlq_binding_key": str(
                    args.get("x-dead-letter-routing-key") or cfg.get("dlq_binding_key") or f"ci.dlq.{stage}"
                ),
                "account": str(
                    ((cons[0].get("channel_details") or {}).get("user")) if cons else cfg.get("account") or ""
                ),
                "http_port": _int_or_none(cfg.get("http_port")),
                "modes": [f"{stage}.{m}" for m in stage_modes(stage)],
                # —— 以下为附加字段（前端 TS 类型会忽略），排障时很有用 ——
                "queue_exists": q is not None,
                "state": (q or {}).get("state") or "missing",
                "messages": _int_or_none((q or {}).get("messages")) or 0,
                "messages_unacknowledged": _int_or_none((q or {}).get("messages_unacknowledged")) or 0,
                "consumers": max(len(cons), _int_or_none((q or {}).get("consumers")) or 0),
                "binding_keys": bound,
            }
        )

    cfg_exchanges: list[dict] = list(doc.get("exchanges") or [])
    ex_out = []
    for row in cfg_exchanges:
        name = str(row.get("name") or "")
        live = snap["exchanges"].get(name)
        ex_out.append(
            {
                "name": name,
                "type": str((live or {}).get("type") or row.get("type") or "topic"),
                "writers": str(row.get("writers") or ""),
                "consumed_by": str(row.get("consumed_by") or ""),
                "exists": live is not None,
            }
        )
    listed = {r["name"] for r in ex_out}
    for name, live in snap["exchanges"].items():
        if name in listed or name.startswith("amq.") or name == "":
            continue
        ex_out.append(
            {
                "name": name,
                "type": str(live.get("type") or ""),
                "writers": "（不在 bus-queues.json 里，broker 上多出来的交换机）",
                "consumed_by": "",
                "exists": True,
            }
        )

    shared_out = []
    for row in doc.get("shared_queues") or []:
        name = str(row.get("name") or "")
        bound_to = str(row.get("bound_to") or "")
        q = snap["queues"].get(name)
        args = (q or {}).get("arguments") or {}
        keys = snap["routes"].get((bound_to, name)) or []
        if q is None:
            missing.append(name)
        shared_out.append(
            {
                "name": name,
                "bound_to": bound_to,
                "binding_key": ",".join(keys) if keys else str(row.get("binding_key") or ""),
                "ttl_ms": _int_or_none(args.get("x-message-ttl")) or _int_or_none(row.get("message_ttl_ms")),
                "max_length": _int_or_none(args.get("x-max-length")) or _int_or_none(row.get("max_length")),
                # 附加
                "queue_exists": q is not None,
                "messages": _int_or_none((q or {}).get("messages")) or 0,
                "consumers": _int_or_none((q or {}).get("consumers")) or 0,
                "note": str(row.get("note") or ""),
            }
        )

    return {
        "vhost": client.vhost,
        "exchanges": ex_out,
        "agents": agents_out,
        "shared_queues": shared_out,
        "source": (
            f"rabbitmq-mgmt:实时（{client.base} vhost={client.vhost}）"
            f"；配置源：{bus_config.source_label()}"
        ),
        "envelope_ttl_ms": bus_config.envelope_ttl_ms(),
        "queues_missing": missing,
    }


def _rate(stats: dict, *keys: str) -> float | None:
    """从 ``message_stats`` 里取每秒速率（``publish_details.rate`` / ``deliver_get_details.rate``）。

    取不到就给 ``None``，不给 0：速率是 mgmt 的滑动窗口统计，队列刚建、采样点没到齐时
    它就是没有值，写成 0 会让大屏画出一条「完全没有流量」的假线。
    """
    for k in keys:
        d = stats.get(k)
        if isinstance(d, dict) and isinstance(d.get("rate"), (int, float)):
            return round(float(d["rate"]), 3)
    return None


# --------------------------------------------------------------------------- GET /api/bus/queues
@router.get("/queues")
async def bus_queues(
    prefix: Annotated[str | None, Query(description="只回名字以此为前缀的队列，例如 q.agent.")] = None,
) -> dict:
    """每条队列的运行状况：积压、未 ack、消费者、绑定（「运行状态」页用它看积压）。

    ``queue`` / ``unacked`` / ``publish_rate`` / ``deliver_rate`` / ``collected_at`` 是给大屏的
    别名与增量（契约 ``bigscreen3d/docs/backend-api.md`` §3）：**老字段一个都不改名**，
    Event Bus 页与 2D 大屏同时在读这份响应，改名等于把两个页面一起弄坏。
    """
    client = MgmtClient()
    try:
        snap = await _snapshot(client)
    except BrokerError as exc:
        raise _broker_http(exc) from exc
    items = []
    for name, q in snap["queues"].items():
        if prefix and not str(name).startswith(prefix):
            continue
        cons = snap["consumers"].get(name) or []
        binds = [
            {"exchange": src, "routing_key": rk}
            for (src, dest), rks in snap["routes"].items()
            if dest == name
            for rk in rks
        ]
        stats = q.get("message_stats") or {}
        unacked = _int_or_none(q.get("messages_unacknowledged"))
        items.append(
            {
                "name": name,
                "queue": name,
                "state": q.get("state"),
                "durable": bool(q.get("durable")),
                "messages": _int_or_none(q.get("messages")) or 0,
                "messages_ready": _int_or_none(q.get("messages_ready")) or 0,
                "messages_unacknowledged": unacked or 0,
                "unacked": unacked,
                "consumers": max(len(cons), _int_or_none(q.get("consumers")) or 0),
                "consumer_users": sorted({str((c.get("channel_details") or {}).get("user") or "") for c in cons}),
                "prefetch": _int_or_none(cons[0].get("prefetch_count")) if cons else None,
                "arguments": q.get("arguments") or {},
                "bindings": binds,
                "memory_bytes": _int_or_none(q.get("memory")) or 0,
                "deliver": _int_or_none(stats.get("deliver_get") or stats.get("deliver")) or 0,
                "ack": _int_or_none(stats.get("ack")) or 0,
                "redeliver": _int_or_none(stats.get("redeliver")) or 0,
                "publish_rate": _rate(stats, "publish_details", "publish"),
                "deliver_rate": _rate(stats, "deliver_get_details", "deliver_details", "deliver_get"),
            }
        )
    items.sort(key=lambda r: (not r["name"].startswith("q.agent."), r["name"]))
    return {"vhost": client.vhost, "collected_at": int(time.time() * 1000), "items": items}


# --------------------------------------------------------------------------- GET /api/bus/queues/{queue}/peek
@router.get("/queues/{queue}/peek")
async def bus_queue_peek(
    queue: str,
    limit: Annotated[int, Query(ge=1, le=50, description="最多回几条")] = 10,
) -> dict:
    """队列里最近几条消息的**摘要**（大屏点「收件室」用）。

    ⚠️ 数据源是**编排层内存里投递时登记的信封摘要**，不是 broker 里的真实队列内容：
    想从 mgmt 的 ``/api/queues/<vhost>/<name>/get`` 实现这个功能是禁止的——那个调用会
    真的把消息取走（即便 requeue 也打乱顺序、还会打上 redelivered 标记），
    等于为了看一眼仪表盘把生产线拨了一下。

    因此三条诚实性约定：

    * 只登记**编排层自己发出去**的命令（agent 之间或第三方投的消息不在这里）；
    * 每队列只留最近 50 条，进程重启即清空；
    * ``source`` 字段明说 ``orchestrator-memory``，别让前端把它当成 broker 现值展示。
    """
    exists = await HUB.queue_exists(queue)
    if exists is False:
        raise HTTPException(404, f"没有这条队列：{queue}")
    items = HUB.peek(queue, limit)
    return {
        "queue": queue,
        "source": "orchestrator-memory",
        "collected_at": int(time.time() * 1000),
        "broker_reachable": HUB.broker_reachable(),
        "total": len(items),
        "items": items,
    }


# --------------------------------------------------------------------------- PUT /api/bus/agents/{stage}
@router.put("/agents/{stage}")
async def bus_agent_update(
    stage: str,
    body: BusAgentPatch,
    # 默认值必须写在签名里，不能写成 `= Query(False)`：后者让**直接调用**
    # （api_contract_check 就这么调）拿到一个恒真的 Query 对象，recreate 会被当成
    # true，「要不要重建队列」就答错了。Annotated 里只放描述，OpenAPI 不受影响。
    dry_run: Annotated[bool, Query(description="只校验并说明将发生什么，不写 broker、不写配置文件")] = False,
    recreate: Annotated[bool, Query(description="允许删旧队列再声明（会丢弃队列里的消息）")] = False,
):
    """下发某个 agent 的队列配置（形状 = 前端 ``BusUpdateResult``）。

    顺序：校验 → 求差异 → （需要时）动 broker → 写配置文件 → 记审计。任何一步不过都不落下一步。
    """
    if stage not in STAGES:
        raise HTTPException(404, f"未知的 stage：{stage}（可用：{'、'.join(STAGES)}）")
    current = bus_config.agent(stage)
    if not current:
        raise HTTPException(500, f"配置文件里没有 stage {stage}，请检查 {bus_config.config_path()}")

    patch = body.provided()
    merged = {**current, **patch}
    client = MgmtClient()
    known_exchanges: set[str] | None = None
    broker_probe_error: str | None = None
    try:
        known_exchanges = {str(e["name"]) for e in await client.exchanges() if e.get("name")}
    except BrokerError as exc:
        # 读不到 broker 不拦校验：规则本身不依赖 broker，仍然可以先把明显错的挡在门外。
        # 但真要动 broker 的那部分必须失败，见下面 apply 阶段。
        broker_probe_error = str(exc)[:200]
    errors = _validate(stage, merged, known_exchanges=known_exchanges)
    if errors:
        return JSONResponse(status_code=422, content={"detail": "配置不合法", "contract_errors": errors})

    changed = [
        f
        for f in bus_config.EDITABLE_FIELDS
        if f in patch and _norm(patch[f]) != _norm(current.get(f))
    ]
    needs_recreate = any(f in bus_config.QUEUE_ARG_FIELDS for f in changed)
    notes: list[str] = []
    result: dict[str, Any] = {
        "stage": stage,
        "changed": changed,
        "restart_required": bool(set(changed) - {"binding_key"}),
        "requires_queue_recreate": needs_recreate and not recreate,
        "broker_error": None,
        # —— 附加字段 ——
        "applied": "noop",
        "dry_run": dry_run,
        "notes": notes,
        "config_path": str(bus_config.config_path()),
    }
    if not changed:
        notes.append("没有字段变化，未写入任何内容。")
        return result

    queue = str(merged.get("queue") or f"q.agent.{stage}")
    exchange = str(merged.get("exchange") or "ci.cmd")
    new_rk = str(merged.get("binding_key") or f"ci.cmd.{stage}.#")
    old_rk = str(current.get("binding_key") or "")
    if broker_probe_error:
        notes.append(
            f"broker 暂时读不到（{broker_probe_error}）：本次只按规则做静态校验，"
            "涉及 broker 的操作会失败。"
        )

    if dry_run:
        result["applied"] = "dry_run"
        notes.append(f"将改动字段：{'、'.join(changed)}。")
        if needs_recreate:
            lost = await _queue_depth(client, queue)
            notes.append(
                f"其中 {'、'.join(f for f in changed if f in bus_config.QUEUE_ARG_FIELDS)} "
                f"属于队列声明参数：需要 ?recreate=true 删队列重建"
                + (f"，当前队列里 {lost} 条消息会被丢弃。" if lost is not None else "。")
            )
        else:
            notes.append("绑定键走热改（删旧绑定 + 加新绑定），队列参数不动。")
        if result["restart_required"]:
            notes.append("prefetch / 账号属于进程启动参数，改完要重启该 agent 进程。")
        return result

    # ---------------- 真改 ----------------
    if needs_recreate and not recreate:
        # 见文件头原则 2：先写配置文件会让下次启动 declare_topology 撞 406，所以整笔不落。
        lost = await _queue_depth(client, queue)
        result["applied"] = "pending_recreate"
        notes.append(
            "未写入任何内容：队列声明参数不可原地修改。"
            + (f"队列 {queue} 当前有 {lost} 条消息，" if lost is not None else "")
            + "确认可以丢弃后，带 ?recreate=true 重发同一份请求。"
        )
        await _audit(stage, changed, current, merged, body.note, "pending_recreate", "；".join(notes))
        return result

    queue_recreated = False
    try:
        if needs_recreate and recreate:
            lost = await _queue_depth(client, queue) or 0
            await client.delete_queue(queue)
            await client.declare_queue(queue, bus_config.queue_arguments_for(merged))
            queue_recreated = True
            await client.add_binding(queue, exchange, new_rk)
            result["applied"] = "recreated"
            result["discarded_messages"] = lost
            notes.append(
                f"已删除并重建 {queue}（丢弃 {lost} 条消息），绑定 {exchange} → {new_rk}。"
                "该 agent 进程的消费者已随队列消失，必须重启该 agent 才会重新消费。"
            )
        elif "binding_key" in changed:
            await _rebind(client, queue, exchange, old_rk, new_rk)
            result["applied"] = "rebinding"
            notes.append(f"已把绑定从 {old_rk} 换成 {new_rk}（命令路由立即生效）。")
        else:
            result["applied"] = "config"
    except BrokerError as exc:
        result["applied"] = "broker_error"
        result["broker_error"] = str(exc)[:300]
        if queue_recreated:
            # 队列已经按新参数重建了，配置文件必须跟着落盘：不写就等于让「配置文件」和
            # 「broker 现值」长期不一致，下一次 declare_topology 直接撞 406，编排层根本起不来
            # —— 比少一条绑定严重得多（实测踩过：补绑定的请求 405 失败后编排层重启失败）。
            saved = bus_config.apply_agent_patch(stage, patch)
            path = bus_config.save_doc(saved)
            result["config_version"] = saved.get("version")
            result["config_path"] = str(path)
            notes.append(
                f"注意：{queue} 已按新参数重建，配置文件已同步写入 {path}"
                "（否则下次启动声明队列会撞 406）。但收尾动作没做完："
                f"{str(exc)[:200]}。请把绑定补上 {exchange} → {queue}（{new_rk}），再重启该 agent。"
            )
        else:
            notes.append("broker 操作未完成，配置文件也未写入（保持与 broker 一致）。")
        if exc.kind == "conflict":
            raise HTTPException(409, f"队列参数与 broker 现值冲突：{exc}") from exc
        await _audit(stage, changed, current, merged, body.note, "broker_error", "；".join(notes))
        return result

    saved = bus_config.apply_agent_patch(stage, patch)
    path = bus_config.save_doc(saved)
    result["config_version"] = saved.get("version")
    result["config_path"] = str(path)
    notes.append(f"配置已写入 {path}（version {saved.get('version')}）。")
    if "account" in changed:
        notes.append("账号与权限属于 broker 侧：还要重跑 python -m iqe_orchestrator.tools.setup_broker。")
    await _audit(stage, changed, current, merged, body.note, result["applied"], "；".join(notes))
    log_with(
        log,
        "info",
        "bus_config_updated",
        stage=stage,
        changed=",".join(changed),
        applied=result["applied"],
        config_version=saved.get("version"),
    )
    return result


async def _queue_depth(client: MgmtClient, queue: str) -> int | None:
    """删队列前先报数；读不到就 None（不因为报不了数而拦住合法操作）。"""
    try:
        q = await client.queue(queue)
    except BrokerError:
        return None
    return _int_or_none(q.get("messages"))


async def _rebind(client: MgmtClient, queue: str, exchange: str, old_rk: str, new_rk: str) -> None:
    """换绑定键：先加新的再删旧的。

    顺序是故意的 —— 反过来会留出一个「谁都收不到命令」的窗口，
    其间投递的消息只能在队列里熬 TTL；先加后删最坏也只是短暂双收，
    而幂等层 1（msg_dedup）会吃掉重复。
    """
    if old_rk and old_rk != new_rk:
        props_key = await _properties_key(client, queue, exchange, old_rk)
        if props_key:
            await client.add_binding(queue, exchange, new_rk)
            await client.delete_binding(queue, exchange, props_key)
        else:
            await client.add_binding(queue, exchange, new_rk)
    else:
        await client.add_binding(queue, exchange, new_rk)


async def _properties_key(client: MgmtClient, queue: str, exchange: str, routing_key: str) -> str | None:
    """删除绑定必须用 broker 给的 ``properties_key``（路由键里的 ``#`` 被编码成 ``%23``）。"""
    try:
        rows = await client.queue_bindings(queue)
    except BrokerError:
        return None
    for r in rows:
        if (r.get("source") or "") == exchange and (r.get("routing_key") or "") == routing_key:
            return str(r.get("properties_key") or "") or None
    return None


# --------------------------------------------------------------------------- GET /api/bus/changes
@router.get("/changes")
async def bus_changes(limit: int = 20, stage: str | None = None) -> dict:
    """改动流水（谁在什么时候改了哪个字段、broker 那边落没落）。"""
    rt = _rt()
    if rt.db is None:
        return {"items": [], "storage": "none", "note": "PG 未连接，改动台账不可用。"}
    try:
        items = await rt.db.bus_config_history(limit=max(1, min(limit, 200)), stage=stage)
    except Exception as exc:  # 表还没建（老库没跑 003）
        return {"items": [], "storage": "error", "note": f"读改动台账失败：{str(exc)[:200]}"}
    return {"items": items, "storage": "bus_config_changes"}


async def _audit(
    stage: str,
    changed: list[str],
    before: dict,
    after: dict,
    note: str | None,
    applied: str,
    detail: str | None,
) -> None:
    """记台账失败不能连累接口 —— 改动本身已经做完了，报 500 反而误导。"""
    rt = _rt()
    if rt.db is None or not changed:
        return
    try:
        await rt.db.bus_config_log(
            stage=stage,
            changed=changed,
            before={k: before.get(k) for k in bus_config.EDITABLE_FIELDS},
            after={k: after.get(k) for k in bus_config.EDITABLE_FIELDS},
            note=note,
            actor="web",
            applied=applied,
            detail=detail,
        )
    except Exception as exc:
        log_with(log, "warn", "bus_config_audit_failed", stage=stage, err=str(exc)[:200])


__all__ = ["router"]
