#!/usr/bin/env python3
"""把**打包版** nodes.json 发布成库里当前世代：升级旧环境用（docs/architecture/12 D11）。

场景：``config_revisions`` 里 published 的那行是拆分前塞进去的（13 个节点、含
``reporting.daily`` 与 ``daily_report`` 产出器）。运行时以库为准，于是每次启动都会打一条

    nodes_config_pg_invalid ... using=2026-12-01.2

编排层虽然能用（退回镜像基线），但 ``degraded_config=true`` 会一直挂在 /readyz 上，
而且下一次热配置发布是在这版坏文档上改的。所以这里显式把打包版发布成新世代：
**旧行退成 retired，不删**（世代历史是审计线索，删了就说不清谁在什么时候改的）。

默认 dry-run，``--apply`` 才写。

    PYTHONPATH=orchestrator/src:agents/src \\
      PG_DSN=postgresql://ci_triage_app:***@127.0.0.1:5432/ci_triage \\
      python -m iqe_orchestrator.tools.migrate_nodes_config --apply
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from iqe_orchestrator.common import db as db_mod
from iqe_orchestrator.common import node_registry as nr

KIND = "nodes"
NOTE = "队列按 mode 拆分：废 reporting.daily 假 mode，节点 13→12（docs/architecture/12 D11）"


async def run(apply: bool) -> int:
    image = nr.load()  # 打包版：读不出来就是镜像坏了，让它抛，别拿半成品去发布
    print(
        f"打包基线：version={image.version} sha={image.sha[:12]} 节点={len(image.doc.get('nodes') or [])}"
    )

    db = await db_mod.DB.create(os.environ.get("PG_DSN"))
    try:
        current = await db.config_published(KIND)
        if current is None:
            print("库里还没有 published 世代：编排层首次启动会自己 seed，无需这个工具。")
            return 0
        cur_version = str(current["version"])
        cur_doc = current["doc"] or {}
        cur_nodes = len(cur_doc.get("nodes") or [])
        print(f"库里现世代：version={cur_version} 节点={cur_nodes} actor={current.get('actor')}")
        if cur_version == image.version:
            print("已经是同一世代，无需迁移。")
            return 0

        # 旧世代是不是真的不合法，决定了这次迁移是「必须」还是「可选」，打出来给运维看清楚
        try:
            body = dict(cur_doc)
            # 和 hotreload._stamp 一样：世代身份由库里的行 + 内容指纹写进 meta，
            # 不这么做就会拿一个「身份对不上」的文档去校验，报出误导性的错。
            body.setdefault("meta", {}).update({"version": cur_version, "sha": nr.doc_sha(body)})
            nr.snapshot_from_doc(body, origin=f"pg:{cur_version}")
            print("旧世代仍可通过校验：本次只是把节点集对齐到打包基线（可跳过）。")
        except nr.NodeRegistryError as exc:
            print(f"旧世代校验不过（就是要迁的原因）：{str(exc)[:200]}")

        if not apply:
            print(
                f"\ndry-run：什么都没写。加 --apply 将发布 version={image.version}（旧行转 retired）。"
            )
            return 0

        await db.config_publish(
            kind=KIND,
            version=image.version,
            sha256=image.sha,
            doc=image.doc,
            note=NOTE,
            actor="migrate",
        )
        after = await db.config_published(KIND)
        if not after:
            print("发布后读不回来：检查 PG_DSN 与 config_revisions 的 kind", file=sys.stderr)
            return 1
        nodes = (after.get("doc") or {}).get("nodes") or []
        print(f"已发布：version={after.get('version')} 节点={len(nodes)}")
        print(
            "下一步重启编排层，日志应出现 nodes_config_from_pg（不再有 nodes_config_pg_invalid）。"
        )
        return 0
    finally:
        await db.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="真正发布（默认只打印对比结果）")
    a = ap.parse_args()
    if not os.environ.get("PG_DSN"):
        print("缺少 PG_DSN", file=sys.stderr)
        return 2
    return asyncio.run(run(a.apply))


if __name__ == "__main__":
    sys.exit(main())
