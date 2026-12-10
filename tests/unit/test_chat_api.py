"""聊天转发这一路的接缝测试：上游助手服务全部用假 transport 演出来。

为什么要这么费事地把「助手」换成假的：``POST /api/chat`` 的价值全在**翻译**上——
上游的一套事件（meta/delta/reasoning/tool/usage/done/error）翻成页面认识的帧，
上游出事（401/429/500/连不上/超时/半路断流）翻成人话。真起一个助手来测，
一是慢（一轮几十秒），二是那些故障场景根本造不出来。所以这里把助手侧的每种行为
都写成 handler，钉成断言。

顺带钉死四件容易随改动漂掉的事：
1) **凭据只在服务端**：token 只出现在我们发出的请求头上，绝不出现在回给页面的任何一帧里；
2) **没配助手要看得见**：不能 500、不能挂住，必须给页面一句能操作的说明；
3) **失败在流里说**：上游怎么坏，HTTP 状态码都是 200，坏消息在帧里。
4) **安静要有证据、断流要留痕迹**：上游一段没东西时中继补 ``: ping`` 注释帧（且不混进数据帧），
   每一轮结束时留下一行完成记账——包括「客户端先挂」这一条以前完全静默的情形。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from iqe_orchestrator import chat_api

pytestmark = pytest.mark.unit

BASE = "http://assistant:3401"


# --------------------------------------------------------------------------- 假助手
class _ChunkStream(httpx.AsyncByteStream):
    """按块吐字节：SSE 的「一段一段到」必须靠真异步流来演，不能一次性给完整 body。"""

    def __init__(self, chunks: list[bytes], fail_after: int | None = None, error: Exception | None = None) -> None:
        self._chunks = chunks
        self._fail_after = fail_after
        self._error = error

    async def __aiter__(self):
        for i, chunk in enumerate(self._chunks):
            if self._fail_after is not None and i >= self._fail_after and self._error is not None:
                raise self._error
            yield chunk


def _ev(event: str, payload: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


def _upstream(*frames: bytes, **kw: Any) -> httpx.Response:
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream; charset=utf-8"},
        stream=_ChunkStream(list(frames), **kw),
    )


def _handler_of(frames: list[bytes], **kw: Any):
    def handler(request: httpx.Request) -> httpx.Response:
        handler.requests.append(request)  # type: ignore[attr-defined]
        return _upstream(*frames, **kw)

    handler.requests = []  # type: ignore[attr-defined]
    return handler


def _make_client(
    monkeypatch,
    handler: Any = None,
    *,
    base: str | None = BASE,
    token: str = "svc-token-1",
    **env: str,
) -> TestClient:
    """起一个只挂 chat 路由的最小 app，并把助手侧换成假 transport。"""
    monkeypatch.setenv("DSH_TOKEN", token)
    if base is None:
        monkeypatch.delenv("DSH_BASE", raising=False)
    else:
        monkeypatch.setenv("DSH_BASE", base)
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    real = httpx.AsyncClient

    def factory(**kwargs: Any) -> httpx.AsyncClient:
        # 只换 transport，其余参数（尤其是超时）保持原样：超时行为本身也要被测到
        kwargs["transport"] = httpx.MockTransport(handler if handler is not None else _handler_of([]))
        return real(**kwargs)

    monkeypatch.setattr(chat_api, "_client", factory)
    app = FastAPI()
    app.include_router(chat_api.router)
    return TestClient(app)


def _frames(body: str) -> list[Any]:
    """把 SSE 响应解成载荷列表；``[DONE]`` 记成字符串，方便断言收尾。"""
    out: list[Any] = []
    for line in body.splitlines():
        if not line.startswith("data:"):
            continue
        raw = line[len("data:") :].strip()
        if raw == "[DONE]":
            out.append("[DONE]")
        elif raw:
            out.append(json.loads(raw))
    return out


# --------------------------------------------------------------------------- 正常一轮
def test_一轮对话按上游事件顺序翻成页面帧(monkeypatch) -> None:
    handler = _handler_of(
        [
            _ev("meta", {"session_id": "s1", "provider": "local", "model": "qwen-x", "new_session": True}),
            b": ping\n\n",  # 心跳：不该产生帧
            _ev("delta", {"text": "今天跑了 "}),
            _ev("tool", {"name": "web_fetch"}),
            _ev("delta", {"text": "12 条"}),
            _ev("reasoning", {"text": "先取 totals"}),
            _ev("usage", {"inputTokens": 900, "outputTokens": 42, "totalTokens": 942, "cacheReadTokens": 300}),
            _ev("done", {"answer": "今天跑了 12 条", "session_id": "s1", "turns": 2, "elapsed_ms": 8000}),
        ]
    )
    client = _make_client(monkeypatch, handler)
    r = client.post("/api/chat", json={"session_id": "s1", "message": "今天跑了多少条"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache"
    frames = _frames(r.text)
    kinds = [next(iter(f)) if isinstance(f, dict) else f for f in frames]
    assert kinds == ["meta", "text", "trace", "text", "reasoning", "usage", "done", "[DONE]"]
    trace = frames[2]["trace"]
    assert trace["kind"] == "tool" and trace["name"] == "web_fetch"
    assert isinstance(trace["at"], int) and trace["at"] > 1_700_000_000
    assert frames[5]["usage"] == {"input_tokens": 900, "output_tokens": 42, "total_tokens": 942, "cached_tokens": 300}
    # 上游驼峰不许漏到前端
    assert "inputTokens" not in r.text


def test_正文增量一个字节都不许丢(monkeypatch) -> None:
    pieces = ["Jenkins 今", "天有 ", "7 条", "失败"]
    handler = _handler_of([_ev("delta", {"text": p}) for p in pieces] + [_ev("done", {"answer": "".join(pieces)})])
    client = _make_client(monkeypatch, handler)
    r = client.post("/api/chat", json={"message": "有什么失败"})
    text = "".join(f["text"] for f in _frames(r.text) if isinstance(f, dict) and "text" in f)
    assert text == "".join(pieces)


def test_上游只给全文不推增量时补一帧正文(monkeypatch) -> None:
    """模型有时只在本地产出全文（没有 token 级增量）。不补这一帧，页面就是一个空气泡。"""
    handler = _handler_of([_ev("meta", {"session_id": "s"}), _ev("done", {"answer": "只有全文"})])
    client = _make_client(monkeypatch, handler)
    frames = _frames(client.post("/api/chat", json={"message": "讲一下"}).text)
    assert {"text": "只有全文"} in frames


def test_上游不发_event_行时按正文兜住(monkeypatch) -> None:
    """SSE 规范里没写 event: 的帧默认事件名是 message。我们的上游偶尔这么发（一次性接口）。"""
    raw = json.dumps({"text": "兜住的正文"}, ensure_ascii=False).encode() + b"\n\n"
    handler = _handler_of([raw, _ev("done", {"answer": "兜住的正文"})])
    client = _make_client(monkeypatch, handler)
    frames = _frames(client.post("/api/chat", json={"message": "x"}).text)
    assert {"text": "兜住的正文"} in frames


def test_不认识的事件宁可不发也不猜(monkeypatch) -> None:
    handler = _handler_of([_ev("plan_revision", {"steps": 9}), _ev("delta", {"text": "答案"}), _ev("done", {})])
    client = _make_client(monkeypatch, handler)
    frames = _frames(client.post("/api/chat", json={"message": "x"}).text)
    flat = json.dumps(frames, ensure_ascii=False)
    assert "plan_revision" not in flat and "steps" not in flat
    assert {"text": "答案"} in frames


# --------------------------------------------------------------------------- 凭据与请求形状
def test_token只出现在我们发出的请求头上(monkeypatch) -> None:
    handler = _handler_of([_ev("delta", {"text": "ok"}), _ev("done", {"answer": "ok"})])
    client = _make_client(monkeypatch, handler, token="super-secret-token")
    r = client.post("/api/chat", json={"session_id": "s9", "message": "你好"})
    sent = handler.requests[0]  # type: ignore[attr-defined]
    assert sent.headers["authorization"] == "Bearer super-secret-token"
    assert sent.url.path == "/ask/stream"
    assert "super-secret-token" not in r.text  # 回给页面的每一帧都不许带
    assert json.loads(sent.content)["session_id"] == "s9"


def test_没有配置token时不发authorization头(monkeypatch) -> None:
    handler = _handler_of([_ev("done", {"answer": "ok"})])
    client = _make_client(monkeypatch, handler, token="")
    client.post("/api/chat", json={"message": "你好"})
    assert "authorization" not in handler.requests[0].headers  # type: ignore[attr-defined]


def test_路径与超时可由环境变量改(monkeypatch) -> None:
    handler = _handler_of([_ev("done", {"answer": "ok"})])
    client = _make_client(monkeypatch, handler, DSH_CHAT_PATH="/v1/ask/stream", DSH_TIMEOUT_S="12")
    client.post("/api/chat", json={"message": "你好"})
    assert handler.requests[0].url.path == "/v1/ask/stream"  # type: ignore[attr-defined]


def test_绑定任务的会话把上下文拼进问题(monkeypatch) -> None:
    handler = _handler_of([_ev("done", {"answer": "ok"})])
    client = _make_client(monkeypatch, handler)
    client.post("/api/chat", json={"message": "这条卡在哪", "subtask_id": "task_abc123_deadbeef0000_0"})
    q = json.loads(handler.requests[0].content)["q"]  # type: ignore[attr-defined]
    assert q.startswith("这条卡在哪")
    assert "task_abc123_deadbeef0000_0" in q


def test_不传session_id时不替页面编一个(monkeypatch) -> None:
    """会话 id 是助手的概念：它自己造并在 meta 帧里回给我们。我们凭空造一个只会让两边对不上。"""
    handler = _handler_of([_ev("meta", {"session_id": "gen-by-dsh"}), _ev("done", {"answer": "ok"})])
    client = _make_client(monkeypatch, handler)
    client.post("/api/chat", json={"message": "你好"})
    body = json.loads(handler.requests[0].content)  # type: ignore[attr-defined]
    assert "session_id" not in body
    assert body["q"] == "你好"


# --------------------------------------------------------------------------- 请求校验
@pytest.mark.parametrize(
    "payload",
    [
        {"message": ""},  # 空问题
        {"message": "x" * 4001},  # 超长：粘日志进聊天框
        {},  # 没问题
        {"message": "你好", "extra_field": 1},  # 多给的字段要走契约文档，不许被吞
        {"message": "你好", "session_id": "s" * 65},
    ],
)
def test_畸形请求在进助手之前就被拦下(monkeypatch, payload: dict[str, Any]) -> None:
    handler = _handler_of([_ev("done", {"answer": "ok"})])
    client = _make_client(monkeypatch, handler)
    assert client.post("/api/chat", json=payload).status_code == 422
    assert handler.requests == []  # type: ignore[attr-defined]


def test_助手侧只收q与session_id两个键(monkeypatch) -> None:
    """我们不把页面的字段原样透传：subtask_id 进正文，别的都不给。给多了上游只会忽略，
    留着一个没人负责的字段比不给更容易日后出错。

    唯一例外是 `model`：它不是页面自己的字段，是助手侧 /ask 契约里的键（见 openHarness
    profiles/webfetch-webapi/web-integration.mjs），只有用户真点名了才发——见下一条。"""
    handler = _handler_of([_ev("done", {"answer": "ok"})])
    client = _make_client(monkeypatch, handler)
    client.post("/api/chat", json={"message": "你好", "session_id": "s1", "subtask_id": "task_x_y_0"})
    assert set(json.loads(handler.requests[0].content)) == {"q", "session_id"}  # type: ignore[attr-defined]


def test_点名模型时才多带一个model键且原样送(monkeypatch) -> None:
    """点名 = 用户在聊天页选了模型池里的某一份。三件事要钉住：
    1. 不点名就不发这个键（老助手 / 助手用自己的启动配置，都不该被我们替它写死）；
    2. 名字**原样**送：模型池的键允许中文与空格，网关与助手目录用的就是这些键，
       在这里"规范化"一次就等于把能用的名字改成不能用；
    3. 送出去的是 `model`，不是 `provider` 或别的别名。"""
    frames = [_ev("meta", {"session_id": "s1", "provider": "iqe-llm", "model": "本机 Qwen（低温）"}), _ev("done", {"answer": "ok"})]
    handler = _handler_of(frames)
    client = _make_client(monkeypatch, handler)

    r = client.post("/api/chat", json={"message": "你好", "session_id": "s1", "model": "本机 Qwen（低温）"})
    assert r.status_code == 200
    sent = json.loads(handler.requests[0].content)  # type: ignore[attr-defined]
    assert set(sent) == {"q", "session_id", "model"}
    assert sent["model"] == "本机 Qwen（低温）"
    # 助手回给我们的 meta 里那份模型，原样翻给页面（页面据此确认"用的真是我选的那份"）
    assert _frames(r.text)[0]["meta"]["model"] == "本机 Qwen（低温）"

    # 不点名：同一个客户端再发一轮，上游不该看到 model
    handler2 = _handler_of([_ev("done", {"answer": "ok"})])
    client2 = _make_client(monkeypatch, handler2)
    client2.post("/api/chat", json={"message": "再来一轮", "session_id": "s1"})
    assert "model" not in json.loads(handler2.requests[0].content)  # type: ignore[attr-defined]


def test_model传null等价于不指定(monkeypatch) -> None:
    """前端"跟随默认"那一项存的就是 null：到 wire 上必须等于"不发这个键"，
    不能让助手收到一个空模型名去建会话。"""
    handler = _handler_of([_ev("done", {"answer": "ok"})])
    client = _make_client(monkeypatch, handler)
    client.post("/api/chat", json={"message": "你好", "session_id": "s1", "model": None})
    assert "model" not in json.loads(handler.requests[0].content)  # type: ignore[attr-defined]


def test_模型名过长直接422不送助手(monkeypatch) -> None:
    """池里的键是人在设置页手打的。超长名字必然不在助手目录里，与其让助手回一句
    「助手没有声明模型〈200 个字符〉」，不如在门口就拦掉（和 message 超 4000 同一处理）。"""
    handler = _handler_of([_ev("done", {"answer": "ok"})])
    client = _make_client(monkeypatch, handler)
    r = client.post("/api/chat", json={"message": "你好", "model": "x" * 129})
    assert r.status_code == 422
    assert handler.requests == []  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- 上游出事
@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, '{"ok":false,"error":"unauthorized"}', "不接受凭据"),
        (429, '{"ok":false,"error":"并发已满"}', "单路并发"),
        (404, '{"detail":"Not Found"}', "ask/stream"),
        (500, "boom from assistant", "助手服务返回 500"),
    ],
)
def test_上游状态码翻成人话且仍在流里(monkeypatch, status: int, body: str, expected: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text=body)

    client = _make_client(monkeypatch, handler)
    r = client.post("/api/chat", json={"message": "你好"})
    assert r.status_code == 200  # 关键：不是 5xx，页面才能把气泡落成一条可读错误
    frames = _frames(r.text)
    assert frames[-1] == "[DONE]" and frames[-2] == {"done": True}
    assert expected in frames[0]["error"]


def test_助手半路断流时已收到的正文保留(monkeypatch) -> None:
    """真实场景：助手进程被重启 / 模型 OOM。已经推出去的正文不该跟着一起消失。"""
    frames = [_ev("delta", {"text": "已经说了一半"}), _ev("delta", {"text": "还要继续"})]
    handler = _handler_of(frames, fail_after=1, error=httpx.ReadError("connection closed"))
    client = _make_client(monkeypatch, handler)
    got = _frames(client.post("/api/chat", json={"message": "讲长一点"}).text)
    assert {"text": "已经说了一半"} in got
    assert any(isinstance(f, dict) and "error" in f for f in got)
    assert got[-1] == "[DONE]"


def test_读超时给的是能操作的建议而不是异常(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timeout")

    client = _make_client(monkeypatch, handler, DSH_TIMEOUT_S="300")
    got = _frames(client.post("/api/chat", json={"message": "你好"}).text)
    err = got[0]["error"]
    assert "超时" in err and "300" in err and "停止" in err


def test_连不上时明说退回本地演练(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client = _make_client(monkeypatch, handler)
    got = _frames(client.post("/api/chat", json={"message": "你好"}).text)
    assert "没连上" in got[0]["error"] and "本地演练" in got[0]["error"] and BASE in got[0]["error"]


def test_上游自己报的错原样转达(monkeypatch) -> None:
    handler = _handler_of([_ev("error", {"error": "等待模型完成超时（300000ms）"})])
    client = _make_client(monkeypatch, handler)
    got = _frames(client.post("/api/chat", json={"message": "你好"}).text)
    assert got[0]["error"] == "等待模型完成超时（300000ms）"
    assert got[1] == {"done": True} and got[2] == "[DONE]"


# --------------------------------------------------------------------------- 没配助手
def test_没配助手时问答也是一句说明不是报错(monkeypatch) -> None:
    client = _make_client(monkeypatch, base=None)
    r = client.post("/api/chat", json={"message": "你好"})
    assert r.status_code == 200
    got = _frames(r.text)
    assert "助手未启用" in got[0]["error"] and "DSH_BASE" in got[0]["error"]
    assert got[-1] == "[DONE]"


def test_没配助手时探针回答503且带结构化原因(monkeypatch) -> None:
    client = _make_client(monkeypatch, base=None)
    r = client.get("/api/chat/health")
    assert r.status_code == 503
    assert r.json() == {"ok": False, "error": chat_api.DISABLED_HINT}


# --------------------------------------------------------------------------- 健康探针
def test_探针把助手身份转成页面要读的键(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/health"
        return httpx.Response(
            200,
            json={
                "ok": True,
                "provider": "local-jsd-flash-next",
                "model": "qwen3.8-flash-next-iq3_xxs",
                "maxConcurrent": 1,
                "sessions": 3,
            },
        )

    client = _make_client(monkeypatch, handler)
    r = client.get("/api/chat/health")
    assert r.status_code == 200
    assert r.json() == {
        "ok": True,
        "provider": "local-jsd-flash-next",
        "model": "qwen3.8-flash-next-iq3_xxs",
        "upstream_ok": True,
        "max_concurrent": 1,
    }


@pytest.mark.parametrize("status", [500, 503])
def test_探针在助手不健康时也给可读原因(monkeypatch, status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="not ready")

    client = _make_client(monkeypatch, handler)
    r = client.get("/api/chat/health")
    assert r.status_code == 503
    assert "健康检查返回" in r.json()["error"] and r.json()["ok"] is False


def test_探针连不上时不抛异常(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client = _make_client(monkeypatch, handler)
    r = client.get("/api/chat/health")
    assert r.status_code == 503 and "没连上" in r.json()["error"]


def test_探针不泄漏token(monkeypatch) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization", ""))
        return httpx.Response(200, json={"ok": True, "provider": "p", "model": "m"})

    client = _make_client(monkeypatch, handler, token="probe-secret")
    r = client.get("/api/chat/health")
    assert seen == ["Bearer probe-secret"]
    assert "probe-secret" not in r.text


# --------------------------------------------------------------------------- 与 SPA 托管的边界
def test_聊天接口不会被SPA壳接管(monkeypatch, tmp_path) -> None:
    """``/api/*`` 必须在 SPA 回落之前注册：否则聊天页拿到的是一段 HTML，
    前端解析 JSON 失败，页面只显示「未知错误」，看不出根因。
    这条测试专门盯注册顺序（app.py 里 include_router 必须早于 mount_web_ui）。
    """
    from iqe_orchestrator.web import mount_web_ui

    (tmp_path / "index.html").write_text('<!doctype html><div id="app"></div>', encoding="utf-8")
    monkeypatch.setenv("IQE_WEB_DIST", str(tmp_path))

    app = FastAPI()
    app.include_router(chat_api.router)
    mount_web_ui(app)

    client = TestClient(app)
    r = client.get("/api/chat/health")
    assert r.status_code == 503
    assert r.json()["ok"] is False
    # 未注册的 /api/* 仍然 404，不许吐 HTML 壳骗过前端
    assert client.get("/api/chat/nothing").status_code == 404
    body = client.get("/api/chat/nothing").text
    assert not re.search(r"<div id=\"app\">", body)


# --------------------------------------------------------------------------- 保活帧与每轮记账
class _SlowStream(httpx.AsyncByteStream):
    """演「上游半天不给东西」：每两块之间睡一段，保活帧才有机会出现。

    为什么需要这个桩而不是直接给完整 body：SSE 的价值在「一段一段到」，而保活帧的触发条件
    恰恰是**等待**。一次性给完的假流永远不会安静，这一条就会被测成假绿。
    """

    def __init__(self, chunks: list[bytes], delay: float) -> None:
        self._chunks = chunks
        self._delay = delay

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk
            await asyncio.sleep(self._delay)


def _slow_handler(frames: list[bytes], delay: float):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            stream=_SlowStream(list(frames), delay),
        )

    return handler


def _completion_notes(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "助手转发完成" in r.getMessage()]


def test_上游安静时中继补保活注释帧(monkeypatch) -> None:
    """等的时候不许零字节：页面据此分得清「在等」和「断了」，按空闲断流的中间层也不会误杀。"""
    frames = [
        _ev("meta", {"session_id": "s1", "provider": "local", "model": "qwen-x"}),
        _ev("delta", {"text": "今天跑了 12 条"}),
        _ev("done", {"answer": "今天跑了 12 条"}),
    ]
    client = _make_client(monkeypatch, _slow_handler(frames, 0.30), DSH_KEEPALIVE_S="0.05")
    body = client.post("/api/chat", json={"session_id": "s1", "message": "今天跑了多少条"}).text

    assert ": ping" in body.splitlines(), "上游安静 0.3 秒，中继一行保活都没补"

    # 保活只走注释行，不许变成帧、不许改数据帧的顺序与内容
    assert all(line == ": ping" for line in body.splitlines() if line.startswith(":")), "注释行长出了别的东西"
    kinds = [next(iter(f)) if isinstance(f, dict) else f for f in _frames(body)]
    assert kinds == ["meta", "text", "done", "[DONE]"]


def test_保活帧可以被关掉(monkeypatch) -> None:
    """有的现场要的是「一个多余字节都没有」：关掉之后必须真的一个都不发。"""
    frames = [_ev("delta", {"text": "第一段"}), _ev("delta", {"text": "第二段"}), _ev("done", {"answer": "第一段第二段"})]
    client = _make_client(monkeypatch, _slow_handler(frames, 0.20), DSH_KEEPALIVE_S="0")
    body = client.post("/api/chat", json={"message": "讲长一点"}).text

    assert ": ping" not in body, "DSH_KEEPALIVE_S=0 却还在发保活帧"
    assert {"text": "第一段"} in _frames(body) and {"text": "第二段"} in _frames(body)


def test_每一轮对话都留下一行完成记账(monkeypatch, caplog) -> None:
    """没有这一行，「界面报流中断、服务端全绿」就只能靠猜；有它，一眼看出断在哪一段。"""
    frames = [_ev("meta", {"session_id": "s9"}), _ev("delta", {"text": "跑了 3 条"}), _ev("done", {"answer": "跑了 3 条"})]
    client = _make_client(monkeypatch, _handler_of(frames))
    with caplog.at_level(logging.INFO, logger="iqe.chat"):
        client.post("/api/chat", json={"session_id": "s9", "message": "今天跑了多少条"})

    notes = _completion_notes(caplog)
    assert len(notes) == 1, f"一轮对话只能留一行记账，实际 {len(notes)} 行：{notes}"
    assert "会话=s9" in notes[0] and "结果=完成" in notes[0], notes[0]
    for part in ("用时=", "数据帧=", "保活帧=", "首帧="):
        assert part in notes[0], f"记账里缺 {part}：{notes[0]}"
    # 首帧必须真量出来：它是「慢在助手侧还是慢在浏览器侧」的分界
    assert "首帧=未出帧" not in notes[0], notes[0]


def test_上游出事与页面先走都写进同一行记账(monkeypatch, caplog) -> None:
    """记账的价值在「结果」这一栏：出事要看得见，页面先走也不能静默。"""
    def _denied(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad token"})

    client = _make_client(monkeypatch, _denied)
    with caplog.at_level(logging.INFO, logger="iqe.chat"):
        client.post("/api/chat", json={"session_id": "s401", "message": "问题"})
    notes = _completion_notes(caplog)
    assert len(notes) == 1 and "结果=上游返回 401" in notes[0], notes

    # 页面只收了一帧就走：以前服务端一个字都不记，现在必须落「客户端先挂」
    frames = [_ev("meta", {"session_id": "scut"}), _ev("delta", {"text": "第一段"}), _ev("delta", {"text": "第二段"})]
    # 这一条不走 TestClient：TestClient 会把整条流读完，测不到「页面半路挂」
    _make_client(monkeypatch, _slow_handler(frames, 0.25), DSH_KEEPALIVE_S="0.05")

    async def drive() -> None:
        resp = await chat_api.chat(chat_api.ChatRequest(message="讲长一点", session_id="scut"))
        stream = resp.body_iterator
        await stream.__anext__()  # 页面收了第一帧就关了标签页
        await stream.aclose()

    caplog.clear()
    with caplog.at_level(logging.INFO, logger="iqe.chat"):
        asyncio.run(drive())

    notes = _completion_notes(caplog)
    assert len(notes) == 1 and "结果=客户端先挂" in notes[0], notes


def test_没配助手也要留下一行记账(monkeypatch, caplog) -> None:
    """未配置是最常见的一种「这一轮没成」，它也不该在服务端静默。"""
    client = _make_client(monkeypatch, base=None)
    with caplog.at_level(logging.INFO, logger="iqe.chat"):
        got = _frames(client.post("/api/chat", json={"message": "问题"}).text)

    assert any(isinstance(f, dict) and "未启用" in f["error"] for f in got)
    notes = _completion_notes(caplog)
    assert len(notes) == 1 and "结果=未配置助手" in notes[0], notes
