"""LLM 配置推送流水：校验 → 落库（config_revisions kind='llm'）→ 物化 → 换指针 → 逐 mode 总线通知。

与节点配置的 hotreload 同一套纪律，两条不同之处都由「消费者在进程外」派生：

1. **没有镜像基线**：一代都没发布过时指针就是空的，``GET /api/llm/config`` 诚实回
   ``published=false``，agent 沿用自己的环境变量 —— 推送是增益，不是启动依赖；
2. **换指针之后还有一步通知**：对 12 个 mode 逐个 ``publish_config``（各自精确绑定键
   ``ci.cfg.llm.<mode_key>``），逐个报送达结果。**通知失败不等于发布失败**：
   落库成功那一瞬间「最新一代」这个事实已经成立（HTTP 永远返回它），
   MQ 只是把「变新了」快一步送到；agent 侧还有启动 + 周期 HTTP 拉取兜底。

「最新」的口径与消费侧一致：按**内容指纹**（:func:`common.llm_config.doc_sha`）判等，
同内容重发不落新版本、不发总线；回滚 = 把历史那版内容再发布一次（新世代号，走全部门）。
"""

from __future__ import annotations

import copy
import json
import logging
from datetime import date
from typing import Any

from .common import bus as bus_mod
from .common import bus_config
from .common import llm_config as llmc
from .common import paths
from .common.logs import counters, log_with

log = logging.getLogger("orchestrator.llm_publish")

#: config_revisions.kind 的取值（表注释里预告过的 'llm' 就用上了）
KIND = "llm"

#: 内存指针 = PG published 那代的缓存。None = 一代都没发布过。
_pointer: dict[str, Any] | None = None
#: 装载退化了（PG 不可用 / 库里那版不合法）。/api/config 会带出来。
degraded = False


class LlmPublishError(ValueError):
    """发布 / 回滚被拒。API 层直接翻成 4xx。"""


# ----------------------------------------------------------------------- 指针
def current() -> dict[str, Any] | None:
    """当前生效世代（含全文档）。HTTP 路由与状态摘要都从这里读。"""
    return _pointer


def _set_pointer(*, version: str, sha: str, doc: dict, published_at: Any, actor: Any, note: Any):
    global _pointer
    _pointer = {
        "version": version,
        "sha": sha,
        "doc": doc,
        "published_at": published_at,
        "actor": actor,
        "note": note,
    }


def materialize(version: str, doc: dict) -> str:
    """物化到 ``<PLANS_DIR>/llm/``：``current.json`` + ``<version>.json``（原子写）。

    与 nodes 同款：排障时按版本号取文件就是回滚的原材料，两份都要。
    """
    d = paths.plans_dir() / "llm"
    d.mkdir(parents=True, exist_ok=True)
    text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    for name in (f"{version}.json", "current.json"):
        target = d / name
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
    return str(d / "current.json")


# ----------------------------------------------------------------------- 发布
async def publish(
    db: Any,
    doc: dict[str, Any],
    *,
    note: str,
    actor: str,
    bus: bus_mod.Bus | None = None,
) -> dict[str, Any]:
    """发布一代 LLM 配置。返回 {version, sha, noop, materialized, mq}。

    「算不算新内容」跟的是**库里 published 那版**（真源是 PG）：同内容重发是幂等，
    本进程落后就把它捡起来对齐，绝不制造空转的世代。
    """
    global degraded
    try:
        body = llmc.validate_doc(doc)
    except llmc.LlmConfigError as exc:
        counters.inc("ci_llm_config_publish_rejected_total")
        raise LlmPublishError(str(exc)) from exc
    # 密钥继承排在指纹之前：设置页读到的 doc 是打码版（``api_key`` 恒为 ``***``），它把 ``***``
    # 原样传回来时，只有在这里能换回真密钥；晚一步就会发布出一个「密钥被擦成空串」的新世代。
    live = await db.config_published(KIND)
    body = llmc.inherit_keys(body, live.get("doc") if live else None)
    sha = llmc.doc_sha(body)

    prev_sha = _pointer["sha"] if _pointer else None
    if live and llmc.doc_sha(live["doc"] or {}) == sha:
        version = str(live["version"])
        _set_pointer(
            version=version,
            sha=sha,
            doc=live["doc"],
            published_at=live.get("published_at"),
            actor=live.get("actor"),
            note=live.get("note"),
        )
        materialize(version, live["doc"])
        degraded = False
        # 本进程本来就在这版 = 纯幂等；本进程落后 = 把它捡起来对齐真源
        log_with(log, "info", "llm_publish_noop" if prev_sha == sha else "llm_config_adopted",
                 version=version, actor=actor)
        # 内容没变就不推总线：agent 按指纹收敛，重复推送只会把 q.cfg 的最新位占掉
        return {"version": version, "sha": sha, "noop": True, "materialized": None, "mq": {}}

    today = date.today().isoformat()
    existing = [r["version"] for r in await db.config_history(KIND, limit=50)]
    from .hotreload import bump_version

    version = bump_version(existing, "", today)
    stamped = dict(body)
    stamped["meta"] = {"version": version, "sha": sha}

    await db.config_publish(
        kind=KIND, version=version, sha256=sha, doc=stamped, note=note, actor=actor
    )
    row = await db.config_published(KIND) or {}
    _set_pointer(
        version=version,
        sha=sha,
        doc=stamped,
        published_at=row.get("published_at"),
        actor=actor,
        note=note,
    )
    file_path = materialize(version, stamped)
    degraded = False
    counters.inc("ci_llm_config_published_total")
    log_with(log, "info", "llm_config_published", version=version, sha=sha[:12],
             actor=actor, note=str(note)[:200], file=file_path)

    mq = await notify(bus, version=version, sha=sha, doc=stamped) if bus else {"skipped": "bus 未就绪"}
    return {"version": version, "sha": sha, "noop": False, "materialized": file_path, "mq": mq}


async def notify(bus: bus_mod.Bus | None, *, version: str, sha: str, doc: dict) -> dict[str, str]:
    """逐 mode 推送一代配置，返回 ``{mode_key: ok|unroutable|error:...}``。

    逐 mode 单发（各自的精确绑定键）是刻意的：mandatory 之下每个 agent 的队列
    存在与否都能被点名，一条广播做不到。全部 unroutable 通常是「编排层升级了、
    broker 权限/拓扑还没重建」—— 日志直接把这层意思说出来。
    """
    if bus is None:
        return {"skipped": "bus 未就绪"}
    msg = llmc.make_config_message(kind=llmc.KIND_LLM, version=version, sha=sha, doc=doc)
    results: dict[str, str] = {}
    for mode_key in bus_config.mode_keys():
        try:
            res = await bus.publish_config(mode_key, msg)
            results[mode_key] = "unroutable" if bus_mod.is_unroutable(res) else "ok"
        except Exception as exc:
            results[mode_key] = f"error:{str(exc)[:80]}"
    bad = {k: v for k, v in results.items() if v != "ok"}
    if bad:
        counters.inc("ci_llm_config_notify_failed_total", n=len(bad))
        log_with(log, "warn", "llm_config_notify_degraded", version=version,
                 bad=dict(list(bad.items())[:6]),
                 hint="队列没绑上=broker 拓扑没重建（重跑 tools/setup_broker.py + 重新部署）；"
                      "agent 侧仍有周期 HTTP 拉取兜底")
    else:
        log_with(log, "info", "llm_config_notified", version=version, modes=len(results))
    return results


async def rollback(db: Any, to_version: str, *, actor: str, bus=None) -> dict[str, Any]:
    """回滚 = 把历史那版的**内容**重新发布一次（回滚也走全部门，与 nodes 同一口径）。"""
    row = await db.config_revision(KIND, to_version)
    if not row:
        raise LlmPublishError(f"库里没有版本 {to_version}（kind={KIND}）")
    return await publish(
        db, copy.deepcopy(row["doc"]), note=f"回滚到 {to_version}", actor=actor, bus=bus
    )


# ------------------------------------------------------------------- 启动装载
async def startup(db: Any) -> dict[str, Any]:
    """进程启动：库里 published 那版 → 校验 → 换指针。三条退路与 nodes 同构。"""
    global degraded
    try:
        row = await db.config_published(KIND)
    except Exception as exc:
        degraded = True
        counters.inc("ci_llm_config_degraded_total", why="pg_unavailable")
        log_with(log, "error", "llm_config_pg_unavailable", err=str(exc)[:300])
        return status()
    if row is None:
        log_with(log, "info", "llm_config_empty", why="库里还没有发布过的世代")
        return status()
    version = str(row["version"])
    body = copy.deepcopy(row["doc"] or {})
    try:
        body = llmc.validate_doc(body)
    except llmc.LlmConfigError as exc:
        degraded = True
        counters.inc("ci_llm_config_degraded_total", why="bad_pg_revision")
        log_with(log, "error", "llm_config_pg_invalid", version=version, err=str(exc)[:400])
        return status()
    sha = llmc.doc_sha(body)  # 指纹永远由内容算，不采信 meta 里的旧值
    stamped = dict(body)
    stamped["meta"] = {"version": version, "sha": sha}
    _set_pointer(
        version=version,
        sha=sha,
        doc=stamped,
        published_at=row.get("published_at"),
        actor=row.get("actor"),
        note=row.get("note"),
    )
    try:
        materialize(version, stamped)
    except OSError as exc:
        # 物化只是排障便利；失败不影响内存指针生效，喊一声就行
        log_with(log, "warn", "llm_config_materialize_failed", err=str(exc)[:200])
    log_with(log, "info", "llm_config_from_pg", version=version, sha=sha[:12])
    return status()


def status() -> dict[str, Any]:
    """给 /api/config 与发布响应用的摘要。**文档里带 api_key，摘要只给打码版。**"""
    return {
        "published": _pointer is not None,
        "version": _pointer["version"] if _pointer else None,
        "sha": _pointer["sha"][:12] if _pointer else None,
        "published_at": _pointer["published_at"] if _pointer else None,
        "actor": _pointer["actor"] if _pointer else None,
        "agents_overridden": len(_pointer["doc"].get("agents") or {}) if _pointer else 0,
        # 模型池的名字清单与默认那一份：设置页与排障一眼看出「配了几份、默认用谁」
        "models": llmc.model_names(_pointer["doc"] if _pointer else None),
        "active": llmc.active_model(_pointer["doc"] if _pointer else None),
        "degraded": degraded,
    }
