#!/usr/bin/env python3
"""复用集群现有 RabbitMQ：为 CI Triage 演示建独立 vhost ``/ci`` + **每个 mode 一个账号**。

价值：星型拓扑「只有编排层能写 ci.cmd」不是代码约定，而是 broker 权限强制。
队列按 mode 拆分之后（``docs/architecture/12-队列按mode拆分与跨团队强制边界.md``），
这条边界细到 mode：``ci_agent_reviewer_gate2`` 只读得到 ``q.agent.reviewer.gate2``、
只写得到 ``ci.result``，它连同一家团队的 ``q.agent.reviewer.gate1`` 都摸不到。
这是 L2 —— 就算有人在 gate2 的代码里手写 ``publish("ci.cmd", "ci.cmd.reviewer.gate3", ...)``，
broker 也会以 ACCESS_REFUSED 回他，而不是让消息悄悄跑通。

账号 / 队列 / 绑定键全部从 ``common/data/bus-queues.json`` 生成（:mod:`iqe_orchestrator.common.bus_config`），
不在这里再抄一份清单：清单抄两遍就一定会有第二遍过期那天。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse

import requests

from iqe_orchestrator.common import bus_config

# dry-run / 摘要里一律用它替口令：这个工具的输出经常被贴进终端记录和 CI 日志。
_REDACTED = "<redacted>"

#: 编排层能写的交换机：命令下发 + 事件 + 死信。注意**不含** ci.result ——
#: 编排层只读结果，这是「agent 是唯一结果生产者」的同一枚硬币。
ORCH_WRITE_EXCHANGES = ["ci.cmd", "ci.cfg", "ci.event", "ci.dlx"]
ORCH_READ_EXCHANGES = ["ci.cmd", "ci.result", "ci.event", "ci.cfg", "ci.dlx"]


def _alt(names: list[str]) -> str:
    r"""把名字列表拼成一条**精确** alternation（每个名字都 re.escape，不掺通配）。

    为什么不用 ``q\\.agent\\.[a-z]+`` 这种结构式正则：拆分后队列名带点
    （``q.agent.reviewer.gate2``），``[a-z]+`` 根本匹配不上；更要紧的是
    ``q\.agent\..*`` 会让「gate2 的账号能不能声明 gate1 的队列」这个问题
    取决于我怎么写正则，而不是取决于合同。列全了，权限表就是拓扑表。
    """
    return "|".join(re.escape(n) for n in names)


def _rx(*names: str) -> str:
    return "^(" + _alt(list(names)) + ")$"


def orch_permissions(queues: list[str]) -> dict[str, str]:
    """编排层账号：唯一能做拓扑声明、唯一能写 ``ci.cmd`` 的账号。

    ``read`` 里包含全部 agent 队列：RabbitMQ 把 ``queue.bind`` 记成「对队列 write +
    对 exchange read」，而声明绑定是编排层的活；``configure`` 覆盖全部队列与交换机，
    因为它是唯一调 ``declare_topology`` 的进程。
    """
    return {
        "configure": _rx(*ORCH_READ_EXCHANGES, *queues),
        "write": _rx(*ORCH_WRITE_EXCHANGES, *queues),
        "read": _rx(*ORCH_READ_EXCHANGES, *queues),
    }


def mode_permissions(mode_key: str) -> dict[str, str]:
    """一个 mode 的账号：读自己的命令队列与配置队列、写 ``ci.result``，别的一样都没有。

    * ``configure`` 只给自己的命令队列 —— 进程启动时那句 ``passive=True`` 声明
      也要 configure 权限（不给就会在启动时 403，而不是在第一次投递时）。
      **不含**回程队列：那是编排层声明、编排层消费的，agent 无权碰。
      **也不含配置队列**：消费它走 ``basic.consume``（只要 read），agent 侧用
      ``get_queue`` 刻意不做声明 —— 少给一个能碰拓扑的口子。
    * ``write`` 只有 ``ci.result``：物理上无法命令别的 agent，也无法往死信交换机投东西。
      配置队列只进不出（坏的 nack 由 broker 路由去死信，不花 agent 的权限）。
    * ``read`` 给自己的命令队列 + 自己的配置队列：读不到别人的积压，也就抄不了别人的消息。
    """
    cmd_queue = str(bus_config.mode(mode_key).get("cmd_queue") or f"q.agent.{mode_key}")
    cfg_queue = bus_config.mode_cfg(mode_key)[0]
    return {
        "configure": _rx(cmd_queue),
        "write": _rx("ci.result"),
        "read": _rx(cmd_queue, cfg_queue),
    }


def build_steps(
    app_pass: str, vq: str, queues: list[str], mode_keys: list[str]
) -> list[tuple[str, str, dict]]:
    steps: list[tuple[str, str, dict]] = [("vhost", f"/api/vhosts/{vq}", {})]
    # tags=management：Event Bus 配置页要读 broker 现值（GET /api/bus/topology 走管理 HTTP API）。
    # 以前这里写的是 "policy" —— 那**不是**一个合法的用户标签（合法的是 management /
    # policymaker / monitoring / administrator），效果等于没标签，
    # 实测 ci_orch 调 /api/* 会拿 401 {"error":"not_authorised","reason":"Not management user"}。
    # 权限边界没有放松：标签只决定「能不能进管理台」，能看到哪些对象仍由下面的 vhost 权限决定，
    # ci_orch 只有 vhost ci 的权限，看不到别的 vhost，更没有 administrator。
    steps.append(("user", "/api/users/ci_orch", {"password": app_pass, "tags": "management"}))
    steps.append(("perm", f"/api/permissions/{vq}/ci_orch", orch_permissions(queues)))
    for mode_key in mode_keys:
        account = str(bus_config.mode(mode_key).get("account") or "")
        if not account:
            print(f"配置里 mode {mode_key} 没有 account 字段，跳过", file=sys.stderr)
            continue
        steps.append(("user", f"/api/users/{account}", {"password": app_pass, "tags": ""}))
        steps.append(("perm", f"/api/permissions/{vq}/{account}", mode_permissions(mode_key)))
    return steps


def put(sess: requests.Session, path: str, body: dict) -> tuple[int, str]:
    r = sess.put(path, json=body, timeout=20)
    return r.status_code, (r.text[:300] if r.text else "")


def main() -> int:
    ap = argparse.ArgumentParser()
    # RabbitMQ svc 是 ClusterIP（没有 NodePort）：本机连集群时先 port-forward，例如
    #   kubectl -n infra-database port-forward svc/rabbitmq 15672:15672
    # 本机 docker 起的开发 broker（scripts/dev_infra.sh）管理口在 15673，要显式指：
    #   python -m iqe_orchestrator.tools.setup_broker --mgmt http://127.0.0.1:15673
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

    mode_keys = bus_config.mode_keys()
    queues = bus_config.all_queue_names()
    accounts = [str(bus_config.mode(k).get("account") or "") for k in mode_keys]

    if a.verify:
        for name in ["ci_orch", *accounts]:
            r = sess.get(f"{base}/api/permissions/{vq}/{name}", timeout=20)
            print(name, r.status_code, r.text[:220])
        return 0

    steps = build_steps(a.app_pass, vq, queues, mode_keys)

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
        print(f"  一个 mode 一个进程、一个账号，共 {len(mode_keys)} 个；队列 {len(queues)} 条。")
        host = "rabbitmq.infra-database.svc.cluster.local"
        print(f"  AMQP_ORCH=amqp://ci_orch:${{CI_APP_PASS}}@{host}:5672/{v}")
        for mode_key in mode_keys:
            account = str(bus_config.mode(mode_key).get("account") or "")
            print(
                f"  AMQP_{mode_key.upper().replace('.', '_')}="
                f"amqp://{account}:${{CI_APP_PASS}}@{host}:5672/{v}"
            )
        print(
            "\n起进程时（每个 mode 一条）：AGENT_MODE=<mode> SVC=iqe.<mode_key> AMQP_URL=上面那条"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
