"""模型连通性探针：在点「保存修改」之前，先把「这份模型到底能不能用」问一遍。

为什么要有它：设置页里 ``base_url`` 或 ``model`` 写错一个字符，页面看上去毫无异常，
要到真提问时才炸——而且炸点离写错的地方隔着两层：先是 DSH 里
``pi-ai provider "iqe-llm" has no configured model "..."``，再往后才是上游那句
``model 'x' is not served by this process``。本机 2026-12-10 就是这么踩的：池里写
``model=qwen3.8``，可那台上游只服务 ``Qwen3.8-Flash-Next-UD-Q4_K_XL``。这条探针把
判定点搬回到写错的地方。

口径（三条都是刻意的）：

* **探的是请求里这份草稿**，不是已经发布的那一代——用户正在改的东西才是要验的东西。
* **只读**：不落库、不换指针、不推总线、不写 ``llm/current.json``。同一份 doc 探十次
  也不会多出一个世代。
* **失败不拦发布**：只报告。有些服务不提供 ``/v1/models``（探不到清单但实际能用），
  硬拦会误伤；所以每条结果带 ``level``（``ok`` / ``warn`` / ``fail``）让界面分颜色。

两段探法：先元数据（清单里到底有没有你写的那个 model 名），再真跑一小口
（``max_tokens`` 很小的非流式补全）。第二段会占上游一个推理槽，所以并发限死 3 份，
超时也给足——本机引擎只有一路，正在跑大请求时探针排队是正常现象，报 ``warn`` 不算失败。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, UTC
from difflib import get_close_matches
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import llm_gateway as GW
from .common import llm_config as llmc

log = logging.getLogger("iqe.llm_probe")

#: 拉模型清单的超时。这一步只是 GET，不给长。
MODELS_TIMEOUT = 6.0
#: 真跑一小口的超时。本机引擎单路，前面排着一个长请求时 30 秒很正常，太短会把
#: 「排队」误报成「坏了」。
COMPLETION_TIMEOUT = 45.0
#: 探针自己最多同时打几台上游。
MAX_PARALLEL = 3
#: 真跑一小口的输出预算。太小会被模型自带的 reasoning 吃满（正文空），见下面那条 warn。
PROBE_MAX_TOKENS = 24
#: 探针用的 prompt：短、无副作用、任何模型都答得出。
PROBE_PROMPT = "Reply with exactly one word: pong"

#: 每条结果的三档。界面上分别给绿／黄／红。
OK, WARN, FAIL = "ok", "warn", "fail"


class ProbeError(ValueError):
    """探针自己就没法开工（比如 doc 根本不是对象）。上游失败不算，那是结果。"""


#: 上游原文里可能夹着的凭据形状。探针的结果会被直接贴到界面上，所以这一层是无条件脱敏：
#: 连「上游把我们的 key 回显进 401 正文」这种少见情况也拦得住（测里钉了一条）。
SECRET_PATTERNS = [
    r"sk-[A-Za-z0-9_.\-]{6,}",
    r"(?i)\bbearer\s+[A-Za-z0-9_.\-]{6,}",
    r"(?i)api[_-]?key\s*[=:]\s*[^\s,;]+",
]
MASK = "‹已隐去›"


def _redact(text: str, secret: str = "") -> str:
    """把可能是凭据的片段换成占位符。先按这份配置里真实的 key 精确替换，再扫常见形状。"""
    out = text or ""
    if secret and len(secret) >= 6:
        out = out.replace(secret, MASK)
    for pat in SECRET_PATTERNS:
        out = re.sub(pat, MASK, out)
    return out


def models_urls(base_url: str) -> list[str]:
    """猜这台上游的模型清单挂在哪，按可能性给几个候选。

    口径跟 :func:`llm_gateway.upstream_url` 一致：``base_url`` 应当自带版本段；
    没带的常见写法（``http://host:11434`` 这种 ollama 根地址）我们补 ``/v1``。
    清单口就在版本段底下 ``/models``。
    """
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return []
    if not urlsplit(base).path.strip("/"):
        base = f"{base}/v1"
    urls = [f"{base}/models"]
    # 写了 `/v1` 以外路径的（少见）：再试一次根地址上的 /v1/models，别因为口径不同就判死
    path = urlsplit(base).path.rstrip("/")
    if path and not path.endswith("/v1"):
        root = f"{urlsplit(base).scheme}://{urlsplit(base).netloc}"
        alt = f"{root}/v1/models"
        if alt not in urls:
            urls.append(alt)
    return urls


def _auth_headers(eff: dict[str, Any]) -> dict[str, str]:
    """按这份配置带上鉴权头。不带就会把「其实能用」误判成连不上。"""
    headers = {"content-type": "application/json"}
    key = str(eff.get("api_key") or "").strip()
    if key:
        headers["authorization"] = f"Bearer {key}"
    return headers


def _served_ids(body: Any) -> list[str] | None:
    """从 ``/v1/models`` 的回应里取出模型 id 列表；形状不对就当没给。"""
    if not isinstance(body, dict):
        return None
    data = body.get("data")
    if not isinstance(data, list):
        return None
    return [str(item.get("id")) for item in data if isinstance(item, dict) and item.get("id")]


async def _check_models(url: str, headers: dict[str, str]) -> tuple[str, list[str] | None, str]:
    """探一次模型清单。返回 ``(档位, 清单, 说明)``；清单为 ``None`` 表示这台上游没给。"""
    host = urlsplit(url).netloc
    try:
        async with GW._client(timeout=MODELS_TIMEOUT) as cli:
            r = await cli.get(url, headers=headers)
    except httpx.TimeoutException:
        return WARN, None, f"{host} 在 {MODELS_TIMEOUT:.0f} 秒内没答模型清单（可能正忙）"
    except httpx.HTTPError as exc:
        return FAIL, None, f"上游 {host} 连不上：{exc}"

    if r.status_code in (401, 403):
        return FAIL, None, (f"上游 {host} 要鉴权（{r.status_code}）：api_key 没填或不对。"
                            f"它回的是：{GW._trim(r.text)}")
    if r.status_code == 404:
        return WARN, None, f"{host} 没有模型清单这个口（404）——只能靠真跑判断"
    if r.status_code >= 400:
        return WARN, None, f"{host} 的模型清单返回 {r.status_code}：{GW._trim(r.text)}"

    try:
        ids = _served_ids(r.json())
    except (json.JSONDecodeError, ValueError):
        return WARN, None, f"{host} 的模型清单不是 JSON：{GW._trim(r.text)}"
    if ids is None:
        return WARN, None, f"{host} 的模型清单形状不认识（没有 data[] 列表）"
    if not ids:
        return WARN, None, f"{host} 的模型清单是空的：那上面没有任何模型在服务"
    return OK, ids, f"{host} 在服务 {len(ids)} 个模型"


def _completion_payload(model: str) -> dict[str, Any]:
    """那一小口到底发什么。

    ``reasoning_effort: "none"`` 是现场量出来的，不是装饰：本机两台上游都带 reasoning，
    不关思考时 ``max_tokens=24`` 会被思考整个吃满——上游回 200、``finish_reason=length``、
    ``content`` 空、只有 ``reasoning_content``（2026-12-10 现场量过，两台都一样）。
    关掉之后 ``completion_tokens`` 从 24 掉到 1、正文就是「pong」：探针又短又便宜，
    单并发的本机引擎只被占住不到一秒。个别上游不认这个参数 → 调用处摘掉再试一次。
    """
    return {"model": model, "messages": [{"role": "user", "content": PROBE_PROMPT}],
            "max_tokens": PROBE_MAX_TOKENS, "stream": False, "reasoning_effort": "none"}


async def _check_completion(url: str, headers: dict[str, str], model: str) -> tuple[str, str, int]:
    """真跑一小口。返回 ``(档位, 说明, 用时毫秒)``。"""
    host = urlsplit(url).netloc
    payload = _completion_payload(model)
    started = time.monotonic()
    try:
        async with GW._client(timeout=COMPLETION_TIMEOUT) as cli:
            r = await cli.post(url, json=payload, headers=headers)
            if r.status_code >= 400 and "reasoning_effort" in r.text.lower():
                # 有些上游不认这个参数：摘掉再试一次，别把「其实能用」判成坏了
                payload = {k: v for k, v in payload.items() if k != "reasoning_effort"}
                r = await cli.post(url, json=payload, headers=headers)
    except httpx.TimeoutException:
        return WARN, f"上游 {host} 在 {COMPLETION_TIMEOUT:.0f} 秒内没答完（引擎可能被占着）", -1
    except httpx.HTTPError as exc:
        return FAIL, f"上游 {host} 不可达：{exc}", -1
    elapsed = int((time.monotonic() - started) * 1000)

    if r.status_code >= 400:
        # 上游原文里常回显整段 prompt，所以照网关的口径只截一段
        return FAIL, f"上游 {r.status_code}：{GW._trim(r.text)}", elapsed
    try:
        data = r.json()
    except (json.JSONDecodeError, ValueError):
        return WARN, f"接口通了但返回的不是 JSON：{GW._trim(r.text)}", elapsed
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices:
        return WARN, f"接口通了但没有 choices（{host} 大概不是 OpenAI 兼容口）", elapsed
    msg = (choices[0] or {}).get("message") if isinstance(choices[0], dict) else None
    text = str((msg or {}).get("content") or "").strip()
    if not text:
        # 已经请求关掉思考还是空：那就是这台上游的 reasoning 关不掉，接口没问题但答不出东西
        return WARN, (f"接口通了、模型也答了，但正文是空的（已请求关掉思考仍空，"
                      f"reasoning 可能吃满了 {PROBE_MAX_TOKENS} token 预算）"), elapsed
    return OK, f"通了，答的是「{GW._trim(text, 40)}」", elapsed


async def _probe_one(name: str, eff: dict[str, Any], *, deep: bool, sem: asyncio.Semaphore) -> dict[str, Any]:
    """探一份模型。**出口统一脱敏**：原因里可能夹着上游回显的凭据，而这段文字要上界面。"""
    out = await _probe_inner(name, eff, deep=deep, sem=sem)
    out["reason"] = _redact(out.get("reason", ""), str(eff.get("api_key") or "").strip())
    return out


async def _probe_inner(name: str, eff: dict[str, Any], *, deep: bool, sem: asyncio.Semaphore) -> dict[str, Any]:
    """探一份模型。任何上游失败都变成结果，不抛异常。"""
    base = str(eff.get("base_url") or "").strip()
    model = str(eff.get("model") or "").strip()
    out: dict[str, Any] = {
        "name": name,
        "level": OK,
        "stage": "",
        "reason": "",
        "model": model,
        "base_url": base,
        "upstream_host": urlsplit(base).netloc or "?",
        "enabled": bool(eff.get("enabled", True)),
        "served": None,
        "latency_ms": None,
    }
    if not base or not model:
        out.update(level=FAIL, stage="配置", reason="base_url 或 model 是空的，这份没法拿去调")
        return out
    if not out["enabled"]:
        out.update(level=WARN, stage="配置", reason="这份被停用了（enabled=false）：探它只为看清配得对不对")

    headers = _auth_headers(eff)
    async with sem:
        notes: list[str] = []
        stage = ""
        uncertain = False  # 清单探不到（没这个口／超时／形状怪）——本身不是毛病
        served_checked = False
        for url in models_urls(base):
            level, served, note = await _check_models(url, headers)
            notes.append(note)
            if served is not None:
                served_checked = True
                out["served"] = served[:12]
                if model not in served:
                    near = get_close_matches(model, served, n=3, cutoff=0.3)
                    hint = f"。最接近的写法：{'、'.join(near)}" if near else ""
                    out.update(level=FAIL, stage="模型名",
                               reason=(f"上游 {out['upstream_host']} 不服务 model={model!r}。"
                                       f"它那边有：{', '.join(served[:6])}{hint}"))
                    return out
                break
            if level == FAIL:
                # 连不上或鉴权不对：再真跑一次也只是把同一句错再说一遍
                out.update(level=FAIL, stage="清单", reason=note)
                return out
            uncertain = True

        completion_level: str | None = None
        if deep and out["level"] != FAIL:
            completion_level, cnote, elapsed = await _check_completion(GW.upstream_url(base), headers, model)
            notes.append(cnote)
            out["latency_ms"] = elapsed if elapsed >= 0 else None

        # 档位取最严的一档。两条刻意的口径：
        #   * 清单探不到但真跑通了 → ok。这类上游就是不老实（没有 /v1/models），能用才是事实。
        #   * 没真跑（deep=false）又什么都探不到 → warn，别装作确认过。
        level = OK
        if completion_level == FAIL:
            level, stage = FAIL, "真跑"
        elif completion_level == WARN:
            level, stage = WARN, "真跑"
        elif uncertain and not (served_checked or completion_level == OK):
            level, stage = WARN, "清单"

        out.update(level=level, stage=out["stage"] or stage, reason="；".join(notes))
    return out


async def probe(doc: Any, *, deep: bool = True) -> dict[str, Any]:
    """探一遍这份草稿。只读，不产生新世代。

    ``doc`` 形状不合法时**不拒绝探测**：把校验错误一起回给你（``doc_errors``），
    能探的照探——因为设置页要的正是「现在这份到底行不行」。
    """
    if not isinstance(doc, dict):
        raise ProbeError("要探的 LLM 配置必须是 JSON 对象")

    doc_errors: list[str] = []
    body = doc
    try:
        body = llmc.validate_doc(doc)
    except llmc.LlmConfigError as exc:
        # 这一条对发布是真拦，对探针只是提示：先把能验的验完
        doc_errors.append(str(exc))

    names = llmc.model_names(body)
    if names:
        targets = [(n, llmc.resolve_model(body, n) or {}) for n in names]
    else:  # 老形状：只有 defaults，没有模型池
        defaults = dict(llmc.PROFILE_DEFAULTS)
        defaults.update(body.get("defaults") or {})
        targets = [("(defaults)", defaults)]

    sem = asyncio.Semaphore(MAX_PARALLEL)
    results = await asyncio.gather(*[_probe_one(n, eff, deep=deep, sem=sem) for n, eff in targets])

    summary = {"ok": 0, "warn": 0, "fail": 0}
    for one in results:
        summary[one["level"]] = summary.get(one["level"], 0) + 1
    log.info("模型连通性探针：%s 份（deep=%s）ok=%s warn=%s fail=%s doc_errors=%s",
             len(results), deep, summary["ok"], summary["warn"], summary["fail"], len(doc_errors))
    return {
        "probed": len(results),
        "deep": deep,
        "results": list(results),
        "summary": summary,
        "doc_errors": doc_errors,
        "active": llmc.active_model(body),
        "checked_at": datetime.now(UTC).isoformat(),
        "note": "探针只读：不落库、不换指针、不推总线，失败也不拦发布。",
    }
