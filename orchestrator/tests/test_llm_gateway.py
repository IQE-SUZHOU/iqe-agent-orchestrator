"""LLM 模型网关的离线测：假上游、真路由。

这一族测试钉的是「网关到底把请求送到哪儿」，不是「模型答得好不好」：
① ``iqe-active`` 走 active 那一份；② 池内名字可以指名；③ 池外一律 400（这一层不能当跳板）；
④ 停用／没配端点的回 409；⑤ 上游 5xx/不可达/超时的状态码形状；⑥ 流式原样透传不聚合；
⑦ 任何响应里都不出现 api_key；⑧ 消费方被记账（给设置页那行用）。
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from starlette.requests import Request

from iqe_orchestrator import llm_gateway as G
from iqe_orchestrator import llm_publish as llmpub

pytestmark = pytest.mark.unit

POOL_DOC = {
    "defaults": {"base_url": "http://old.internal/v1", "model": "old-one"},
    "models": {
        "本地 Qwen": {"base_url": "http://qwen.internal/v1", "model": "qwen-max", "api_key": "sk-qwen-9f3",
                      "temperature": 0.7},
        "deepseek": {"base_url": "http://ds.internal/v1", "model": "ds-v3", "api_key": "sk-ds-1a2b"},
        "停用的那份": {"base_url": "http://off.internal/v1", "model": "off", "enabled": False},
        "没配端点的那份": {"model": ""},
    },
    "active": "deepseek",
}


@pytest.fixture()
def published(monkeypatch):
    """把「已发布某一代」这件事摆好，不碰库。"""
    monkeypatch.setattr(llmpub, "_pointer", {
        "version": "llm-0007", "sha": "abcdef1234567890", "doc": json.loads(json.dumps(POOL_DOC)),
        "published_at": "2026-12-08T10:00:00", "actor": "ops", "note": "网关测",
    })
    monkeypatch.setattr(G, "_clients_seen", G.OrderedDict())
    return llmpub._pointer


class FakeResponse:
    def __init__(self, status: int = 200, *, json_body=None, text: str = "", headers=None,
                 chunks=None) -> None:
        self.status_code = status
        self._json = json_body
        self._text = text
        self.headers = headers or {}
        self._chunks = chunks or []

    async def aread(self) -> bytes:
        return self._text.encode()

    async def aiter_raw(self):
        for c in self._chunks:
            yield c

    async def aclose(self) -> None:
        return None

    def json(self):
        if self._json is None:
            raise json.JSONDecodeError("no json", self._text.encode(), 0)
        return self._json

    @property
    def text(self) -> str:
        return self._text


class FakeClient:
    """假 httpx：把每次出口记下来，让测试能问「到底请求了哪个 URL、带了哪个 key」。"""

    def __init__(self, responder) -> None:
        self.responder = responder
        self.sent: list[dict] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def aclose(self) -> None:
        return None

    def build_request(self, method, url, json=None, headers=None, timeout=None):
        return {"method": method, "url": url, "json": json, "headers": headers or {}}

    async def send(self, request, stream=False):
        self.sent.append(request)
        return self.responder(request, stream=stream)

    async def post(self, url, json=None, headers=None):
        request = {"method": "POST", "url": url, "json": json, "headers": headers or {}}
        self.sent.append(request)
        return self.responder(request)


def _install(monkeypatch, responder):
    holder: dict = {}

    def factory(**kwargs):
        cli = FakeClient(responder)
        holder["cli"] = cli
        holder["kwargs"] = kwargs
        return cli

    monkeypatch.setattr(G, "_client", factory)
    return holder


def _req(model=None, stream=None, **extra):
    return G.GatewayChatRequest(**{"messages": [{"role": "user", "content": "hi"}],
                                   **({"model": model} if model is not None else {}),
                                   **({"stream": stream} if stream is not None else {}), **extra})


def _request(client_name: str = "dsh", peer: str = "10.0.0.9") -> Request:
    return Request({"type": "http", "method": "POST", "path": "/x", "headers":
                    [(b"x-iqe-client", client_name.encode())], "client": (peer, 4321), "query_string": b""})


# ----------------------------------------------------------------------- 路由到哪一份


def test_alias_routes_to_active_and_rewrites_model(published, monkeypatch):
    holder = _install(monkeypatch, lambda r, stream=False: FakeResponse(
        json_body={"id": "c1", "object": "chat.completion", "model": "ds-v3", "choices": []}))
    r = asyncio.run(G.gateway_chat(_request(), _req("iqe-active")))
    out = json.loads(r.body)
    sent = holder["cli"].sent[0]
    assert sent["url"] == "http://ds.internal/v1/chat/completions", "active 那份的端点"
    assert sent["json"]["model"] == "ds-v3", "上游只认它自己的模型名"
    assert sent["headers"]["authorization"] == "Bearer sk-ds-1a2b"
    assert out["model"] == "iqe-active", "回给消费方的还是它请求的那个名字"
    assert out["iqe"] == {"version": "llm-0007", "sha": "abcdef123456", "model_name": "deepseek",
                          "active": "deepseek", "upstream_host": "ds.internal"}


def test_pool_name_can_be_chosen_by_name(published, monkeypatch):
    holder = _install(monkeypatch, lambda r, stream=False: FakeResponse(
        json_body={"id": "c2", "model": "qwen-max", "choices": []}))
    out = json.loads(asyncio.run(G.gateway_chat(_request(), _req("本地 Qwen"))).body)
    sent = holder["cli"].sent[0]
    assert sent["url"] == "http://qwen.internal/v1/chat/completions"
    assert sent["json"]["model"] == "qwen-max" and sent["headers"]["authorization"] == "Bearer sk-qwen-9f3"
    assert out["iqe"]["model_name"] == "本地 Qwen"
    assert sent["json"]["temperature"] == 0.7, "调用方没写就用配置里的值"


def test_caller_supplied_params_win_over_profile(published, monkeypatch):
    holder = _install(monkeypatch, lambda r, stream=False: FakeResponse(json_body={"choices": []}))
    asyncio.run(G.gateway_chat(_request(), _req("deepseek", temperature=0.9, max_tokens=7, top_p=0.5)))
    sent = holder["cli"].sent[0]["json"]
    assert sent["temperature"] == 0.9 and sent["max_tokens"] == 7
    assert sent["top_p"] == 0.5, "网关不认识参数也要原样转出去"


def test_model_outside_pool_is_400_and_teaches_the_pool(published, monkeypatch):
    _install(monkeypatch, lambda r, stream=False: FakeResponse(json_body={}))
    r = asyncio.run(G.gateway_chat(_request(), _req("随便一个外部模型")))
    assert r.status_code == 400
    body = json.loads(r.body)
    assert "deepseek" in body["error"]["message"] and G.MODEL_ALIAS in body["error"]["message"]


def test_disabled_or_unconfigured_profile_is_409(published, monkeypatch):
    _install(monkeypatch, lambda r, stream=False: FakeResponse(json_body={}))
    assert asyncio.run(G.gateway_chat(_request(), _req("停用的那份"))).status_code == 409
    assert asyncio.run(G.gateway_chat(_request(), _req("没配端点的那份"))).status_code == 409


# ----------------------------------------------------------------------- 上游失败的样子


def test_upstream_5xx_becomes_502_with_its_status(published, monkeypatch):
    _install(monkeypatch, lambda r, stream=False: FakeResponse(500, text="上游炸了"))
    body = json.loads(asyncio.run(G.gateway_chat(_request(), _req("deepseek"))).body)
    assert body["error"]["upstream_status"] == 500 and "上游炸了" in body["error"]["message"]


def test_unreachable_upstream_is_502_and_timeout_is_504(published, monkeypatch):
    def boom(r, stream=False):
        raise httpx.ConnectError("connection refused")
    _install(monkeypatch, boom)
    assert asyncio.run(G.gateway_chat(_request(), _req("deepseek"))).status_code == 502

    def slow(r, stream=False):
        raise httpx.TimeoutException("no answer")
    _install(monkeypatch, slow)
    assert asyncio.run(G.gateway_chat(_request(), _req("deepseek"))).status_code == 504


def test_no_generation_published_is_503(monkeypatch):
    monkeypatch.setattr(llmpub, "_pointer", None)
    monkeypatch.setattr(G, "_clients_seen", G.OrderedDict())
    r = asyncio.run(G.gateway_chat(_request(), _req("iqe-active")))
    assert r.status_code == 503 and "还没发布过" in json.loads(r.body)["error"]["message"]


# ----------------------------------------------------------------------- 流式


def test_stream_is_passed_through_byte_for_byte(published, monkeypatch):
    chunks = [b": ping\n\n", b'data: {"choices":[{"delta":{"content":"\xe4\xbd\xa0"}}]}\n\n', b"data: [DONE]\n\n"]
    holder = _install(monkeypatch, lambda r, stream=False: FakeResponse(
        200, headers={"content-type": "text/event-stream"}, chunks=chunks))
    resp = asyncio.run(G.gateway_chat(_request(), _req("deepseek", stream=True)))
    assert resp.status_code == 200
    assert resp.media_type == "text/event-stream"
    got = b"".join(asyncio.run(_drain(resp)))
    assert got == b"".join(chunks), "不许聚合、不许改写"
    assert holder["cli"].sent[0]["json"]["model"] == "ds-v3"


def test_stream_upstream_error_before_body_is_plain_json(published, monkeypatch):
    _install(monkeypatch, lambda r, stream=False: FakeResponse(429, text="rate limited"))
    resp = asyncio.run(G.gateway_chat(_request(), _req("deepseek", stream=True)))
    assert resp.status_code == 502 and "429" in json.loads(resp.body)["error"]["message"]


async def _drain(resp) -> list[bytes]:
    out = []
    async for c in resp.body_iterator:
        out.append(c if isinstance(c, bytes) else c.encode())
    return out


# ----------------------------------------------------------------------- 模型列表与状态


def test_models_endpoint_lists_alias_and_pool(published):
    body = asyncio.run(G.gateway_models())
    ids = [d["id"] for d in body["data"]]
    assert ids[0] == G.MODEL_ALIAS and "本地 Qwen" in ids and "deepseek" in ids
    assert all(d["owned_by"] == "iqe:llm-0007" for d in body["data"]), "一眼看出挂在哪一代"
    assert body["iqe"]["active"] == "deepseek"


def test_status_reports_pool_upstreams_and_consumers(published):
    st = asyncio.run(G.gateway_status())
    assert st["version"] == "llm-0007" and st["alias"] == G.MODEL_ALIAS
    hosts = {u["host"] for u in st["upstreams"]}
    assert hosts == {"qwen.internal", "ds.internal", "off.internal", ""}, "只露 host:port，不露路径与 key"
    assert next(u for u in st["upstreams"] if u["name"] == "deepseek")["active"] is True

    asyncio.run(G.gateway_chat(_request(client_name="dsh", peer="10.0.0.9"), _req("deepseek")))
    st2 = asyncio.run(G.gateway_status())
    assert st2["consumers"][0]["client"] == "dsh" and st2["consumers"][0]["version"] == "llm-0007"
    assert st2["consumers"][0]["model"] == "deepseek"


def test_no_response_ever_carries_the_key(published, monkeypatch):
    _install(monkeypatch, lambda r, stream=False: FakeResponse(json_body={"choices": [], "model": "ds-v3"}))
    for coro in (G.gateway_chat(_request(), _req("deepseek")), G.gateway_models(), G.gateway_status()):
        r = asyncio.run(coro)
        blob = json.dumps(json.loads(r.body)) if hasattr(r, "body") else json.dumps(r)
        assert "sk-ds-1a2b" not in blob and "sk-qwen-9f3" not in blob


def test_upstream_url_gets_v1_when_base_has_no_path():
    assert G.upstream_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434/v1/chat/completions"
    assert G.upstream_url("http://h:8091/v1/") == "http://h:8091/v1/chat/completions"
