"""L3 端到端负向五场景（doc 16 §5.2 L3 层，真 PG + 真 MQ，本机 dev 栈）。

每条用例自带编排层进程生命周期管理（conftest + _l3l4_helpers 的 Stack）：
kill -9 在飞、双副本单飞、真 MQ 迟到结果、暂停期间 replay 误点、长 waiting 后关开关。
跑法::

    ../.venv/bin/python -m pytest tests/integration/test_l3_negative_e2e.py -m integration -v

（中间件端口映射与凭据由 fixture 自动推导：dev infra 容器 + deploy/secrets.env
的三个凭据键，测试数据只落本机容器库，绝不碰集群。）

场景与「现行语义」结论写在旁路 test_l3_negative_e2e.md（每条用例断言的都是
实测行为，不理想化——做不出「不丢」保证的地方把真实缺陷写进旁路文档）。
"""

from __future__ import annotations

import time
from urllib.parse import quote

import pytest
import requests

from _l3l4_helpers import (
    FAKE_JENKINS_PORT,
    REPLICA_PORT,
    Stack,
    api,
    counter_total,
    make_q,
    paused_task,
    resume_pause,
    wait_task_status,
)

pytestmark = pytest.mark.integration

#: 图的终态全集（workflow 路径上 needs_info 回炉后可能以 closed_rejected 收口）
TERMINAL = {"closed", "closed_rejected", "blocked"}


@pytest.fixture(autouse=True)
def _orch_lifecycle(stack: Stack, clean_orchestrators, fake_jenkins):
    """挂上 session 栈 + 假 Jenkins + 每条用例前后清编排层（负向用例各自决定 env 起栈）。"""
    yield


def _trigger_scan(stack: Stack, scenario: str) -> str:
    res = api(
        stack.base_url,
        "/api/scan",
        method="POST",
        # v1.5 统一下发型：pipelines 必填；url 指向 fixture 的假 Jenkins
        # （monitor 的窗口扫描只读 api/json + consoleText 两个端点）
        json={
            "scenario": scenario,
            "lookback": "24h",
            "pipelines": [{"url": f"http://127.0.0.1:{FAKE_JENKINS_PORT}/job/demo"}],
            "wait": False,
        },
        timeout=120,
    )
    assert res["status"] in ("done", "blocked"), res
    return res["scan_id"]


def _wait_e1_inflight(stack: Stack, q1, scan_id: str, timeout_s: float = 90):
    """等 s2_full 任务的 reproduction:evidence（e1）进入在飞窗口（dispatched）。

    scenario=timeout 的 evidence 夹具 sleep 75s，而 e1 的 plan 步固定 timeout_s=60
    ——这 15s 的差就是「命令已发、结果未回」的确定性崩溃窗口。
    """
    deadline = time.time() + timeout_s
    row = None
    while time.time() < deadline:
        row = q1(
            "select sr.*, sr.task_id as tid from stage_runs sr"
            " join tasks t on t.task_id = sr.task_id"
            " where t.scan_id=$1 and sr.step_id='e1'"
            " order by sr.id desc limit 1",
            scan_id,
        )
        if row and row["status"] == "dispatched":
            return row
        time.sleep(0.2)
    raise AssertionError(f"e1 未在 {timeout_s}s 内进入在飞窗口：{row and row['status']}")


# ─────────────────────────── L3-1：kill -9 在飞 ───────────────────────────


def test_l3_1_kill9_inflight_replays_without_loss(stack: Stack):
    """步骤执行中 kill -9 编排层，重启后：decision 不丢、幂等键不死账、任务可续跑。

    崩溃窗口：e1 在飞（夹具睡 75s > 60s 超时窗）的正中央 SIGKILL——命令已发出、
    回执未回、本步业务写入与 checkpoint 都没落。
    """
    q, q1 = make_q(stack)
    stack.start_orch({"RESUME_ON_START": "true"})
    scan_id = _trigger_scan(stack, "timeout")
    e1 = _wait_e1_inflight(stack, q1, scan_id)
    tid = e1["tid"]
    # 崩溃前已落库的进度快照（decision 不丢的对照样本）
    pre_progress = q1("select progress from tasks where task_id=$1", tid)["progress"]
    g1_pre = (pre_progress.get("outputs") or {}).get("g1")

    stack.kill_orchestrators()  # SIGKILL：无任何收尾，命令/result 都悬在 broker 上
    stack.start_orch({"RESUME_ON_START": "true"})  # 重启：A3 扫描续跑
    row = wait_task_status(stack, q1, tid, TERMINAL, 300)
    assert row["status"] in {"closed", "closed_rejected"}, (
        f"重启后未收敛到成功终态：{row['status']} / {row['blocked_reason']}"
    )

    # 幂等键不死账：同一键只可能有一行（upsert），终态没有卡在 dispatched 的行
    rows = q("select * from stage_runs where task_id=$1 order by id", tid)
    keys = [r["idempotency_key"] for r in rows]
    assert len(keys) == len(set(keys)), "幂等键重复落行"
    stuck = [r for r in rows if r["status"] == "dispatched"]
    assert not stuck, f"有卡死在 dispatched 的在飞账：{[r['step_id'] for r in stuck]}"
    # 崩溃前已完成的步不重跑：t1/g1 各恰一行、attempt 1
    for sid in ("t1", "g1"):
        r1 = [r for r in rows if r["step_id"] == sid and r["attempt"] == 1]
        assert len(r1) == 1 and r1[0]["status"] == "done", r1
    # decision 不丢：闸门 1 的输出原样保留（重启没有清账、没有重算）
    g1_post = (row["progress"].get("outputs") or {}).get("g1")
    assert g1_post == g1_pre, "崩溃重启后 g1 输出与崩溃前不一致（进度丢失）"
    # e1 收敛为 done 且 attempt 仍 1：重发同键被 Agent 缓存吸收，没有重执行、没有新 attempt
    e1_after = q1(
        "select * from stage_runs where task_id=$1 and step_id='e1' order by id desc", tid
    )
    assert e1_after["status"] == "done", e1_after
    assert e1_after["attempt"] == 1, e1_after


