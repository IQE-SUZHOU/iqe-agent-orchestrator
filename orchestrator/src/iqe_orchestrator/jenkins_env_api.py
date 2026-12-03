"""Jenkins 环境管理接口：环境 CRUD + 连通性测试（巡检三层：环境 → pipeline → 地址）。

设计约束（见巡检环境分层方案）：

1. **token 永不回显**。列表 / 详情只给 ``has_token``；更新时 token 留空（或缺省）
   表示保留原值——编辑表单不用把密码回填到页面上。
2. **base_url 拒绝内嵌凭据**（``http://user:pass@host`` 一律 422）：凭据只从
   user/token 字段走，避免 URL 里悄悄带一份进日志或命令载荷。
3. **删除要查引用**。环境被巡检计划的 pipelines 对象数组引用（``{env_id,...}``）
   时返回 409，回执里给出是哪几条计划，而不是留下悬空引用。
4. 拉 job 树用标准库 urllib（不引新依赖，也不动 common/ 双副本），
   ``fetch_job_tree`` 同时供 ``GET /api/jenkins/pipelines?env_id=`` 复用。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.common.logs import log_with

log = logging.getLogger("orchestrator.jenkins_env")

router = APIRouter(prefix="/api/jenkins/envs", tags=["jenkins-env"])

_URL_RE = re.compile(r"^https?://", re.I)


def _rt():
    """运行态延迟取：本模块被 app.py import，反向 import 会成环。"""
    from .app import RT

    return RT


# --------------------------------------------------------------------------- 校验与形状
class JenkinsEnvBody(BaseModel):
    """POST 全量、PUT 增量（model_fields_set 决定改哪些；token 空串=不变更）。"""

    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    base_url: str | None = None
    user: str | None = None
    token: str | None = None


def _clean_base_url(raw: str) -> str:
    s = (raw or "").strip().rstrip("/")
    if not _URL_RE.match(s):
        raise HTTPException(422, "base_url 必须是 http:// 或 https:// 开头的完整地址")
    parts = urlsplit(s)
    if not parts.netloc:
        raise HTTPException(422, "base_url 缺少主机名")
    if "@" in parts.netloc:
        raise HTTPException(422, "base_url 不允许内嵌账号密码（user:pass@），凭据请填 user/token 字段")
    return s


def _public(env: dict) -> dict:
    """出库形状：token 换成 has_token，username 对外叫 user。"""
    return {
        "env_id": env["env_id"],
        "name": env["name"],
        "base_url": env["base_url"],
        "user": env.get("username") or "",
        "has_token": bool(env.get("token")),
        "created_at": env.get("created_at"),
        "updated_at": env.get("updated_at"),
    }


# --------------------------------------------------------------------------- job 树拉取（urllib）
def fetch_job_tree(base_url: str, user: str, token: str, timeout: float = 10.0) -> list[dict]:
    """同步拉 ``{base}/api/json?tree=jobs[name,url,color,jobs[name,url,color]]``。

    返回扁平化 job 列表（folder 展开两层），元素 ``{name, url, color}``。
    失败抛 ``JenkinsEnvFetchError``（带人话信息），由调用方决定回 4xx/5xx 还是 error 字段。
    """

    url = f"{base_url.rstrip('/')}/api/json"
    req = urllib.request.Request(url + "?tree=" + urllib.parse.quote("jobs[name,url,color,jobs[name,url,color]]", safe="[]"))
    if user or token:
        basic = base64.b64encode(f"{user}:{token}".encode()).decode()
        req.add_header("Authorization", f"Basic {basic}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310（https 由校验保证）
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        hint = {401: "认证失败（user/token 不对）", 403: "无权限（账号看不到 job 树）", 404: "地址不存在（确认 Jenkins 根路径）"}.get(
            exc.code, f"HTTP {exc.code}"
        )
        raise JenkinsEnvFetchError(f"Jenkins 返回 {exc.code}：{hint}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise JenkinsEnvFetchError(f"连不上 {base_url}：{getattr(exc, 'reason', exc)}") from exc
    except (ValueError, json.JSONDecodeError) as exc:
        raise JenkinsEnvFetchError(f"{base_url} 返回的不是合法 JSON（是 Jenkins 地址吗？）") from exc

    items: list[dict] = []
    for job in data.get("jobs") or []:
        if job.get("jobs"):  # folder：子 job 以 Jenkins 路径名展开一层
            for sub in job["jobs"] or []:
                items.append({"name": f"{job['name']}/{sub['name']}", "url": sub.get("url"), "color": sub.get("color")})
        else:
            items.append({"name": job["name"], "url": job.get("url"), "color": job.get("color")})
    return items


class JenkinsEnvFetchError(RuntimeError):
    """job 树拉取失败（网络 / 认证 / 非 Jenkins 响应），消息可直接透给前端。"""



# --------------------------------------------------------------------------- 端点
@router.get("")
async def api_env_list():
    envs = await _rt().db.list_jenkins_envs()
    return {"items": [_public(e) for e in envs]}


@router.post("", status_code=201)
async def api_env_create(req: JenkinsEnvBody):
    name = (req.name or "").strip()
    if not name:
        raise HTTPException(422, "环境名称不能为空")
    base_url = _clean_base_url(req.base_url or "")
    db = _rt().db
    if await db.jenkins_env_find_by_name(name):
        raise HTTPException(409, f"已有一个同名 Jenkins 环境：{name}")
    env = await db.jenkins_env_upsert(
        env_id=ulid(),
        name=name,
        base_url=base_url,
        username=(req.user or "").strip(),
        token=(req.token or "").strip(),
    )
    log_with(log, "info", "jenkins_env_created", env_id=env["env_id"], name=name, base_url=base_url)
    return _public(env)


@router.put("/{env_id}")
async def api_env_update(env_id: str, req: JenkinsEnvBody):
    db = _rt().db
    if await db.jenkins_env_get(env_id) is None:
        raise HTTPException(404, f"没有这个 Jenkins 环境：{env_id}")
    fields: dict = {}
    if req.name is not None:
        name = req.name.strip()
        if not name:
            raise HTTPException(422, "环境名称不能为空")
        hit = await db.jenkins_env_find_by_name(name)
        if hit and hit["env_id"] != env_id:
            raise HTTPException(409, f"已有一个同名 Jenkins 环境：{name}")
        fields["name"] = name
    if req.base_url is not None:
        fields["base_url"] = _clean_base_url(req.base_url)
    if req.user is not None:
        fields["username"] = req.user.strip()
    if req.token:  # 留空 / 缺省 = 保留原 token
        fields["token"] = req.token.strip()
    if not fields:
        return _public(await db.jenkins_env_get(env_id))
    env = await db.jenkins_env_update(env_id, **fields)
    log_with(log, "info", "jenkins_env_updated", env_id=env_id, changed=sorted(fields))
    return _public(env)


@router.delete("/{env_id}")
async def api_env_delete(env_id: str):
    db = _rt().db
    if await db.jenkins_env_get(env_id) is None:
        raise HTTPException(404, f"没有这个 Jenkins 环境：{env_id}")
    refs = await db.jenkins_env_referenced(env_id)
    if refs:
        raise HTTPException(409, f"该环境仍被 {len(refs)} 条巡检计划引用：{'、'.join(refs)}；请先改计划")
    await db.jenkins_env_delete(env_id)
    log_with(log, "info", "jenkins_env_deleted", env_id=env_id)
    return {"deleted": env_id}


@router.post("/{env_id}/test")
async def api_env_test(env_id: str):
    """连通性测试：拉一层 job 树数 job，回 {ok, jobs, names, error}。"""
    db = _rt().db
    env = await db.jenkins_env_get(env_id)
    if env is None:
        raise HTTPException(404, f"没有这个 Jenkins 环境：{env_id}")
    try:
        items = await asyncio.to_thread(
            fetch_job_tree, env["base_url"], env.get("username") or "", env.get("token") or ""
        )
    except JenkinsEnvFetchError as exc:
        return {"ok": False, "jobs": 0, "names": [], "error": str(exc)}
    return {
        "ok": True,
        "jobs": len(items),
        "names": [it["name"] for it in items][:200],
    }
