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


# ─────────────────────────── L3-2：多副本单飞 ───────────────────────────


def test_l3_2_two_replicas_break_reply_pairing(stack: Stack):
    """多副本单飞（Q5 剩余项）：双编排层吃同一批回执队列 → 配对 Future 找不到主人。

    预期验证「多副本会坏」的守卫边界并产出证据，不是修多副本（不变量 4：
    replicas: 1 + Recreate）。实测行为：迟到的回执被另一副本记 late、原副本
    超时重试（新幂等键）后收敛——任务最终仍终态，但账面留下 late/timeout 痕迹。
    """
    q, _q1 = make_q(stack)
    stack.start_orch({"STAGE_TIMEOUT_S": "10"})
    stack.start_replica(REPLICA_PORT)

    # 确定性证据：12 条回程队列 + 死信队列都挂着 2 个消费者（同一批队列被两份进程吃）。
    # aio_pika 的 consumer 注册与 readyz 放行之间有毫秒级竞态，这里给 10s 窗口；
    # 超窗就dump 实际消费者数帮助定位。
    deadline = time.time() + 10
    shared: list[str] = []
    while time.time() < deadline:
        queues = requests.get(
            f"http://127.0.0.1:{stack.mgmt_port()}/api/queues/ci",
            auth=("guest", "guest"),
            timeout=10,
        ).json()
        shared = [
            x["name"]
            for x in queues
            if (x["name"].startswith("q.reply.") or x["name"].startswith("q.dlq"))
            and x.get("consumers", 0) == 2
        ]
        if len(shared) == 13:
            break
        time.sleep(0.5)
    assert len(shared) == 13, (
        f"应有 13 条队列挂双消费者，实际 {len(shared)}；实际计数："
        f"{[(x['name'], x.get('consumers')) for x in queues if x['name'].startswith('q.reply.')][:4]}"
    )

    # 概率性证据：12 条回执 ~50% 落错副本（round-robin），全对概率 2^-12 ≈ 0.02%。
    # 用 6 个无固定超时的观察任务（s1：triage → reporting）把窗口铺满。
    before_a = counter_total(
        requests.get(f"{stack.base_url}/metrics", timeout=10).text,
        "ci_late_or_duplicate_results_total",
    )
    before_b = counter_total(
        requests.get(f"http://127.0.0.1:{REPLICA_PORT}/metrics", timeout=10).text,
        "ci_late_or_duplicate_results_total",
    )
    tids: list[str] = []
    for _ in range(6):
        res = api(
            stack.base_url,
            "/api/workflows/s1_observe_only/run",
            method="POST",
            json={"signal": "none", "wait": False},
            timeout=60,
        )
        tids.append(res["task_id"])
    deadline = time.time() + 240
    rows: list[dict] = []
    ph = ",".join(f"${i + 1}" for i in range(len(tids)))
    while time.time() < deadline:
        rows = q(f"select task_id, status from tasks where task_id in ({ph})", *tids)
        if rows and all(r["status"] in TERMINAL for r in rows):
            break
        time.sleep(1)
    statuses = {r["status"] for r in rows}
    assert statuses <= TERMINAL, (
        f"240s 内未全部终态：{[(r['task_id'][:8], r['status']) for r in rows]}"
    )

    late_total = (
        counter_total(
            requests.get(f"{stack.base_url}/metrics", timeout=10).text,
            "ci_late_or_duplicate_results_total",
        )
        - before_a
        + counter_total(
            requests.get(f"http://127.0.0.1:{REPLICA_PORT}/metrics", timeout=10).text,
            "ci_late_or_duplicate_results_total",
        )
        - before_b
    )
    late_rows = q(
        f"select count(*) n from stage_runs where task_id in ({ph})"
        " and status in ('late','timeout')",
        *tids,
    )
    assert late_total >= 1 or late_rows[0]["n"] >= 1, (
        "12 条回执全部配对成功（概率 ~0.02%）——多副本故障未被观测到，请重跑"
    )

    # 守卫底线：坏了也不能坏账——幂等键依旧唯一，没有重复落行
    dup = q(
        f"select idempotency_key from stage_runs where task_id in ({ph})"
        " group by 1 having count(*) > 1",
        *tids,
    )
    assert not dup, f"幂等键重复落行：{dup}"


# ─────────────────────────── L3-3：真 MQ 迟到结果 ───────────────────────────


def test_l3_3_late_result_is_ledgered_not_revived(stack: Stack):
    """命令超时后才回 result：迟到结果记 late 台账 + 计数器，不复活 attempt、不进 DLQ。

    现行语义（dispatch._handle_result / db.stage_run_mark_late）：pending Future 已被
    超时摘除 → 结果按「迟到」记入 stage_runs（status=late，只允许改写 dispatched/
    timeout/failed），编排层不会把它当成功继续推进图，也不 nack 进死信。
    """
    _q, q1 = make_q(stack)
    # STAGE_MAX_ATTEMPTS=1：60s 超时一次即 blocked，不必等第二次重试再等 60s
    stack.start_orch({"STAGE_MAX_ATTEMPTS": "1"})
    # 临时把 evidence agent 换成 timeout 夹具（sleep 75s > e1 的 60s 超时窗）：
    # v1.5 REST 路径的观察行不携带 mock_scenario，进程级 MOCK_SCENARIO 是唯一注入口。
    # 用完在 finally 恢复默认夹具，避免污染同 session 的其它用例。
    stack.restart_agent("reproduction.evidence", {"MOCK_SCENARIO": "timeout"})
    try:
        scan_id = _trigger_scan(stack, "default")  # evidence 夹具 sleep 75s > e1 的 60s
        e1 = _wait_e1_inflight(stack, q1, scan_id)
        tid = e1["tid"]

        row = wait_task_status(
            stack, q1, tid, {"blocked", "closed", "closed_rejected"}, 200
        )
        assert row["status"] == "blocked", row
        assert "timeout" in (row["blocked_reason"] or "").lower(), row["blocked_reason"]

        e1_row = q1("select * from stage_runs where task_id=$1 and step_id='e1'", tid)
        assert e1_row["status"] == "timeout", e1_row
        key = e1_row["idempotency_key"]

        # 75s 夹具睡醒后回执到达（约在判超时 ~15s 后）：台账被改写为 late
        deadline = time.time() + 40
        late = None
        while time.time() < deadline:
            late = q1("select * from stage_runs where idempotency_key=$1", key)
            if late["status"] == "late":
                break
            time.sleep(1)
        assert late and late["status"] == "late", (
            f"迟到结果未被记 late 台账：{late and late['status']}"
        )
        assert late["output"], "迟到产物应随 late 行留档（可追溯，不可复活）"
        # 不进 DLQ：迟到不是毒消息（信封合法、对得上队列），只是没人等
        n = q1("select count(*) n from dlq where idempotency_key=$1", key)
        assert n["n"] == 0, n
        # 计数器可见
        metrics = requests.get(f"{stack.base_url}/metrics", timeout=10).text
        assert counter_total(metrics, "ci_late_or_duplicate_results_total") >= 1, (
            "ci_late_or_duplicate_results_total 应 ≥ 1"
        )
        # 任务仍是 blocked：迟到结果没有把已判死的 attempt 复活成 done
        row2 = q1("select status from tasks where task_id=$1", tid)
        assert row2["status"] == "blocked", row2
    finally:
        stack.restart_agent("reproduction.evidence", {})


# ─────────────────────────── L3-4：暂停期间 replay 误点 ───────────────────────────


def test_l3_4_replay_during_pause_abandons_old_gen(stack: Stack):
    """任务 waiting_review 时 POST replay（new_gen）：旧 gen 暂停作废 + 新 gen 正常；
    from_checkpoint 模式对暂停中任务 409（doc 16 §3.2 拍板：放行换代、拒绝时间旅行）。

    新 gen 无断点、gate1 无声明暂停 → 走 needs_info 回炉（上限 2 轮）后
    closed_rejected 收口——「正常」以到达终态为准，不预设分支。
    """
    q, q1 = make_q(stack)
    tid, pause = paused_task(stack, q1)
    pid = pause["pause_id"]

    # from_checkpoint 与在途 interrupt 冲突 → 409（须先裁决）
    r = requests.post(
        f"{stack.base_url}/api/tasks/{tid}/replay",
        json={"mode": "from_checkpoint", "from_checkpoint_id": "dummy"},
        timeout=30,
    )
    assert r.status_code == 409, (
        f"from_checkpoint 对暂停任务应 409：{r.status_code} {r.text[:200]}"
    )

    # new_gen 直通换代：旧 gen 的 waiting 暂停作废
    res = api(
        stack.base_url, f"/api/tasks/{tid}/replay", method="POST",
        json={"mode": "new_gen"}, timeout=300,
    )
    assert res["ok"] is True and res.get("gen") == 2, res

    abandoned = q1("select * from review_pauses where pause_id=$1", pid)
    assert abandoned["status"] == "done", abandoned
    assert (abandoned["decision"] or {}).get("action") == "abandoned_by_replay", abandoned
    assert (abandoned["decision"] or {}).get("actor") == "system", abandoned

    # 新 gen 正常跑到终态（replay 端点 drain 后才返回；再兜底等一次）
    row = wait_task_status(stack, q1, tid, TERMINAL, 240)
    assert row["status"] in {"closed", "closed_rejected"}, (
        f"新 gen 未正常收口：{row['status']} / {row['blocked_reason']}"
    )
    assert row["progress"]["gen"] == 2, row["progress"]
    # 新 gen 没有再产生新的 waiting 暂停（断点一次性、声明位为空——现行口径）
    waiting = q("select * from review_pauses where task_id=$1 and status='waiting'", tid)
    assert not waiting, waiting
    # 作废后的暂停不能被跨 gen 裁决：resume 对非 waiting_review 任务 409
    r2 = requests.post(
        f"{stack.base_url}/api/review-pauses/{quote(pid, safe='')}/resume",
        json={"action": "confirm", "actor": "late-human"},
        timeout=30,
    )
    assert r2.status_code == 409, f"作废暂停再裁决应 409：{r2.status_code}"


# ─────────────────────────── L3-5：长 waiting 后关开关 ───────────────────────────


def test_l3_5_switch_off_keeps_existing_pause_resumable(stack: Stack):
    """REVIEW_PAUSES_ENABLED=false 重启后：waiting_review 不被启动扫描自动续跑，
    存量 waiting 暂停原样保留，人工放行照常生效（R1：中途关开关不得静默丢弃 decision）。
    """
    _q, q1 = make_q(stack)
    tid, pause = paused_task(stack, q1)
    pid = pause["pause_id"]

    stack.kill_orchestrators()
    # 关开关 + 开启动恢复扫描：证明排除靠 _SCAN_EXCLUDE 而不是「没开扫描」
    stack.start_orch({"REVIEW_PAUSES_ENABLED": "false", "RESUME_ON_START": "true"})
    time.sleep(4)  # 启动扫描在 /readyz 放行前已跑完（lifespan await），这里再宽限一下

    row = q1("select * from tasks where task_id=$1", tid)
    assert row["status"] == "waiting_review", (
        f"等待人审的任务被启动扫描自动续跑了：{row['status']}"
    )
    kept = q1("select * from review_pauses where pause_id=$1", pid)
    assert kept["status"] == "waiting" and kept["decision"] is None, kept

    # 人工放行照常：开关关不拦存量暂停的重入守卫
    ret = resume_pause(stack, pid, {"action": "confirm", "actor": "l3-5"})
    assert ret is None or ret["status"] == "resuming", ret
    row = wait_task_status(stack, q1, tid, TERMINAL, 240)
    assert row["status"] in {"closed", "closed_rejected"}, (
        f"放行后未正常收口：{row['status']} / {row['blocked_reason']}"
    )
    done = q1("select * from review_pauses where pause_id=$1", pid)
    assert done["status"] == "done", done
    assert (done["decision"] or {}).get("actor") == "l3-5", done
