"""3D/2D 大屏的对外接口：`WS /ws/bigscreen` 与 `GET /api/bigscreen/snapshot`。

帧的字段口径在 ``docs/backend-api.md``（前端写的契约）与
``docs/architecture/11-3D大屏后端接口实现与差异裁决.md``（本仓的裁决）里，这里只写传输层的事。

为什么 WS 端点单独一个模块、还挂在 ``/ws/`` 而不是 ``/api/``：
2D 大屏的 ``live.ts`` 直接连 ``ws(s)://<同一个 host>/ws/bigscreen``，
和页面同源，不额外开端口、不引鉴权；而 ``web.py`` 只挂了 ``/ui``，``/ws/*`` 不会被吃掉。
"""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .bigscreen_hub import HUB, Client

log = logging.getLogger("orchestrator.bigscreen.ws")

router = APIRouter()


async def _pump(client: Client) -> None:
    """唯一的发送者：一个连接只有一个写入口，帧才不会交错成半条 JSON。"""
    try:
        while True:
            frame = await client.queue.get()
            await client.ws.send_json(frame)
    except Exception:
        pass


def _enqueue(client: Client, frame: dict) -> None:
    try:
        client.queue.put_nowait(frame)
    except asyncio.QueueFull:  # pragma: no cover - 刚 attach 不可能满
        pass


async def _handle_incoming(client: Client, raw: str) -> None:
    """入站帧：``subscribe`` 改订阅、``snapshot`` 现点一次全量、``ping`` 回 pong。

    ``type`` 和 ``action`` 都认：契约文档里客户端首帧用的是 ``type``，
    而 ``action`` 是本地探针惯用的写法，两端不该因为这一个键名对不上。
    """
    try:
        msg = json.loads(raw)
    except json.JSONDecodeError:
        _enqueue(client, {"type": "error", "code": "bad_frame", "detail": "不是合法 JSON"})
        return
    if not isinstance(msg, dict):
        _enqueue(client, {"type": "error", "code": "bad_frame", "detail": "顶层不是对象"})
        return
    kind = str(msg.get("type") or msg.get("action") or "")
    if kind == "subscribe":
        HUB.subscribe(client, msg.get("topics"), msg.get("interval_ms"))
        _enqueue(
            client,
            {
                "type": "subscribed",
                "topics": sorted(client.topics),
                "interval_ms": client.interval_ms,
                "server_cycles": {"flow_ms": 1000, "agent_metrics_ms": 2000, "ping_ms": 15000},
            },
        )
    elif kind == "snapshot":
        _enqueue(client, await HUB.snapshot_payload())
    elif kind == "ping":
        _enqueue(client, {"type": "pong"})


@router.websocket("/ws/bigscreen")
async def bigscreen_ws(ws: WebSocket) -> None:
    """大屏实时通道。无鉴权（只在内网/演示机开，出内网在前面加反代白名单）。"""
    await ws.accept()
    client = HUB.attach(ws)
    # 首帧必须是 snapshot：契约要求「连上就有一帧全量」，重连后同理（attach 即重连）。
    _enqueue(client, await HUB.snapshot_payload())
    pump = asyncio.create_task(_pump(client))
    try:
        while True:
            raw = await ws.receive_text()
            await _handle_incoming(client, raw)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        log.debug("bigscreen_ws_read_error %s", str(exc)[:160])
    finally:
        pump.cancel()
        HUB.detach(client)


@router.get("/api/bigscreen/snapshot")
async def bigscreen_snapshot() -> dict:
    """一次性聚合快照，字段与 ``snapshot`` 帧同名（无 WS 部署 / 回归冒烟用）。"""
    return await HUB.snapshot_payload()
