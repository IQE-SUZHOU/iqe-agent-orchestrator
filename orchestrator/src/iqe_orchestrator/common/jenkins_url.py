"""Jenkins 地址解析：巡检统一形状里 ``url`` 就是唯一地址字段，这里只做纯函数换算。

统一下发型（方案 v1.5）约定 ``url`` 是 **pipeline 基地址**、以 ``/`` 结尾，构建详情地址
按字符串拼接：``{url}{build}/api/json``（例 ``…/rocr-runtime_rocdxg_develop/trigger/2312/``）。
本模块不发请求、不认凭据，全部纯函数，方便测透：

- :func:`normalize_base`：去空白、认 ``http(s)://`` 头、补齐结尾 ``/``；
- :func:`build_url`：基地址 + 构建号拼出构建地址；
- :func:`job_path_from_url`：从 ``/job/a/job/b/`` 提 ``a/b``（台账/签名的 job 口径兜底）。

agent 侧实现不在本仓范围内，但它拼地址必须与此同源 —— 这里是编排层的唯一口径。
"""

from __future__ import annotations

import re
import urllib.parse

_URL_HEAD_RE = re.compile(r"^https?://", re.I)
# /job/<名>/ 是 Jenkins folder/job 路径的标志段；构建号段等杂项都排在它后面
_JOB_SEG_RE = re.compile(r"^job/([^/]+)")


def normalize_base(url: object) -> str:
    """pipeline 基地址归一：必须是 http(s) 绝对地址，统一补齐结尾 ``/``。

    不合法一律 ValueError（API 层翻 422 / 计划校验翻 StrategyError），
    绝不静默兜底 —— 「存下来了但地址是坏的」是最难查的坑。
    """
    s = str(url or "").strip()
    if not s:
        raise ValueError("url 不能为空")
    if not _URL_HEAD_RE.match(s):
        raise ValueError(f"url 必须是 http(s) 绝对地址：{s[:80]!r}")
    if len(s) > 512:
        raise ValueError(f"url 过长（≤512）：{s[:60]!r}")
    return s if s.endswith("/") else s + "/"


def build_url(base: object, build: object) -> str:
    """构建详情地址：``{base}{build}/``。build 必须是正整数。"""
    if isinstance(build, bool) or not isinstance(build, int) or build < 1:
        raise ValueError(f"build 必须是正整数：{build!r}")
    return normalize_base(base) + str(build) + "/"


def build_api_url(base: object, build: object) -> str:
    """构建状态查询地址（契约 §1.1：盯 ``{url}{N}/api/json`` 的 building）。"""
    return build_url(base, build) + "api/json"


def job_path_from_url(url: object) -> str:
    """从 pipeline 地址提取 job 路径（``a/b/c``，与 Jenkins job 全名同口径）。

    优先认 ``/job/<名>/`` 段（folder 路径的标志）；整条路径里没有 job 段时退回
    「最后一个非数字路径段」（比如自定义触发路径 ``/trigger/``），再不行给空串，
    让调用方决定怎么兜底 —— 这里不猜。
    """
    try:
        path = urllib.parse.urlparse(str(url or "").strip()).path
    except ValueError:
        return ""
    segs = [s for s in path.split("/") if s]
    jobs: list[str] = []
    i = 0
    while i < len(segs):
        m = _JOB_SEG_RE.match("/".join(segs[i:]))
        if not m:
            break
        jobs.append(urllib.parse.unquote(m.group(1)))
        i += 2
    if jobs:
        return "/".join(jobs)
    for seg in reversed(segs):
        if seg in ("api", "json") or seg.isdigit():
            continue
        return urllib.parse.unquote(seg)
    return ""
