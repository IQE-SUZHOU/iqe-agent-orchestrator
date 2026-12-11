"""L4 故障注入：用 graph._step 的四个崩溃点钩子（CRASH_POINT env）注入精确崩溃。

doc 16 §5.2 L4 层：每类崩溃点崩溃一次，重启后断言「不丢 decision、不重复落账」
（stage_runs / pause 行去重、幂等键语义）。钩子覆盖不到的注入面用 /api/ops/inject
（另行演练，见既有 test_duplicate_command / test_bad_command_goes_to_dlq）。

四点位置与恢复语义见 graph.md「崩溃注入钩子」节。实测结论（详见旁路 md）：

- Command(resume) 的 decision 会随 checkpoint 落盘，重启后 RESUME_ON_START 的
  None 输入续跑可以直接拿到它——decision 不丢；
- save_review 对暂停重放**不幂等**（无唯一键，重放多一行）——这是现行架构的真实
  缺陷，在 before_finish_pause 用例里以现状固化（characterization），不许造假抹平。
"""

from __future__ import annotations

import pytest

from _l3l4_helpers import (
    Stack,
    make_q,
    post_breakpoint_g1,
    resume_pause,
    run_s2_full,
    wait_orch_death,
    wait_task_status,
)
from test_l3_negative_e2e import TERMINAL

pytestmark = pytest.mark.integration

#: 与 api_resume_review 组装出的 decision 字典逐字一致（幂等重投递按相等比较）
CONFIRM_BODY = {"action": "confirm", "actor": "l4-crash", "reason": None}


@pytest.fixture(autouse=True)
def _orch_lifecycle(stack: Stack, clean_orchestrators):
    yield


def _pause_then_crash(stack: Stack, q1, crash_point: str) -> tuple[str, str]:
    """武装崩溃点 → 跑到 g1 暂停 → 人工放行 → 图重入拿到 decision 的瞬间进程自杀。

    返回 (task_id, pause_id)。gate1 无声明暂停，暂停由 API 断点驱动；g1 无产物
    之外的写入面，崩溃点只会命中恢复重放的那一次。
    """
    stack.start_orch({
        "REVIEW_PAUSES_ENABLED": "true",
        "REVIEW_STEP_DELAY_S": "1",
        "CRASH_POINT": crash_point,
    })
    tid = run_s2_full(stack)
    post_breakpoint_g1(stack, tid)
    wait_task_status(stack, q1, tid, {"waiting_review"}, 40)
    pause = q1("select * from review_pauses where task_id=$1 and status='waiting'", tid)
    assert pause, "没有 waiting 暂停行"
    resume_pause(stack, pause["pause_id"], CONFIRM_BODY)
    rc = wait_orch_death(stack, 40)
    assert rc == -9, f"编排层应被 SIGKILL 带走（returncode={rc}，CRASH_POINT 未命中？）"
    return tid, pause["pause_id"]


def _restart_and_recover(stack: Stack, q1, tid: str, pause_id: str) -> dict:
    """重启（清掉 CRASH_POINT）并按现行语义恢复，返回终态 tasks 行。

    两条恢复路径都接受（哪种走通取决于任务行在崩溃瞬间的状态）：

    - 自动续跑：任务行非 waiting_review（_persist 已把状态推进过）→ 启动扫描
      None 输入续跑，interrupt 直接拿到已持久化的 resume 值；
    - 回到 waiting_review：任务行还是 waiting_review（_persist 未执行）→ 启动扫描
      按 _SCAN_EXCLUDE 排除，人工**幂等重投递**同 decision（API 的 resuming 分支
      按相等比较复用已落库 decision）。
    """
    stack.start_orch({"REVIEW_PAUSES_ENABLED": "true", "RESUME_ON_START": "true"})
    row = wait_task_status(
        stack, q1, tid, {"closed", "closed_rejected", "blocked", "waiting_review"}, 40
    )
    if row["status"] == "waiting_review":
        ret = resume_pause(stack, pause_id, CONFIRM_BODY)
        assert ret is None or ret.get("status") == "resuming", ret
    row = wait_task_status(stack, q1, tid, TERMINAL, 240)
    assert row["status"] in {"closed", "closed_rejected"}, (
        f"恢复后未正常收口：{row['status']} / {row['blocked_reason']}"
    )
    return row


def _common_invariants(q, q1, tid: str, pause_id: str | None) -> None:
    """每类崩溃点共用的验收底线：decision 不丢、pause 收尾、幂等键不重行。"""
    if pause_id:
        done = q1("select * from review_pauses where pause_id=$1", pause_id)
        assert done["status"] == "done", done
        assert (done["decision"] or {}).get("action") == "confirm", done
        assert (done["decision"] or {}).get("actor") == "l4-crash", done
    rows = q("select * from stage_runs where task_id=$1 order by id", tid)
    keys = [r["idempotency_key"] for r in rows]
    assert len(keys) == len(set(keys)), "幂等键重复落行（stage_runs 靠主键 upsert 去重）"
    stuck = [r for r in rows if r["status"] == "dispatched"]
    assert not stuck, f"有卡死在 dispatched 的在飞账：{[r['step_id'] for r in stuck]}"


def _gate1_reviews(q, tid: str) -> list[dict]:
    return q(
        "select verdict, loop_seq from reviews where task_id=$1 and gate='gate1' order by id",
        tid,
    )


# ── 注入点 a：发命令后崩溃（在飞窗口）─────────────────────────────────


def test_l4_after_dispatch_replays_without_dup(stack: Stack):
    """dispatch 返回后自杀：checkpoint 停在上个 advance，续跑同幂等键重发被 A1 缓存
    吸收——不丢进度、不重复落账、attempt 不涨。"""
    q, q1 = make_q(stack)
    stack.start_orch({"CRASH_POINT": "after_dispatch"})
    tid = run_s2_full(stack)  # 第一步（triage）的 dispatch 一返回即命中崩溃
    assert wait_orch_death(stack, 30) == -9
    stack.start_orch({"RESUME_ON_START": "true"})  # 重启续跑（无注入）
    row = wait_task_status(stack, q1, tid, TERMINAL, 240)
    assert row["status"] in {"closed", "closed_rejected"}, (
        f"续跑后未正常收口：{row['status']} / {row['blocked_reason']}"
    )

    _common_invariants(q, q1, tid, None)
    t1 = q(
        "select * from stage_runs where task_id=$1 and step_id='t1' and attempt=1", tid
    )
    assert len(t1) == 1 and t1[0]["status"] == "done", t1


# ── 注入点 b：落 decision 后崩溃 ─────────────────────────────────────


def test_l4_after_decision_keeps_claimed_decision(stack: Stack):
    """interrupt 返回 decision 后自杀：decision 已被 API claim 落库（resuming），
    重启后必须原样可读，恢复走幂等重投递，业务写入恰好一次。"""
    q, q1 = make_q(stack)
    tid, pid = _pause_then_crash(stack, q1, "after_decision")

    # 崩溃后（重启前）：decision 不丢
    kept = q1("select * from review_pauses where pause_id=$1", pid)
    assert kept["status"] == "resuming", kept
    assert (kept["decision"] or {}).get("actor") == "l4-crash", kept

    _restart_and_recover(stack, q1, tid, pid)
    _common_invariants(q, q1, tid, pid)
    # 业务写入恰好一次：崩溃点在写入之前，恢复重放只写一遍
    # （needs_info 回炉上限 2 轮 → gate1 共 3 轮评审，loop_seq 各自唯一）
    reviews = _gate1_reviews(q, tid)
    seqs = [r["loop_seq"] for r in reviews]
    assert len(reviews) == 3 and len(set(seqs)) == 3, (
        f"恢复重放应恰好写入一次/轮：{reviews}"
    )


# ── 注入点 c：业务写入前崩溃 ─────────────────────────────────────────


def test_l4_before_artifacts_writes_once_after_replay(stack: Stack):
    """_store_artifacts 前自杀：产物零写入；续跑重放本步写入恰好一次。"""
    q, q1 = make_q(stack)
    tid, pid = _pause_then_crash(stack, q1, "before_artifacts")

    # 崩溃现场：decision 已收但产物一行未写
    kept = q1("select * from review_pauses where pause_id=$1", pid)
    assert kept["status"] == "resuming", kept
    assert q("select count(*) n from reviews where task_id=$1", tid)[0]["n"] == 0, (
        "崩溃点在业务写入前，reviews 不应已有行"
    )

    _restart_and_recover(stack, q1, tid, pid)
    _common_invariants(q, q1, tid, pid)
    reviews = _gate1_reviews(q, tid)
    seqs = [r["loop_seq"] for r in reviews]
    assert len(reviews) == 3 and len(set(seqs)) == 3, (
        f"恢复后每轮恰好写入一次：{reviews}"
    )


# ── 注入点 d：finish_pause 前崩溃 ────────────────────────────────────


def test_l4_before_finish_pause_replay_rewrites_reviews(stack: Stack):
    """_persist 后、finish_pause 前自杀：业务写入已发生、台账停在 resuming。

    修复后口径（原为 characterization 缺陷登记）：恢复重放会**再走一次**本步的
    _store_artifacts，save_review 必须幂等（唯一键 (task_id, gate, loop_seq) +
    ON CONFLICT DO NOTHING，迁移 010）→ 每轮评审恰好一行，不重不丢。
    「不丢 decision / pause 收尾 / stage_runs 不重行」同时成立。
    """
    q, q1 = make_q(stack)
    tid, pid = _pause_then_crash(stack, q1, "before_finish_pause")

    # 崩溃现场：写入已发生、台账未收尾
    kept = q1("select * from review_pauses where pause_id=$1", pid)
    assert kept["status"] == "resuming", kept
    n = q("select count(*) n from reviews where task_id=$1", tid)[0]["n"]
    assert n == 1, f"崩溃点在 finish_pause 前，reviews 应已有一行（第 1 轮），实际 {n}"

    _restart_and_recover(stack, q1, tid, pid)
    _common_invariants(q, q1, tid, pid)
    reviews = _gate1_reviews(q, tid)
    seqs = [r["loop_seq"] for r in reviews]
    dup = {s for s in seqs if seqs.count(s) > 1}
    assert len(reviews) == 3 and dup == set(), (
        f"save_review 必须幂等：每轮恰好一行、无重复 loop_seq，实际 {reviews}"
    )
