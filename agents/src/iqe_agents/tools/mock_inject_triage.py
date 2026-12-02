#!/usr/bin/env python3
"""向指定 agent 的命令队列注入一条模拟命令（envelope.command），观察 triage 等 agent 的
入队 → 处理 → 发回编排层结果队列 的完整链路。

用法（容器内）：
    python mock_inject_triage.py                 # triage.classify 默认 1 条
    python mock_inject_triage.py -n 15           # 发 15 条（case_id 不同）
    python mock_inject_triage.py --stage reviewer --action gate1 --case C-xxx
          # 换 agent：改 --stage/--action/--payload-json（payload 需含 mode+input）

原理：构造 envelope.make_command（schema v1，ci.cmd 路由），发到
q.agent.<stage>.<mode>（该 agent 唯一收队列），agent prefetch=1 手动 ack，
跑 mock handler（150–500ms）后发回 ci.result.<stage>.<mode> → q.orch.<stage>.<mode>。
本脚本纯发命令，不连编排层状态机；结果观察用 rabbitmqctl / PG results / agent 日志。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid

# 容器内 iqe_agents 装在 site-packages；本脚本随部署放在包外，用环境变量指定包路径
# （allinone 容器内 iqe_agents 已 pip 安装，可直接 import）。


def build_envelope(stage: str, action: str, case_id: str, payload: dict, scenario: str) -> dict:
    """构造 command envelope（与编排层 dispatch 同构，但纯发不收）。"""
    from iqe_agents.common import envelope

    payload.setdefault("mode", action)
    env = envelope.make_command(
        stage=stage,
        action=action,
        payload=payload,
        run_id=f"mock{uuid.uuid4().hex[:8]}",
        step_id=f"m{action[:12]}",
        attempt=1,
        case_id=case_id,
        mode=action,
        scenario_hint=scenario,
    )
    return env


async def send_one(env: dict, rk: str, durable: bool = True) -> str:
    """发到 ci.cmd exchange（routing_key 精确到 stage.mode，落到 q.agent.<stage>.<mode>）。"""
    import aio_pika
    from iqe_agents.common import envelope

    amqp_url = os.environ.get("AMQP_URL") or "amqp://ci_orch:ci-demo-pass@127.0.0.1:5672/ci"
    conn = await aio_pika.connect_robust(amqp_url)
    try:
        ch = await conn.channel()
        ex = await ch.declare_exchange("ci.cmd", aio_pika.ExchangeType.TOPIC, durable=True)
        q = "q.agent." + rk.removeprefix("ci.cmd.")
        # passive 声明校验队列存在（agent 启动时已建），不重复声明
        await ch.declare_queue(q, durable=durable, passive=True)
        msg = aio_pika.Message(
            body=envelope.dump(env),
            delivery_mode=2,
            message_id=env["msg_id"],
            correlation_id=env["correlation_id"],
        )
        await ex.publish(msg, routing_key=rk)
        return rk
    finally:
        await conn.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=1, help="发送条数（每条 case_id 不同）")
    ap.add_argument("--stage", default="triage")
    ap.add_argument("--action", default="classify")
    ap.add_argument("--scenario", default="default")
    ap.add_argument("--case-id", default=None, help="固定 case_id；缺省每条形如 DEMO-xxxx")
    ap.add_argument(
        "--payload-json",
        default=None,
        help="payload JSON（需含 input 字典）；缺省按 stage 给最小合法 input",
    )
    args = ap.parse_args()

    payload = json.loads(args.payload_json) if args.payload_json else None

    if payload is None:
        # 各 agent 的最小合法 input（log_excerpt 缺省回退夹具；required 字段补齐）
        payloads = {
            "triage": {
                "input": {
                    "case_id": None,
                    "job": "os-staging-image",
                    "signal": "error",
                    "signature": "gfx:crash:mock",
                    "source": "mock",
                }
            },
            "reviewer": {
                "input": {
                    "case_id": None,
                    "gate": args.action,
                    "rca": "driver",
                    "component": "gfx",
                    "signature": "gfx:crash:mock",
                    "path": "external",
                }
            },
            "reproduction": {
                "input": {
                    "case_id": None,
                    "job": "os-staging-image",
                    "signature": "gfx:crash:mock",
                    "focus": "repro" if args.action == "verify" else "evidence",
                }
            },
            "regression": {
                "input": {
                    "case_id": None,
                    "job": "os-staging-image",
                    "signature": "gfx:crash:mock",
                    "change_window": ["c1", "c2"] if args.action == "bisect" else [],
                }
            },
            "reporting": {
                "input": {
                    "case_id": None,
                    "day": None,
                    "kind": "case",
                }
            },
        }
        payload = payloads.get(args.stage, {"input": {"case_id": None, "job": "j", "signal": "error", "signature": "s", "source": "mock"}})

    rk = f"ci.cmd.{args.stage}.{args.action}"
    sent = []
    for i in range(args.n):
        case_id = args.case_id or f"DEMO-{uuid.uuid4().hex[:8]}"
        p = json.loads(json.dumps(payload))
        p["input"]["case_id"] = case_id
        env = build_envelope(args.stage, args.action, case_id, p, args.scenario)
        rk_used = asyncio.run(send_one(env, rk))
        sent.append(case_id)
        print(f"sent #{i+1}/{args.n}  case_id={case_id}  routing_key={rk_used}")
    print(f"\n共发 {len(sent)} 条 → q.agent.{args.stage}.{args.action}")
    print(f"观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.{args.stage}.{args.action}|q.orch.{args.stage}.{args.action}'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
