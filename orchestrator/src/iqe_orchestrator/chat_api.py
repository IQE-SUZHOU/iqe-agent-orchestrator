"""自然语言入口：``POST /api/chat`` 把页面上的问题转给助手服务（DSH），再把助手的事件流转成页面认识的帧。

为什么这个模块存在，而不是让浏览器直连助手服务
--------------------------------------------------
聊天页（``web-ui/src/pages/ChatPage.vue``）早就写好了，接口契约也定在
``web-ui/docs/chat-contract.md``，但后端这一路一直是空的：页面缺省落在前端 mock 适配器上，
「助手」其实是前端演的一段假回复。要让它真说话，只有两条路：

1. 浏览器直连助手服务 —— 要把助手端口暴露到用户侧（跨源、要发前端一份长期 token），
   而助手是内网组件、只该被编排层这一路访问；
2. 编排层同源转发 —— 浏览器只请求本站 ``/api/chat``，凭据在服务端注入。

这里走第 2 条。它同时解决三件事：**同源**（不需要 CORS、不需要给浏览器发 token）、
**凭据只在服务端**（从环境变量读，前端拿不到）、**降级可见**（助手没配好时明确告诉页面「未启用」，
而不是让页面挂着一个永远转圈的发送按钮）。

转发的是「事件流」而不是「一次 JSON」
--------------------------------------
助手跑一轮要几十秒（它会自己去调编排层自己的 ``/api/*`` 取数），所以这里必须是流：
上游每推一个事件，我们立刻转一帧给浏览器。上游事件与页面帧的对应关系写在
``_FRAME_OF_EVENT`` 里，页面只认 ``text / done / error`` 三个键，其余（``meta / trace / usage``）
是这次扩展出来的，**页面不认识也必须能忽略**——契约文档里钉死了这条向后兼容原则。

上游不可达时不许把 HTTP 状态码当答案
------------------------------------
一轮对话的失败必须出现在**流里**（``{"error": "..."}``），不能是 502：页面已经渲染了
「助手」这一条气泡，一个 5xx 会让它变成空白加控制台里一条看不懂的报错。所以本模块
把上游的连接失败、并发满、凭据不对，统统翻成一句人话推到流里，再补一帧 ``done`` 收尾。

安静要有证据，断流要留痕迹
--------------------------
助手的第一帧之前可能要等十几秒（它要先自己去编排层取数），这段时间中继可以一直零字节。
页面那侧看不出「在等」还是「断了」；而这一跳被掐掉时（助手重启、中间层按空闲断开、
用户关了标签页），浏览器报出来的就是一句 ``流中断：…``，服务端过去**什么都不记**，
排障只能靠猜。所以这里加两件事：

1. **保活注释帧**：超过 ``DSH_KEEPALIVE_S`` 秒没有新帧就补一行 ``: ping``。SSE 的注释行
   按规范不带数据，前端解析器只认 ``data:`` 开头的行（``web-ui/src/api/chat.ts`` 就是这么写的），
   所以它安全；同时任何按空闲时间断流的中间层不会把正常的一轮误杀。设 0 关掉。
2. **每一轮一行完成日志**：会话、结果（完成 / 上游返回 4xx / 助手不可达 / 转发异常 /
   客户端先挂 / 未配置助手）、用时、数据帧数、保活帧数、首帧延迟。「客户端先挂」这一条
   以前是完全静默的，而它恰恰是「浏览器报流中断、服务端却全绿」这种现场唯一能分辨的记号。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .common.db import DB

log = logging.getLogger("iqe.chat")

router = APIRouter(tags=["chat"])

#: 用户一句话的最长长度。比这个长的输入基本是「把整页日志粘进聊天框」，
#: 助手那边会被截断成看不懂的输入，不如在这里直接拒掉并告诉页面为什么。
MAX_MESSAGE_CHARS = 4000

#: 助手服务没配好时，健康探针给页面的说明。页面据此退回本地演练。
DISABLED_HINT = "助手未启用：未配置助手服务地址（环境变量 DSH_BASE）"

#: 一轮里最多安静这么多秒，然后补一行 SSE 注释帧告诉页面「服务端还活着」。0 = 不发保活帧。
DEFAULT_KEEPALIVE_S = 5.0

#: 保活帧本体。SSE 的注释行不承载数据，页面解析器只处理 ``data:`` 开头的行，所以它安全。
_PING_FRAME = ": ping\n\n"

#: 页面先走了以后，最多再陪跑这么多秒，把这一轮的结果读完并存档。
#: 为什么要有这一段：浏览器掐流时，助手那一轮往往还在跑，而且**已经发生的写不会撤回**；
#: 中继一撒手，那轮的结论就只存在于服务端，页面上看到的是一条「流中断」——像失败，其实是结果被吞。
#: 上限必须存在：助手那边排到一定深度就会拒收新提问（槽满先排队，排队有上限），陪跑太久会把下一个问的人堵在门外（见 ``DSH_CHAT_DRAIN_S``）。
#: 0 = 不陪跑，页面走了就立刻放弃这一轮。
DEFAULT_DRAIN_S = 90.0

#: 存档时答案与思考链的字数上限。一轮长答案可以上十万字，聊天存档不是文档存储。
MAX_STORED_CHARS = 60_000


@dataclass(frozen=True)
class AssistantSettings:
    """一次请求读一次环境变量，不在 import 期固化。

    为什么不缓存成模块常量：编排层的配置来自部署环境（容器里由清单注入），
    测试也要能临时改指向。import 期读一次会让「改了环境变量不重启就无效」这种
    半吊子行为留在代码里，而这里本来就不需要那个性能差别。
    """

    base: str
    token: str
    chat_path: str
    health_path: str
    timeout_s: float
    connect_timeout_s: float
    #: 安静多少秒补一行保活注释帧；0 关掉
    keepalive_s: float
    #: 页面先走了以后，最多再陪跑这么多秒把这一轮读完并存档；0 不陪跑
    drain_s: float

    @property
    def enabled(self) -> bool:
        return self.base != ""


def settings() -> AssistantSettings:
    base = os.environ.get("DSH_BASE", "").strip().rstrip("/")
    return AssistantSettings(
        base=base,
        token=os.environ.get("DSH_TOKEN", "").strip(),
        chat_path=os.environ.get("DSH_CHAT_PATH", "/ask/stream").strip() or "/ask/stream",
        health_path=os.environ.get("DSH_HEALTH_PATH", "/health").strip() or "/health",
        # 一轮里助手会自己发好几次 HTTP 请求给编排层，整轮读超时给足；
        # 连接超时保持短：助手没起来要立刻看得见，而不是等满 300 秒。
        timeout_s=float(os.environ.get("DSH_TIMEOUT_S", "300")),
        connect_timeout_s=float(os.environ.get("DSH_CONNECT_TIMEOUT_S", "5")),
        # 保活帧的节拍。给 0 就是不发——有的现场要的是「一个多余字节都没有」，让它可关。
        keepalive_s=float(os.environ.get("DSH_KEEPALIVE_S", str(DEFAULT_KEEPALIVE_S))),
        # 页面走了以后陪跑多久把这一轮读完存档。助手单路并发，这个值就是「下一个问的人等多久」的上限。
        drain_s=float(os.environ.get("DSH_CHAT_DRAIN_S", str(DEFAULT_DRAIN_S))),
    )


class ChatRequest(BaseModel):
    """聊天页的一问。字段名与 ``web-ui/docs/chat-contract.md`` §4 一致。

    ``subtask_id`` 是历史名字，契约文档里已换代成「一把尺 taskid」：页面在任务详情里
    打开会话时会带上它，本模块只把它当作「本轮问题的上下文」拼进问题文本，
    **不据此改任何数据**——聊天页不许成为第二条写数据的通道。
    """

    #: 页面侧的会话 id（同一个 id 对应助手侧同一个上下文）；缺省由助手新建
    session_id: str | None = Field(default=None, max_length=64)
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    #: 会话绑定的任务 id（可空）。只用于给助手加上下文，不做校验
    subtask_id: str | None = Field(default=None, max_length=64)
    #: 本轮用哪一份模型：「设置 → 模型」已发布模型池里的名字，或 `iqe-active`（默认那一份）。
    #: 缺省 = 不指定，由网关解析成当前 active。池外名字不在这里拒——网关那边的 400
    #: 已经带着「可写哪些名字」的清单，两处各判一次只会让两边口径漂移。
    model: str | None = Field(default=None, max_length=128)

    # 多给的字段直接 422：页面以后加字段要走契约文档，不要靠后端宽容地吞掉
    model_config = ConfigDict(extra="forbid")


def _frame(payload: dict[str, Any]) -> str:
    """一帧 SSE。``ensure_ascii=False``：中文答案不该被转义成 \\uXXXX 占字数。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _final_frames() -> str:
    return _frame({"done": True}) + "data: [DONE]\n\n"


def _error_then_done(message: str) -> str:
    """把失败翻成人话，并收尾。页面据此把气泡从「正在思考」落成一条可读的错误。"""
    return _frame({"error": message}) + _final_frames()


def _friendly_upstream_error(status: int, body: str) -> str:
    """上游状态码 → 给用户的说法。

    上游是我们自己的助手服务，它的 4xx 基本都是「这套没配好」，所以每条都带下一步该怎么查。
    """
    if status == 401:
        return "助手服务不接受凭据（服务端 DSH_TOKEN 与助手配置不一致）"
    if status == 403:
        return "助手服务拒绝了这个来源（检查它的 allowOrigins）"
    if status == 429:
        return ("助手那边的槽与队伍都满了（正在跑的和排队的都到上限了）。"               "稍等一下再问，或者先去另一个会话。")
    if status == 404:
        return f"助手服务上没有 {settings().chat_path} 这个接口（检查 DSH_CHAT_PATH）"
    detail = body.strip().replace("\n", " ")[:200]
    return f"助手服务返回 {status}" + (f"：{detail}" if detail else "")


#: meta 帧里要送到页面的键。助手排队成功时会多带 queued_ms / ahead_turns：
#: 「等了 14 秒才开口、前面有 2 轮」在页面上是一次正常排队，不是卡死。
_META_KEYS = (
    "provider", "model", "new_session", "session_id", "queued_ms", "ahead_turns",
)

#: 上游事件名 → 页面帧的键。上游每来一个事件，我们只换外壳，不改内容语义。
_FRAME_OF_EVENT = {
    "meta": "meta",
    "delta": "text",
    "reasoning": "reasoning",
    "tool": "trace",
    "usage": "usage",
}


def _map_usage(data: dict[str, Any]) -> dict[str, Any]:
    """助手用驼峰（``inputTokens``），页面用下划线。在这里换一次，别把驼峰漏到前端。"""
    out: dict[str, Any] = {}
    pairs = {
        "input_tokens": ("inputTokens", "input_tokens"),
        "output_tokens": ("outputTokens", "output_tokens"),
        "total_tokens": ("totalTokens", "total_tokens"),
        "cached_tokens": ("cacheReadTokens", "cached_tokens"),
    }
    for key, candidates in pairs.items():
        for c in candidates:
            if isinstance(data.get(c), (int, float)):
                out[key] = data[c]
                break
    return out


def _map_event(event: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """上游事件 → 页面帧载荷。不认识的事件返回 None（宁可少给，不许猜）。"""
    key = _FRAME_OF_EVENT.get(event)
    if key is None:
        return None
    if key == "text" or key == "reasoning":
        text = data.get("text")
        if not isinstance(text, str) or text == "":
            return None
        return {key: text}
    if key == "trace":
        name = data.get("name")
        if not isinstance(name, str) or name == "":
            return None
        return {"trace": {"kind": "tool", "name": name, "at": int(time.time())}}
    if key == "usage":
        usage = _map_usage(data if isinstance(data, dict) else {})
        return {"usage": usage} if usage else None
    return {"meta": {k: data[k] for k in _META_KEYS if k in data}}


async def _iter_upstream_events(
    client: httpx.AsyncClient, url: str, body: dict[str, Any], headers: dict[str, str]
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """读上游 SSE，产出 ``(event_name, payload)``。

    上游的帧形如 ``event: X`` + ``data: {...}`` + 空行，另有 ``: ping`` 心跳行。
    这里不解析 ``id:``/``retry:``（助手不发）。上游只发 ``data:`` 不发 ``event:`` 时，
    按 SSE 规范默认事件名是 ``message``，我们把它当 ``delta`` 兜住，避免漏正文。
    """
    event = "message"
    async with client.stream("POST", url, json=body, headers=headers) as resp:
        if resp.status_code != 200:
            raw = (await resp.aread()).decode("utf-8", "replace")
            raise UpstreamHTTPError(resp.status_code, raw)
        async for line in resp.aiter_lines():
            if not line or line.startswith(":"):
                continue  # 空行是帧结束，":" 是心跳
            if line.startswith("event:"):
                event = line[len("event:") :].strip()
                continue
            if not line.startswith("data:"):
                continue
            raw = line[len("data:") :].strip()
            if raw == "[DONE]" or raw == "":
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                log.warning("助手事件不是合法 JSON，已跳过：%s", raw[:120])
                continue
            yield (
                event if event != "message" else "delta",
                payload if isinstance(payload, dict) else {},
            )


class UpstreamHTTPError(Exception):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"upstream {status}")
        self.status = status
        self.body = body


def _client(**kwargs: Any) -> httpx.AsyncClient:
    """整个模块只从这里拿 HTTP 客户端。

    留这一个口子是为了测试：换掉 transport 就能把「助手服务」的所有行为——正常事件流、
    401/429/500、连不上、读超时——都钉成断言，不需要真起一个助手，也不需要网络。
    """
    return httpx.AsyncClient(**kwargs)


#: 上游任务写进队列的三类条目：事件、结束、要交给页面翻译的异常。
_QueueItem = tuple[str, Any, Any]


async def _pump_upstream(
    queue: asyncio.Queue[_QueueItem],
    cfg: AssistantSettings,
    body: dict[str, Any],
    headers: dict[str, str],
) -> None:
    """把上游事件抽进队列，让 ``stream()`` 能带超时地取——这是保活帧能存在的前提。

    为什么不是直接在 ``stream()`` 里 ``async for`` 上游：要在「上游暂时没东西」时补保活帧，
    就必须能在等待上设超时。而给一个 async generator 的 ``__anext__`` 套 ``asyncio.wait_for``
    是不安全的——超时一取消，那个 generator 直接被关掉，httpx 的流上下文也跟着半途收场，
    正常的一轮会被自己掐死。所以读上游独立成一个任务，连「结束」和「出事」也写进队列，
    翻译成人话这件事仍然只在 ``stream()`` 一处做。
    """
    timeout = httpx.Timeout(cfg.timeout_s, connect=cfg.connect_timeout_s)
    try:
        async with _client(timeout=timeout) as client:
            async for event, data in _iter_upstream_events(client, cfg.base + cfg.chat_path, body, headers):
                await queue.put(("event", event, data))
        await queue.put(("end", None, None))
    except asyncio.CancelledError:
        raise  # 页面先走了：不往队列里塞东西，收尾与记账归 stream()
    except Exception as exc:  # UpstreamHTTPError / httpx.* / 意外异常：原样递给 stream()
        await queue.put(("raise", exc, None))


def _drain_pump(task: asyncio.Task[None]) -> None:
    """吃掉被我们取消的上游任务的残留异常。

    不吃掉的话，它会以「Task exception was never retrieved」冒到日志里，而那条噪音会被
    误认成「助手出事了」——实际上页面那一侧已经有收尾帧与完成日志了。
    """
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log.warning("助手上游任务残留异常（队列已收不到，忽略）：%s", exc)


# ---------------------------------------------------------------------------
# 一轮的存档：断流不等于丢答案
# ---------------------------------------------------------------------------


@dataclass
class _TurnLog:
    """这一轮**服务端**实际收到了什么。页面收没收到是另一回事，两者分开记才看得见「被吞了」。"""

    session_id: str | None
    question: str
    started: float = field(default_factory=time.monotonic)
    model: str | None = None
    provider: str | None = None
    text: list[str] = field(default_factory=list)
    reasoning: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    outcome: str = "完成"
    error: str | None = None
    #: 给页面推过多少帧正文：全文兜底那一帧只在一次都没推过时才补
    text_frames: int = 0
    #: 上游自己说完了没有。False = 这一轮被客户端或我们半路截断，存档是不完整的。
    finished: bool = False
    sent_frames: int = 0
    #: 安静期补的状态帧。不混进「数据帧」：否则排障时看不出真正推了几帧正文。
    status_frames: int = 0
    sent_pings: int = 0
    first_frame_ms: float | None = None

    def answer(self) -> str:
        return "".join(self.text)

    def thinking(self) -> str:
        return "".join(self.reasoning)

    def elapsed_s(self) -> float:
        return time.monotonic() - self.started


def _absorb(turn: _TurnLog, event: str, data: dict[str, Any]) -> None:
    """把上游事件的内容并进存档。与 ``_map_event`` 各干各的：那边是「给页面什么」，这边是「服务端留下了什么」。"""
    if event == "meta":
        turn.model = data.get("model") or turn.model
        turn.provider = data.get("provider") or turn.provider
        # 页面没给会话 id 时，助手新建的那一个只有这里知道——存档要按会话找得回来
        sid = data.get("session_id")
        if isinstance(sid, str) and sid and not turn.session_id:
            turn.session_id = sid
        return
    if event == "delta":
        text = data.get("text")
        if isinstance(text, str):
            turn.text.append(text)
        return
    if event == "reasoning":
        text = data.get("text")
        if isinstance(text, str):
            turn.reasoning.append(text)
        return
    if event == "tool":
        name = data.get("name")
        if isinstance(name, str) and name:
            turn.tools.append(name)
        return
    if event == "usage":
        mapped = _map_usage(data)
        if mapped:
            turn.usage = mapped
        return
    if event == "done":
        # 与给页面补那一帧正文同一条口径：增量没推出来时才用全文
        answer = data.get("answer")
        if isinstance(answer, str) and answer != "" and not turn.text:
            turn.text.append(answer)
        # 「上游说到哪儿算说完」由这一帧定义：存档的完整/不完整以后照它判，
        # 不出错、超时、半路截断都算不完整——半截答案混进完整里最误导人。
        turn.finished = True


def _status_payload(turn: _TurnLog, quiet_s: float) -> dict[str, Any]:
    """安静期给页面的一口「现在在干什么」。只给事实，话怎么说归前端（它要按语言说）。"""
    return {
        "elapsed_s": round(turn.elapsed_s(), 1),
        "quiet_s": round(quiet_s, 1),
        "chars": len(turn.answer()),
        "reasoning_chars": len(turn.thinking()),
        "tools": len(turn.tools),
        "last_tool": turn.tools[-1] if turn.tools else None,
    }


#: 聊天存档用的库。没库（Agent 侧、单测）时存档与取回自动降级，聊天本身照跑。
_db: DB | None = None


def configure(db: DB | None) -> None:
    """把库交给本模块。由 ``app.lifespan`` 在建库之后调一次。"""
    global _db
    _db = db


def _clip(text: str) -> str:
    return text if len(text) <= MAX_STORED_CHARS else text[:MAX_STORED_CHARS] + "…（存档截断）"


async def _persist_turn(turn: _TurnLog) -> None:
    """把这一轮落进 ``chat_turns``。存不下不是聊天的错：任何失败只记账、不掀这一轮。"""
    if _db is None:
        return
    answer = _clip(turn.answer())
    if answer == "" and turn.error is None:
        # 一个字都没收到也没有失败话：这条记录没有价值，页面那边同样是空气
        return
    try:
        async with _db.pool.acquire() as conn:
            await conn.execute(
                """
                insert into chat_turns (
                    session_id, question, answer, reasoning, tools, usage, model, provider,
                    outcome, error, frames, keepalives, first_frame_ms, elapsed_s, partial
                ) values (
                    $1, $2, $3, $4, $5::jsonb, $6::jsonb, $7, $8, $9, $10, $11, $12, $13, $14, $15
                )
                """,
                turn.session_id,
                _clip(turn.question),
                answer,
                _clip(turn.thinking()),
                json.dumps(turn.tools, ensure_ascii=False),
                json.dumps(turn.usage, ensure_ascii=False),
                turn.model,
                turn.provider,
                turn.outcome,
                turn.error,
                turn.sent_frames,
                turn.sent_pings,
                None if turn.first_frame_ms is None else int(turn.first_frame_ms),
                round(turn.elapsed_s(), 2),
                not turn.finished,
            )
    except Exception as exc:  # 库没了 / 表没建 / 值太长：都不该让一次问答变成 500
        log.warning("聊天轮次存档失败（这一轮本身不受影响）：%s: %s", type(exc).__name__, exc)


#: 收尾里派出去的后台任务（存档、陪跑）。不抓住引用会被垃圾回收半路杀掉。
_BG_TASKS: set[asyncio.Task[Any]] = set()


def _spawn(coro: Any) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _BG_TASKS.add(task)

    def _done(t: asyncio.Task[Any]) -> None:
        _BG_TASKS.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.warning("聊天后台收尾出事（不影响问答本身）：%s", t.exception())

    task.add_done_callback(_done)
    return task


async def _drain_after_client_gone(
    queue: asyncio.Queue[_QueueItem], turn: _TurnLog, pump: asyncio.Task[None], limit_s: float
) -> None:
    """页面先走了，也把这一轮的上游读完并存档。

    浏览器掐流时助手那一轮往往还在跑，**已经发生的写不会撤回**；中继一撒手，结论就只活在服务端，
    页面上留下的是一条看着像失败的「流中断」。为什么要设上限：助手侧单路并发，这里多占一秒，
    下一个问的人就多等一秒。
    """
    deadline = time.monotonic() + limit_s
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                turn.error = (
                    turn.error or f"客户端先挂后陪跑 {limit_s:g} 秒仍未跑完，这一轮存档不完整"
                )
                break
            try:
                kind, event, data = await asyncio.wait_for(queue.get(), timeout=min(left, 10.0))
            except TimeoutError:
                continue
            if kind == "end":
                turn.finished = True
                break
            if kind == "raise":
                turn.error = turn.error or f"客户端先挂之后上游出事：{type(event).__name__}"
                break
            _absorb(turn, event, data)
    finally:
        if not pump.done():
            pump.cancel()
        await _persist_turn(turn)


def _question(req: ChatRequest) -> str:
    """把「会话绑定了哪条任务」拼进问题文本。

    助手侧的流式接口只吃一个 ``q``（它的一次性接口另有 ``instruction``），
    所以上下文只能走正文。写成人能读的括号句，而不是塞个 JSON —— 助手要照它决定去查哪条任务。
    """
    text = req.message.strip()
    if req.subtask_id:
        return f"{text}\n\n（本次会话绑定任务 {req.subtask_id}；回答优先围绕这条任务，需要细节就去它的接口取。）"
    return text


@router.post("/api/chat")
async def chat(req: ChatRequest) -> StreamingResponse:
    """一问一答，事件流回吐。响应恒是 200 + SSE：失败也在流里说。"""
    cfg = settings()

    async def stream() -> AsyncIterator[str]:
        turn = _TurnLog(session_id=req.session_id, question=_question(req))
        pump: asyncio.Task[None] | None = None
        pump_done = False  # 上游自己说完了，就不必再取消它
        handed_off = False  # 页面先走了：上游归陪跑任务读完并存档，这里不能取消它
        queue: asyncio.Queue[_QueueItem] = asyncio.Queue()

        try:
            if not cfg.enabled:
                # 助手没配：不连上游，直接给页面一句可操作的说明（页面据此退回本地演练）
                turn.outcome = "未配置助手"
                turn.error = DISABLED_HINT
                yield _error_then_done(DISABLED_HINT)
                return

            headers = {"accept": "text/event-stream"}
            if cfg.token:
                headers["authorization"] = f"Bearer {cfg.token}"
            body: dict[str, Any] = {"q": _question(req)}
            if req.session_id:
                body["session_id"] = req.session_id
            # 只有前端真的点名了才发：缺省让助手用它的启动配置（DSH_LLM_MODEL）
            if req.model:
                body["model"] = req.model

            pump = asyncio.create_task(_pump_upstream(queue, cfg, body, headers))
            pump.add_done_callback(_drain_pump)

            while True:
                if cfg.keepalive_s > 0:
                    try:
                        kind, event, data = await asyncio.wait_for(
                            queue.get(), timeout=cfg.keepalive_s
                        )
                    except TimeoutError:
                        # 这一段上游没东西。注释帧让浏览器和中间层不掐流；状态帧让页面能说出
                        # 「还在等、等到第几秒、正在跑第几个工具」。只有注释帧的安静期，在页面上
                        # 和断流长得一模一样——线上那条「流中断」就是这么被当成失败读出来的。
                        turn.sent_pings += 1
                        yield _PING_FRAME
                        turn.status_frames += 1
                        yield _frame({"status": _status_payload(turn, cfg.keepalive_s)})
                        continue
                else:
                    kind, event, data = await queue.get()

                if kind == "raise":
                    # 上游那边出的事（状态码 / 连不上 / 读超时）在这里重新抛出，交给下面
                    # 同一段翻译——「失败翻成人话」这件事只留一处代码。
                    raise event
                if kind == "end":
                    pump_done = True
                    turn.finished = True
                    break
                if event == "error":
                    turn.outcome = "上游报错"
                    turn.error = str(data.get("error") or "助手没有给出原因")
                    yield _error_then_done(turn.error)
                    return
                _absorb(turn, event, data)
                if event == "done":
                    # 最终答案与推过的增量应当一致；全文已经并进存档（没推增量时才算进来），
                    # 正文帧在循环外面统一补，不在这里各走一遍。
                    continue
                frame = _map_event(event, data)
                if frame is not None:
                    if turn.first_frame_ms is None:
                        turn.first_frame_ms = turn.elapsed_s() * 1000
                    turn.sent_frames += 1
                    if "text" in frame:
                        turn.text_frames += 1
                    yield _frame(frame)

            if turn.text and turn.text_frames == 0:
                # 模型只在本地产出全文（没推增量）：补一帧正文，页面就不会是空气泡。
                turn.sent_frames += 1
                turn.text_frames += 1
                yield _frame({"text": turn.answer()})
            turn.sent_frames += 1
            yield _final_frames()
        except UpstreamHTTPError as exc:
            turn.outcome = f"上游返回 {exc.status}"
            turn.error = _friendly_upstream_error(exc.status, exc.body)
            log.warning("助手返回 %s：%s", exc.status, exc.body[:200])
            yield _error_then_done(turn.error)
        except httpx.HTTPError as exc:
            # 连不上 / 读超时 / 连接被助手侧掐断：三种都翻译成能操作的一句话
            log.warning("助手转发失败：%s: %s", type(exc).__name__, exc)
            if isinstance(exc, httpx.TimeoutException):
                turn.outcome = "助手这一轮超时"
                turn.error = (
                    f"助手这一轮超时了（超过 {int(cfg.timeout_s)} 秒没有说完）。"
                    "问题拆小一点，或去聊天页点「停止」后重试。"
                )
            else:
                turn.outcome = "助手不可达"
                turn.error = f"助手服务没连上（{cfg.base} 不可达）。聊天页已退回本地演练。"
            yield _error_then_done(turn.error)
        except Exception as exc:
            turn.outcome = "转发异常"
            turn.error = f"助手转发异常：{exc}"
            log.exception("助手转发异常")
            yield _error_then_done(turn.error)
        except (GeneratorExit, asyncio.CancelledError):
            # 页面关了标签页、点了「停止」，或者浏览器把这条流掐了（Firefox 那句
            # "Error in input stream" 就是这一类）：页面那侧报「流中断」。
            turn.outcome = "客户端先挂"
            if cfg.drain_s > 0 and pump is not None and not pump_done and not pump.done():
                # 别撒手：这一轮往往还在跑，写也已经落了。陪跑到它说完（上限 drain_s 秒），
                # 把结论存进台账，页面就能「取回这一轮结果」而不是只能重问一遍。
                _spawn(_drain_after_client_gone(queue, turn, pump, cfg.drain_s))
                handed_off = True
            raise
        finally:
            if not handed_off:
                if pump is not None and not pump_done and not pump.done():
                    pump.cancel()  # 不 await：这段收尾可能正跑在一个已被取消的任务里
                # 被取消的生成器里不要 await 存档：把它丢给后台任务，收尾保持干净。
                _spawn(_persist_turn(turn))
            log.info(
                "助手转发完成：会话=%s 结果=%s 用时=%.1fs 数据帧=%d 状态帧=%d 保活帧=%d 首帧=%s 存档=%s",
                req.session_id or "（页面未给）",
                turn.outcome,
                turn.elapsed_s(),
                turn.sent_frames,
                turn.status_frames,
                turn.sent_pings,
                "未出帧" if turn.first_frame_ms is None else f"{turn.first_frame_ms:.0f}ms",
                "交给陪跑任务" if handed_off else ("完整" if turn.finished else "不完整"),
            )

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        # no-cache：会话内容不能被中间层缓存；X-Accel-Buffering 关掉 nginx 类代理的缓冲，
        # 否则「增量」会变成「最后一次性到齐」，页面就看不出助手在做什么。
        headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
    )


@router.get("/api/chat/health")
async def chat_health() -> JSONResponse:
    """助手可用性探针：页面挂载时问一次，据此决定是真助手还是本地演练。

    这里刻意不用 ``HTTPException``：仓库里大多数错误走 ``detail`` 字符串，而页面需要的是一个
    能直接渲染的 ``{"ok": false, "error": "..."}``。探针的语义是「能力有没有」，
    不是「请求错了」，所以 503 + 结构化 body 比 5xx detail 更贴。
    """
    cfg = settings()
    if not cfg.enabled:
        return JSONResponse(status_code=503, content={"ok": False, "error": DISABLED_HINT})
    headers = {"accept": "application/json"}
    if cfg.token:
        headers["authorization"] = f"Bearer {cfg.token}"
    try:
        async with _client(timeout=httpx.Timeout(4.0, connect=2.0)) as client:
            resp = await client.get(cfg.base + cfg.health_path, headers=headers)
    except httpx.HTTPError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "ok": False,
                "error": f"助手服务没连上（{cfg.base} 不可达）：{type(exc).__name__}",
            },
        )
    if resp.status_code != 200:
        return JSONResponse(
            status_code=503,
            content={"ok": False, "error": f"助手服务健康检查返回 {resp.status_code}"},
        )
    try:
        info = resp.json()
    except json.JSONDecodeError:
        return JSONResponse(status_code=503, content={"ok": False, "error": "助手健康检查返回的不是 JSON"})
    return JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "provider": info.get("provider"),
            "model": info.get("model"),
            "upstream_ok": True,
            # 助手侧的并发闸：页面据此把「再问一次」变成可理解的等待，而不是重复点击
            "max_concurrent": info.get("maxConcurrent"),
        },
    )


@router.get("/api/chat/turns")
async def chat_turns(
    session_id: str = Query(..., min_length=1, max_length=64, description="页面侧的会话 id"),
    limit: int = Query(default=10, ge=1, le=50, description="最多回几条，新的在前"),
) -> JSONResponse:
    """把这一会话已经跑完的轮次捞回来。

    为什么要有这条：浏览器掐流时中继报「客户端先挂」，但助手那一轮常常照样跑完，
    写也落了——页面上只剩一条看着像失败的「流中断」。有了台账，页面可以问「这一轮
    服务端到底跑出了什么」，而不是让用户重问一遍（重问在带写的轮次里是危险动作）。
    没配库时明确说不支持，不装作「没有历史」。
    """
    if _db is None:
        return JSONResponse(
            status_code=503,
            content={"ok": False, "error": "聊天台账没启用：编排层没有可用的库"},
        )
    try:
        async with _db.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                select session_id, question, answer, reasoning, tools, usage, model, provider,
                       outcome, error, frames, keepalives, first_frame_ms, elapsed_s, partial, created_at
                from chat_turns
                where session_id = $1
                order by created_at desc, id desc
                limit $2
                """,
                session_id,
                limit,
            )
    except Exception as exc:  # 表没建（老库没跑迁移）与库掉了要分得开，但都不该是 500 堆栈
        log.warning("读聊天台账失败：session=%s err=%s: %s", session_id, type(exc).__name__, exc)
        return JSONResponse(
            status_code=503,
            content={"ok": False, "error": f"读聊天台账失败（{type(exc).__name__}）"},
        )
    return JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "session_id": session_id,
            "turns": [
                {
                    "question": r["question"],
                    "answer": r["answer"],
                    "reasoning": r["reasoning"],
                    "tools": _json_or(r["tools"], []),
                    "usage": _json_or(r["usage"], {}),
                    "model": r["model"],
                    "provider": r["provider"],
                    "outcome": r["outcome"],
                    "error": r["error"],
                    "frames": r["frames"],
                    "keepalives": r["keepalives"],
                    "first_frame_ms": r["first_frame_ms"],
                    "elapsed_s": float(r["elapsed_s"]) if r["elapsed_s"] is not None else None,
                    "partial": r["partial"],
                    "created_at": r["created_at"].isoformat(),
                }
                for r in rows
            ],
        },
    )


def _json_or(raw: Any, fallback: Any) -> Any:
    """asyncpg 的 jsonb 回的是字符串。这里解一次，别让页面自己猜类型。"""
    if isinstance(raw, (dict, list)):
        return raw
    if not isinstance(raw, str) or raw == "":
        return fallback
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return fallback
