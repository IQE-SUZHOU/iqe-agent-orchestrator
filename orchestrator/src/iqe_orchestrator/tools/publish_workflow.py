#!/usr/bin/env python3
"""把画布编译成 workflow 版本并（可选）发布成生效版本：升级旧环境、回滚、CI 自检都用它。

为什么要有这个命令行工具（而不是只留 HTTP 接口）：
  * 旧环境里 `workflows` 表只有 YAML 镜像（`source='file'`），没有版本行；首次切到
    「唯一 workflow + 版本」需要一条能离线预演、再显式落库的路径，口径照
    tools/migrate_nodes_config.py（默认 dry-run，`--apply` 才写）。
  * 排障时要能回答「这条 case 跑的是哪一版」：`--show` 直接把某版快照打出来。
  * 回滚 = 把历史版本重新设为生效，不需要重新编译，所以 `--activate-only` 单独可用。

    # 预演（不写库）
    PYTHONPATH=orchestrator/src:agents/src PG_DSN=... \\
      python -m iqe_orchestrator.tools.publish_workflow

    # 编译 + 存为新版并生效
    python -m iqe_orchestrator.tools.publish_workflow --apply --note "v2：非回归跳过 6c"

    # 只切换生效版本（回滚到 v1）
    python -m iqe_orchestrator.tools.publish_workflow --activate-only --version 1

    # 看版本链 / 看某一版
    python -m iqe_orchestrator.tools.publish_workflow --history
    python -m iqe_orchestrator.tools.publish_workflow --show 1
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from iqe_orchestrator import workflow_compile as wc
from iqe_orchestrator.common import db as db_mod

VALIDATOR = "workflow-compiler/v1"


def _canvas_path(args: argparse.Namespace) -> Path:
    if args.canvas:
        return Path(args.canvas)
    return Path(__file__).resolve().parents[1] / "workflows" / f"{args.key}.canvas.json"


async def run(args: argparse.Namespace) -> int:
    # 纯编译预演不碰库：CI 里没有 PG 也要能校验画布
    needs_db = bool(args.apply or args.history or args.show is not None or args.activate_only)
    db = await db_mod.DB.create(os.environ.get("PG_DSN")) if needs_db else None
    try:
        if args.history:
            rows = await db.workflow_history(args.key, limit=args.limit)
            if not rows:
                print(f"workflow {args.key} 还没有任何版本")
                return 0
            print(f"workflow {args.key} 的版本链：")
            for r in rows:
                mark = "← 生效" if r["active"] else ""
                print(
                    f"  v{r['version']:<3} {r['status']:<9} {r['step_count']} 步 "
                    f"sha={str(r['sha256'])[:12]} {r['actor'] or '-'} {mark}"
                )
            return 0

        if args.show is not None:
            row = await db.workflow_revision(args.key, args.show)
            if not row:
                print(f"没有 {args.key} v{args.show}", file=sys.stderr)
                return 2
            print(json.dumps(row, ensure_ascii=False, indent=2, default=str))
            return 0

        if args.activate_only:
            row = await db.workflow_publish(key=args.key, version=args.version, actor=args.actor)
            print(f"已把 {args.key} v{row['version']} 设为生效版本（sha={row['sha256'][:12]}）")
            return 0

        path = _canvas_path(args)
        if not path.exists():
            print(f"画布不存在：{path}", file=sys.stderr)
            return 2
        canvas = json.loads(path.read_text(encoding="utf-8"))
        result = wc.compile_canvas(canvas, key=args.key)
        print(
            f"画布 {path.name}：{len(canvas.get('nodes') or [])} 节点 → {result['step_count']} 步 "
            f"sha={result['sha256'][:12]}"
        )
        for err in result["canvas_violations"]:
            print(f"  画布违规 {err['path']}: {err['message']}", file=sys.stderr)
        for err in result["violations"]:
            print(f"  计划违规: {err}", file=sys.stderr)
        if not result["ok"]:
            print("编译未通过，不落库。", file=sys.stderr)
            return 1
        if not args.apply:
            print("dry-run：未写库。加 --apply 才存版本并生效。")
            print(json.dumps(result["steps"], ensure_ascii=False)[:400])
            return 0

        saved = await db.workflow_revision_put(
            key=result["key"],
            canvas=result["canvas"],
            steps=result["steps"],
            branch_map=wc.branch_map_from_canvas(canvas),
            title=result["title"],
            validator=VALIDATOR,
            note=args.note,
            actor=args.actor,
        )
        row = await db.workflow_publish(key=result["key"], version=saved["version"], actor=args.actor)
        active = await db.workflow_active(result["key"])
        print(
            f"已发布 {result['key']} v{row['version']}（sha={row['sha256'][:12]}），"
            f"当前生效 v{(active or {}).get('version')}"
        )
        print("提醒：切换只影响此后新建的 case；进行中的 case 仍按自己绑定的版本跑完。")
        return 0
    finally:
        if db is not None:
            await db.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="编译并发布唯一 workflow 的版本")
    ap.add_argument("--key", default=wc.WORKFLOW_KEY, help=f"workflow key（默认 {wc.WORKFLOW_KEY}）")
    ap.add_argument("--canvas", help="画布 JSON 路径（默认包内 workflows/<key>.canvas.json）")
    ap.add_argument("--apply", action="store_true", help="真正写库：存新版并设为生效")
    ap.add_argument("--note", default=None, help="版本说明（进 workflow_revisions.note）")
    ap.add_argument("--actor", default=os.environ.get("USER", "cli"), help="操作者")
    ap.add_argument("--activate-only", action="store_true", help="只切换生效版本（回滚），不重新编译")
    ap.add_argument("--version", type=int, default=None, help="配合 --activate-only 指定版本号")
    ap.add_argument("--history", action="store_true", help="打印版本链")
    ap.add_argument("--show", type=int, default=None, help="打印某一版快照")
    ap.add_argument("--limit", type=int, default=20, help="--history 的条数")
    args = ap.parse_args()
    if args.activate_only and args.version is None:
        ap.error("--activate-only 需要 --version")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
