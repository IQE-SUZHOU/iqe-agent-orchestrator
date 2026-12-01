"""Jenkins 只读客户端：巡检页选 pipeline、Monitor 巡检时取构建流水。

只读，而且刻意只有读：本模块没有任何触发构建、改配置、装插件的能力。
「巡检」的定义是去看某条 pipeline 最近建成了什么样；真要去 Jenkins 跑构建是另一件事，
不在巡检这条路上。

依赖只有标准库（urllib + asyncio.to_thread）：common 层是「一份源码、两处副本」，
orchestrator 与 agents 都得能用，所以不能引 orchestrator 独有的 requests。

失败一律抛 JenkinsError(code, detail)，code 固定这几种，UI 与 Agent 都照它说话：
not_configured（没配 JENKINS_URL）· unreachable（连不上/超时）· auth（401/403）
· not_found（这条 pipeline 不存在）· bad_response（返回的不是能解析的 JSON）
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, UTC

from .config import cfg

log = logging.getLogger("common.jenkins")

JOB_TREE = "name,url,color,builds[number,result,timestamp,duration,estimatedDuration,displayName,building,changeSet[items[msg,author[fullName],path]],actions[causes[shortDescription,userName]]]"
# 文件夹最多套三层：team/folder/job —— 再深就得改这里，但本环境没有更深的
LIST_TREE = "jobs[name,url,color,jobs[name,url,color,jobs[name,url,color,jobs[name,url,color]]]]"
MAX_CONSOLE_CHARS = 4000


class JenkinsError(RuntimeError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail

    def as_dict(self) -> dict:
        return {"code": self.code, "detail": self.detail}


def configured() -> bool:
    return bool((cfg.jenkins_url or "").strip())


def base_url() -> str:
    return (cfg.jenkins_url or "").strip().rstrip("/")


def redacted_url() -> str:
    """给 UI / 日志看的地址：带上主机，但绝不出现在配置里的凭据。"""
    u = urllib.parse.urlparse(base_url())
    if not u.scheme:
        return "未配置"
    host = f"{u.scheme}://{u.hostname}"
    if u.port:
        host += f":{u.port}"
    return host


def _job_path(job: str) -> str:
    """`team/folder/job` → `/job/team/job/folder/job`（Jenkins 的嵌套任务地址）。"""
    parts = [p for p in str(job).split("/") if p]
    if not parts:
        raise JenkinsError("not_found", "pipeline 名是空的")
    return "/".join("job/" + urllib.parse.quote(p, safe="") for p in parts)


def _fetch(path: str, *, tree: str | None = None, raw: bool = False) -> dict | str:
    if not configured():
        raise JenkinsError("not_configured", "JENKINS_URL 未配置，巡检没有数据源")
    url = base_url() + path
    if tree:
        url += ("&" if "?" in url else "?") + "tree=" + tree
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    user, token = cfg.jenkins_user or "", cfg.jenkins_token or ""
    if user and token:
        token64 = base64.b64encode(f"{user}:{token}".encode()).decode()
        req.add_header("Authorization", f"Basic {token64}")
    try:
        with urllib.request.urlopen(req, timeout=cfg.jenkins_timeout_s) as resp:
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise JenkinsError(
                "auth", f"Jenkins 拒绝认证（HTTP {exc.code}）：检查 JENKINS_USER / JENKINS_TOKEN"
            ) from exc
        if exc.code == 404:
            raise JenkinsError("not_found", f"Jenkins 上没有这个地址：{path}") from exc
        raise JenkinsError("unreachable", f"Jenkins 返回 HTTP {exc.code}：{path}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise JenkinsError("unreachable", f"连不上 Jenkins（{redacted_url()}）：{exc}") from exc
    if raw:
        return body
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise JenkinsError("bad_response", f"Jenkins 返回的不是 JSON：{path}") from exc


async def fetch(path: str, *, tree: str | None = None, raw: bool = False) -> dict | str:
    """同步 urllib 放到线程里跑：Agent 与编排层都在事件循环内，不能把它堵死。"""
    return await asyncio.to_thread(_fetch, path, tree=tree, raw=raw)


async def fetch_doc(path: str, *, tree: str | None = None) -> dict:
    """取 JSON，并且要求它是**对象**。

    ``fetch`` 的返回类型是 ``dict | str``（``raw=True`` 给人取日志文本），而所有 JSON
    接口调用方都需要对象。Jenkins 挂掉时常见的是回来一段 HTML 字符串 —— 那种情况
    在这里明确报 ``bad_response``，比让调用方在 ``.get`` 上抛 AttributeError 诚实得多。
    """
    doc = await fetch(path, tree=tree)
    if not isinstance(doc, dict):
        raise JenkinsError("bad_response", f"Jenkins 对 {path} 返回的不是 JSON 对象")
    return doc


# ────────────────────────── 巡检页：可选的 pipeline 列表 ──────────────────────────


def _walk_jobs(node: dict, prefix: str, depth: int, out: list[dict], limit: int) -> None:
    for job in node.get("jobs") or []:
        if len(out) >= limit:
            return
        name = str(job.get("name") or "")
        path = f"{prefix}/{name}".lstrip("/") if prefix else name
        children = job.get("jobs")
        if children is not None and depth < 3:
            _walk_jobs(job, path, depth + 1, out, limit)
            continue
        out.append(
            {
                "name": path,
                "color": job.get("color"),
                "url": job.get("url"),
                "kind": "job",
            }
        )


async def list_pipelines(limit: int = 300) -> list[dict]:
    doc = await fetch_doc("/api/json", tree=LIST_TREE)
    out: list[dict] = []
    _walk_jobs(doc, "", 1, out, limit)
    return out


async def status() -> dict:
    """巡检页顶栏要说的老实话：配了没配、连不连得上、能看到几条 pipeline。"""
    if not configured():
        return {
            "configured": False,
            "reachable": False,
            "jobs": 0,
            "detail": "JENKINS_URL 未配置：巡检计划照样能建，但 Monitor 那一轮会明确报「没有 Jenkins 数据源」",
        }
    try:
        jobs = await list_pipelines()
        info = await fetch_doc("/api/json", tree="version,useSecurity,numExecutors")
        return {
            "configured": True,
            "reachable": True,
            "jobs": len(jobs),
            "jenkins_version": info.get("version"),
            "server": redacted_url(),
            "detail": f"{len(jobs)} 条 pipeline 可读",
        }
    except JenkinsError as exc:
        return {
            "configured": True,
            "reachable": False,
            "jobs": 0,
            "server": redacted_url(),
            "error": exc.as_dict(),
            "detail": exc.detail,
        }


# ────────────────────────── Monitor：某条 pipeline 最近的构建 ──────────────────────────


def _lookback_seconds(lookback: str) -> int:
    text = str(lookback or "24h").strip()
    unit = text[-1:]
    try:
        n = int(text[:-1])
    except ValueError as exc:
        raise JenkinsError("bad_response", f"lookback 看不懂：{lookback!r}") from exc
    return n * {"s": 1, "m": 60, "h": 3600, "d": 86400}.get(unit, 3600)


def _build_row(job: str, b: dict) -> dict:
    """把 Jenkins 的 build 折成 Monitor 剧本吃的那一行（签名算法不看 Jenkins 字段名）。"""
    causes = []
    for act in b.get("actions") or []:
        for c in act.get("causes") or []:
            if c.get("shortDescription"):
                causes.append(str(c["shortDescription"]))
    changes = []
    for item in (b.get("changeSet") or {}).get("items") or []:
        author = (item.get("author") or {}).get("fullName") or ""
        msg = str(item.get("msg") or "").strip().replace("\n", " ")
        if msg:
            changes.append(f"{author}: {msg}"[:180])
    ts = b.get("timestamp")
    started = None
    if isinstance(ts, (int, float)):
        started = datetime.fromtimestamp(ts / 1000.0, tz=timezone_utc())
    return {
        "job": job,
        "number": b.get("number"),
        "result": b.get("result") or ("RUNNING" if b.get("building") else "UNKNOWN"),
        "started_at": started.isoformat() if started else None,
        "duration_s": round((b.get("duration") or 0) / 1000.0, 1),
        "branch": None,
        "log_excerpt": "",  # 由 build_console_tail 填（只有要签名判定的失败构建才取）
        "context": {
            "display_name": b.get("displayName"),
            "causes": causes[:3],
            "changes": changes[:5],
            "estimated_duration_s": round((b.get("estimatedDuration") or 0) / 1000.0, 1),
        },
    }


def timezone_utc():

    return UTC


async def job_recent_builds(job: str, *, lookback: str, limit: int) -> list[dict]:
    """取这条 pipeline 最近、且不早于 lookback 起点的构建。RUNNING 的也带回来（result=RUNNING）。"""
    limit = max(1, min(int(limit or 20), 100))
    floor_ms = (
        datetime.now(timezone_utc()) - timedelta(seconds=_lookback_seconds(lookback))
    ).timestamp() * 1000
    doc = await fetch_doc(f"/{_job_path(job)}/api/json", tree=JOB_TREE)
    rows: list[dict] = []
    for b in doc.get("builds") or []:
        ts = b.get("timestamp")
        if isinstance(ts, (int, float)) and ts < floor_ms:
            continue  # Jenkins 的 builds 是新的在前，遇到比窗口旧的一条就可以停了
        rows.append(_build_row(job, b))
        if len(rows) >= limit:
            break
    return rows


async def console_tail(job: str, number, max_chars: int = MAX_CONSOLE_CHARS) -> str:
    """失败构建的日志尾部。取不到就返回空串并记一条 warn —— 不编日志。"""
    if number is None:
        return ""
    try:
        text = await fetch(
            f"/{_job_path(job)}/{urllib.parse.quote(str(number))}/consoleText", raw=True
        )
    except JenkinsError as exc:
        log.warning(
            "jenkins_console_missing",
            extra={"ctx": {"job": job, "build": number, "code": exc.code}},
        )
        return ""
    return str(text)[-max_chars:]
