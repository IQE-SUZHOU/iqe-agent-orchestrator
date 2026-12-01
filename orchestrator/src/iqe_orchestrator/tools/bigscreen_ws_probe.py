#!/usr/bin/env python
"""大屏 WebSocket 现场探针：``make bigscreen-probe`` 或 ``ci-bigscreen-probe [秒数] [url]``。

为什么要有这个脚本：前端（2D ``web-ui/bigscreen`` 与 3D ``bigscreen3d``）是「缺一个键就
整条丢掉」的写法，而 3D 目录里连一行网络代码都没有，出问题时没人能替后端说清
「是接口没推还是画面没画」。这个探针按前端实际的收帧方式连一次，把证据打成一份 JSON。

它验证的是 ``bigscreen3d/docs/backend-api.md`` 的验收条目，不是单元测试：
``orchestrator/tests/test_bigscreen_api.py`` 用 TestClient 测帧的形状，
这里测的是**运行中的进程**在真实流量下的节奏（首帧多快、flow 有没有、死信有没有）。

约定与前端逐字对齐（改动前先读 ``live.ts:378-412``）：

- 首帧必须是 ``snapshot``，且 **1s 内**到（前端拿它当「接到线了」的依据）；
- 订阅帧用 ``type`` 键（2D 用 ``type``，3D 文档示例用 ``action``，后端两个都认）；
- 收到 ``ping`` 必须回 ``{"type":"pong"}``，否则服务端以为连接死了；
- ``flow.items[]`` 的 ``from_mode``/``to_mode`` **任一为 null 就是废帧**：2D 的
  ``normalizeFlowItem`` 会直接丢弃，画面上等于没这条流量。
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections import Counter
from typing import Any

try:
    import websockets
except ImportError as exc:  # pragma: no cover - uvicorn[standard] 会带进来
    print("缺少 websockets 库：pip install 'uvicorn[standard]'", file=sys.stderr)
    raise SystemExit(2) from exc

DEFAULT_URL = "ws://127.0.0.1:8080/ws/bigscreen"
#: 5 个 topic 是 3D 的订法（2D 只订 4 个，少 node_status）
TOPICS = ["topology", "agent_metrics", "flow", "node_status", "dlq"]
#: 一帧等 10s 还没来就算线断了（服务端最慢周期是 ping 15s，正常不会触发）
RECV_TIMEOUT_S = 10


async def probe(url: str, seconds: float) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    edges: dict[str, dict] = {}
    problems: list[str] = []
    dlq_frames: list[dict] = []
    first_type = ""
    first_after = -1.0
    agent_rows = node_rows = ping_seen = 0
    subscribed: dict = {}

    async with websockets.connect(url, max_size=4_000_000) as ws:
        t0 = asyncio.get_running_loop().time()
        await ws.send(json.dumps({"type": "subscribe", "topics": TOPICS, "interval_ms": 2000}))
        while asyncio.get_running_loop().time() - t0 < seconds:
            try:
                raw = await asyncio.wait_for(ws.recv(), RECV_TIMEOUT_S)
            except TimeoutError:  # 3.11+ 里 asyncio.TimeoutError 就是它
                problems.append(f"{RECV_TIMEOUT_S}s 内没有任何帧")
                break
            except websockets.ConnectionClosed as exc:
                problems.append(f"连接断开：{exc}")
                break
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                problems.append(f"收到非 JSON 帧：{str(raw)[:80]}")
                continue
            frame_type = str(msg.get("type") or "?")
            if first_type == "":
                first_type = frame_type
                first_after = asyncio.get_running_loop().time() - t0
            counts[frame_type] += 1

            if frame_type == "subscribed":
                subscribed = msg
            elif frame_type == "ping":
                ping_seen += 1
                await ws.send(json.dumps({"type": "pong"}))
            elif frame_type == "error":
                problems.append(f"服务端 error 帧：{msg}")
            elif frame_type in ("snapshot", "agent_metrics"):
                agent_rows = len(msg.get("agents") or [])
                if agent_rows != 12:
                    problems.append(f"{frame_type}.agents 应 12 条，实为 {agent_rows}")
                if any(not r.get("mode_key") for r in msg.get("agents") or []):
                    problems.append(f"{frame_type} 有 mode_key 为空的行（前端匹配不上节点）")
            elif frame_type == "node_status":
                node_rows = len(msg.get("items") or [])
                if node_rows != 12:
                    problems.append(f"node_status.items 应 12 条，实为 {node_rows}")
            elif frame_type == "flow":
                for it in msg.get("items") or []:
                    frm, to = it.get("from_mode"), it.get("to_mode")
                    if frm is None or to is None:
                        problems.append(f"flow item 缺 from/to（2D 会整条丢掉）：{it}")
                        continue
                    edges[f"{frm} -> {to}"] = it
            elif frame_type == "dlq":
                items = msg.get("items") or []
                if not items:
                    problems.append("dlq 帧的 items 是空的")
                dlq_frames.extend(items)

    return {
        "url": url,
        "seconds": seconds,
        "first_frame": {"type": first_type, "after_s": round(first_after, 3)},
        "counts": dict(counts),
        "subscribed": subscribed,
        "ping_sent_back": ping_seen,
        "agent_rows": agent_rows,
        "node_status_rows": node_rows,
        "distinct_edges": len(edges),
        "edges": sorted(edges),
        "dlq_frames": dlq_frames[:5],
        "problems": problems,
        # 判定口径写在 doc 11 §8：首帧 snapshot ≤1s、有 flow、没有任何废帧/错误帧
        "ok": not problems
        and first_type == "snapshot"
        and first_after <= 1.0
        and counts.get("flow", 0) > 0,
    }


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 30.0
    url = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_URL
    summary = asyncio.run(probe(url, seconds))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
