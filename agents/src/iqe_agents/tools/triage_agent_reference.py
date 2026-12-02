"""triage agent 参考实现（最小骨架）：展示「从编排层队列收 → 处理 → 发回编排层队列」。

这就是 triage agent 预期的**输入**（收自 q.agent.triage.classify 的 command 信封）与
**输出**（发往 q.orch.triage.classify 的 result 信封）。照此骨架接自己的 agent，把
``process`` 里的 mock 规则换成真实推理/取证即可。

队列/账号（与 agents/common/bus.py 的 AGENT_QUEUES / RESULT_QUEUES 一致）：
- 收：q.agent.triage.classify，routing key ci.cmd.triage.classify，账号 ci_agent_triage_classify
- 发：q.orch.triage.classify，routing key ci.result.triage.classify（结果面，编排层消费）

默认**离线演示**（无 RabbitMQ/PG，直接构造信封 + 打印输入/输出，随处可跑）。
加 ``--live`` 才真连 RabbitMQ 收发——注意会与在跑的 mock triage agent 抢同一队列
（AGENTS.md §6 坑），需先停 mock triage（allinone 不能单停，见 L2 文档）或用独立 vhost/账号。

运行：
    python3 agents/src/iqe_agents/tools/triage_agent_reference.py            # 离线演示
    python3 agents/src/iqe_agents/tools/triage_agent_reference.py --live     # 连真实 MQ 收发
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import uuid

log = logging.getLogger("triage-agent-reference")

# ---- 队列/路由键/账号（与 agents/common/bus.py 完全一致）----
STAGE = "triage"
MODE = "classify"
RECV_QUEUE = "q.agent.triage.classify"
RECV_RK = "ci.cmd.triage.classify"
SEND_QUEUE = "q.orch.triage.classify"
SEND_RK = "ci.result.triage.classify"
ACCOUNT = "ci_agent_triage_classify"
AMQP_URL = f"amqp://{ACCOUNT}:ci-demo-pass@127.0.0.1:5672/ci"  # vhost=ci（容器内）

# ---- triage.classify 的输入契约（编排层下发的 input）----
# 必填：case_id；可选：job/build/signal/signature/context/log_excerpt/requested_focus
TRIGAE_INPUT_CONTRACT = {
    "required": ["case_id"],
    "fields": {
        "case_id": "string（编排层建的 case，关联键）",
        "job": "string（Jenkins job 路径）",
        "build": "int（构建号）",
        "signal": "'error'|'none'（失败/成功）",
        "signature": "string（LogDistiller 指纹，用于同族归并）",
        "context": "object（component 等上下文）",
        "log_excerpt": "string（Monitor 传来的失败日志段，缺则 agent 自取）",
    },
}

# ---- triage.classify 的输出契约（agent 发回的 output）----
TRIGAE_OUTPUT_CONTRACT = {
    "required": ["component", "rca", "confidence", "path"],
    "fields": {
        "component": "string（ci-infra/driver/test/... 归因组件）",
        "rca": "'driver'|'test'|'environment'|'infrastructure'|'unknown'（根因）",
        "confidence": "number 0-1（置信度）",
        "path": "'internal'|'external'（路径预判，最终由 reviewer.gate1 定）",
        "signature": "string（沿用输入指纹）",
        "kb_refs": "array（知识库同族历史条目）",
    },
}


def build_sample_input() -> dict:
    """编排层下发给 triage agent 的**输入**（command 信封的 payload.input）。"""
    return {
        "case_id": "DEMO-REF-" + uuid.uuid4().hex[:8],
        "job": "ci/gfx1151/llama.cpp/build",
        "build": 1234,
        "signal": "error",
        "signature": "sig-driver-timeout-001",
        "context": {"component": "driver"},
        "log_excerpt": "ERROR driver init: timeout after 30s\nassert failed: ctx.handle != null",
    }


def process(input_: dict) -> dict:
    """agent 的处理核心：输入 → 输出。这里是 mock 规则表（替换点=真实推理/取证）。"""
    comp = str(input_.get("context", {}).get("component") or "unknown")
    rca = {"ci-infra": "infrastructure", "driver": "driver", "test": "test",
           "image-build": "environment"}.get(comp, "unknown")
    path = "internal" if comp in ("ci-infra", "test", "toolchain", "apt-repo", "install") else "external"
    confidence = 0.95 if comp != "unknown" else 0.30
    return {
        "case_id": input_.get("case_id"),
        "component": comp,
        "rca": rca,
        "confidence": confidence,
        "path": path,
        "signature": input_.get("signature", "sig-unknown"),
        "kb_refs": [],
    }


def command_envelope(input_: dict) -> dict:
    """编排层发来的**完整 command 信封**（与 envelope.make_command 同构，agent 收到的就是它）。"""
    case_id = input_.get("case_id") or uuid.uuid4().hex
    return {
        "msg_id": uuid.uuid4().hex,
        "msg_type": "command",
        "schema": "v1",
        "produced_by": "orchestrator",
        "correlation_id": case_id,
        "run_id": uuid.uuid4().hex,
        "case_id": case_id,
        "stage": STAGE,
        "scenario_hint": None,
        "payload": {"mode": MODE, "input": input_},
        "step_id": "t1",
        "attempt": 1,
        "idempotency_key": f"{case_id}:t1:1",
        "ttl_ms": 300000,
        "priority": 5,
    }


def result_envelope(command: dict, output: dict, status: str = "ok") -> dict:
    """agent 发回的**完整 result 信封**（与 envelope.make_result 同构，编排层收到的就是它）。"""
    return {
        "msg_id": uuid.uuid4().hex,
        "msg_type": "result",
        "schema": "v1",
        "produced_by": STAGE,
        "correlation_id": command.get("case_id"),
        "run_id": command.get("run_id"),
        "case_id": command.get("case_id"),
        "stage": STAGE,
        "scenario_hint": command.get("scenario_hint"),
        "payload": {
            "stage": STAGE,
            "attempt": command.get("attempt", 1),
            "status": status,
            "duration_ms": 0,
            "output": output,
            "evidence_refs": [],
        },
        "step_id": command.get("step_id"),
        "attempt": command.get("attempt", 1),
        "idempotency_key": command.get("idempotency_key"),
    }


def run_offline() -> None:
    """离线演示三步：收(输入) → 处理 → 发(输出)，不连 MQ，随处可跑。"""
    print("═" * 72)
    print("第 1 步【收】编排层 → agent：q.agent.triage.classify（rk ci.cmd.triage.classify）")
    print(f"   队列 {RECV_QUEUE}，账号 {ACCOUNT}")
    cmd = command_envelope(build_sample_input())
    print("   收到的 command 信封（agent 预期的**输入**）：")
    print("   " + json.dumps(cmd, ensure_ascii=False, indent=3).replace("\n", "\n   "))
    input_ = cmd["payload"]["input"]
    print(f"   → 取 payload.input（triage 要处理的载荷）：{json.dumps(input_, ensure_ascii=False)}")

    print("═" * 72)
    print("第 2 步【处理】agent 内部：input → output（mock 规则，替换点=真实推理）")
    output = process(input_)
    print(f"   输出：{json.dumps(output, ensure_ascii=False)}")

    print("═" * 72)
    print("第 3 步【发】agent → 编排层：q.orch.triage.classify（rk ci.result.triage.classify）")
    res = result_envelope(cmd, output)
    print("   发出的 result 信封（agent 预期的**输出**）：")
    print("   " + json.dumps(res, ensure_ascii=False, indent=3).replace("\n", "\n   "))
    print("═" * 72)
    print("契约对照：")
    print(f"   输入（triage.classify.input）必填 {TRIGAE_INPUT_CONTRACT['required']}")
    print(f"   输出（triage.classify.output）必填 {TRIGAE_OUTPUT_CONTRACT['required']}")
    print("   真实 agent：收 q.agent.triage.classify → 处理 → 发 q.orch.triage.classify → ack 原命令")


async def run_live() -> None:
    """连真实 RabbitMQ：从 q.agent.triage.classify 消费 → 处理 → 发 q.orch.triage.classify → ack。"""
    import aio_pika  # 延迟 import：离线模式不需要 MQ

    async with aio_pika.connect_robust(AMQP_URL) as conn:
        ch = await conn.channel()
        await ch.set_qos(prefetch_count=1)
        # passive declare：校验队列存在（拓扑由 allinone setup_broker 建好）
        await ch.declare_queue(RECV_QUEUE, durable=True, passive=True)
        await ch.declare_queue(SEND_QUEUE, durable=True, passive=True)
        # 结果 exchange ci.result + 发路由键（与 setup_broker 一致）
        ex = await ch.declare_exchange("ci.result", aio_pika.ExchangeType.TOPIC)
        log.info("live: consuming %s (account=%s)", RECV_QUEUE, ACCOUNT)

        async def handle(msg: aio_pika.abc.AbstractIncomingMessage) -> None:
            cmd = json.loads(msg.body.decode("utf-8"))
            print(f"[收] {RECV_QUEUE}：{cmd['idempotency_key']} input={json.dumps(cmd['payload']['input'], ensure_ascii=False)}")
            output = process(cmd["payload"]["input"])
            res = result_envelope(cmd, output)
            await ex.publish(
                aio_pika.Message(body=json.dumps(res, ensure_ascii=False).encode(),
                                 content_type="application/json", delivery_mode=2),
                routing_key=SEND_RK,
            )
            await msg.ack()
            print(f"[发] {SEND_QUEUE}（{SEND_RK}）：{res['idempotency_key']} status={res['payload']['status']}")
            print(f"     output={json.dumps(output, ensure_ascii=False)}")

        await ch.consume(RECV_QUEUE, handle)
        print(f"live: 已订阅 {RECV_QUEUE}，等编排层/工具下发命令……（Ctrl-C 退出）")
        # 让循环持续
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            pass


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if "--live" in sys.argv:
        print(f"⚠ 连真实 MQ 会与在跑的 mock triage agent 抢 {RECV_QUEUE}；需先停 mock triage 或换独立 vhost/账号")
        try:
            asyncio.run(run_live())
        except Exception as e:
            print(f"live 模式需 aio_pika + 可达 RabbitMQ：{e}")
            print("改跑离线：python3 .../triage_agent_reference.py")
        return 0
    run_offline()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
