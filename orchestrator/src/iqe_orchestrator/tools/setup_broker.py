#!/usr/bin/env python3
"""复用集群现有 RabbitMQ：为 CI Triage 演示建独立 vhost `/ci` + 每个单元独立账号。

价值：星型拓扑「只有编排层能写 ci.cmd」不是代码约定，而是 broker 权限强制——
Agent 账号对 ci.cmd 没有 write 权限，也读不到别的 Agent 的队列。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse

import requests

# dry-run / 摘要里一律用它替口令：这个工具的输出经常被贴进终端记录和 CI 日志。
_REDACTED = "<redacted>"

# 方案 A：13 个独立 agent（stage.mode 粒度），各独占 1 账号 + 1 命令队列 + 1 结果队列。
STAGES = [
    "monitor.scan",
    "triage.classify",
    "reviewer.gate1",
    "reviewer.gate2",
    "reviewer.gate3",
    "remediation.fix",
    "reproduction.verify",
    "reproduction.evidence",
    "regression.check",
    "regression.bisect",
    "ticketing.create",
    "reporting.case",
]
QUEUES = ["q.agent." + s for s in STAGES] + [
    "q.orch." + s for s in STAGES
] + [
    "q.orch.events",
    "q.dlq",
    "q.audit.results",
    "q.audit.events",
]
EXCHANGES = ["ci.cmd", "ci.result", "ci.event", "ci.dlx"]


def put(sess: requests.Session, path: str, body: dict) -> tuple[int, str]:
    r = sess.put(path, json=body, timeout=20)
    return r.status_code, (r.text[:300] if r.text else "")


def main() -> int:
    ap = argparse.ArgumentParser()
    # RabbitMQ svc 是 ClusterIP（没有 NodePort）：本机跑时先 port-forward，例如
    #   kubectl -n infra-database port-forward svc/rabbitmq 15672:15672
    ap.add_argument("--mgmt", default="http://127.0.0.1:15672")
    ap.add_argument("--admin-user", default=os.environ.get("RABBITMQ_ADMIN_USER", "admin"))
    # 口令只来自环境变量（deploy/secrets.env 提供），命令行可临时覆盖；仓库里不留明文
    ap.add_argument("--admin-pass", default=os.environ.get("RABBITMQ_ADMIN_PASS", ""))
    ap.add_argument("--vhost", default="ci")
    ap.add_argument("--app-pass", default=os.environ.get("CI_APP_PASS", ""))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()

    if not a.admin_pass or not a.app_pass:
        print(
            "缺少口令：请设 RABBITMQ_ADMIN_PASS / CI_APP_PASS（或 cp deploy/secrets.env.example "
            "deploy/secrets.env），也可用 --admin-pass / --app-pass 传入",
            file=sys.stderr,
        )
        return 2

    sess = requests.Session()
    sess.auth = (a.admin_user, a.admin_pass)
    base = a.mgmt.rstrip("/")
    v = a.vhost
    vq = urllib.parse.quote(v, safe="")  # vhost 名 "ci" → "ci"；"/ci" → "%2Fci"

    if a.verify:
        for name in ["ci_orch"] + [f"ci_agent_{s.replace('.', '_')}" for s in STAGES]:
            r = sess.get(f"{base}/api/permissions/{vq}/{name}", timeout=20)
            print(name, r.status_code, r.text[:220])
        return 0

    # 方案 A：13 个 mode，账号名 = ci_agent_<stage>_<mode>（点转下划线）。
    # ci_orch 需 configure/write/read 全部 q.agent.*、q.orch.*、q.dlq、q.audit.*、q.orch.results/events。
    # 正则用 [.a-z0-9_]* 通配段名（含 . 与 _），覆盖 13 个 agent 队列 + 13 个结果队列 + 审计 + DLQ。
    orch_configure = r"^(ci\.(cmd|result|event|dlx)|q\.(agent|orch|dlq|audit)\.?[a-z0-9_.]*)$"
    steps = [("vhost", f"/api/vhosts/{v}", {})]
    steps.append(("user", "/api/users/ci_orch", {"password": a.app_pass, "tags": "policy"}))
    steps.append(
        (
            "perm",
            f"/api/permissions/{vq}/ci_orch",
            # read 里包含 q.agent.* / q.orch.*：RabbitMQ 的 queue.bind 需要对队列的 read 权限
            # （编排层负责把 agent 队列绑到 ci.cmd、结果队列绑到 ci.result）。
            # 方案 A：13 agent 各独占 1 命令队列 + 1 结果队列 + 1 账号，互不共用、零竞争。
            {
                "configure": orch_configure,
                "write": r"^(ci\.(cmd|event|dlx)|q\.(agent|orch|dlq|audit)\.?[a-z0-9_.]*)$",
                "read": r"^(ci\.(cmd|result|event|dlx)|q\.(agent|orch|dlq|audit)\.?[a-z0-9_.]*)$",
            },
        )
    )
    for s in STAGES:
        u = f"ci_agent_{s.replace('.', '_')}"
        steps.append(("user", f"/api/users/{u}", {"password": a.app_pass, "tags": ""}))
        steps.append(
            (
                "perm",
                f"/api/permissions/{vq}/{u}",
                {
                    "configure": rf"^(q\.agent\.{s}|q\.orch\.{s}|ci\.result)$",
                    # 方案 A：agent 独占结果队列（q.orch.<stage>.<mode>），写 ci.result 路由过去
                    "write": r"^ci\.result$",
                    "read": rf"^(q\.agent\.{s}|q\.orch\.{s})$",
                },
            )
        )
    for kind, path, body in steps:
        if a.dry_run:
            # 口令一律不落终端：dry-run 只展示账号结构
            shown = {**body, "password": _REDACTED} if "password" in body else body
            print(f"[dry-run] PUT {path} {json.dumps(shown, ensure_ascii=False)}")
            continue
        code, text = put(sess, base + path, body)
        flag = "OK" if code in (201, 204) else "FAIL"
        print(f"{flag:4} {kind:5} {path} -> {code} {text}")
        if flag == "FAIL":
            return 1

    if not a.dry_run:
        # 只打印结构，不打印口令：口令在 deploy/secrets.env，K8s Secret 由 deploy/deploy.sh 生成。
        print("\nAMQP URLs（口令取自环境变量 CI_APP_PASS，不在此回显）：")
        host = "rabbitmq.infra-database.svc.cluster.local"
        print(f"  AMQP_ORCH=amqp://ci_orch:${{CI_APP_PASS}}@{host}:5672/{v}")
        for s in STAGES:
            print(f"  AMQP_{s.upper()}=amqp://ci_agent_{s}:${{CI_APP_PASS}}@{host}:5672/{v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
