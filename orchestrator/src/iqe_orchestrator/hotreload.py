"""节点配置的发布与启动装载（doc 09 §5 / §6.1，P4）。

一句话：**PG 是真源，文件是运行时读取路径，内存指针是生效开关**。
发布必须按 `校验 → 写 PG → 物化文件 → 换指针` 的顺序走，任何一步失败都停在原地，
绝不出现「内存里是新配置、库里没有」或者「库里有、文件没落地」的半截状态。

热更新只做一件事：换 `node_registry` 的世代指针。不重编译图、不重启进程、
不 `compile()`、不碰 `cfg`（那些都在 doc 09 §5.5 的「明确不能热更」清单里）。
"""

from __future__ import annotations

import copy
import json
import logging
from datetime import date
from pathlib import Path
from typing import Any

from iqe_orchestrator.common import node_registry as nr
from iqe_orchestrator.common.logs import counters, log_with

log = logging.getLogger("orchestrator.hotreload")

#: config_revisions.kind 的取值；契约 JSON 与工作流的编辑接口后置（doc 09 决策 D4）。
KIND = "nodes"

#: 装载退回了镜像内基线（PG 不可用，或库里那版本身不合法）。/readyz 会带出来。
degraded = False


class HotReloadError(ValueError):
    """发布 / 回滚被拒。调用方（P5 的 admin API）直接翻成 4xx。"""


# ----------------------------------------------------------------------- 物化
def materialize(snap: nr.Snapshot) -> Path:
    """把一代配置写到 ``<PLANS_DIR>/nodes/``：``current.json`` + ``<version>.json``。

    原子写：先 ``.tmp`` 再原子改名。排障时按版本号取文件就是回滚的原材料，
    所以两份都要写，而不是只覆盖 current。
    """
    d = nr.export_dir()
    d.mkdir(parents=True, exist_ok=True)
    text = json.dumps(snap.doc, ensure_ascii=False, indent=2) + "\n"
    for name in (f"{snap.version}.json", "current.json"):
        target = d / name
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)  # 同一目录内改名，原子
    return d / "current.json"


def bump_version(existing_versions: list[str], current_version: str, today: str) -> str:
    """新版本号 = 当天已用过的最大序号 + 1（与 gen 脚本的 ``next_version`` 同构）。

    公开函数：LLM 配置（llm_publish）用的是**同一条版本号规则**，复制一份必过期。
    """
    # 版本号形如 ``2026-11-27.3``：日期里是短横线，所以按点切恰好两段。
    nums = [
        int(v.split(".")[1])
        for v in [*existing_versions, current_version]
        if v.startswith(f"{today}.") and len(v.split(".")) == 2
    ]
    return f"{today}.{max(nums, default=0) + 1}"


def _stamp(doc: dict[str, Any], version: str, sha: str) -> dict[str, Any]:
    """把世代身份写进 ``meta``：文档里的版本必须和库里的行一致，否则排障时对不上。"""
    meta = doc.setdefault("meta", {})
    meta["version"] = version
    meta["sha"] = sha
    return doc


# ----------------------------------------------------------------------- 发布
async def publish(
    db: Any,
    doc: dict[str, Any],
    *,
    note: str,
    actor: str,
) -> nr.Snapshot:
    """发布一代节点配置。返回换上去的快照；失败抛 HotReloadError 且世代不变。

    「算不算变更」跟的是**库里 published 那一版的内容**，不是本进程内存里的指针：
    真源是 PG，别的进程（或另一个副本）可能已经抢先发布了同一份内容。
    """
    global degraded
    body = json.loads(json.dumps(doc, ensure_ascii=False))  # 深拷贝：别动调用方的对象
    sha = nr.doc_sha(body)
    current = nr.current()
    live = await db.config_published(KIND)
    live_sha = nr.doc_sha(live["doc"]) if live else None

    if live_sha == sha:
        # 库里已经是这份内容：不再造新版本。本进程落后就把它捡起来（对齐真源），
        # 已经一致就是纯幂等，什么都不做。
        version = str(live["version"])
        if current.sha == sha:
            log_with(log, "info", "nodes_publish_noop", version=current.version, actor=actor)
            return current
        snap = nr.snapshot_from_doc(_stamp(body, version, sha), origin=f"pg:{version}")
        materialize(snap)
        nr.swap(snap)
        degraded = False
        log_with(
            log,
            "info",
            "nodes_config_adopted",
            version=version,
            from_version=current.version,
            actor=actor,
        )
        return snap

    if live is None and sha == current.sha:
        # 全新的库（还没登记过任何版本）：别把镜像基线当成一次「变更」发布出去。
        log_with(log, "info", "nodes_publish_noop", version=current.version, actor=actor)
        return current

    today = date.today().isoformat()
    existing = [r["version"] for r in await db.config_history(KIND, limit=50)]
    version = bump_version(existing, current.version, today)
    stamped = _stamp(body, version, sha)

    try:
        snap = nr.snapshot_from_doc(stamped, origin=f"pg:{version}")
    except nr.NodeRegistryError as exc:
        counters.inc("ci_nodes_publish_rejected_total")
        raise HotReloadError(str(exc)) from exc

    await db.config_publish(
        kind=KIND, version=version, sha256=sha, doc=snap.doc, note=note, actor=actor
    )
    path = materialize(snap)
    nr.swap(snap)
    degraded = False
    counters.inc("ci_nodes_publish_total")
    log_with(
        log,
        "info",
        "nodes_published",
        version=version,
        sha=sha[:12],
        actor=actor,
        note=note[:200],
        file=str(path),
        from_version=current.version,
    )
    return snap


async def rollback(db: Any, to_version: str, *, actor: str) -> nr.Snapshot:
    """回滚 = 把历史里那一版的**内容**重新发布一次（doc 09 §5.4：回滚也走全部门）。"""
    row = await db.config_revision(KIND, to_version)
    if not row:
        raise HotReloadError(f"库里没有版本 {to_version}（kind={KIND}）")
    return await publish(
        db,
        row["doc"],
        note=f"回滚到 {to_version}",
        actor=actor,
    )


# ------------------------------------------------------------------- 启动装载
async def startup(db: Any) -> dict[str, Any]:
    """进程启动时的装载：PG published 版 → 校验 → 物化 → 换指针。

    三条退路，按「宁可退回镜像基线也不要起不来」排序：

    1. PG 连不上 / 查不到 → 用镜像内 v1，``degraded_config=True``；
    2. 库里那版校验不过（有人直接改了表）→ 同样退回 v1，并把问题打进日志；
    3. 库里一版都没有 → 把镜像 v1 登记进去，之后的发布都有历史可回。
    """
    global degraded
    image = nr.load()  # 打包时就校验过；真读不出来说明镜像坏了，让它抛
    row: dict[str, Any] | None = None
    try:
        row = await db.config_published(KIND)
    except Exception as exc:
        degraded = True
        counters.inc("ci_nodes_config_degraded_total", why="pg_unavailable")
        log_with(
            log, "error", "nodes_config_pg_unavailable", err=str(exc)[:300], using=image.version
        )
        nr.swap(image)
        return status()

    if row is None:
        try:
            await db.config_seed(kind=KIND, version=image.version, sha256=image.sha, doc=image.doc)
        except Exception as exc:
            degraded = True
            log_with(log, "warn", "nodes_config_seed_failed", err=str(exc)[:300])
        nr.swap(image)
        log_with(log, "info", "nodes_config_seeded", version=image.version)
        return status()

    version = str(row["version"])
    body = copy.deepcopy(row["doc"] or {})
    sha = nr.doc_sha(body)  # 指纹永远由内容算，不采信表里的 sha 字段
    if version == image.version and sha == image.sha:
        nr.swap(image)  # 库里就是镜像基线，没必要再解析一遍
        log_with(log, "info", "nodes_config_from_image", version=version)
        return status()

    # 世代身份以库里的行为准：有人直接往表里塞过文档时，doc.meta 里可能还是旧号。
    _stamp(body, version, sha)

    try:
        snap = nr.snapshot_from_doc(body, origin=f"pg:{version}")
    except nr.NodeRegistryError as exc:
        degraded = True
        counters.inc("ci_nodes_config_degraded_total", why="bad_pg_revision")
        log_with(
            log,
            "error",
            "nodes_config_pg_invalid",
            version=version,
            err=str(exc)[:500],
            using=image.version,
        )
        nr.swap(image)
        return status()

    materialize(snap)
    nr.swap(snap)
    log_with(log, "info", "nodes_config_from_pg", version=snap.version, sha=snap.sha[:12])
    return status()


def status() -> dict[str, Any]:
    """给 /readyz 与 /api/config 看的配置世代摘要。"""
    snap = nr.current()
    return {
        "nodes_version": snap.version,
        "nodes_sha": snap.sha[:12],
        "nodes_origin": snap.origin,
        "degraded_config": degraded,
        "nodes_history": [
            {"version": s.version, "sha": s.sha[:12], "origin": s.origin} for s in nr.history()
        ],
    }
