"""端到端用的最小编排层实例：真网关 + 真发布路径，只有存储是假的（内存）。

为什么要有这个脚本：``test-llm-hotreload.sh`` 要证明的是「IQE 发布新一代 → DSH 不重启就用上」。
把整条编排层连上真 PG 也能证，但那条路上有太多与本次验证无关的东西（PG、总线、12 个 agent）。
所以这里只留三样真东西：

* ``llm_gateway.router`` —— 真的路由代码，一行都不换；
* ``llm_publish.publish()`` —— 真的发布路径（校验、密钥继承、指纹、世代号）；
* 假 db 只实现 ``publish()`` 用到的那三个方法，语义照抄真库（published 只有一版、history 新→旧）。

用法（用仓库那个 .oh-py 起，别用裸 python——共享 venv 的 editable 安装指向主 worktree）：

    .oh-py openHarness/scripts/llm-gateway-e2e.py --port 8180
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

from iqe_orchestrator import llm_gateway as G
from iqe_orchestrator import llm_publish as llmpub

app = FastAPI(title="iqe-llm-gateway-e2e")
app.include_router(G.router)


class FakeDb:
    """只实现 publish 用到的三个方法；语义照抄真库，别让测试骗自己。"""

    def __init__(self) -> None:
        self.published: dict[str, Any] | None = None
        self.history: list[dict[str, Any]] = []

    async def config_published(self, kind: str) -> dict[str, Any] | None:
        return self.published

    async def config_history(self, kind: str, limit: int = 20, include_doc: bool = False) -> list[dict[str, Any]]:
        return list(reversed(self.history))[:limit]

    async def config_publish(self, *, kind: str, version: str, sha256: str, doc: dict,
                             note: str, actor: str) -> None:
        row = {"kind": kind, "version": version, "sha256": sha256, "doc": doc, "note": note,
               "actor": actor, "status": "published", "created_at": "e2e", "published_at": version}
        self.history.append(row)
        self.published = row


DB = FakeDb()


class PublishIn(BaseModel):
    doc: dict
    note: str = "e2e"


@app.post("/e2e/publish")
async def publish(req: PublishIn) -> dict[str, Any]:
    """真发布。返回里带 ``noop``，脚本据此确认「切 active 确实产生了新一代」。"""
    return await llmpub.publish(DB, req.doc, note=req.note, actor="e2e", bus=None)


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    return {"ok": True, "gateway": "/api/llm/gateway/v1/chat/completions",
            "published": llmpub.current() is not None}


@app.post("/e2e/reset")
async def reset() -> dict[str, Any]:
    global DB
    DB = FakeDb()
    llmpub._pointer = None
    return {"ok": True}


# 与编排层同名的那条读法也在，脚本用它核对「设置页看到的那一代」与网关用的是同一代
@app.get("/api/llm/config")
async def api_llm_config() -> dict[str, Any]:
    from iqe_orchestrator.common import llm_config as llmc

    ptr = llmpub.current()
    doc = ptr["doc"] if ptr else None
    return {"published": ptr is not None, "version": ptr and ptr["version"], "sha": ptr and ptr["sha"],
            "doc": llmc.mask_doc(doc), "degraded": llmpub.degraded}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8180)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    import uvicorn

    # 网关每次路由都记一行（不含密钥）；uvicorn 的 access 行也要在——
    # 「DSH 的请求到底有没有到网关」只能靠这两样东西分辨
    import logging

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s :: %(message)s")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
