#!/usr/bin/env python3
"""现网跑一遍三层强制边界（L1 不可路由 / L2 账号权限 / L3 跨 mode 信封）。

拆分的意义全在这三层上：配置写对了不算数，得让「越界的那一手真的被挡住」。
所以这个工具**不看配置，只打现网**：连 broker、投消息、读权限表、查死信台账。
任何一项不过，退出码非 0（可以直接挂到升级流水线的最后一步）。

    PYTHONPATH=orchestrator/src:agents/src \\
      python -m iqe_orchestrator.tools.bus_boundary_check \\
        --mgmt http://127.0.0.1:15673 --admin-user guest --admin-pass guest \\
        --amqp 127.0.0.1:5672 --vhost ci --app-pass ci-demo-pass \\
        --base-url http://127.0.0.1:8080

前提：编排层 + 12 个 mode 进程在跑（L3 要有活的消费者才看得到死信），
且 ``setup_broker`` 已建好账号。口令一律走命令行/环境变量，仓库里不留明文。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from urllib.parse import quote, unquote, urlsplit

import aio_pika
import requests

from iqe_orchestrator.common import bus_config
from iqe_orchestrator.common.envelope import make_command

PASS_MARK = "PASS"
FAIL_MARK = "**FAIL**"

# try_read 的四种结局。只有 REFUSED 能证明边界生效；
# ERROR/MISSING 是「探针自己没跑通」，把它当「读不到」等于自证成功（本机踩过：
# --amqp 被当主机名拼进 URL → DNS 失败 → 14 条「必须不可读」全绿）。
READABLE = "readable"
REFUSED = "refused"
MISSING = "missing"
ERROR = "error"


def classify_amqp_endpoint(value: str, default_port: int = 5672) -> tuple[str, str]:
    """把 ``--amqp`` 归一成 ``(host:port, vhost)``，vhost 为空表示不覆盖 ``--vhost``。

    接受 ``127.0.0.1:5672`` / ``127.0.0.1`` / ``amqp://user:pass@host:5672/ci``。
    """
    raw = (value or "").strip()
    if not raw:
        raise ValueError("--amqp 不能为空")
    if "://" not in raw:
        return (raw if ":" in raw else f"{raw}:{default_port}"), ""
    parsed = urlsplit(raw)
    host = parsed.hostname or ""
    if not host:
        raise ValueError(f"--amqp 里解析不出主机名：{value!r}")
    vhost = unquote(parsed.path.lstrip("/")) if parsed.path else ""
    return f"{host}:{parsed.port or default_port}", vhost


def classify_amqp_error(exc: BaseException) -> str:
    """按异常文字定性：文字里带 RabbitMQ 的回复码才算数，别的都是探针故障。"""
    text = f"{type(exc).__name__} {exc}".upper()
    if "QUEUE_EMPTY" in text or "QUEUE IS EMPTY" in text:
        return READABLE
    if "ACCESS_REFUSED" in text or "NOT_ALLOWED" in text:
        return REFUSED
    if "NOT_FOUND" in text or "NOT EXISTS" in text or "PRECONDITION_FAILED" in text:
        return MISSING
    return ERROR


def probe_expectation(want_readable: bool, verdict: str) -> tuple[bool, str]:
    """判定一条探针：返回 (是否通过, 附加说明)。"""
    expected = READABLE if want_readable else REFUSED
    if verdict == expected:
        return True, ""
    if verdict == ERROR:
        return False, "（探针没跑通，不能当作边界生效）"
    if verdict == MISSING:
        return False, "（队列不存在/形状不符，不能当作边界生效）"
    return False, ""


class Checker:
    def __init__(self, a: argparse.Namespace) -> None:
        self.a = a
        self.failures: list[str] = []

    def report(self, label: str, ok: bool, detail: str = "") -> bool:
        print(f"  {PASS_MARK if ok else FAIL_MARK} {label}{('  ' + detail) if detail else ''}")
        if not ok:
            self.failures.append(label)
        return ok

    def endpoint(self) -> str:
        """broker 的 host:port。``--amqp`` 写整条 URL 也吃得下。"""
        hostport, url_vhost = classify_amqp_endpoint(self.a.amqp)
        if url_vhost and url_vhost != self.a.vhost:
            print(f"  注意：--amqp 里的 vhost 是 {url_vhost}，以 --vhost={self.a.vhost} 为准")
        return hostport

    def amqp(self, account: str) -> str:
        # 账号/口令/vhost 都要转义：口令里出现 @ 或 / 时，裸拼会拼出畸形 URI
        return (
            f"amqp://{quote(account, safe='')}:{quote(self.a.app_pass, safe='')}"
            f"@{self.endpoint()}/{quote(self.a.vhost, safe='')}"
        )

    def mgmt(self, path: str) -> dict | list:
        r = requests.get(
            f"{self.a.mgmt.rstrip('/')}/api/{path.lstrip('/')}",
            auth=(self.a.admin_user, self.a.admin_pass),
            timeout=20,
        )
        r.raise_for_status()
        return r.json()

    # ---------------- L1 ----------------
    def l1(self) -> None:
        print("\n== L1 不可路由：投一个不存在的 mode（应被 broker 退回 + 编排层补死信行）==")
        r = requests.post(
            f"{self.a.base_url}/api/ops/inject",
            json={
                "kind": "bad_command",
                "stage": "monitor",
                "mode": "ghostmode",
                "step_id": "l1chk",
                "attempt": 1,
            },
            timeout=30,
        )
        self.report(
            "inject 返回 200（投不出去是预期，不该 500）",
            r.status_code == 200,
            f"http={r.status_code}",
        )
        if r.status_code != 200:
            return
        body = r.json()
        self.report(
            'status == "unroutable"', body.get("status") == "unroutable", str(body.get("status"))
        )
        self.report(
            "published == 0", body.get("published") == 0, f"published={body.get('published')}"
        )
        self.report(
            "routing_key 精确到不存在的 mode",
            str(body.get("routing_key", "")).endswith(".bogus_mode"),  # inject 的坏 mode 就叫这个
            str(body.get("routing_key")),
        )
        self.report(
            "死信台账补了一行",
            int(body.get("dlq_rows") or 0) >= 1,
            f"dlq_rows={body.get('dlq_rows')}",
        )
        row = self._ledger_row(str(body.get("idempotency_key") or "")) or {}
        self.report(
            "台账 reason 是 unroutable_command",
            str(row.get("reason", "")).startswith("unroutable_command"),
            str(row.get("reason", ""))[:80],
        )

    def _ledger_row(self, key: str) -> dict | None:
        r = requests.get(f"{self.a.base_url}/api/dlq?limit=20", timeout=20)
        for row in r.json().get("items") or []:
            if row.get("idempotency_key") == key:
                return row
        return None

    # ---------------- L2 ----------------
    async def try_read(self, account: str, queue: str) -> tuple[str, str]:
        """真的 basic.get 一条，返回 ``(结局, 说明)``，结局见上面四个常量。

        ``passive declare`` 在 RabbitMQ 里**不需要任何权限**，只有 consume/get 校验 read；
        拿 passive 当探针会得出「谁都能读任何队列」的假结论（本机就踩过）。
        队列空导致的 ``QueueEmpty`` 算「可读」；连不上/DNS 挂了 **不算** 不可读。
        """
        conn = None
        try:
            conn = await aio_pika.connect_robust(self.amqp(account), heartbeat=30)
            ch = await conn.channel()
            q = await ch.declare_queue(queue, durable=True, passive=True)
            await q.get(no_ack=False, timeout=2)
            return READABLE, ""
        except aio_pika.exceptions.QueueEmpty:
            # 队列空不是被拒：basic.get 空队列抛 QueueEmpty，权限是有的
            return READABLE, "（队列当前为空）"
        except Exception as exc:
            text = str(exc).replace("\n", " ")
            return classify_amqp_error(exc), f"{type(exc).__name__}: {text}"[:100]
        finally:
            if conn is not None:
                try:
                    await conn.close()
                except Exception:
                    pass

    async def l2(self) -> None:
        print("\n== L2 账号边界：每个 mode 账号只读得到自己那条命令队列 ==")
        keys = bus_config.mode_keys()
        probes: list[tuple[str, str, bool]] = []
        for mode_key in keys[:3]:  # 抽三个 mode，矩阵再全也不值得等
            account = str(bus_config.mode(mode_key).get("account") or "")
            probes.append((account, f"q.agent.{mode_key}", True))
            for other in keys:
                if other != mode_key and other.split(".")[0] == mode_key.split(".")[0]:
                    probes.append((account, f"q.agent.{other}", False))  # 同团队的别的 mode
                elif other.split(".")[0] != mode_key.split(".")[0]:
                    probes.append((account, f"q.agent.{other}", False))
            probes.append((account, f"q.reply.{mode_key}", False))  # 回程只归编排层
        for account, queue, want in probes[:14]:
            verdict, err = await self.try_read(account, queue)
            ok, note = probe_expectation(want, verdict)
            self.report(f"{account} → {queue} {'可读' if want else '必须不可读'}{note}", ok, err)

        print("\n-- 权限表（broker 里存的是转义后的正则，比关键片段） --")

        # broker 存的是**转义后**的正则（``q\.agent\.x``），直接 substring 一定比不中
        def plain(v: object) -> str:
            return str(v).replace("\\", "")

        def perm(user: str) -> dict[str, str]:
            data = self.mgmt(f"permissions/{self._vq()}/{user}")
            obj = data[0] if isinstance(data, list) and data else data
            if not isinstance(obj, dict):
                self.report(f"读到 {user} 的权限表", False, str(data)[:80])
                return {}
            return {str(k): plain(v) for k, v in obj.items()}

        orch = perm("ci_orch")
        one = keys[0]
        agent = perm(str(bus_config.mode(one).get("account") or ""))
        self.report("编排层 write 含 ci.cmd", "cmd" in str(orch.get("write", "")))
        self.report(
            "编排层 read 覆盖 mode 命令队列",
            all(f"q.agent.{k}" in str(orch.get("read", "")) for k in keys),
        )
        self.report(
            "agent write 只有 ci.result（写不了 ci.cmd）",
            "cmd" not in str(agent.get("write", "")) and "result" in str(agent.get("write", "")),
            str(agent.get("write", ""))[:60],
        )
        self.report(
            "agent configure 只覆盖自己那条队列",
            str(agent.get("configure", "")).count("q.agent") == 1,
            str(agent.get("configure", ""))[:60],
        )
        self.report(
            "agent 读不到死信/审计镜像",
            "q.dlq" not in str(agent.get("read", "")) and "audit" not in str(agent.get("read", "")),
        )

    def _vq(self) -> str:
        from urllib.parse import quote

        return quote(self.a.vhost, safe="")

    # ---------------- L3 ----------------
    async def l3(self) -> None:
        print("\n== L3 跨 mode 信封：把 gate2 的信封投进 gate1 的队列 ==")
        victim = (
            "reviewer.gate2"
            if "reviewer.gate2" in bus_config.mode_keys()
            else bus_config.mode_keys()[0]
        )
        host = (
            "reviewer.gate1"
            if "reviewer.gate1" in bus_config.mode_keys()
            else bus_config.mode_keys()[0]
        )
        if victim == host:
            self.report("需要至少两个 mode 才能演跨 mode", False)
            return
        # idempotency_key 有形状约束：<case>:<step_id>:<attempt>，随手起名会被 envelope schema 拒掉
        key = f"l3chk-{os.getpid()}:l3chk:1"
        env = make_command(
            stage=victim.split(".")[0],
            action=victim.split(".")[1],
            subtask_id="l3-chk-case",
            run_id="l3-chk-run",
            step_id="l3chk",
            attempt=1,
            # input 故意空着：若定性靠猜，这条会被写成 contract_violation 而不是投错队列
            payload={"mode": victim.split(".")[1], "input": {}},
            mode=victim.split(".")[1],
            scenario_hint="default",
        )
        env["idempotency_key"] = key
        try:
            conn = await aio_pika.connect_robust(self.amqp("ci_orch"), heartbeat=30)
        except Exception as exc:
            self.report("编排层账号连得上 broker", False, f"{type(exc).__name__}: {str(exc)[:90]}")
            return
        try:
            ch = await conn.channel(publisher_confirms=True)
            exchange = await ch.declare_exchange(
                "ci.cmd", aio_pika.ExchangeType.TOPIC, durable=True
            )
            await exchange.publish(
                aio_pika.Message(body=json.dumps(env).encode(), content_type="application/json"),
                routing_key=f"ci.cmd.{host}",
                mandatory=True,
            )
        except Exception as exc:
            self.report("编排层账号能把信封投出去", False, f"{type(exc).__name__}: {str(exc)[:90]}")
            return
        finally:
            await conn.close()
        print(f"  已投出 ci.cmd.{host}（信封 mode={victim}），key={key}")
        row: dict | None = None
        for _ in range(10):  # 等消费者 nack → 死信 → 编排层落账
            await asyncio.sleep(1)
            row = self._ledger_row(key)
            if row:
                break
        if row is None:
            self.report("死信台账查得到这条", False, "等 10s 无果（agent 没在跑？）")
            return
        reason = str(row.get("reason") or "")
        self.report(
            "台账 reason = queue_mode_mismatch（不是被契约检查抢走）",
            reason.startswith("queue_mode_mismatch"),
            reason[:100],
        )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mgmt", default="http://127.0.0.1:15673")
    ap.add_argument("--admin-user", default=os.environ.get("RABBITMQ_ADMIN_USER", "guest"))
    ap.add_argument("--admin-pass", default=os.environ.get("RABBITMQ_ADMIN_PASS", "guest"))
    ap.add_argument(
        "--amqp",
        default="127.0.0.1:5672",
        help="broker 地址：host:port 或整条 amqp:// URL（账号/vhost 由本工具另行拼）",
    )
    ap.add_argument("--vhost", default="ci")
    ap.add_argument("--app-pass", default=os.environ.get("AMQP_PASS", ""))
    ap.add_argument(
        "--base-url", default="http://127.0.0.1:8080", help="编排层地址（L1/台账走 HTTP）"
    )
    ap.add_argument("--skip-l1", action="store_true", help="只验 L2/L3（L1 会往台账里写一行）")
    a = ap.parse_args()
    if not a.app_pass:
        print("缺少 --app-pass（业务账号口令）", file=sys.stderr)
        return 2
    try:
        classify_amqp_endpoint(a.amqp)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    c = Checker(a)
    if not a.skip_l1:
        c.l1()
    asyncio.run(c.l2())
    asyncio.run(c.l3())
    print(f"\n结果：{len(c.failures)} 项未通过" if c.failures else "\n结果：三层强制全部生效")
    return 1 if c.failures else 0


if __name__ == "__main__":
    sys.exit(main())
