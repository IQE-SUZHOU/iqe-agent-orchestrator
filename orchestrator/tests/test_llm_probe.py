"""连通性探针的离线测：假上游、真判断。

这一族测钉的是「探针有没有把话说对」，因为它是发布按钮旁边那个新入口，说错话比不说更糟：
① 上游不服务你写的那个 model 名 → 必须 fail，并且给出它那边真实的 id（不许让人自己猜）；
② 那种情况**不许再去真跑**（本机引擎只有一路，别白占一个槽）；
③ 连不上／鉴权不对 → fail 且说清是哪一层；
④ 上游没有 /v1/models 但真跑通了 → **算可用**，不许因为探不到清单就判它坏；
⑤ 正文空／超时 → warn 不是 fail（前者是 reasoning 吃满预算，后者是引擎被占着）；
⑥ 探针只读：不产生新世代、不推总线；
⑦ 结果里永远不出现 api_key；
⑧ 草稿形状不合法也照探（错误进 doc_errors，不回 422）。
"""

from __future__ import annotations

import asyncio
import inspect
import json

import httpx
import pytest

from iqe_orchestrator import llm_probe as P
from iqe_orchestrator import llm_publish as llmpub

pytestmark = pytest.mark.unit

DOC = {
    "defaults": {"base_url": "http://old.internal/v1", "model": "old-one"},
    "models": {
        "本机那台": {"base_url": "http://a.internal/v1", "model": "Qwen3.8-Flash-Next-UD-Q4_K_XL",
                     "api_key": "sk-a-9f3c1e7b24"},
        "写错名字的那份": {"base_url": "http://b.internal/v1", "model": "qwen3.8", "api_key": "sk-b-secret"},
        "没配端点的那份": {"base_url": "", "model": ""},
    },
    "active": "本机那台",
}

#: 假上游的「它那边到底有什么」
SERVED_A = ["Qwen3.8-Flash-Next-UD-Q4_K_XL", "Qwen3.8-Flash-Next-IQ3_XXS"]


class FakeResponse:
    def __init__(self, status=200, json_body=None, text=""):
        self.status_code = status
        self._json = json_body
        self._text = text if json_body is None else json.dumps(json_body)

    def json(self):
        if self._json is None:
            raise json.JSONDecodeError("no json", self._text.encode(), 0)
        return self._json

    @property
    def text(self):
        return self._text


class FakeClient:
    """假 httpx：记下每一次出口，让测能问「探清单去了哪个 URL、真跑有没有发生」。"""

    def __init__(self, responder):
        self.responder = responder
        self.sent: list[dict] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def aclose(self):
        return None

    async def get(self, url, headers=None):
        req = {"method": "GET", "url": url, "json": None, "headers": headers or {}}
        self.sent.append(req)
        return await self._answer(req)

    async def post(self, url, json=None, headers=None):
        req = {"method": "POST", "url": url, "json": json, "headers": headers or {}}
        self.sent.append(req)
        return await self._answer(req)

    async def _answer(self, req):
        out = self.responder(req)
        if inspect.isawaitable(out):
            out = await out
        return out


def _install(monkeypatch, responder):
    holder: dict = {}

    def factory(**kwargs):
        cli = FakeClient(responder)
        holder.setdefault("clients", []).append(cli)
        holder["kwargs"] = kwargs
        return cli

    monkeypatch.setattr(P.GW, "_client", factory)
    return holder


def _sent(holder, method=None):
    out = []
    for cli in holder.get("clients", []):
        out += [s for s in cli.sent if method is None or s["method"] == method]
    return out


def _one(holder, name):
    for r in holder["result"]["results"]:
        if r["name"] == name:
            return r
    raise AssertionError(f"结果里没有 {name!r}：{[x['name'] for x in holder['result']['results']]}")


def _doc(*names):
    return json.loads(json.dumps({**DOC, "models": {n: DOC["models"][n] for n in names}}))


def _probe(monkeypatch, responder, doc, **kw):
    holder = _install(monkeypatch, responder)
    holder["result"] = asyncio.run(P.probe(doc, **kw))
    return holder


# ---------------------------------------------------- 上游不服务你写的那个名字（今天的事故）


def test_upstream_does_not_serve_that_model_and_teaches_the_real_id(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"object": "list", "data": [{"id": x} for x in SERVED_A]})
        return FakeResponse(json_body={"choices": [{"message": {"content": "pong"}}]})

    holder = _probe(monkeypatch, responder, _doc("写错名字的那份"))
    r = _one(holder, "写错名字的那份")
    assert r["level"] == "fail", "上游不服务这个 model 名，必须当场判死"
    assert r["stage"] == "模型名"
    assert "qwen3.8" in r["reason"] and "Qwen3.8-Flash-Next-UD-Q4_K_XL" in r["reason"]
    assert "最接近的写法" in r["reason"], "要给出可抄的写法，不能只说不对"
    assert not _sent(holder, "POST"), "已经判死了就不许再去真跑——本机引擎只有一路，别白占槽"


def test_correct_name_is_ok_and_actually_calls_that_upstream(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": x} for x in SERVED_A]})
        return FakeResponse(json_body={"choices": [{"message": {"content": "pong"}}]})

    holder = _probe(monkeypatch, responder, _doc("本机那台"))
    r = _one(holder, "本机那台")
    assert r["level"] == "ok", r["reason"]
    post = _sent(holder, "POST")[0]
    assert post["url"] == "http://a.internal/v1/chat/completions"
    assert post["json"]["model"] == "Qwen3.8-Flash-Next-UD-Q4_K_XL"
    assert post["json"]["max_tokens"] <= P.PROBE_MAX_TOKENS, "真跑一小口不许变成一次真提问"
    assert post["json"]["reasoning_effort"] == "none", "不关思考的话这一口全被 reasoning 吃满、正文是空的"
    assert post["headers"]["authorization"] == "Bearer sk-a-9f3c1e7b24", "不带鉴权会把能用的判成连不上"


# ------------------------------------------------------------------------------------------------ 连不上 / 鉴权


def test_unreachable_upstream_is_fail_and_does_not_retry_completion(monkeypatch):
    def responder(req):
        raise httpx.ConnectError("connection refused")

    holder = _probe(monkeypatch, responder, _doc("本机那台"))
    r = _one(holder, "本机那台")
    assert r["level"] == "fail" and r["stage"] == "清单"
    assert "a.internal" in r["reason"]
    assert not _sent(holder, "POST"), "连不上就别再真跑一次把同一句错说两遍"


def test_auth_failure_is_fail_and_points_at_api_key(monkeypatch):
    def responder(req):
        return FakeResponse(status=401, text='{"error":"invalid api key"}')

    holder = _probe(monkeypatch, responder, _doc("本机那台"))
    r = _one(holder, "本机那台")
    assert r["level"] == "fail"
    assert "api_key" in r["reason"], "要直接说是该查 api_key"


# --------------------------------------------------------------- 探不到清单但能用：算可用


def test_upstream_without_models_endpoint_counts_as_usable_when_completion_works(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(status=404, text="no route")
        return FakeResponse(json_body={"choices": [{"message": {"content": "pong"}}]})

    holder = _probe(monkeypatch, responder, _doc("本机那台"))
    r = _one(holder, "本机那台")
    assert r["level"] == "ok", "这台上游就是没有 /v1/models，能用才是事实：不许因为探不到就判坏"
    assert "404" in r["reason"], "但要如实写出清单没探到"


def test_deep_false_never_touches_the_completion_endpoint(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": x} for x in SERVED_A]})
        raise AssertionError("deep=false 不许真跑")

    holder = _probe(monkeypatch, responder, _doc("本机那台"), deep=False)
    assert _one(holder, "本机那台")["level"] == "ok"
    assert not _sent(holder, "POST")


# ------------------------------------------------------------------------------ warn 不是 fail


def test_empty_completion_content_is_warn_not_fail(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": x} for x in SERVED_A]})
        return FakeResponse(json_body={"choices": [{"message": {"content": ""}}]})

    holder = _probe(monkeypatch, responder, _doc("本机那台"))
    r = _one(holder, "本机那台")
    assert r["level"] == "warn" and r["stage"] == "真跑"
    assert "已请求关掉思考仍空" in r["reason"], "已经试过关思考了，这一条要说清楚，别让人以为再调调参数就好"


def test_probe_asks_to_skip_reasoning_and_retries_without_it_when_upstream_rejects(monkeypatch):
    """本机两台上游都带 reasoning：不关思考，24 token 全被吃掉、正文是空的（现场量过）。
    少数上游不认这个参数——摘掉再试一次，别把「能用」判成坏。"""
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": x} for x in SERVED_A]})
        if "reasoning_effort" in (req["json"] or {}):
            return FakeResponse(status=400, text='{"error":"unknown parameter: reasoning_effort"}')
        return FakeResponse(json_body={"choices": [{"message": {"content": "pong"}}]})

    holder = _probe(monkeypatch, responder, _doc("本机那台"))
    posts = _sent(holder, "POST")
    assert len(posts) == 2, "第一次被上游顶回来，应该摘掉那个参数再试一次"
    assert posts[0]["json"]["reasoning_effort"] == "none"
    assert "reasoning_effort" not in posts[1]["json"]
    assert _one(holder, "本机那台")["level"] == "ok"


def test_completion_timeout_is_warn_not_fail(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": x} for x in SERVED_A]})
        raise httpx.TimeoutException("read timeout")

    holder = _probe(monkeypatch, responder, _doc("本机那台"))
    r = _one(holder, "本机那台")
    assert r["level"] == "warn", "引擎被大请求占着时探针会排队，不能报成坏了"
    assert "没答完" in r["reason"]


def test_completion_rejected_by_upstream_is_fail_with_its_own_words(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": x} for x in SERVED_A]})
        return FakeResponse(status=400, text='{"error":{"message":"temperature not supported"}}')

    holder = _probe(monkeypatch, responder, _doc("本机那台"))
    r = _one(holder, "本机那台")
    assert r["level"] == "fail" and r["stage"] == "真跑"
    assert "temperature not supported" in r["reason"], "上游的原话要传回来，别自己编"


# ---------------------------------------------------------------------------- 配置自己就有问题


def test_missing_base_url_is_fail_without_any_upstream_call(monkeypatch):
    holder = _probe(monkeypatch, lambda req: FakeResponse(json_body={"data": []}), _doc("没配端点的那份"))
    r = _one(holder, "没配端点的那份")
    assert r["level"] == "fail" and r["stage"] == "配置"
    assert not holder.get("clients"), "配置就没填全，不该去打任何上游"


def test_invalid_draft_is_reported_but_still_probed(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": x} for x in SERVED_A]})
        return FakeResponse(json_body={"choices": [{"message": {"content": "pong"}}]})

    bad = _doc("本机那台")
    bad["active"] = "根本不存在的那份"
    holder = _probe(monkeypatch, responder, bad)
    assert holder["result"]["doc_errors"], "形状不合法要如实说出来（这条对发布是真拦）"
    assert "active" in holder["result"]["doc_errors"][0]
    assert holder["result"]["probed"] == 1, "形状有问题也照探：设置页要的就是「现在这份行不行」"


def test_legacy_defaults_only_doc_is_probed_too(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": "old-one"}]})
        return FakeResponse(json_body={"choices": [{"message": {"content": "pong"}}]})

    legacy = {"defaults": {"base_url": "http://old.internal/v1", "model": "old-one"}}
    holder = _probe(monkeypatch, responder, legacy)
    assert holder["result"]["probed"] == 1
    assert holder["result"]["results"][0]["name"] == "(defaults)"
    assert holder["result"]["results"][0]["level"] == "ok"


# --------------------------------------------------------------------------- 只读与不泄密


def test_probe_creates_no_generation_and_touches_nothing(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("探针不许发布、不许换指针、不许推总线")

    monkeypatch.setattr(llmpub, "publish", boom)
    monkeypatch.setattr(llmpub, "_pointer", None)

    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": x} for x in SERVED_A]})
        return FakeResponse(json_body={"choices": [{"message": {"content": "pong"}}]})

    holder = _probe(monkeypatch, responder, _doc("本机那台"))
    assert llmpub._pointer is None, "探完还是「一代都没发布过」"
    assert "只读" in holder["result"]["note"]


def test_api_key_never_appears_in_the_results(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(status=401, text='{"error":"bad key sk-b-secret"}')
        return FakeResponse(json_body={"choices": [{"message": {"content": "pong"}}]})

    holder = _probe(monkeypatch, responder, _doc("写错名字的那份"))
    blob = json.dumps(holder["result"], ensure_ascii=False)
    assert "sk-b-secret" not in blob, "结果会被贴到界面上：密钥一个字都不许进去"


def test_parallel_upstream_calls_are_capped(monkeypatch):
    """探针会同时打好几台上游，但真跑那一口必须限并发——本机只有一路推理。"""
    live = {"now": 0, "max": 0}

    async def responder(req):
        if req["method"] == "POST":
            live["now"] += 1
            live["max"] = max(live["max"], live["now"])
            await asyncio.sleep(0.01)
            live["now"] -= 1
            return FakeResponse(json_body={"choices": [{"message": {"content": "pong"}}]})
        return FakeResponse(json_body={"data": [{"id": "qwen3.8"}]})

    models = {f"第{i}份": {"base_url": f"http://h{i}.internal/v1", "model": "qwen3.8"} for i in range(7)}
    result = None
    holder = _install(monkeypatch, responder)
    result = asyncio.run(P.probe({"models": models, "active": "第0份"}, deep=True))
    holder["result"] = result
    assert result["summary"]["ok"] == 7
    assert live["max"] <= P.MAX_PARALLEL, f"同时打了 {live['max']} 家，超过上限 {P.MAX_PARALLEL}"


def test_summary_counts_match_the_rows(monkeypatch):
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": x} for x in SERVED_A]})
        return FakeResponse(json_body={"choices": [{"message": {"content": "pong"}}]})

    holder = _probe(monkeypatch, responder, _doc("本机那台", "写错名字的那份", "没配端点的那份"))
    s = holder["result"]["summary"]
    levels = [r["level"] for r in holder["result"]["results"]]
    assert s["ok"] == levels.count("ok") and s["fail"] == levels.count("fail") and s["warn"] == levels.count("warn")
    assert s["fail"] == 2, "一份名字不对、一份没配端点"


def test_credentials_echoed_by_another_upstream_are_masked_too(monkeypatch):
    """不是我们的 key 也一样遮：上游原文没有可信边界。"""
    def responder(req):
        if req["method"] == "GET":
            return FakeResponse(json_body={"data": [{"id": "qwen3.8"}]})
        return FakeResponse(status=400, text='{"error":"upstream auth failed: Bearer sk-someone-elses-token"}')

    holder = _probe(monkeypatch, responder, _doc("写错名字的那份"))
    blob = json.dumps(holder["result"], ensure_ascii=False)
    assert "sk-someone-elses-token" not in blob
    assert "已隐去" in _one(holder, "写错名字的那份")["reason"]
