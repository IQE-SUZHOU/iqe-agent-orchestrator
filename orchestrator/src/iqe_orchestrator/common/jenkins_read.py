"""按绝对地址的 Jenkins 只读小手：统一下发型里编排层自己只需要读一个数 —— lastBuild。

与 :mod:`common.jenkins` 的分工：那个模块是「进程配置（JENKINS_URL）+ job 名」口径的
老客户端；本模块只吃 **绝对 url + 一次性凭据**，与统一下发型的 ``{url, build}`` 同口径。
计划里 ``build: "auto"`` 的条目，编排层在 dispatch 前用它取一次 ``lastBuild[number]``
（只读，绝不触发构建 —— 触发新构建是二期）。

失败一律抛 :class:`common.jenkins.JenkinsError`，code 与老模块同一套
（unreachable / auth / not_found / bad_response），编排层照 code 写 blocked 台账。

依赖只有标准库（urllib + asyncio.to_thread）：common 是「一份源码、两处副本」。
"""

from __future__ import annotations

import asyncio
import base64
import json
import urllib.error
import urllib.parse
import urllib.request

from .jenkins import JenkinsError

DEFAULT_TIMEOUT_S = 10.0


def _get(url: str, creds: dict | None, timeout_s: float) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    user = str((creds or {}).get("username") or "")
    token = str((creds or {}).get("token") or "")
    if user or token:
        raw = f"{user}:{token}".encode()
        req.add_header("Authorization", "Basic " + base64.b64encode(raw).decode())
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # 地址来自计划配置
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise JenkinsError("auth", f"Jenkins 拒绝访问（HTTP {exc.code}）：凭据缺失或无权") from exc
        if exc.code == 404:
            raise JenkinsError("not_found", f"地址不存在（HTTP 404）：{url}") from exc
        raise JenkinsError("unreachable", f"Jenkins 返回 HTTP {exc.code}：{url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise JenkinsError("unreachable", f"连不上 Jenkins：{exc}") from exc
    try:
        doc = json.loads(body)
    except ValueError as exc:
        raise JenkinsError("bad_response", f"{url} 返回的不是能解析的 JSON") from exc
    if not isinstance(doc, dict):
        raise JenkinsError("bad_response", f"{url} 返回的 JSON 不是对象")
    return doc


async def fetch_json(url: str, creds: dict | None = None, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> dict:
    return await asyncio.to_thread(_get, url, creds, timeout_s)


async def last_build_number(base_url: str, creds: dict | None = None) -> int:
    """``GET {url}api/json?tree=lastBuild[number]`` —— auto 条目 dispatch 前的定号。

    没有任何构建时 Jenkins 给 ``lastBuild: null``：按 not_found 说清楚，
    让计划 blocked 一轮而不是拿着 build=None 下发。
    """
    doc = await fetch_json(url_api_last_build(base_url), creds)
    last = doc.get("lastBuild")
    if not isinstance(last, dict) or not isinstance(last.get("number"), int):
        raise JenkinsError("not_found", f"{base_url} 还没有任何构建，无从确定 lastBuild")
    return int(last["number"])


def url_api_last_build(base_url: str) -> str:
    """基地址 → lastBuild 查询地址（补 ``api/json?tree=…``，基地址保证带 ``/``）。"""
    s = str(base_url or "").strip()
    if not s.endswith("/"):
        s += "/"
    return s + "api/json?tree=lastBuild%5Bnumber%5D"


def url_api_builds(base_url: str, limit: int = 50) -> str:
    """基地址 → 最近构建列表查询地址（``builds[number,building,result]{0,N}``）。"""
    s = str(base_url or "").strip()
    if not s.endswith("/"):
        s += "/"
    n = max(1, min(int(limit), 200))
    return s + f"api/json?tree=builds%5Bnumber,building,result%5D%7B0%2C{n}%7D"


async def recent_builds(
    base_url: str, creds: dict | None = None, *, limit: int = 50
) -> list[dict]:
    """拉最近构建列表，按号**倒序**返回 ``[{number, building, result}, …]``。

    前端 triager 的「刷新构建号」用：拿到就下拉选最新，拉不到允许直接手填。
    Jenkins 对无构建的 job 给 ``builds: null``——那是正常的空列表，不是错误。
    """
    doc = await fetch_json(url_api_builds(base_url, limit), creds)
    rows = doc.get("builds")
    out: list[dict] = []
    for b in rows if isinstance(rows, list) else []:
        if isinstance(b, dict) and isinstance(b.get("number"), int):
            out.append(
                {
                    "number": int(b["number"]),
                    "building": bool(b.get("building")),
                    "result": b.get("result"),
                }
            )
    out.sort(key=lambda x: x["number"], reverse=True)
    return out[: max(1, min(int(limit), 200))]
