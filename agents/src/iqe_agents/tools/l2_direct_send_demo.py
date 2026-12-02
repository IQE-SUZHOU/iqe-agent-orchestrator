#!/usr/bin/env python3
"""L2 逐个 agent 直发演示生成器：把「每个 agent 单独 L2 直发 → 四步取证 → Web UI 可观测」
逐 agent 生成一份可复现的 markdown，作为 agent 开发者验收「我收/发的消息 == 编排层发/收的消息」。

机制（每个 agent 单独走真实链路，不是全链路 /api/scan）：
    收 `q.agent.<stage>.<mode>` → agent 处理（mock 150-500ms）→ 发 `q.orch.<stage>.<mode>` → 编排层接收
四步取证（每个 agent）：
    ① 触发   mock-inject-triage -n 1 --stage <s> --action <a>   （模拟编排层 dispatch，同构命令，纯发不收）
    ② 队列   rabbitmqctl list_queues | grep q.(agent|orch).<s>.<a>  （agent 在线时都 drain，无积压）
    ③ agent  grep <case_id> agent-<s>-<a>.log | grep result_published  （我发出的结果）
    ④ 编排层 grep <case_id> orchestrator.log | grep result_consumed     （编排层接收到的结果）
    同 case_id 的 ③④ 对齐 + status=ok + redelivered=false = 消息保真。

Web UI 可观测（每个 agent 通用 3 点）：
    /ui/ops → counters `ci_results_inbound_total{stage=<s>,status=ok}` +1（按 stage 聚合）
    /ui/agents → 该 `<stage>.<mode>` 条目 input/output 契约形状
    /ui/ops → DLQ：output 违反契约则进死信

自包含：只用 stdlib（subprocess/re/argparse/time），宿主机 `python3` 直接跑，shells 到容器
（`sudo docker exec`）。**每次运行都是新的**：11 个 agent 缺省随机 `DEMO-*` case_id，
`reporting.case` 用最新一条 closed 真实 case。输出覆盖写到 --out。

用法（宿主机，仓库根目录）：
    python3 agents/src/iqe_agents/tools/l2_direct_send_demo.py --out docs/l2-逐个-agent-直发.md
    python3 agents/src/iqe_agents/tools/l2_direct_send_demo.py --no-sudo   # 本机 docker 免 sudo
    （等价模块调用：PYTHONPATH=agents/src python -m iqe_agents.tools.l2_direct_send_demo）
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time

# 12 个 stage.mode（方案 A 部署拓扑，顺序即 DAG 外→内）。
PAIRS: list[tuple[str, str]] = [
    ("monitor", "scan"),
    ("triage", "classify"),
    ("reviewer", "gate1"),
    ("remediation", "fix"),
    ("reproduction", "verify"),
    ("reviewer", "gate2"),
    ("reproduction", "evidence"),
    ("regression", "check"),
    ("regression", "bisect"),
    ("ticketing", "create"),
    ("reviewer", "gate3"),
    ("reporting", "case"),
]

AGENT_COUNT = len(PAIRS)


class Runner:
    """宿主机侧 shell 到容器的封装。sudo 可关。"""

    def __init__(self, container: str, sudo: bool, sleep_s: float = 2.0) -> None:
        self.c = container
        self.docker = ["sudo", "docker"] if sudo else ["docker"]
        self.sleep_s = sleep_s

    def dexec(self, cmd: str) -> tuple[str, str]:
        """容器内跑 sh -c cmd，返回 (stdout, stderr)。"""
        p = subprocess.run(
            [*self.docker, "exec", "-i", self.c, "sh", "-c", cmd],
            capture_output=True, text=True,
        )
        return (p.stdout or "").strip(), (p.stderr or "").strip()

    def psql(self, query: str) -> str:
        out, _ = self.dexec(
            f'PGPASSWORD=ci-demo-pass psql -h 127.0.0.1 -U postgres ci_triage -t -A -c "{query}"'
        )
        return out.strip()

    def real_case_id(self) -> str:
        return (self.psql("select case_id from cases where status='closed' order by created_at desc limit 1;")
                .splitlines() or [""])[0].strip()


def gen(runner: Runner, pairs: list[tuple[str, str]]) -> str:
    lines: list[str] = []
    L = lines.append
    real = runner.real_case_id()
    L("# L2 逐个 agent 触发（单独直发）+ 四步输出 + Web UI 可观测")
    L("")
    L(f"> 本文档由 `agents/src/iqe_agents/tools/l2_direct_send_demo.py` 生成，**每次运行都新**"
      f"（11 个 agent 随机 `DEMO-*` case_id，`reporting.case` 用最新真实 case `{real[:10]}…`）。"
      "下方命令与输出是**一次运行的快照**；重跑生成器即刷新。")
    L("")
    L("约定：每个 agent **单独** L2 直发（`mock-inject-triage`），走真实链路 收 `q.agent.<stage>.<mode>` → 处理 → 发 "
      "`q.orch.<stage>.<mode>` → 编排层接收；四步 = ①触发 ②队列 ③agent 日志 ④编排层日志。")
    L("")

    for i, (stg, act) in enumerate(pairs, 1):
        sm = f"{stg}.{act}"
        log = f"agent-{stg}-{act}.log"
        ci_arg = f" --case-id {real}" if stg == "reporting" else ""
        # ① 触发
        t_out, _ = runner.dexec(f"mock-inject-triage -n 1 --stage {stg} --action {act}{ci_arg}")
        m = re.search(r"case_id=(\S+)", t_out)
        cidx = m.group(1) if m else ""
        time.sleep(runner.sleep_s)  # 等 mock 处理完（150-500ms），否则 ③④ 抓不到
        L(f"## 第 {i} 个：`{sm}`")
        L("")
        L("**① 触发命令 + 输出**")
        L("```bash")
        L(f"sudo docker exec {runner.c} mock-inject-triage -n 1 --stage {stg} --action {act}{ci_arg}")
        L("```")
        L("```")
        L(t_out or "(无输出)")
        L("```")
        L("")
        L(f"**② 队列（收 `q.agent.{stg}.{act}` + 发 `q.orch.{stg}.{act}`，agent 在线时都 drain）**")
        L("```bash")
        L(f'sudo docker exec {runner.c} sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E \'q.(agent|orch).{stg}.{act}\'"')
        L("```")
        q_out, _ = runner.dexec(f"rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers 2>/dev/null | grep -E 'q.(agent|orch).{stg}.{act}'")
        L("```")
        L(q_out or "(空 = 队列 drain / agent 未起)")
        L("```")
        L("")
        L("**③ agent 日志 `result_published`**")
        L("```bash")
        L(f'sudo docker exec {runner.c} sh -c "grep -a \'{cidx}\' /var/log/ci-triage/{log} | grep -a result_published | head -1"')
        L("```")
        a_out, _ = runner.dexec(f"grep -a '{cidx}' /var/log/ci-triage/{log} | grep -a result_published | head -1")
        L("```")
        L(a_out or "(无：可能幂等 dedup 跳过)")
        L("```")
        L("")
        L("**④ 编排层日志 `result_consumed`**")
        L("```bash")
        L(f'sudo docker exec {runner.c} sh -c "grep -a \'{cidx}\' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"')
        L("```")
        o_out, _ = runner.dexec(f"grep -a '{cidx}' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1")
        L("```")
        L(o_out or "(无)")
        L("```")
        L("")
        L("**Web UI 可观测**")
        L(f"- `/ui/ops` → counters：`ci_results_inbound_total{{stage=\"{stg}\",status=\"ok\"}}` +1（按 stage 聚合，`{stg}` 各 mode 共享一个计数）")
        L(f"- `/ui/agents` → 条目 `{sm}` 的 input/output 契约形状（这个 agent 收/发哪些字段）")
        L("- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）")
        L("")

    L("## 12 个 agent 触发参数速查")
    L("")
    L("| # | agent | 触发参数 `--stage/--action` | 备注 |")
    L("|---|---|---|---|")
    for i, (stg, act) in enumerate(pairs, 1):
        note = "需 `--case-id <真实case>`" if stg == "reporting" else "缺省随机 DEMO-*"
        L(f"| {i} | `{stg}.{act}` | `--stage {stg} --action {act}` | {note} |")
    L("")
    L("## Web UI counters 总览（`/ui/ops`，按 stage）")
    L("```bash")
    L(f"sudo docker exec {runner.c} curl -s localhost:8080/api/counters | grep ci_results_inbound_total")
    L("```")
    c_out, _ = runner.dexec("curl -s localhost:8080/api/counters | grep ci_results_inbound_total")
    L("```")
    L(c_out or "(无)")
    L("```")
    L("")
    L("> 注意：单独 L2 直发的 `DEMO-*` case 不在 `cases` 表（没走 `start_case`），所以 `/ui/cases/:id` 与 `/ui/ops` "
      "stats（stage_runs）看不到它；UI 痕迹只有 `/ui/ops` counters + `/ui/agents` 契约 + `/ui/ops` DLQ。"
      "要看「case 走完整张 DAG」的阶段链，用 `/api/scan`（全链路）+ `/ui/cases/:id`。")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="L2 逐个 agent 直发 + 四步 + Web UI 可观测 生成器")
    ap.add_argument("--container", default="ci-allinone", help="allinone 容器名")
    ap.add_argument("--out", default="", help="输出 markdown 路径（缺省打印到 stdout）")
    ap.add_argument("--no-sudo", action="store_true", help="本机 docker 免 sudo")
    ap.add_argument("--agents", default="", help="只跑部分 stage，逗号分隔，如 triage,reporting")
    ap.add_argument("--sleep", type=float, default=2.0, help="每 agent 触发后等待秒数（默认 2）")
    args = ap.parse_args()

    pairs = PAIRS
    if args.agents:
        want = {a for a in args.agents.split(",") if a}
        pairs = [p for p in PAIRS if p[0] in want] or PAIRS

    runner = Runner(args.container, sudo=not args.no_sudo, sleep_s=args.sleep)
    text = gen(runner, pairs)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text)
        print(f"生成 {args.out}：{len(text.splitlines())} 行；{len(pairs)} 个 agent。")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
