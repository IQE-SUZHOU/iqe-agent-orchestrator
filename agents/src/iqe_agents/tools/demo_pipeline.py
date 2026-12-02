#!/usr/bin/env python3
"""5 步链路演示：把「编排层发命令 → triage 收 → triage 发结果 → 编排层收」逐步打印出来，
让同事看懂「我负责的 agent 怎么把信息发到指定队列」。

实际机制（agent 在线 in-flight 观察；allinone entrypoint wait -n 不能停 agent 造稳定堆积）：
  ① 模拟编排层发 n 条命令到 q.agent.triage.classify（真发，triage agent 在线 prefetch=1 即时拿走）
  ② q.agent.messages(ready)≈0（drain 快），q.agent.messages_unacknowledged(in-flight) 非 0（agent 处理中 mock 150-500ms）
  ③ triage 消费完 → 真实发结果到 q.orch.triage.classify（durable）
  ④ 编排层 consume_all_results 即时收走（q.orch 常态 0）；本脚本另补发 1 条 result envelope 演示「发结果」骨架
  ⑤ PG stage_runs/evidence 落地（最稳证据）

用法（容器内）：
    demo-pipeline --stage triage --mode classify -n 5
    （console script demo-pipeline，等价 python -m iqe_agents.tools.demo_pipeline）

同事照抄：把自己 agent 的 stage/mode 换成自己的，看 ②③ 的「收/发」骨架即可复刻到自己 agent。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import uuid


def step(n: int, title: str, **kw) -> None:
    print(f"\n{'=' * 64}\n步骤 {n}：{title}\n" + "=" * 64)
    for k, v in kw.items():
        if isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False, indent=2)
        print(f"  {k}: {v}")


_AGENT_PIDS = ["monitor.scan", "triage.classify", "reviewer.gate1", "reviewer.gate2",
               "reviewer.gate3", "remediation.fix", "reproduction.verify",
               "reproduction.evidence", "regression.check", "regression.bisect",
               "ticketing.create", "reporting.case"]


def _agent_pid(stage_mode: str) -> str:
    """[已弃用，保留占位] 返回 python 子进程 pid。allinone wait -n 下不能 STOP/TERM agent（挂容器），
    故 run() 不再调用；保留仅供排查用。精确匹配 /usr/local/bin/python 开头的 python 子（排除 runuser 父与 shell）。"""
    module_map = {
        "monitor.scan": "iqe_agents.monitor.main",
        "triage.classify": "iqe_agents.triage.main",
        "reviewer.gate1": "iqe_agents.reviewer.main",
        "reviewer.gate2": "iqe_agents.reviewer_gate2.main",
        "reviewer.gate3": "iqe_agents.reviewer_gate3.main",
        "remediation.fix": "iqe_agents.remediation.main",
        "reproduction.verify": "iqe_agents.reproduction.main",
        "reproduction.evidence": "iqe_agents.reproduction_evidence.main",
        "regression.check": "iqe_agents.regression.main",
        "regression.bisect": "iqe_agents.regression_bisect.main",
        "ticketing.create": "iqe_agents.ticketing.main",
        "reporting.case": "iqe_agents.reporting.main",
    }
    module = module_map.get(stage_mode)
    if not module:
        return ""
    pat = module
    r = subprocess.run(
        ["sh", "-c",
         f'for p in $(pgrep -f "{pat}" 2>/dev/null); do '
         f'c=$(tr "\\0" " " < /proc/$p/cmdline 2>/dev/null); '
         f'case "$c" in /usr/local/bin/python*) echo $p; break;; esac; done'],
        capture_output=True, text=True,
    )
    return r.stdout.strip()


async def queue_counts(names: list[str]) -> dict[str, dict]:
    """读管理台（rabbitmq_management 插件，15672）的队列计数。用内置 urllib（无新依赖）。"""
    import urllib.request
    import base64

    base = os.environ.get("RABBIT_MGMT", "http://127.0.0.1:15672")
    user = os.environ.get("MGMT_USER", "ci_integration")
    pwd = os.environ.get("MGMT_PASS", "ci-demo-pass")
    out: dict[str, dict] = {}
    try:
        req = urllib.request.Request(f"{base}/api/queues/ci")
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{pwd}".encode()).decode())
        with urllib.request.urlopen(req, timeout=5) as r:
            data = json.loads(r.read())
        for q in data:
            if q.get("name") in names:
                out[q["name"]] = {
                    "messages": q.get("messages"),
                    "messages_ready": q.get("messages_ready"),
                    "messages_unacknowledged": q.get("messages_unacknowledged"),
                    "consumers": q.get("consumers"),
                }
        if not out:
            out["_note"] = {"说明": "管理台需认证（ci_integration / ci-demo-pass）；未配置则跳过计数，靠 PG 看落地"}
    except Exception as exc:
        out["_error"] = {"err": str(exc)[:200]}
    return out


async def run(stage: str, mode: str, n: int, scenario: str) -> int:
    from iqe_agents.common import envelope
    import aio_pika

    rk_cmd = f"ci.cmd.{stage}.{mode}"
    rk_res = f"ci.result.{stage}.{mode}"
    q_agent = f"q.agent.{stage}.{mode}"
    q_orch = f"q.orch.{stage}.{mode}"
    case_id = f"DEMO-{uuid.uuid4().hex[:8]}"

    # ---------- 步骤 1：编排层发命令到 q.agent.<stage>.<mode> ----------
    step(
        1,
        "编排层 → 发送命令到 agent 收队列",
        exchange="ci.cmd",
        routing_key=rk_cmd,
        queue=q_agent,
        账号=f"ci_orch（编排层）→ ci_agent_{stage}_{mode}（agent）",
        payload摘要={
            "msg_type": "command",
            "stage": stage,
            "payload": {"mode": mode, "input": {"case_id": case_id, "job": "os-staging-image", "signal": "error", "signature": "gfx:crash:mock", "source": "mock"}},
        },
        说明="envelope.make_command(...) → publish 到 ci.cmd，durable。",
    )
    env = envelope.make_command(
        stage=stage, action=mode,
        payload={"mode": mode, "input": {"case_id": case_id, "job": "os-staging-image", "signal": "error", "signature": "gfx:crash:mock", "source": "mock"}},
        run_id=f"demo{uuid.uuid4().hex[:8]}", step_id=f"m{mode[:4]}",
        attempt=1, case_id=case_id, mode=mode, scenario_hint=scenario,
    )
    amqp_url = os.environ.get("AMQP_URL") or "amqp://ci_orch:ci-demo-pass@127.0.0.1:5672/ci"
    conn = await aio_pika.connect_robust(amqp_url)
    ch = await conn.channel()
    ex = await ch.declare_exchange("ci.cmd", aio_pika.ExchangeType.TOPIC, durable=True)
    # 命令此刻发（agent 在线），步骤 2 读 in-flight 计数
    print(f"  → 命令已备好（rk={rk_cmd}，目标队列 {q_agent}）；步骤 2 发 n 条 + 读 agent 在线 in-flight。")

    # ---------- 步骤 2：agent 在线消费（in-flight unacked 可见；allinone wait -n 不能造稳定堆积）----------
    for i in range(n):
        eid = f"{case_id}-{i}" if i else case_id
        e2 = dict(env)
        e2["case_id"] = eid
        e2["idempotency_key"] = f"{eid}:{env['step_id']}:{env['attempt']}"
        e2["payload"]["input"]["case_id"] = eid
        msg = aio_pika.Message(body=envelope.dump(e2), delivery_mode=2,
                               message_id=e2["msg_id"], correlation_id=e2["correlation_id"])
        await ex.publish(msg, routing_key=rk_cmd)
    print(f"  → 已发 {n} 条到 {q_agent}（rk={rk_cmd}）；agent 在线 prefetch=1 即时拿走处理中（unacked）。")
    time.sleep(0.2)  # agent 刚拿到，unacked 非 0
    c1 = await queue_counts([q_agent, q_orch])
    step(
        2,
        "agent 在线消费：命令进 q.agent → unacked（in-flight）→ agent 处理（mock 150-500ms）",
        队列=q_agent,
        管理页=f"http://127.0.0.1:15672/#/queues/ci/{q_agent}",
        此刻计数=c1,
        说明="agent 在线时 q.agent.messages(ready)≈0（drain 快），messages_unacknowledged=in-flight（agent 拿着处理中）。管理台刷新拍 unacked。稳定堆积需停 agent，但 allinone entrypoint wait -n 下停任一即容器停，故用 in-flight + PG 证据（步骤 5）。",
    )

    # ---------- 步骤 3：agent 已消费完 → 发结果到 q.orch.<stage>.<mode>（在线即时被编排层收走）----------
    time.sleep(2.5)  # 等 agent 消费完 n 条（mock 150-500ms/条）
    c3_agent = await queue_counts([q_agent, q_orch])
    step(
        3,
        "agent（triage）消费完 → 发结果到编排层收队列 q.orch.<stage>.<mode>",
        结果队列=q_orch,
        账号=f"ci_agent_{stage}_{mode}",
        说明="真实 agent：runtime._handle 调 handler(ctx) 出 output → make_result(...) → bus.publish_result → ci.result.<stage>.<mode>（durable，编排层 consume_all_results 收）。",
        agent处理完后计数=c3_agent,
    )
    # 演示脚本额外补发 1 条 result envelope（模拟「agent 发结果」动作，同事照抄看骨架）
    result = envelope.make_result(
        command=env, status="ok",
        output={"case_id": case_id, "component": "gfx", "confidence": 0.62,
                "rca": "driver", "path": "external", "duplicate_of": None,
                "key_frames": ["crash@0x7f", "gpu hang"], "kb_refs": ["gfx:crash"],
                "llm_calls": 0, "routed_reason": "mock 识别 gfx 组件", "os_stage": None},
        evidence_refs=[f"ev-{uuid.uuid4().hex[:8]}"],
        produced_by=stage,
    )
    rmsg = aio_pika.Message(body=envelope.dump(result), delivery_mode=2,
                            message_id=result["msg_id"], correlation_id=result["correlation_id"])
    await ex.publish(rmsg, routing_key=rk_res)
    print(f"  → 已补发 1 条 result 到 {q_orch}（rk={rk_res}，模拟 agent 发结果动作）")
    print("  result.payload.status =", result["payload"]["status"])
    print("  result.payload.output =", json.dumps(result["payload"]["output"], ensure_ascii=False))

    # ---------- 步骤 4：编排层消费结果（在线即时收走；q.orch 常态 0）----------
    c4 = await queue_counts([q_agent, q_orch])
    step(
        4,
        "编排层 → 消费结果队列（consume_all_results，在线即时收走，q.orch 常态 0）",
        队列=q_orch,
        管理页=f"http://127.0.0.1:15672/#/queues/ci/{q_orch}",
        此刻计数=c4,
        说明="dispatch._on_result 配对 idempotency_key → Future.resolve → case 状态机 advance。agent 在线 + 编排层在线时 q.orch 即时 drain 归 0。",
    )
    await conn.close()

    # ---------- 步骤 5：落地事实（PG）----------
    step(
        5,
        "落地事实（最稳的「出」证据）",
        命令="psql -d ci_triage -c \\\"SELECT case_id, status FROM results WHERE case_id LIKE 'DEMO-%' ORDER BY created_at DESC LIMIT 5;\\\"",
        说明="每条 agent 结果都落 results 表；triage 还写 3 条 evidence（distilled_log/skill_card/triage_note）。",
    )
    print("\n完成。管理页 http://127.0.0.1:15672/#/queues 刷新看 q.agent / q.orch 计数变化。")
    print("注：本脚本步骤 3 是「模拟 agent 发结果」（真发 q.orch）；真实 agent 是 runtime._handle 调 handler(ctx) 出 output 再发——见 demo 文档。")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="triage")
    ap.add_argument("--mode", default="classify")
    ap.add_argument("-n", type=int, default=5)
    ap.add_argument("--scenario", default="default")
    args = ap.parse_args()
    try:
        return asyncio.run(run(args.stage, args.mode, args.n, args.scenario))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
