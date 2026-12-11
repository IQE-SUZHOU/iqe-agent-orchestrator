"""LLM 模型网关：把 IQE 已发布的那一代模型配置，变成一个可以直接当 provider 用的 OpenAI 兼容端点。

为什么要有这一层
----------------
IQE 的模型配置（模型池 ``models`` + 默认那一份 ``active``）已经是后端的真源，但 **DSH 用不上它**：
DSH 的 provider 与模型列表写在 ``cordis.patch.yml``/``settings.yaml`` 里，是启动期装配的。
本机实测（2026-12-08）：改 profile 的 ``cordis.patch.yml``（克隆一路 provider 并把
``agent-default-model.provider`` 指过去）**不会自动热生效**——90 秒内 ``/health`` 的 provider 不变、
进程不变。DSH 侧真正能运行时换 provider 的通道只有它 GUI 那条 volatile 写
（``loader/volatile-update`` → ``llm-pi-ai`` 的 ``registration.replace(routes)``），
外部程序去驱动那条 WS RPC 又得握手与鉴权，成本高且与「IQE 是配置真源」的定位重复。

所以把方向反过来：**DSH 侧的 provider 定义保持不变**（一路 ``iqe-llm``、一个模型名 ``iqe-active``），
「这次到底用哪份模型」由本模块在每个请求上现读现路由。于是 IQE 设置页点「发布」之后，
DSH 的下一次请求就走新模型——免重启、免改文件、免 RPC，这就是这套设计要的「热加载」。

设计定稿见 ``docs/design/llm-config-dsh-gateway.md``。

三条口径
--------
* **只认池内名字**：``model`` 取 ``iqe-active`` 或 ``models`` 里的某个名字，池外一律 400。
  否则这一层就变成任意 URL 跳板（SSRF），而它恰好是唯一一个「服务端自己发请求」的出口。
* **api_key 只进不出**：密钥只出现在 IQE→上游的请求头里；本模块的任何响应、任何日志都不含它。
  状态端点里上游只露 ``host:port``。
* **流式不缓冲**：``stream=true`` 时上游的 SSE 字节原样透传，不聚合、不压缩、不改写
  （聊天页的增量渲染依赖这条，和 ``/api/chat`` 同一套理由）。非流式才改写响应，
  把 ``model`` 回填成 IQE 这一侧的名字并附 ``iqe`` 段，方便「到底走了哪一代」一眼可见。
"""

from __future__ import annotations

import json
import logging
import time
from collections import OrderedDict
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from . import llm_publish as llmpub
from .common import llm_config as llmc

log = logging.getLogger("iqe.llm_gateway")

router = APIRouter(tags=["llm-gateway"])

#: DSH（以及任何消费方）在 provider 里写死的模型名：它永远存在，永远指向当前 active 那一份。
#: 有了这个常量，消费方就不需要知道池里有几份模型。
MODEL_ALIAS = "iqe-active"

#: 消费方自报家门用的请求头（DSH 的 provider headers 里写死 `X-IQE-Client: dsh`）。
CLIENT_HEADER = "x-iqe-client"

#: 内存里保留多少个消费方记录。落库版本（llm_consumers 表）是 P1，这里先保证「看得见」。
CONSUMER_KEEP = 32

_clients_seen: OrderedDict[str, dict[str, Any]] = OrderedDict()


class GatewayError(Exception):
    """网关这一层能自己判定的失败（没发布过、模型不在池里、那份被停用、端点没配全）。"""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _client(**kwargs: Any) -> httpx.AsyncClient:
    """测试接缝：单测换掉它就能假扮上游。"""
    return httpx.AsyncClient(**kwargs)


# --------------------------------------------------------------------------- 读当前那一代


def current_doc() -> tuple[dict[str, Any], dict[str, Any]]:
    """当前 published 的那份文档，以及它的指针（version/sha/…）。

    一代都没发布过时抛 :class:`GatewayError`（503）——网关没有任何「兜底模型」可以兜：
    悄悄回退到某个硬编码端点，等于让设置页显示的东西和实际用的东西不是一回事。
    """
    ptr = llmpub.current()
    if not ptr or not ptr.get("doc"):
        raise GatewayError(503, "还没发布过任何一代 LLM 配置：网关没有可路由的模型")
    return ptr["doc"], ptr


def effective_defaults(doc: dict[str, Any]) -> dict[str, Any]:
    """老配置（没有模型池）的生效形状：出厂默认 ⊕ ``defaults``。"""
    eff = dict(llmc.PROFILE_DEFAULTS)
    eff.update(doc.get("defaults") or {})
    return eff


def resolve_target(doc: dict[str, Any], wanted: str | None) -> tuple[str, dict[str, Any]]:
    """把请求里的 ``model`` 解析成 (这份在池里的名字, 生效形状)。

    ``iqe-active``／空 → 用 active 那一份；没有模型池的老配置 → 用 ``defaults``。
    其余只认池内名字（原样匹配，池里允许中文与空格）。
    """
    active = llmc.active_model(doc)
    name = (wanted or "").strip() or MODEL_ALIAS

    if name == MODEL_ALIAS:
        if active:
            eff = llmc.resolve_model(doc, active)
            if eff is None:  # validate_doc 不许 active 指空，真到了这里说明库里躺着坏数据
                raise GatewayError(503, f"active={active!r} 在 models 里找不到：这一代数据是坏的")
            return active, eff
        return MODEL_ALIAS, effective_defaults(doc)

    eff = llmc.resolve_model(doc, name)
    if eff is None:
        pool = "、".join(llmc.model_names(doc)) or "（这一代没有模型池，只有 defaults）"
        raise GatewayError(400, f"model={name!r} 不在模型池里。可写 {MODEL_ALIAS}（默认那一份）或：{pool}")
    return name, eff


def upstream_url(base_url: str) -> str:
    """把配置里的 ``base_url`` 拼成真正的 chat/completions 地址。

    口径：``base_url`` 应当已经带上版本段（``http://host:port/v1``）。没带版本段的常见写法
    （``http://host:11434`` 这种 ollama 根地址）我们补 ``/v1``——ollama 的 OpenAI 兼容口就在那儿。
    """
    base = (base_url or "").strip().rstrip("/")
    path = urlsplit(base).path.strip("/")
    if not path:
        base = f"{base}/v1"
    return f"{base}/chat/completions"


# --------------------------------------------------------------------------- 消费方记账


def _note_client(request: Request, *, version: str, name: str) -> None:
    """记一笔「谁在什么时候走了哪一代」，给状态端点与设置页那行用。

    只存自报的客户端名 + 来源 host + 世代/模型名 + 时间戳，**不存请求内容、不存密钥**。
    """
    who = (request.headers.get(CLIENT_HEADER) or "").strip() or "anonymous"
    peer = request.client.host if request.client else "?"
    key = f"{who}@{peer}"
    rec = {
        "client": who,
        "peer": peer,
        "version": version,
        "model": name,
        "seen_at": time.time(),
        "hits": (_clients_seen.get(key) or {}).get("hits", 0) + 1,
    }
    _clients_seen[key] = rec
    _clients_seen.move_to_end(key)
    while len(_clients_seen) > CONSUMER_KEEP:
        _clients_seen.popitem(last=False)


def consumers() -> list[dict[str, Any]]:
    """最近用过网关的消费方（新→旧）。"""
    return [dict(v, seen_iso=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(v["seen_at"])))
            for v in reversed(_clients_seen.values())]


# --------------------------------------------------------------------------- 端点


# response_model=None：这两个端点可能回 JSON 也可能回 StreamingResponse，
# 让 FastAPI 从返回注解去推响应模型会直接报错（Union[Response, dict] 不是合法的 pydantic 字段）。
@router.get("/api/llm/gateway/v1/models", response_model=None)
async def gateway_models() -> dict[str, Any] | JSONResponse:
    """OpenAI 的模型列表形状：固定 ``iqe-active``，再加池内名字。

    ``owned_by`` 写成 ``iqe:<version>``——消费方只看这一个字段就知道自己现在挂在哪一代上。
    """
    try:
        doc, ptr = current_doc()
    except GatewayError as exc:
        return JSONResponse({"error": {"message": exc.message, "type": "iqe_gateway"}}, status_code=exc.status)
    names = llmc.model_names(doc)
    active = llmc.active_model(doc)
    data = [{"id": MODEL_ALIAS, "object": "model", "created": 0, "owned_by": f"iqe:{ptr['version']}"}]
    for n in names:
        data.append({"id": n, "object": "model", "created": 0, "owned_by": f"iqe:{ptr['version']}"})
    return {"object": "list", "data": data, "iqe": {"version": ptr["version"], "sha": ptr["sha"][:12],
            "active": active, "pool": names}}


class GatewayChatRequest(BaseModel):
    """OpenAI 兼容请求体。``extra="allow"``：网关不认识参数就原样转给上游，别替上游挑食。"""

    model: str | None = None
    messages: list[dict[str, Any]] = []
    stream: bool | None = None

    model_config = {"extra": "allow"}


@router.post("/api/llm/gateway/v1/chat/completions", response_model=None)
async def gateway_chat(request: Request, body: GatewayChatRequest):
    """按当前那一代路由一次补全。失败一律是明确的 JSON，绝不回「看起来像模型说的」内容。"""
    try:
        doc, ptr = current_doc()
    except GatewayError as exc:
        return JSONResponse({"error": {"message": exc.message, "type": "iqe_gateway"}}, status_code=exc.status)
    _note_client(request, version=str(ptr["version"]), name=str(body.model or MODEL_ALIAS))
    try:
        name, eff = resolve_target(doc, body.model)
    except GatewayError as exc:
        return JSONResponse({"error": {"message": exc.message, "type": "iqe_gateway"}}, status_code=exc.status)

    if not eff.get("enabled"):
        return JSONResponse({"error": {"message": f"模型「{name}」被停用了（enabled=false）",
                                       "type": "iqe_gateway"}}, status_code=409)
    if not str(eff.get("base_url") or "").strip() or not str(eff.get("model") or "").strip():
        return JSONResponse({"error": {"message": f"模型「{name}」的 base_url 或 model 是空的，没法路由",
                                       "type": "iqe_gateway"}}, status_code=409)

    url = upstream_url(str(eff["base_url"]))
    headers = {"content-type": "application/json"}
    if str(eff.get("api_key") or "").strip():
        headers["authorization"] = f"Bearer {str(eff['api_key']).strip()}"

    payload: dict[str, Any] = dict(body.model_dump(exclude_none=True))
    payload["model"] = str(eff["model"])  # 上游只认它自己那份模型名
    # 调用方没指定的参数才用配置里的值：显式写了的以调用方为准
    payload.setdefault("temperature", eff.get("temperature"))
    payload.setdefault("max_tokens", eff.get("max_tokens"))
    timeout = float(eff.get("timeout_s") or 30.0)
    stream = bool(body.stream)
    # 每次路由都记一行：这套设计的代价就是「DSH 侧看不见模型换了没有」，
    # 所以「这一代到底被谁用了」必须在服务端可见。日志里同样没有密钥。
    log.info("模型网关：%s → %s（%s，host=%s，stream=%s）",
             body.model or MODEL_ALIAS, name, ptr["version"], urlsplit(url).netloc, stream)

    if stream:
        return await _stream_forward(url, payload, headers, timeout, name=name, version=str(ptr["version"]))

    try:
        async with _client(timeout=timeout) as cli:
            r = await cli.post(url, json=payload, headers=headers)
    except httpx.TimeoutException:
        host = urlsplit(url).netloc
        return JSONResponse({"error": {"message": f"上游 {host} 在 {timeout:.0f} 秒内没答完",
                                       "type": "upstream_timeout"}}, status_code=504)
    except httpx.HTTPError as exc:
        host = urlsplit(url).netloc
        log.warning("模型网关：上游 %s 不可达（model=%s version=%s）：%s", host, name, ptr["version"], exc)
        return JSONResponse({"error": {"message": f"上游 {host} 不可达：{exc}", "type": "upstream_unreachable"}},
                            status_code=502)

    if r.status_code >= 400:
        # 上游的错误原样转出去（含它的 status），但只截 400 字：上游常把整段 prompt 回显进错误里
        return JSONResponse({"error": {"message": f"上游 {r.status_code}：{_trim(r.text)}",
                                       "type": "upstream_error",
                                       "upstream_status": r.status_code}}, status_code=502)

    try:
        data = r.json()
    except (json.JSONDecodeError, ValueError):
        return JSONResponse({"error": {"message": f"上游返回的不是 JSON：{_trim(r.text)}",
                                       "type": "upstream_bad_json"}}, status_code=502)

    # 回填成消费方请求的那个名字（它不该看到上游模型名在中间被换掉），走了哪一份写在 ``iqe`` 里
    if isinstance(data, dict):
        data["model"] = (body.model or "").strip() or MODEL_ALIAS
        data["iqe"] = {"version": ptr["version"], "sha": str(ptr["sha"])[:12], "model_name": name,
                       "active": llmc.active_model(doc), "upstream_host": urlsplit(url).netloc}
    return JSONResponse(data, status_code=r.status_code)


async def _stream_forward(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float,
                          *, name: str, version: str):
    """转一条上游流。连接失败在**开流之前**判定，所以页面拿到的是干净 502/504，而不是一半的流。

    ``httpx`` 的 client 生命周期必须跟着流走：在 ``async with`` 里返回 ``StreamingResponse``
    会在流被消费之前就把连接关掉，表现为「响应到一半断掉」——所以这里显式地由生成器负责关闭。
    """
    cli = _client(timeout=timeout)
    try:
        req = cli.build_request("POST", url, json=payload, headers=headers, timeout=httpx.Timeout(timeout))
        upstream = await cli.send(req, stream=True)
    except httpx.TimeoutException:
        await cli.aclose()
        return JSONResponse({"error": {"message": f"上游在 {timeout:.0f} 秒内没接请求",
                                       "type": "upstream_timeout"}}, status_code=504)
    except httpx.HTTPError as exc:
        await cli.aclose()
        log.warning("模型网关：上游不可达（model=%s version=%s）：%s", name, version, exc)
        return JSONResponse({"error": {"message": f"上游不可达：{exc}", "type": "upstream_unreachable"}},
                            status_code=502)

    if upstream.status_code >= 400:
        detail = (await upstream.aread()).decode("utf-8", "replace")[:400]
        await upstream.aclose()
        await cli.aclose()
        return JSONResponse({"error": {"message": f"上游 {upstream.status_code}：{detail}",
                                       "type": "upstream_error",
                                       "upstream_status": upstream.status_code}}, status_code=502)

    async def forward():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        except httpx.HTTPError as exc:  # 流到一半断：能做的只有记一条，剩下的交给消费方重试
            log.warning("模型网关：流式转发中断（model=%s version=%s）：%s", name, version, exc)
        finally:
            await upstream.aclose()
            await cli.aclose()

    return StreamingResponse(forward(), status_code=upstream.status_code,
                             media_type=upstream.headers.get("content-type") or "text/event-stream")


@router.get("/api/llm/gateway/status")
async def gateway_status() -> dict[str, Any]:
    """网关自述：现在挂在哪一代、池里有几份、默认是哪份、谁在用。排障与设置页共用。"""
    try:
        doc, ptr = current_doc()
    except GatewayError:
        return {"ok": False, "published": False, "reason": "还没发布过任何一代 LLM 配置",
                "consumers": consumers()}
    names = llmc.model_names(doc)
    active = llmc.active_model(doc)
    upstreams = []
    for n in names:
        eff = llmc.resolve_model(doc, n) or {}
        base = str(eff.get("base_url") or "").strip()
        upstreams.append({"name": n, "enabled": bool(eff.get("enabled")), "active": n == active,
                          "model": str(eff.get("model") or ""),
                          # 只露 host:port：路径与密钥都不属于「状态」这件事
                          "host": urlsplit(base).netloc or (base and "（base_url 不是 http 地址）") or ""})
    return {"ok": True, "published": True, "version": ptr["version"], "sha": str(ptr["sha"])[:12],
            "published_at": ptr.get("published_at"), "actor": ptr.get("actor"),
            "alias": MODEL_ALIAS, "active": active, "pool": names, "upstreams": upstreams,
            "consumers": consumers()}


def _trim(text: str, limit: int = 400) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else f"{text[:limit]}…"
