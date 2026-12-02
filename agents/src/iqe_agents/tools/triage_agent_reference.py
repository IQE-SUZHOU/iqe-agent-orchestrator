"""triage agent 参考骨架（连真实 MQ）：连接队列 → 触发一个新 case → 收 → 处理 → 推送结果 → ack。

照此骨架接自己的 agent：把 process() 里的 mock 规则换成真实推理/取证即可。
**每次运行都触发一个「新」case**（case_id 是新生成的 ULID，不复现、不手动输入）。

队列/路由键/账号（与 agents/common/bus.py、setup_broker.py 一致）：
- 收（agent 从编排层拿命令）：q.agent.triage.classify，routing key ci.cmd.triage.classify，账号 ci_agent_triage_classify
- 发（agent 推结果回编排层）：q.orch.triage.classify，routing key ci.result.triage.classify

四段 MQ 代码（用户要的「怎么连 + 怎么推」）都在 connect() / push_command() /
on_command()（内 publish_result）里，注释已标出。

运行（容器内可达 RabbitMQ）：
    python3 agents/src/iqe_agents/tools/triage_agent_reference.py          # 真连 + 触发新 case，跑 1 条
    python3 agents/src/iqe_agents/tools/triage_agent_reference.py --count 3
    python3 agents/src/iqe_agents/tools/triage_agent_reference.py --dry   # 离线：只构造信封打印，不连 MQ

⚠ 与在跑的 mock triage agent 共用 q.agent.triage.classify（同一命令队列）：命令会被
在线的某个消费者吃掉。本脚本「触发新 + 消费 + 推送」要独占处理，需先停 mock triage
（allinone 因 wait -n 不能单停，见 docs/operations/agent-验证实操.md §6），或换独立 vhost/账号。
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from datetime import datetime, UTC

log = logging.getLogger("triage-agent-reference")


def now_iso() -> str:
    """与 agents/common/envelope.py 的 now_iso() 一致（必填 produced_at）。"""
    return datetime.now(UTC).isoformat()


def ulid() -> str:
    """26 位 Crockford base32 ULID（与 agents/common/envelope.ulid 同口径，msg_id/run_id 用）。"""
    import secrets
    import time

    crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    value = (int(time.time() * 1000) << 80) | secrets.randbits(80)
    return "".join(crock[(value >> (5 * (25 - i))) & 31] for i in range(26))

# ---- 队列 / 路由键 / exchange / 账号（与 agents/common/bus.py、setup_broker.py 一致）----
STAGE = "triage"
MODE = "classify"
RECV_QUEUE = "q.agent.triage.classify"     # 收：agent 从编排层拿命令
RECV_RK = "ci.cmd.triage.classify"          # 命令 exchange ci.cmd 上的路由键
SEND_QUEUE = "q.orch.triage.classify"      # 发：agent 推结果回编排层
SEND_RK = "ci.result.triage.classify"       # 结果 exchange ci.result 上的路由键
CMD_EXCHANGE = "ci.cmd"
RESULT_EXCHANGE = "ci.result"
# 两个角色两个账号（最小权限设计）：
# - 编排层 ci_orch：只有它能把命令「推送」到 ci.cmd（触发新 case）
# - agent ci_agent_triage_classify：收 q.agent + 把结果「推送」到 ci.result
ORCH_URL = "amqp://ci_orch:ci-demo-pass@127.0.0.1:5672/ci"
AGENT_URL = "amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci"


def new_case_id() -> str:
    """触发一个「新」case：每次运行/每条都生成新 case_id（不复现旧数据）。"""
    return "NEW-" + ulid()


def sample_input(case_id: str) -> dict:
    """triage.classify 的输入载荷（编排层下发给 agent 的部分；真实 agent 只读这些字段）。
    契约 required: case_id/source/job/signal/signature；additionalProperties 严格，只放已知字段。"""
    return {
        "case_id": case_id,
        "source": "jenkins",
        "job": "ci/gfx1151/llama.cpp/build",
        "build": 1234,
        "signal": "error",
        "signature": "sig-driver-timeout-001",
        "context": {"component": "driver"},
        "log_excerpt": "ERROR driver init: timeout after 30s\nassert failed: ctx.handle != null",
    }


def command_envelope(case_id: str) -> dict:
    """编排层发来的 command 信封（agent 预期的**输入**；与 envelope.make_command 同构）。"""
    return {
        "msg_id": ulid(),
        "msg_type": "command",
        "schema": "v1",
        "produced_at": now_iso(),
        "produced_by": "orchestrator",
        "correlation_id": case_id,
        "run_id": ulid(),
        "case_id": case_id,
        "stage": STAGE,
        "scenario_hint": None,
        "payload": {"mode": MODE, "input": sample_input(case_id)},
        "step_id": "t1",
        "attempt": 1,
        "idempotency_key": f"{case_id}:t1:1",
        "ttl_ms": 300000,
        "priority": 5,
    }


def process(input_: dict) -> dict:
    """agent 处理核心：input → output。这里是 mock 规则表（替换点=真实推理/取证）。
    返回 triage.classify 的**完整 output 契约**（14 个必填字段，契约校验过）。"""
    comp = str(input_.get("context", {}).get("component") or "unknown")
    rca = {"ci-infra": "infrastructure", "driver": "driver", "test": "test",
           "image-build": "environment"}.get(comp, "unknown")
    path = "internal" if comp in ("ci-infra", "test", "toolchain", "apt-repo", "install") else "external"
    confidence = 0.95 if comp != "unknown" else 0.30
    sig = input_.get("signature") or "sig-unknown"
    return {
        # ── 判别结论 ──
        "case_id": input_.get("case_id"),
        "component": comp,
        "rca": rca,
        "confidence": confidence,
        "path": path,
        "signature": sig,
        "os_stage": "build",
        "routed_reason": f"按 component={comp} 路由到 {path}（mock 规则）",
        # ── 证据 / 引用 / 过程（mock 下多为空，但契约要求存在）──
        "evidence": [],
        "duplicate_of": None,
        "kb_refs": [],
        "key_frames": [],
        "skill_refs": [],
        "triage_notes": [f"mock 判别：component={comp} → rca={rca}, path={path}"],
        "llm_calls": 0,
    }


def result_envelope(command: dict, output: dict, status: str = "ok") -> dict:
    """agent 发回的 result 信封（agent 预期的**输出**；与 envelope.make_result 同构）。"""
    return {
        "msg_id": ulid(),
        "msg_type": "result",
        "schema": "v1",
        "produced_at": now_iso(),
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


async def run(count: int = 1) -> None:
    """真连 RabbitMQ，按真实两个角色演示「连接 + 推送」：
    ① 编排层 ci_orch 连接 → 把新命令「推送」到 ci.cmd（触发 count 个新 case）；
    ② agent 账号连接 → 「连接」q.agent.triage.classify 消费（收）→ 处理 →
       把结果「推送」到 ci.result → q.orch（发）→ ack。"""
    import aio_pika  # 延迟 import：只有真连才需要
    import aio_pika.abc

    orch_conn = await aio_pika.connect_robust(ORCH_URL)   # 编排层：推送命令（触发新 case）
    agent_conn = await aio_pika.connect_robust(AGENT_URL)  # agent：收 q.agent + 推结果 ci.result
    try:
        # ── agent 侧：连接队列 + 订阅（收）──
        ach = await agent_conn.channel()
        await ach.set_qos(prefetch_count=1)  # 与真实 agent 一致：一次只拿 1 条
        res_ex = await ach.declare_exchange(RESULT_EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
        recv_q = await ach.declare_queue(RECV_QUEUE, durable=True, passive=True)
        await ach.declare_queue(SEND_QUEUE, durable=True, passive=True)

        processed = 0

        async def on_command(msg: aio_pika.abc.AbstractIncomingMessage) -> None:
            nonlocal processed
            cmd = json.loads(msg.body.decode("utf-8"))
            case_id = cmd["case_id"]
            print(f"[收] {RECV_QUEUE}：case={case_id}（新）input={json.dumps(cmd['payload']['input'], ensure_ascii=False)}")
            output = process(cmd["payload"]["input"])          # 处理（替换点=真实推理）
            print(f"[处理] case={case_id}  读 input(component={output['component']}) → 判别 rca={output['rca']}、"
                  f"路由 {output['path']}、置信 {output['confidence']}（agent 内部，可换成真实推理/取证）")
            res = result_envelope(cmd, output)
            await res_ex.publish(                              # 推送结果到 q.orch（结果面）
                aio_pika.Message(
                    body=json.dumps(res, ensure_ascii=False).encode("utf-8"),
                    content_type="application/json",
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                ),
                routing_key=SEND_RK,
            )
            await msg.ack()  # 先发结果再 ack（与 agents/runtime.py 一致）
            processed += 1
            print(f"[发] {SEND_QUEUE}（{SEND_RK}）：case={case_id} status={res['payload']['status']}")
            print(f"     output={json.dumps(output, ensure_ascii=False)}")

        await recv_q.consume(on_command, no_ack=False)
        log.info("agent 侧已连 %s 并订阅 %s", AGENT_URL, RECV_QUEUE)

        # ── 编排层侧：推送命令到 ci.cmd（触发 count 个「新」case）──
        och = await orch_conn.channel()
        cmd_ex = await och.declare_exchange(CMD_EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
        for i in range(count):
            cid = new_case_id()
            cmd = command_envelope(cid)
            await cmd_ex.publish(                               # 推送 command 到 q.agent（编排层动作）
                aio_pika.Message(
                    body=json.dumps(cmd, ensure_ascii=False).encode("utf-8"),
                    content_type="application/json",
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                ),
                routing_key=RECV_RK,
            )
            print(f"[触发新] 推送 command 到 {RECV_QUEUE}（{RECV_RK}）：case={cid}（第 {i + 1}/{count}，新 case_id）")
            await asyncio.sleep(1.5)  # prefetch=1 一条一条来

        await asyncio.sleep(0.5)
        print(f"完成：触发 {count} 个新 case，本脚本 agent 消费处理并推送结果 {processed} 条")
        print("（processed < count = 有别的在线消费者如 mock triage 抢走了部分命令；结果仍会落到 q.orch）")
        print_webui_note(processed)
    finally:
        await orch_conn.close()
        await agent_conn.close()


def run_offline() -> None:
    """离线：只构造信封 + 打印输入/输出，不连 MQ（随处可跑）。"""
    cid = new_case_id()
    cmd = command_envelope(cid)
    print(f"[收·离线] {RECV_QUEUE} 的 command（输入）：")
    print(json.dumps(cmd, ensure_ascii=False, indent=2))
    out = process(cmd["payload"]["input"])
    print(f"[处理·离线] case={cid}  读 input(component={out['component']}) → 判别 rca={out['rca']}、"
          f"路由 {out['path']}、置信 {out['confidence']}（agent 内部，可换成真实推理/取证）")
    res = result_envelope(cmd, out)
    print(f"[发·离线] {SEND_QUEUE} 的 result（输出）：")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    print_webui_note(1, live=False)


def print_webui_note(processed: int, *, live: bool = True) -> None:
    """本次 L2 直发在 Web UI 上的反映（加深理解：L2 逐 agent 直发、不建 case，case 级视图基本不可见）。"""
    if not live:
        print("（--dry 离线模式：以下为 L2 直发在 Web UI 上「会怎么反映」的说明，本次并未真正收发）")
    print(f"[Web UI] 本次 L2 直发（本脚本消费 {processed} 条）在 Web UI 上的反映：")
    print("  · /ui/ops counters → ci_results_inbound_total{stage=\"triage\",status=\"ok\"} +N"
          "（编排层收到并消费的 triage 结果；Prometheus /metrics 同值，累计）")
    print("  · /ui/agents → triage.classify 契约（输入/输出形状），静态参考，一直可见")
    print("  · /ui/tasks、/ui/ops stats、/ui/reports → 这些是「case 级」视图，看不到本次 L2：")
    print("      因为 L2 直发走 result_without_pending（不建 case、不建 stage_run，NEW-* case 数=0）")
    print("      → 要看 case 台账 / 各 stage 计数 / 日报，走 /api/scan（编排层驱动建 case，见第一部分⑥），12 agent 全跑后全亮")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if "--dry" in sys.argv:
        run_offline()
        return 0
    count = 1
    if "--count" in sys.argv:
        count = int(sys.argv[sys.argv.index("--count") + 1])
    try:
        asyncio.run(run(count))
    except Exception as e:
        print(f"真连失败（需容器内可达 RabbitMQ + aio_pika）：{e}")
        print("离线看信封：python3 .../triage_agent_reference.py --dry")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
