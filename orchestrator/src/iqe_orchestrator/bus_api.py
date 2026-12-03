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
from iqe_orchestrator.common.logs import log_with

from .bigscreen_hub import HUB
from .broker_mgmt import BrokerError, MgmtClient, amqp_host_only, summarize_queues

log = logging.getLogger("orchestrator.bus_api")

router = APIRouter(prefix="/api/bus", tags=["bus"])


def _rt():
    """运行态（RT）延迟取：bus_api 被 app.py import，反向 import 会成环。"""
    from .app import RT

    return RT


# --------------------------------------------------------------------------- 校验
class BusAgentPatch(BaseModel):
    """``PUT /api/bus/agents/{key}`` 的请求体（key 可写 stage 或 ``stage.mode``）。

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
        """调用方真正给出的**可改**字段（前端表单会把整张表单发过来，没改的字段值与现值相同）。"""
        return {
            k: v
            for k, v in self.model_dump().items()
            if k in bus_config.EDITABLE_FIELDS and v is not None
        }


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


def _mode_broker_targets(mode_key: str, cfg: dict) -> list[tuple[str, str, str]]:
    """一条 mode 边界在 broker 上的「队列 / 交换机 / 精确绑定键」，收 + 回两条。

    回程队列的参数与命令队列同源（同一个 mode 的 TTL / 死信指向），所以改一处要重建两条，
    否则会出现「命令队列 TTL 5 分钟、回程还是 1 小时」这种查起来很费劲的组合。
    """
    return [
        (
            str(cfg.get("cmd_queue") or f"q.agent.{mode_key}"),
            str(cfg.get("cmd_exchange") or "ci.cmd"),
            str(cfg.get("cmd_binding_key") or f"ci.cmd.{mode_key}"),
        ),
        (
            str(cfg.get("reply_queue") or f"q.reply.{mode_key}"),
            str(cfg.get("reply_exchange") or "ci.result"),
            str(cfg.get("reply_binding_key") or f"ci.result.{mode_key}"),
        ),
    ]


#: 表单字段 → mode 配置里的字段。这四个在拆分后就是合同本身，页面上只读。
_FROZEN_FIELDS: tuple[tuple[str, str], ...] = (
    ("queue", "cmd_queue"),
    ("exchange", "cmd_exchange"),
    ("binding_key", "cmd_binding_key"),
    ("account", "account"),
)


def _frozen_diff(body: BusAgentPatch, cfgs: list[dict], universe: list[dict]) -> list[dict]:
    """页面上填了、但**不允许改**的字段。

    队列名 / 命令交换机 / 绑定键 / 账号在拆分后就是跨团队的合同本身：能让它们在页面上改，
    L1（broker 绑定）就退化成一个开关，出事时连「谁改的」都说不清。要动它们走代码评审 +
    ``setup_broker`` 重建（docs/architecture/12 D3/D6）。

    判定分两档，是因为**还没改的前端**会把整张表单原样发回来（含这四个字段）：

    * 值等于**这条 key 自己那一族**的现值 → 当作「表单回填的显示值」，收下但不写（后端从来不会写这些字段）；
    * 值不属于这一族（``q.agent.reviewer`` 这种拆分前的老名字、随手新起的名字，
      或者别的 stage 的队列名）→ 422。这一档必须硬：静默忽略就等于
      「页面上写着能改、改了又不生效」，那是最难排查的一类。

    ``universe`` 传的是同一 stage 名下的 mode 配置，不是全部 12 条：拿 reviewer.gate2 的
    队列名发给 monitor.scan，说明前端把行搞错了，这正是拆分要拦住的那种串边界，
    不该被当成"回填值"咽下去。
    """
    data = body.model_dump()
    known = {
        cfg_key: {str(c.get(cfg_key) or "") for c in universe} for _, cfg_key in _FROZEN_FIELDS
    }
    errors: list[dict] = []
    for field, cfg_key in _FROZEN_FIELDS:
        got = data.get(field)
        if got is None or not str(got).strip():
            continue
        value = str(got)
        if value in known.get(cfg_key, set()):
            continue
        current = sorted({str(c.get(cfg_key) or "") for c in cfgs if c.get(cfg_key)})
        errors.append(
            _err(
                field,
                f"{field} 不是页面可改字段：这条边界现在是 {'、'.join(current) or '未配置'}，"
                f"收到的是 {value}。队列名 / 绑定键 / 账号 = 跨团队交付合同，"
                "改它们要走代码评审 + 重跑 setup_broker + 队列重建，见 docs/architecture/12。",
            )
        )
    return errors


def _validate(mode_key: str, merged: dict, *, known_exchanges: set[str] | None) -> list[dict]:
    """服务端复核（不信任前端）。规则与 ``web-ui/src/utils/busConfig.ts`` 同源。

    与前端唯一的差别是级别：前端把「死信路由」标成 warn 让人看得见，服务端把它也当 error
    拦下来 —— 改错的后果是死信进不了台账 / 台账里的 stage 认不出来，
    属于「故障现象离原因很远」那一类，值得硬拦。
    """
    errors: list[dict] = []

    pf = _as_int(merged.get("prefetch"))
    if pf is None:
        errors.append(_err("prefetch", "prefetch 必须是整数。"))
    elif pf < 1:
        errors.append(_err("prefetch", "prefetch 至少 1；0 或不合法等于不消费。"))
    elif pf > 64:
        errors.append(
            _err(
                "prefetch",
                "prefetch 上限 64：并发再高只是把慢剧本同时压给数据库与 broker，演示环境不需要。",
            )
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

    # 死信路由键必须精确等于 ci.dlq.<stage>.<mode>：q.dlq 绑 ci.dlq.#，换前缀死信直接不进台账；
    # 少一段 mode，台账与大屏死信灯就只能认到 stage，等于把刚分清的边界又糊回去。
    want_dlq_rk = f"ci.dlq.{mode_key}"
    dlq_rk = merged.get("dlq_binding_key")
    if not isinstance(dlq_rk, str) or dlq_rk != want_dlq_rk:
        errors.append(
            _err(
                "dlq_binding_key",
                f"死信路由键必须是 {want_dlq_rk}：q.dlq 绑的是 ci.dlq.#，前缀不对死信不再进台账；"
                "少了 mode 那一段，台账与大屏就认不出是哪个 mode 出的事。",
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
        details = await asyncio.gather(
            *(client.queue(n) for n in no_detail), return_exceptions=True
        )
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
    """12 个 mode 进程 + 交换机 + 共享队列的现值（形状 = 前端 ``BusTopologyResponse``）。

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

    modes_cfg: dict = doc.get("modes") or {}
    agents_cfg: dict = doc.get("agents") or {}
    agents_out: list[dict] = []
    missing: list[str] = []
    # **一行 = 一个 mode**（以前一行 = 一个 stage）：队列、绑定、账号都按 mode 建，
    # 页面上按 stage 显示会让人以为 reviewer 三道闸门共用一条队列 —— 那正是拆掉的东西。
    for mode_key in bus_config.mode_keys():
        cfg = dict(modes_cfg.get(mode_key) or {})
        stage = str(cfg.get("stage") or mode_key.split(".")[0])
        mode = str(cfg.get("mode") or mode_key.split(".")[-1])
        stage_cfg = dict(agents_cfg.get(stage) or {})
        qname = str(cfg.get("cmd_queue") or f"q.agent.{mode_key}")
        reply_q = str(cfg.get("reply_queue") or f"q.reply.{mode_key}")
        exch = str(cfg.get("cmd_exchange") or "ci.cmd")
        reply_exch = str(cfg.get("reply_exchange") or "ci.result")
        q = snap["queues"].get(qname)
        if q is None:
            missing.append(qname)
        reply_live = snap["queues"].get(reply_q)
        if reply_live is None:
            missing.append(reply_q)
        args = (q or {}).get("arguments") or {}
        cons = snap["consumers"].get(qname) or []
        # broker 上真有的绑定优先（有人手工 add_binding 也能看见）
        bound = snap["routes"].get((exch, qname)) or []
        reply_bound = snap["routes"].get((reply_exch, reply_q)) or []
        agents_out.append(
            {
                "stage": stage,
                "mode": mode,
                "mode_key": mode_key,
                "queue": qname,
                "cmd_queue": qname,
                "reply_queue": reply_q,
                "exchange": exch,
                "reply_exchange": reply_exch,
                "binding_key": (
                    bound[0] if bound else str(cfg.get("cmd_binding_key") or f"ci.cmd.{mode_key}")
                ),
                "reply_binding_key": (
                    reply_bound[0]
                    if reply_bound
                    else str(cfg.get("reply_binding_key") or f"ci.result.{mode_key}")
                ),
                "prefetch": (
                    _int_or_none(cons[0].get("prefetch_count"))
                    if cons
                    else int(cfg.get("prefetch") or stage_cfg.get("prefetch") or 1)
                ),
                "message_ttl_ms": (
                    _int_or_none(args.get("x-message-ttl"))
                    if args.get("x-message-ttl") is not None
                    else int(
                        cfg.get("message_ttl_ms") or stage_cfg.get("message_ttl_ms") or 3_600_000
                    )
                ),
                "dlq_exchange": str(
                    args.get("x-dead-letter-exchange")
                    or cfg.get("dlq_exchange")
                    or stage_cfg.get("dlq_exchange")
                    or "ci.dlx"
                ),
                "dlq_binding_key": str(
                    args.get("x-dead-letter-routing-key")
                    or cfg.get("dlq_binding_key")
                    or f"ci.dlq.{mode_key}"
                ),
                "account": str(
                    ((cons[0].get("channel_details") or {}).get("user"))
                    if cons
                    else cfg.get("account") or f"ci_agent_{stage}_{mode}"
                ),
                "http_port": _int_or_none(cfg.get("http_port")),
                # 兼容旧字段：前端把它当「这个 agent 提供哪些 mode」。拆分后一行就是一个 mode。
                "modes": [mode_key],
                # 同 stage 名下全部 mode 的**全名**（stage.mode）：前端拿它提示
                # 「改这一格属于哪一族」。写 str(c["mode"]) 只会给出 "scan"，
                # 一族里 reviewer 的三个闸门就全撞成 gate1/gate2/gate3 三个没法区分的词。
                "all_modes": [
                    str(mk) for mk, c in modes_cfg.items() if (c or {}).get("stage") == stage
                ],
                # —— 以下为附加字段（前端 TS 类型会忽略），排障时很有用 ——
                "queue_exists": q is not None,
                "reply_queue_exists": reply_live is not None,
                "state": (q or {}).get("state") or "missing",
                "messages": _int_or_none((q or {}).get("messages")) or 0,
                "messages_unacknowledged": _int_or_none((q or {}).get("messages_unacknowledged"))
                or 0,
                "consumers": max(len(cons), _int_or_none((q or {}).get("consumers")) or 0),
                "binding_keys": bound,
                "reply_messages": _int_or_none((reply_live or {}).get("messages")) or 0,
                "reply_consumers": _int_or_none((reply_live or {}).get("consumers")) or 0,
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
                "ttl_ms": _int_or_none(args.get("x-message-ttl"))
                or _int_or_none(row.get("message_ttl_ms")),
                "max_length": _int_or_none(args.get("x-max-length"))
                or _int_or_none(row.get("max_length")),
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


async def _broker_identity(client: MgmtClient) -> dict[str, Any]:
    """「这份数据是从哪个 broker 读的」（只含地址与节点名，不含口令）。

    管理口身份拿不到时**不让接口失败**：队列主体已经读到了，身份只是解释性字段，
    降级成 ``identity_error`` 让页面写「身份未知」，比整个 500 有用得多 —— 排查时
    最需要的恰恰是「拿到了数据，但说不清是谁的数据」这一层的线索。
    """
    try:
        ident = await client.identity()
    except Exception as exc:  # 管理口 overview 失败不影响队列主体
        ident = {
            "mgmt_url": getattr(client, "base", None),
            "vhost": getattr(client, "vhost", None),
            "account": getattr(client, "account", None),
            "amqp_host": amqp_host_only(),
        }
        ident["identity_error"] = f"{type(exc).__name__}: {exc}"
    return ident


# --------------------------------------------------------------------------- GET /api/bus/queues
@router.get("/queues")
async def bus_queues(
    prefix: Annotated[
        str | None, Query(description="只回名字以此为前缀的队列，例如 q.agent.")
    ] = None,
) -> dict:
    """每条队列的运行状况：积压、未 ack、消费者、绑定（「运行状态」页用它看积压）。

    响应另带 ``broker``（读的是哪个 broker）、``counts``（该有的/多出的/缺的分组计数）、每条队列的
    ``category``/``expected``/``note`` 定性：这些是大屏「不同机器队列数不同」的唯一自证途径。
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
        cls = bus_config.classify_queue(str(name))
        items.append(
            {
                "name": name,
                "queue": name,
                # 定性三兄弟：这条队列在不在拓扑表里、不在的话该怎么解释。
                # 光给条数没用——「本机 39 条、那台 27 条」的差异必须落到「多出的是哪 12 条、
                # 各自是旧 stage 级遗留还是别人的应用」，否则页面上永远是一个说不清的总数。
                "category": cls["category"],
                "expected": cls["expected"],
                "note": cls["note"],
                "state": q.get("state"),
                "durable": bool(q.get("durable")),
                "messages": _int_or_none(q.get("messages")) or 0,
                "messages_ready": _int_or_none(q.get("messages_ready")) or 0,
                "messages_unacknowledged": unacked or 0,
                "unacked": unacked,
                "consumers": max(len(cons), _int_or_none(q.get("consumers")) or 0),
                "consumer_users": sorted(
                    {str((c.get("channel_details") or {}).get("user") or "") for c in cons}
                ),
                "prefetch": _int_or_none(cons[0].get("prefetch_count")) if cons else None,
                "arguments": q.get("arguments") or {},
                "bindings": binds,
                "memory_bytes": _int_or_none(q.get("memory")) or 0,
                "deliver": _int_or_none(stats.get("deliver_get") or stats.get("deliver")) or 0,
                "ack": _int_or_none(stats.get("ack")) or 0,
                "redeliver": _int_or_none(stats.get("redeliver")) or 0,
                "publish_rate": _rate(stats, "publish_details", "publish"),
                "deliver_rate": _rate(
                    stats, "deliver_get_details", "deliver_details", "deliver_get"
                ),
            }
        )
    items.sort(key=lambda r: (not r["name"].startswith("q.agent."), r["name"]))
    # counts 按 vhost 全量算，不受 prefix 影响：它回答的是「这个 broker 上有几条该有、几条不该有」，
    # 跟着筛选条件变就会变成「筛完就干净了」的假象。
    return {
        "vhost": client.vhost,
        "collected_at": int(time.time() * 1000),
        "items": items,
        "broker": await _broker_identity(client),
        "counts": summarize_queues(list(snap["queues"].keys())),
        "config_source": bus_config.source_label(),
    }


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


# --------------------------------------------------------------------------- PUT /api/bus/agents/{key}
@router.put("/agents/{key}")
async def bus_agent_update(
    key: str,
    body: BusAgentPatch,
    # 默认值必须写在签名里，不能写成 `= Query(False)`：后者让**直接调用**
    # （api_contract_check 就这么调）拿到一个恒真的 Query 对象，recreate 会被当成
    # true，「要不要重建队列」就答错了。Annotated 里只放描述，OpenAPI 不受影响。
    dry_run: Annotated[
        bool, Query(description="只校验并说明将发生什么，不写 broker、不写配置文件")
    ] = False,
    recreate: Annotated[
        bool, Query(description="允许删旧队列再声明（会丢弃队列里的消息）")
    ] = False,
):
    """下发送/回边界配置（形状 = 前端 ``BusUpdateResult``）。

    ``key`` 两种写法，语义不同，这是拆分之后新增的区别：

    * ``reviewer`` —— 这个 stage 名下**全部** mode（现在是 3 条）一起改；
    * ``reviewer.gate2`` —— 只动这一条边界，跨团队改自己那一格就用它。

    顺序：校验 → 求差异 → （需要时）动 broker → 写配置文件 → 记审计。任何一步不过都不落下一步。
    """
    all_modes = bus_config.mode_keys()
    stage_cfgs = bus_config.agents()
    if key in all_modes:
        targets = [key]
    elif key in stage_cfgs:
        targets = [k for k in all_modes if k.startswith(f"{key}.")]
        if not targets:
            raise HTTPException(
                500, f"stage {key} 名下一个 mode 都没有，请检查 {bus_config.config_path()}"
            )
    else:
        raise HTTPException(
            404,
            f"未知的 stage 或 mode：{key}（stage：{'、'.join(sorted(stage_cfgs))}；"
            f"mode：{'、'.join(all_modes)}）",
        )
    stage = key if key in stage_cfgs else str(key.split(".", 1)[0])

    patch = body.provided()
    # mode 表是权威；stage 默认值垫在下面，只是为了让 note / account_prefix 这类字段可读。
    mode_cfgs = {mk: bus_config.mode(mk) for mk in targets}
    views = {mk: {**bus_config.agent(str(mk.split(".", 1)[0])), **mode_cfgs[mk]} for mk in targets}
    # 冻结字段的"合法回显值"只在本 stage 那一族里取（见 _frozen_diff）。
    universe = [bus_config.mode(mk) for mk in all_modes if mk.startswith(f"{stage}.")]

    errors = _frozen_diff(body, list(mode_cfgs.values()), universe)
    if len(targets) > 1 and "dlq_binding_key" in patch:
        # 死信路由键带 mode 那一段，12 条各不相同，整族下发时这个值本身就是歧义的。
        errors.append(
            _err(
                "dlq_binding_key",
                f"这个字段按 mode 各不相同（如 {targets[0]} → ci.dlq.{targets[0]}），不能整族下发；"
                f"请把 URL 写成完整 mode，例如 {targets[0]}。",
            )
        )
    if errors:
        return JSONResponse(
            status_code=422, content={"detail": "配置不合法", "contract_errors": errors}
        )

    client = MgmtClient()
    known_exchanges: set[str] | None = None
    broker_probe_error: str | None = None
    try:
        known_exchanges = {str(e["name"]) for e in await client.exchanges() if e.get("name")}
    except BrokerError as exc:
        # 读不到 broker 不拦校验：规则本身不依赖 broker，仍然可以先把明显错的挡在门外。
        # 但真要动 broker 的那部分必须失败，见下面 apply 阶段。
        broker_probe_error = str(exc)[:200]
    for mk in targets:
        errors.extend(_validate(mk, {**views[mk], **patch}, known_exchanges=known_exchanges))
    if errors:
        return JSONResponse(
            status_code=422, content={"detail": "配置不合法", "contract_errors": errors}
        )

    changed = [
        f
        for f in bus_config.EDITABLE_FIELDS
        if f in patch and any(_norm(patch[f]) != _norm(v.get(f)) for v in views.values())
    ]
    # 整族下发时未必 3 条都要动：只把「值确实会变」的边界算进 targets_touched，
    # 重建队列是丢消息的操作，没必要为了别人已经是 4 的 prefetch 再丢一次。
    targets_touched = [
        mk for mk in targets if any(_norm(patch[f]) != _norm(views[mk].get(f)) for f in changed)
    ]
    needs_recreate = any(f in bus_config.QUEUE_ARG_FIELDS for f in changed)
    recreate_targets = (
        [
            mk
            for mk in targets_touched
            if any(
                f in bus_config.QUEUE_ARG_FIELDS and _norm(patch[f]) != _norm(views[mk].get(f))
                for f in changed
            )
        ]
        if needs_recreate
        else []
    )
    notes: list[str] = []
    result: dict[str, Any] = {
        "stage": stage,
        # —— 附加字段 ——
        "key": key,
        "mode": targets[0].split(".", 1)[1] if len(targets) == 1 else None,
        "targets": targets_touched,
        "changed": changed,
        # 拆分后可改字段里没有能热改的：prefetch 是消费者启动参数，其余是队列声明参数。
        "restart_required": bool(changed),
        "requires_queue_recreate": bool(recreate_targets) and not recreate,
        "broker_error": None,
        "applied": "noop",
        "dry_run": dry_run,
        "notes": notes,
        "config_path": str(bus_config.config_path()),
    }
    if not changed:
        notes.append("没有字段变化，未写入任何内容。")
        return result
    if len(targets_touched) < len(targets):
        skipped = [mk for mk in targets if mk not in targets_touched]
        notes.append(f"{len(skipped)} 条边界已是目标值，不动：{'、'.join(skipped)}。")

    if broker_probe_error:
        notes.append(
            f"broker 暂时读不到（{broker_probe_error}）：本次只按规则做静态校验，"
            "涉及 broker 的操作会失败。"
        )

    if dry_run:
        result["applied"] = "dry_run"
        notes.append(f"将改动字段：{'、'.join(changed)}（影响 {'、'.join(targets_touched)}）。")
        if recreate_targets:
            lost = await _queued_total_in(client, recreate_targets, patch, views)
            notes.append(
                f"其中 {'、'.join(f for f in changed if f in bus_config.QUEUE_ARG_FIELDS)} "
                f"属于队列声明参数：需要 ?recreate=true 删队列重建（每条 mode 收 + 回两条一起重建）"
                + (f"，共 {lost} 条消息会被丢弃。" if lost is not None else "。")
            )
        else:
            notes.append("prefetch 是消费者侧参数，broker 上不用动队列。")
        if result["restart_required"]:
            notes.append("改完要重启这些 mode 对应的 agent 进程（一个 mode 一个进程）。")
        return result

    # ---------------- 真改 ----------------
    if recreate_targets and not recreate:
        # 见文件头原则 2：先写配置文件会让下次启动 declare_topology 撞 406，所以整笔不落。
        lost = await _queued_total_in(client, recreate_targets, patch, views)
        result["applied"] = "pending_recreate"
        notes.append(
            "未写入任何内容：队列声明参数不可原地修改。"
            + (f"这些队列当前共 {lost} 条消息，" if lost is not None else "")
            + "确认可以丢弃后，带 ?recreate=true 重发同一份请求。"
        )
        await _audit(
            key,
            changed,
            views[targets_touched[0]],
            {**views[targets_touched[0]], **patch},
            body.note,
            "pending_recreate",
            "；".join(notes),
        )
        return result

    queue_recreated = False
    discarded_total = 0
    try:
        if recreate_targets and recreate:
            for mk in recreate_targets:
                merged = {**views[mk], **patch}
                for q, ex, rk in _mode_broker_targets(mk, merged):
                    lost = await _queue_depth(client, q) or 0
                    discarded_total += lost
                    await _delete_queue_quiet(client, q)
                    await client.declare_queue(q, bus_config.queue_arguments_for(merged))
                    # 从这一行起，broker 上的队列参数已经和配置文件不一致了 —— 标记必须打在
                    # 这里，不能等整个循环跑完：后面任何一条（下一条队列的删除、或收尾的
                    # add_binding）失败时，except 分支都要知道「已经动过手」，否则配置文件
                    # 停在旧值，下一次 declare_topology 撞 406，编排层直接起不来。
                    queue_recreated = True
                    await client.add_binding(q, ex, rk)
            restored = "; ".join(
                f"{mk}: "
                + ", ".join(
                    f"{q}←{rk}" for q, _, rk in _mode_broker_targets(mk, {**views[mk], **patch})
                )
                for mk in recreate_targets
            )
            result["applied"] = "recreated"
            result["discarded_messages"] = discarded_total
            notes.append(
                f"已按新参数重建 {len(recreate_targets)} 条 mode 的收 / 回队列（丢弃 {discarded_total} 条消息），"
                f"绑定按配置逐条恢复：{restored}。"
                "这些 mode 的消费者已随队列消失，必须重启对应进程才会重新消费。"
            )
        else:
            result["applied"] = "config"
            notes.append("broker 侧无改动（prefetch 由消费者建立连接时声明）。")
    except BrokerError as exc:
        result["applied"] = "broker_error"
        result["broker_error"] = str(exc)[:300]
        if queue_recreated:
            # 队列已经按新参数重建了，配置文件必须跟着落盘：不写就等于让「配置文件」和
            # 「broker 现值」长期不一致，下一次 declare_topology 直接撞 406，编排层根本起不来
            # —— 比少一条绑定严重得多（实测踩过：补绑定的请求 405 失败后编排层重启失败）。
            saved = bus_config.apply_bus_patch(key, patch)
            path = bus_config.save_doc(saved)
            result["config_version"] = saved.get("version")
            result["config_path"] = str(path)
            notes.append(
                f"注意：{'、'.join(recreate_targets)} 的队列已按新参数重建，配置文件已同步写入 {path}"
                "（否则下次启动声明队列会撞 406）。但收尾动作没做完："
                f"{str(exc)[:200]}。请按配置把绑定补回来，再重启这些 mode 的进程。"
            )
        else:
            notes.append("broker 操作未完成，配置文件也未写入（保持与 broker 一致）。")
        if exc.kind == "conflict":
            raise HTTPException(409, f"队列参数与 broker 现值冲突：{exc}") from exc
        await _audit(
            key,
            changed,
            views[targets_touched[0]],
            {**views[targets_touched[0]], **patch},
            body.note,
            "broker_error",
            "；".join(notes),
        )
        return result

    saved = bus_config.apply_bus_patch(key, patch)
    path = bus_config.save_doc(saved)
    result["config_version"] = saved.get("version")
    result["config_path"] = str(path)
    notes.append(f"配置已写入 {path}（version {saved.get('version')}）。")
    notes.append("broker 账号与权限不在这里改：那部分由 setup_broker 按 mode 生成。")
    await _audit(
        key,
        changed,
        views[targets_touched[0]],
        {**views[targets_touched[0]], **patch},
        body.note,
        result["applied"],
        "；".join(notes),
    )
    log_with(
        log,
        "info",
        "bus_config_updated",
        stage=stage,
        key=key,
        modes=",".join(targets_touched),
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


async def _queued_total_in(
    client: MgmtClient, mode_keys: list[str], patch: dict, views: dict
) -> int | None:
    """这几条 mode 的收 / 回队列里现在一共压了多少条（有任何一条读不到就返回 None）。"""
    total = 0
    for mk in mode_keys:
        merged = {**views[mk], **patch}
        for q, _, _ in _mode_broker_targets(mk, merged):
            depth = await _queue_depth(client, q)
            if depth is None:
                return None
            total += depth
    return total


async def _delete_queue_quiet(client: MgmtClient, queue: str) -> None:
    """队列本来就不存在（第一次建 / 手工删过）不算失败：我们要的结果就是「按新参数存在」。"""
    try:
        await client.delete_queue(queue)
    except BrokerError as exc:
        if exc.kind == "not_found":
            return
        raise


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
