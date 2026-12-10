#!/usr/bin/env python3
"""一次性迁移：把 stage 级队列（``q.agent.<stage>``）换成 mode 级拓扑（docs/architecture/12）。

队列名、绑定键、账号都是**不可变**的合同字段，broker 里改不了，只能删了重建。
这个工具做三件事，默认 **dry-run**，要真删必须显式加 ``--apply``：

1. **删旧队列**：broker 里存在、但新拓扑表（``bus-queues.json``）里没有的队列 →
   purge + delete。只碰我们自己前缀（``q.agent.`` / ``q.reply.`` / ``q.orch.`` /
   ``q.audit.`` / ``q.dlq``）的队列，别人的队列一律列出来不动 —— 这是复用集群，
   不是我们的沙盒。
2. **修残留绑定**：``q.audit.results`` 老绑定是 ``ci.result.*``（3 段），新的是
   ``ci.result.#``。``declare_topology`` 只会**加**绑定、不会删，留着就会出现
   「配置写的是 #，broker 里还挂着 *」—— Event Bus 页显示的就不是真相。
   这里把不在配置里的绑定删掉，缺的交给进程启动时补。
3. **删旧账号**：``ci_agent_<stage>`` 这类账号权限指向已经不存在的队列，
   留着下次排查会浪费半天。

用法（本机 docker 开发 broker，管理口 15673）：

    PYTHONPATH=orchestrator/src:agents/src \\
      python -m iqe_orchestrator.tools.migrate_bus_to_modes \\
      --mgmt http://127.0.0.1:15673 --admin-user guest --admin-pass guest --vhost ci

看完清单再执行：同一条命令后面加 ``--apply``，然后跑 ``setup_broker`` 建 12 个 mode 账号，
最后重启编排层 + 12 个 mode 进程（``scripts/run_local.sh``）。
"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.parse
from typing import Any

import requests

from iqe_orchestrator.common import bus_config

#: 只清理这些前缀的队列。复用集群里可能有别的应用的队列，删了就是一次事故。
#: q.cfg.（配置推送队列，见 common/llm_config.py）必须在内：它是我们自己的，
#: 漏了就会在别的清理路径上被当「别人的队列」跳过对账（而不是按拓扑表校正）。
OWN_PREFIXES = ("q.agent.", "q.reply.", "q.orch.", "q.audit.", "q.cfg.", "q.dlq")
#: 旧账号前缀（stage 级），新账号是 ci_agent_<stage>_<mode>，精确集合差即删除清单
OLD_ACCOUNT_PREFIX = "ci_agent_"


def expected_bindings() -> dict[tuple[str, str], str]:
    """(交换机, 队列) -> 该队列在该交换机上**唯一**的绑定键。

    拆分后一条队列只有一个精确键（见 ``declare_topology`` 里的「不许 #」校验），
    所以这里用 dict 而不是集合：多出来的键一定是残留，不是「另一种写法」。
    """
    out: dict[tuple[str, str], str] = {}
    for mode_key in bus_config.mode_keys():
        cfg = bus_config.mode(mode_key)
        cmd_q = str(cfg.get("cmd_queue") or f"q.agent.{mode_key}")
        out[(str(cfg.get("cmd_exchange") or "ci.cmd"), cmd_q)] = str(
            cfg.get("cmd_binding_key") or ""
        )
        reply_q = str(cfg.get("reply_queue") or f"q.reply.{mode_key}")
        out[(str(cfg.get("reply_exchange") or "ci.result"), reply_q)] = str(
            cfg.get("reply_binding_key") or ""
        )
        # 配置队列与 declare_topology 建的那条对齐：漏了这里，
        # --apply 会把刚建好的 ci.cfg 绑定判成「多出来的键」删掉。
        cfg_q = str(cfg.get("cfg_queue") or f"q.cfg.{mode_key}")
        out[("ci.cfg", cfg_q)] = str(cfg.get("cfg_binding_key") or f"ci.cfg.llm.{mode_key}")
    for row in bus_config.shared_queues():
        name = str(row.get("name") or "")
        if not name:
            continue
        source = str(row.get("bound_to") or "ci.event")
        for key in row.get("binding_keys") or (
            [row["binding_key"]] if row.get("binding_key") else []
        ):
            out[(source, name)] = str(key)
    return out


def plan(
    current_queues: list[dict[str, Any]],
    current_bindings: dict[str, list[dict[str, Any]]],
    current_users: list[str],
) -> dict[str, Any]:
    """纯计算：给 broker 现状，返回「该删什么」。不碰网络，所以可单测。"""
    want_queues = set(bus_config.all_queue_names())
    want_accounts = {
        str(bus_config.mode(k).get("account") or "") for k in bus_config.mode_keys()
    } - {""}

    to_delete: list[dict[str, Any]] = []
    foreign: list[str] = []
    blocked: list[dict[str, Any]] = []
    for row in current_queues:
        name = str(row.get("name") or "")
        if not name or name in want_queues:
            continue
        if not name.startswith(OWN_PREFIXES):
            foreign.append(name)
            continue
        consumers = int(row.get("consumers") or 0)
        item = {"name": name, "messages": int(row.get("messages") or 0), "consumers": consumers}
        # 还有消费者说明进程没停干净：这时删队列，消息会被扔进死信或直接消失，
        # 现场也变成「agent 连着一个不存在的队列」，比不删更难查。
        (blocked if consumers else to_delete).append(item)

    want = expected_bindings()
    bindings_to_delete: list[dict[str, str]] = []
    for queue, rows in current_bindings.items():
        if not queue.startswith(OWN_PREFIXES):
            continue
        for b in rows:
            source = str(b.get("source") or "")
            key = str(b.get("routing_key") or "")
            # source 为空的是队列自己的默认绑定（AMQP 内置），删不掉也不该删
            if not source:
                continue
            if want.get((source, queue)) == key:
                continue
            bindings_to_delete.append(
                {
                    "queue": queue,
                    "source": source,
                    "routing_key": key,
                    "properties_key": str(b.get("properties_key") or ""),
                }
            )

    users_to_delete = sorted(
        u for u in current_users if u.startswith(OLD_ACCOUNT_PREFIX) and u not in want_accounts
    )
    return {
        "queues_to_delete": to_delete,
        "queues_blocked_by_consumers": blocked,
        "foreign_queues": foreign,
        "bindings_to_delete": bindings_to_delete,
        "users_to_delete": users_to_delete,
        "want_queue_count": len(want_queues),
        "want_account_count": len(want_accounts),
    }


def _del(sess: requests.Session, path: str) -> tuple[int, str]:
    r = sess.delete(path, timeout=20)
    return r.status_code, (r.text[:200] if r.text else "")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mgmt", default="http://127.0.0.1:15672")
    ap.add_argument("--admin-user", default=os.environ.get("RABBITMQ_ADMIN_USER", "admin"))
    ap.add_argument("--admin-pass", default=os.environ.get("RABBITMQ_ADMIN_PASS", ""))
    ap.add_argument("--vhost", default="ci")
    ap.add_argument("--apply", action="store_true", help="真正执行删除（默认只列清单）")
    ap.add_argument(
        "--force",
        action="store_true",
        help="即使队列还有消费者也删（会丢在途消息，除非你确定进程已停但计数没归零）",
    )
    a = ap.parse_args()
    if not a.admin_pass:
        print("缺少口令：设 RABBITMQ_ADMIN_PASS 或 --admin-pass", file=sys.stderr)
        return 2

    sess = requests.Session()
    sess.auth = (a.admin_user, a.admin_pass)
    base = a.mgmt.rstrip("/")
    vq = urllib.parse.quote(a.vhost, safe="")

    def esc(x: str) -> str:
        return urllib.parse.quote(x, safe="")

    r = sess.get(f"{base}/api/queues/{vq}", timeout=20)
    if r.status_code != 200:
        print(f"读队列清单失败：{r.status_code} {r.text[:200]}", file=sys.stderr)
        return 1
    queues = r.json()

    bindings: dict[str, list[dict[str, Any]]] = {}
    for row in queues:
        name = str(row.get("name") or "")
        rb = sess.get(f"{base}/api/queues/{vq}/{esc(name)}/bindings", timeout=20)
        if rb.status_code == 200:
            bindings[name] = rb.json()
    ru = sess.get(f"{base}/api/users", timeout=20)
    users = [str(u.get("name")) for u in ru.json()] if ru.status_code == 200 else []

    p = plan(queues, bindings, users)

    print(f"目标拓扑：{p['want_queue_count']} 条队列 / {p['want_account_count']} 个 mode 账号")
    print(f"旧队列 {len(p['queues_to_delete'])} 条：")
    for row in p["queues_to_delete"]:
        print(f"  - {row['name']:26s} 积压 {row['messages']} 条")
    if p["queues_blocked_by_consumers"]:
        print(
            f"\n还有消费者、先不动的队列 {len(p['queues_blocked_by_consumers'])} 条（先把进程停干净）："
        )
        for row in p["queues_blocked_by_consumers"]:
            print(f"  ! {row['name']:26s} consumers={row['consumers']}")
    if p["foreign_queues"]:
        print(f"\n不是我们的队列（不动）：{', '.join(p['foreign_queues'])}")
    print(f"配置外的绑定 {len(p['bindings_to_delete'])} 条：")
    for b in p["bindings_to_delete"]:
        print(f"  - {b['source']} / {b['routing_key']} -> {b['queue']}")
    print(f"旧账号 {len(p['users_to_delete'])} 个：{', '.join(p['users_to_delete']) or '（无）'}")

    if p["queues_blocked_by_consumers"] and not a.force:
        print(
            "\n有队列还在被消费，拒绝执行。先停栈（scripts/run_local.sh stop 或 dev_console.sh stop all），"
            "确认 --apply；真需要忽略消费者计数加 --force。",
            file=sys.stderr,
        )
        return 3
    if not a.apply:
        print("\ndry-run：什么都没删。确认清单无误后加 --apply。")
        return 0

    for row in p["queues_to_delete"]:
        name = row["name"]
        sess.delete(f"{base}/api/queues/{vq}/{esc(name)}/contents", timeout=30)
        code, text = _del(sess, f"{base}/api/queues/{vq}/{esc(name)}")
        if code == 404:
            print(f"SKIP delete {name}（队列已不存在）")
            continue
        print(f"{'OK  ' if code in (200, 204) else 'FAIL'} delete {name} -> {code} {text}")
        if code not in (200, 204):
            return 1
    for b in p["bindings_to_delete"]:
        path = (
            f"{base}/api/bindings/{vq}/e/{esc(b['source'])}/q/{esc(b['queue'])}/"
            f"{esc(b['properties_key'])}"
        )
        code, text = _del(sess, path)
        if code == 404:
            # 队列刚才已经被删掉，绑定是级联消失的；重跑这个工具时也会撞 404。
            # 这里当成就绪，不当事故 —— 目标是「broker 里没有这条绑定」，现在确实没有。
            print(f"SKIP unbind {b['source']}/{b['routing_key']} -> {b['queue']}（绑定已不存在）")
            continue
        ok = code in (200, 204)
        print(
            f"{'OK  ' if ok else 'FAIL'} unbind {b['source']}/{b['routing_key']} -> {b['queue']} -> {code} {text}"
        )
        if not ok:
            return 1
    for user in p["users_to_delete"]:
        code, text = _del(sess, f"{base}/api/users/{esc(user)}")
        if code == 404:
            print(f"SKIP delete user {user}（账号已不存在）")
            continue
        print(f"{'OK  ' if code in (200, 204) else 'FAIL'} delete user {user} -> {code} {text}")
        if code not in (200, 204):
            return 1

    print(
        "\n旧拓扑已清。下一步：\n"
        "  1) python -m iqe_orchestrator.tools.setup_broker --mgmt <mgmt> --vhost <vhost>"
        "   # 建 mode 账号与权限\n"
        "  2) 启动编排层 + 每个 mode 一个进程（scripts/run_local.sh），缺的队列与绑定由"
        " declare_topology 补齐"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
