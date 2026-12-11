"""L3/L4 负向端到端共享助手（非 pytest 模块，test_l3/test_l4 顶层导入）。

与既有 ``test_e2e_monitor_scenarios.py`` 的差别：那套假设栈已经在跑、只读
ORCH_BASE_URL/PG_DSN；负向测试必须**掐死并重启编排层**（kill -9 在飞、CRASH_POINT
注入、关开关重启、临时起第二个副本），所以这里直接管理进程生命周期：

- 中间件：本机 dev infra 容器（``scripts/dev_infra.sh``，幂等 start），连接参数按
  容器实际端口映射推导——5432 可能被别的项目容器占用，dev infra 用 DEV_PG_PORT 重映射；
- Agent：12 个 mode 进程各起一次（session 级，整个测试会话共用，用完清理）；
- 编排层：每条用例用 ``Stack.start_orch(extra_env)`` 按需起/杀/带任意 env 重启
  （REVIEW_PAUSES_ENABLED / RESUME_ON_START / CRASH_POINT 等旋钮全部 env 定型）。

硬约束（AGENTS.md §5.5 / 任务书）：

- **绝不把测试数据写进集群库**：PG_DSN 一律本机容器 DSN，secrets.env 只取三个凭据
  （PG_APP_USER/PG_APP_PASS/CI_APP_PASS），它的 PG_DSN/AMQP_HOST（集群指向）被丢弃；
- 进程一律 ``start_new_session=True`` 脱离会话 + fixture finalizer 兜底清理，
  不用 shell & 裸跑；
- 端口冲突 fail-fast（宁可报清楚是谁占着，也别和旧栈互抢回执队列）。
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import requests

REPO = Path(__file__).resolve().parents[2]
INFRA_CONTAINER = "ci-dev-infra"
LOG_DIR = REPO / ".run" / "l3l4-tests"
ORCH_PORT = 8080
#: L3-2 第二副本的 HTTP 口（同一 PG/MQ，只换 HTTP 口）
REPLICA_PORT = 8081
#: s2_full 里闸门 1 的 step_id（断点挂这里；payload 见 workflows/s2_full.yaml）
G1_STEP = "g1"


def secrets_creds() -> dict[str, str]:
    """从 deploy/secrets.env 只取三个凭据键（绝不导出它的 PG_DSN/AMQP_HOST 集群指向）。"""
    out = subprocess.run(
        ["bash", "-c",
         'set -a; . deploy/secrets.env >/dev/null 2>&1; set +a; '
         'printf "%s\\n%s\\n%s\\n" "$PG_APP_USER" "$PG_APP_PASS" "$CI_APP_PASS"'],
        cwd=REPO, capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    if len(out) != 3 or not all(out):
        raise RuntimeError("secrets.env 缺 PG_APP_USER / PG_APP_PASS / CI_APP_PASS")
    return {"user": out[0], "pg_pass": out[1], "ci_pass": out[2]}


def docker_port(container: str, private: str) -> str:
    """容器端口在宿主上的映射端口（如 5432→15432）。容器不在跑则返回空串。"""
    r = subprocess.run(
        ["docker", "port", container, f"{private}/tcp"],
        capture_output=True, text=True,
    )
    return r.stdout.strip().rsplit(":", 1)[-1] if r.returncode == 0 and r.stdout.strip() else ""


def port_free(p: int) -> bool:
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


def wait_http(url: str, timeout_s: float) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            if requests.get(url, timeout=2).status_code == 200:
                return True
        except requests.RequestException:
            pass
        time.sleep(0.5)
    return False


class Stack:
    """一套自管栈：dev infra（幂等）+ 12 个 Agent（session 级）+ 可反复杀起的编排层。"""

    def __init__(self) -> None:
        creds = secrets_creds()
        self.creds = creds
        LOG_DIR.mkdir(parents=True, exist_ok=True)  # agent/编排层日志目录
        self.pg_port = docker_port(INFRA_CONTAINER, "5432")
        self.amqp_port = docker_port(INFRA_CONTAINER, "5672")
        if not self.pg_port or not self.amqp_port:
            # 容器不在跑：按 dev_infra.sh 的默认档起（幂等），再取映射
            subprocess.run(["bash", "scripts/dev_infra.sh", "start"], cwd=REPO, check=True,
                           stdout=subprocess.DEVNULL)
            self.pg_port = docker_port(INFRA_CONTAINER, "5432") or "5432"
            self.amqp_port = docker_port(INFRA_CONTAINER, "5672") or "5672"
        self.pg_dsn = (
            f"postgresql://{creds['user']}:{creds['pg_pass']}"
            f"@127.0.0.1:{self.pg_port}/ci_triage"
        )
        self.amqp_host = f"127.0.0.1:{self.amqp_port}"
        self.base_url = f"http://127.0.0.1:{ORCH_PORT}"
        self.agents: dict[str, subprocess.Popen] = {}
        self.orchestrators: list[subprocess.Popen] = []
        self._logs: list[Any] = []

    # ------------------------------------------------------------ 编排层
    def mgmt_port(self) -> str:
        return docker_port(INFRA_CONTAINER, "15672") or "15673"

    def orch_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = {
            **os.environ,
            "PG_DSN": self.pg_dsn,
            "AMQP_URL": f"amqp://ci_orch:{self.creds['ci_pass']}@{self.amqp_host}/ci",
            "HTTP_PORT": str(ORCH_PORT),
            "LOG_JSON": "false",
            "PLANS_DIR": str(REPO / ".plans"),
            # 巡检定时器关掉：负向用例的现场必须只由用例自己造，定时扫描会掺噪声
            "SCHEDULER_ENABLED": "false",
            "MQ_MGMT_URL": f"http://127.0.0.1:{self.mgmt_port()}",
        }
        env.update(extra or {})
        return env

    def kill_orchestrators(self, sig: signal.Signals = signal.SIGKILL) -> None:
        """杀掉本 fixture 起的所有编排层进程（默认 SIGKILL = kill -9 语义）。"""
        for p in self.orchestrators:
            if p.poll() is None:
                try:
                    os.kill(p.pid, sig)
                except ProcessLookupError:
                    pass
        for p in self.orchestrators:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.kill(p.pid, signal.SIGKILL)
                p.wait(timeout=5)
        self.orchestrators.clear()

    def start_orch(self, extra: dict[str, str] | None = None) -> subprocess.Popen:
        """起一个编排层进程并等 /readyz（已有多副本时先全杀——用例自己保证现场干净）。"""
        if not port_free(ORCH_PORT):
            raise RuntimeError(
                f"端口 {ORCH_PORT} 被占用：先停掉旧编排栈，本 fixture 不与旧栈共存"
            )
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = (LOG_DIR / f"orchestrator-{int(time.time() * 1000)}.log").open("ab")
        self._logs.append(log)
        p = subprocess.Popen(
            [sys.executable, "-m", "iqe_orchestrator.main"],
            cwd=REPO, env=self.orch_env(extra),
            stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )
        self.orchestrators.append(p)
        if not wait_http(f"{self.base_url}/readyz", 90):
            tail = Path(log.name).read_text(errors="replace")[-1500:]
            raise AssertionError(f"编排层 /readyz 90s 未就绪（extra={extra}），日志尾部：\n{tail}")
        return p

    def start_replica(self, port: int) -> subprocess.Popen:
        """临时起第二个编排层副本（L3-2 多副本单飞）：同 PG/MQ，只换 HTTP 口。"""
        env = self.orch_env()
        env["HTTP_PORT"] = str(port)
        log = (LOG_DIR / f"orchestrator-replica-{port}.log").open("ab")
        self._logs.append(log)
        p = subprocess.Popen(
            [sys.executable, "-m", "iqe_orchestrator.main"],
            cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self.orchestrators.append(p)
        if not wait_http(f"http://127.0.0.1:{port}/readyz", 60):
            tail = Path(log.name).read_text(errors="replace")[-1500:]
            raise AssertionError(f"副本 :{port} /readyz 60s 未就绪，日志尾部：\n{tail}")
        return p

    # ------------------------------------------------------------ Agent
    def start_agents(self) -> None:
        from iqe_agents.common import bus_config

        # 所有 agent 的夹具延迟钉成固定 2s（默认 150:500ms）：把每步的「dispatched
        # 在飞窗口」从亚秒级拉宽到 2s，L3-1 的 kill -9 才能确定性掐在窗正中央；
        # 2s 远小于各步超时（30s 起），不会制造伪超时。
        for mode_key in bus_config.mode_keys():
            stage, _, mode = mode_key.partition(".")
            m = bus_config.mode(mode_key)
            port = int(m["http_port"])
            if not port_free(port):
                raise RuntimeError(f"agent {mode_key} 端口 {port} 被占用：先停掉旧栈")
            env = {
                **os.environ,
                "AMQP_URL": (
                    f"amqp://{m['account']}:{self.creds['ci_pass']}@{self.amqp_host}/ci"
                ),
                "SVC": f"agent-{mode_key}",
                "AGENT_MODE": mode,
                "HTTP_PORT": str(port),
                "LOG_JSON": "false",
                "MOCK_DELAY_MS": "2000:2000",
                "MQ_MGMT_URL": f"http://127.0.0.1:{self.mgmt_port()}",
            }
            log = (LOG_DIR / f"{mode_key}.log").open("ab")
            self._logs.append(log)
            p = subprocess.Popen(
                [sys.executable, "-m", f"iqe_agents.{stage}.main"],
                cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            self.agents[mode_key] = p
            if not wait_http(f"http://127.0.0.1:{port}/healthz", 40):
                tail = Path(log.name).read_text(errors="replace")[-1500:]
                raise AssertionError(f"agent {mode_key} 40s 未就绪，日志尾部：\n{tail}")

    def restart_agent(self, mode_key: str, extra_env: dict[str, str] | None = None) -> None:
        """杀掉并按新 env 重启单个 agent（L3-3 用它临时换 timeout 夹具，用完恢复）。"""
        from iqe_agents.common import bus_config

        old = self.agents.get(mode_key)
        if old and old.poll() is None:
            old.terminate()
            try:
                old.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.kill(old.pid, signal.SIGKILL)
                old.wait(timeout=5)
        stage, _, mode = mode_key.partition(".")
        m = bus_config.mode(mode_key)
        port = int(m["http_port"])
        env = {
            **os.environ,
            "AMQP_URL": f"amqp://{m['account']}:{self.creds['ci_pass']}@{self.amqp_host}/ci",
            "SVC": f"agent-{mode_key}",
            "AGENT_MODE": mode,
            "HTTP_PORT": str(port),
            "LOG_JSON": "false",
            "MOCK_DELAY_MS": "2000:2000",
            "MQ_MGMT_URL": f"http://127.0.0.1:{self.mgmt_port()}",
            **(extra_env or {}),
        }
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = (LOG_DIR / f"{mode_key}.log").open("ab")
        self._logs.append(log)
        p = subprocess.Popen(
            [sys.executable, "-m", f"iqe_agents.{stage}.main"],
            cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self.agents[mode_key] = p
        if not wait_http(f"http://127.0.0.1:{port}/healthz", 40):
            tail = Path(log.name).read_text(errors="replace")[-1500:]
            raise AssertionError(f"agent {mode_key} 40s 未就绪，日志尾部：\n{tail}")

    def shutdown(self) -> None:
        self.kill_orchestrators()
        for p in self.agents.values():
            if p.poll() is None:
                try:
                    p.terminate()
                except ProcessLookupError:
                    pass
        deadline = time.time() + 10
        for p in self.agents.values():
            try:
                p.wait(timeout=max(0.1, deadline - time.time()))
            except subprocess.TimeoutExpired:
                try:
                    os.kill(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        self.agents.clear()
        for log in self._logs:
            try:
                log.close()
            except Exception:
                pass


# ------------------------------------------------------------ 测试帮助器
def api(base: str, path: str, **kw: Any) -> Any:
    method = kw.pop("method", "GET")
    timeout = kw.pop("timeout", 120)
    r = requests.request(method, f"{base}{path}", timeout=timeout, **kw)
    if r.status_code >= 400:
        raise AssertionError(f"{path} -> {r.status_code}: {r.text[:300]}")
    return r.json() if "json" in r.headers.get("content-type", "") else r.text


def make_q(stack: Stack):
    """PG 查询帮助器（asyncpg + jsonb 解码，语义与 test_e2e_monitor_scenarios 相同）。"""
    import asyncio

    import asyncpg

    async def _fetch(sql: str, *args: Any) -> list[dict]:
        conn = await asyncpg.connect(stack.pg_dsn, timeout=20)
        for typ in ("jsonb", "json"):
            await conn.set_type_codec(
                typ, schema="pg_catalog", format="text",
                encoder=lambda v: (
                    v if v is None or isinstance(v, (str, bytes))
                    else json.dumps(v, ensure_ascii=False)
                ),
                decoder=json.loads,
            )
        try:
            return [dict(r) for r in await conn.fetch(sql, *args)]
        finally:
            await conn.close()

    def q(sql: str, *args: Any) -> list[dict]:
        return asyncio.run(_fetch(sql, *args))

    def q1(sql: str, *args: Any) -> dict | None:
        rows = q(sql, *args)
        return rows[0] if rows else None

    return q, q1


def wait_task_status(
    stack: Stack, q1, task_id: str, statuses: set[str], timeout_s: float = 120
) -> dict:
    """轮询 tasks 行直到进入给定状态集合（负向用例里「等暂停 / 等终态」的统一口径）。"""
    deadline = time.time() + timeout_s
    row: dict | None = None
    while time.time() < deadline:
        row = q1("select * from tasks where task_id=$1", task_id)
        assert row, f"task {task_id} 不存在"
        if row["status"] in statuses:
            return row
        time.sleep(0.5)
    raise AssertionError(
        f"task {task_id} {timeout_s}s 内未进入 {statuses}，现状 {row and row['status']}"
    )


def run_s2_full(stack: Stack, scenario: str = "default", wait: bool = False) -> str:
    res = api(
        stack.base_url,
        "/api/workflows/s2_full/run",
        method="POST",
        json={"signal": "error", "scenario": scenario, "wait": wait},
        timeout=300,
    )
    assert res["ok"] is True, res
    return res["task_id"]


def post_breakpoint_g1(stack: Stack, task_id: str) -> None:
    """在 g1 挂一次性断点。

    计划 seal（progress.plan_steps 落库）是 worker 里的异步动作，POST 跑得太快会 422；
    慢动作旋钮把 g1 的断点检查推到 ~2.5s 之后，这里 0.5s 步进的短重试稳在窗口内。
    """
    deadline = time.time() + 5
    while time.time() < deadline:
        r = requests.post(
            f"{stack.base_url}/api/review-breakpoints",
            json={"task_id": task_id, "step_id": G1_STEP},
            timeout=10,
        )
        if r.status_code == 201:
            return
        assert r.status_code == 422, f"挂断点意外失败 {r.status_code}: {r.text[:200]}"
        time.sleep(0.5)
    raise AssertionError("5s 内没能挂上 g1 断点（计划未 seal 或步骤已过）")


def paused_task(stack: Stack, q1, *, scenario: str = "default") -> tuple[str, dict]:
    """起栈（暂停开 + 慢动作 1s）→ 手动跑 s2_full → 挂断点 → 等任务 waiting_review。

    返回 (task_id, waiting 状态的 pause 行)。
    """
    stack.start_orch({"REVIEW_PAUSES_ENABLED": "true", "REVIEW_STEP_DELAY_S": "1"})
    tid = run_s2_full(stack, scenario=scenario)
    post_breakpoint_g1(stack, tid)
    wait_task_status(stack, q1, tid, {"waiting_review"}, 40)
    pause = q1("select * from review_pauses where task_id=$1 and status='waiting'", tid)
    assert pause, f"task {tid} waiting_review 但没有 waiting 暂停行"
    return tid, pause


def resume_pause(stack: Stack, pause_id: str, body: dict) -> dict | None:
    """人工放行；202 后 worker 才跑，崩溃注入会把进程带走——连接被 reset 也算送达。"""
    from urllib.parse import quote

    try:
        r = requests.post(
            f"{stack.base_url}/api/review-pauses/{quote(pause_id, safe='')}/resume",
            json=body,
            timeout=30,
        )
        if r.status_code >= 400:
            raise AssertionError(f"resume {r.status_code}: {r.text[:200]}")
        return r.json()
    except requests.ConnectionError:
        return None  # 202 没送出去但 claim 已落库，决策已生效


def orch_proc(stack: Stack):
    assert stack.orchestrators, "没有在跑的编排层进程"
    return stack.orchestrators[-1]


def wait_orch_death(stack: Stack, timeout_s: float = 30) -> int:
    """等编排层进程死透（SIGKILL → returncode == -9）。"""
    p = orch_proc(stack)
    deadline = time.time() + timeout_s
    while time.time() < deadline and p.poll() is None:
        time.sleep(0.3)
    assert p.poll() is not None, f"编排层 {timeout_s}s 内未退出"
    return p.poll()


def counter_total(metrics_text: str, name: str) -> float:
    """累加 /metrics 里同名计数器（本仓库 Counters.render 无空格分隔：
    ``name{labels}1.0``，与 Prometheus 官方文本不同，不能按空格切）。"""
    import re

    total = 0.0
    pat = re.compile(rf"^{re.escape(name)}(?:\{{[^}}]*\}})?([0-9.]+)$")
    for line in metrics_text.splitlines():
        m = pat.match(line.strip())
        if m:
            total += float(m.group(1))
    return total


# ------------------------------------------------------------ 假 Jenkins
#: v1.5 起扫描走真 Jenkins REST（无 mock 兜底），负向用例要一个只读的假源：
#: monitor 的窗口扫描协议只有两个读点——{url}/api/json（builds 清单）与
#: {build_url}/consoleText（失败日志尾部，进 triage 上下文）。
FAKE_JENKINS_PORT = 18999


class _FakeJenkinsHandler(BaseHTTPRequestHandler):
    """GET /job/demo/api/json → builds 清单（42=FAILURE，41=SUCCESS）；其余路径 404。"""

    def log_message(self, *args: Any) -> None:  # 静默默认 stderr 噪声
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # 基类命名约束（N802 由测试目录 ruff 配置豁免）
        path = self.path.split("?")[0]
        if path == "/job/demo/api/json":
            now_ms = int(time.time() * 1000)
            doc = {
                "name": "demo",
                "builds": [
                    {
                        "number": 42,
                        "result": "FAILURE",
                        "timestamp": now_ms - 600_000,
                        "duration": 600_000,
                        "url": f"http://127.0.0.1:{FAKE_JENKINS_PORT}/job/demo/42/",
                    },
                    {
                        "number": 41,
                        "result": "SUCCESS",
                        "timestamp": now_ms - 3_600_000,
                        "duration": 300_000,
                        "url": f"http://127.0.0.1:{FAKE_JENKINS_PORT}/job/demo/41/",
                    },
                ],
            }
            self._send(200, json.dumps(doc).encode(), "application/json")
        elif path == "/job/demo/42/api/json":
            doc = {"number": 42, "building": False, "result": "FAILURE",
                   "url": f"http://127.0.0.1:{FAKE_JENKINS_PORT}/job/demo/42/"}
            self._send(200, json.dumps(doc).encode(), "application/json")
        elif path == "/job/demo/42/consoleText":
            log = "\n".join([
                "[2026-12-11 11:00:00] step compile OK",
                "[2026-12-11 11:01:00] step test FAILED",
                "driver crash: segfault at 0xdeadbeef in amdgpu_test",
                "dmesg: [drm] ring timeout on pipe 1",
                "BUILD STEP 'repro' returned 1",
            ])
            self._send(200, log.encode(), "text/plain")
        else:
            self._send(404, b"not found", "text/plain")


class FakeJenkins:
    """进程内假 Jenkins（daemon 线程，session 级，用例只读）。"""

    def __init__(self, port: int = FAKE_JENKINS_PORT) -> None:
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self._srv = ThreadingHTTPServer(("127.0.0.1", port), _FakeJenkinsHandler)
        self._srv.daemon_threads = True
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()
