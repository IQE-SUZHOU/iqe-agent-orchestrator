"""评审暂停台账留存守卫（R1–R10）：台账行只能被状态机推进，任何路径都不得删行。

背景：检查点页（web-ui /ui/checkpoint）用户反馈「之前有的暂停记录后来不见了」。
排查定位两个数据面嫌疑（全局列表截断、created_at 打平序不稳定）+ 两个 UX 缺陷
（auto 跳选、下拉无台账指示）。机理与修复方向见旁路文档 test_pause_record_retention.md。
本文件守住数据面不变量：行不丢、decision 不丢、by-task 全量可回放、读路径契约稳定；
R8/R9 以 strict xfail 固化已知缺陷——修复后转 XPASS 会红，提醒摘除标记。

基建直接 import 复用 test_review_pauses / test_checkpoint_api（照后者的跨文件 import
惯例），不复制 FakeDB：CkptFakeDB 在 ReviewFakeDB 上补了 list_pauses_by_task，
replay 作废路径（app.py api_task_replay 遍历台账）依赖它。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from urllib.parse import quote

import pytest
from langgraph.checkpoint.memory import MemorySaver

from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.tools.graph_smoke import FakeGateway

from test_checkpoint_api import CkptFakeDB  # type: ignore[import-not-found]
from test_review_pauses import (  # type: ignore[import-not-found]
    _api,
    _engine,
    _pause_at,
    _paused_engine,
)

pytestmark = pytest.mark.unit

_CONFIRM = {"action": "confirm", "actor": "reviewer-a", "reason": "evidence checked"}
_REJECT = {"action": "reject", "actor": "reviewer-a", "reason": "证据造假"}
_T0 = datetime(2026, 12, 10, 9, 0, 0)


async def _seed_pause(
    db: CkptFakeDB,
    pid: str,
    tid: str,
    *,
    created_at: datetime = _T0,
    step: str = "g1",
    attempt: int = 1,
    gen: int = 1,
) -> None:
    """直灌一行台账（不跑图）：字段与 graph.create_pause 调用同构，时间戳显式给值。

    真库由列默认值填 created_at；FakeDB 不模拟默认值，灌行时显式传才能对齐
    「插入序 = created_at 序」的真实语义。gen 必须随 pid 同步给值——uniq 是
    (task_id, gen, step_id, attempt)，pause_id 写 #2 而 gen 传 1 会撞 uniq 被吞。
    """
    await db.create_pause(
        pause_id=pid,
        task_id=tid,
        gen=gen,
        step_id=step,
        attempt=attempt,
        mode="reviewer:gate1",
        agent_output={},
        created_at=created_at,
    )


# ── R1：基线——confirm 放行后台账行仍在（不丢基线）────────────────────────────


def test_r1_baseline_confirm_keeps_ledger_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """R1：confirm 放行 → 行仍 status=done、decision 完整；单查与列表两条路径都可见。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        async with _api(db, e2) as c:
            url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
            assert (await c.post(url, json=_CONFIRM)).status_code == 202
            await asyncio.gather(*list(e2.tasks))
            assert db.tasks[tid]["status"] == "closed"
            # 放行只推进状态机（waiting→resuming→done），从不删行
            one = (await c.get(f"/api/review-pauses/{quote(pid, safe='')}")).json()
            assert one["pause"]["status"] == "done"
            assert one["pause"]["decision"] == _CONFIRM
            done = (await c.get("/api/review-pauses", params={"status": "done"})).json()["items"]
            assert [it["pause_id"] for it in done] == [pid]
            every = (await c.get("/api/review-pauses")).json()["items"]
            assert [it["pause_id"] for it in every] == [pid]

    asyncio.run(scenario())


# ── R2：reject 不删行─────────────────────────────────────────────────────────


def test_r2_reject_keeps_ledger_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2：reject 废弃任务 → 行仍 done、decision.action=reject，GET 全局列表仍可见。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        async with _api(db, e2) as c:
            url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
            assert (await c.post(url, json=_REJECT)).status_code == 202
            await asyncio.gather(*list(e2.tasks))
            assert db.tasks[tid]["status"] == "blocked"
            # 任务被废弃，台账行不陪葬：审计要求 reject 痕迹可回溯
            items = (await c.get("/api/review-pauses")).json()["items"]
            assert [it["pause_id"] for it in items] == [pid]
            assert items[0]["status"] == "done"
            assert items[0]["decision"] == _REJECT

    asyncio.run(scenario())


# ── R3：replay 不删行（作废走状态机，不是 DELETE）─────────────────────────────


def test_r3_replay_abandon_keeps_ledger_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """R3：waiting 中 replay → 行仍在，decision.action=abandoned_by_replay。

    触发路径（app.py api_task_replay，已读码确认）：paused 任务 mode=new_gen 放行时，
    对 list_pauses_by_task 里 waiting 的行 claim（落作废决定）+ finish（→done），
    全程无 delete；engine.replay_task 自身不碰台账。
    """

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        async with _api(db, e2) as c:
            r = await c.post(f"/api/tasks/{tid}/replay")
            assert r.status_code == 200 and r.json()["gen"] == 2
        await asyncio.gather(*list(e2.tasks))
        assert db.tasks[tid]["status"] == "closed"
        # 行总数不变：作废是终态推进，不是清理
        assert len(db.pauses) == 1
        row = db.pauses[pid]
        assert row["status"] == "done"
        assert row["decision"]["action"] == "abandoned_by_replay"
        assert row["decision"]["actor"] == "system"
        async with _api(db, e2) as c:
            items = (await c.get("/api/review-pauses")).json()["items"]
            assert [it["pause_id"] for it in items] == [pid]
            assert items[0]["decision"]["action"] == "abandoned_by_replay"

    asyncio.run(scenario())


# ── F4：resuming 残留收敛（两条路径）──────────────────────────────────────────


_ABANDON = {
    "action": "abandoned_by_replay",
    "actor": "system",
    "reason": "replay 放行换代，旧 gen 暂停作废",
}


def test_f4_resuming_stale_gen_converges_done(monkeypatch: pytest.MonkeyPatch) -> None:
    """F4-a：claim 后任务换代（replay 开新 gen）→ 同 decision 重试收敛 done，不再 409 卡死。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        assert await db.claim_pause(pid, _CONFIRM)  # 模拟 claim 后、投递前崩溃
        db.tasks[tid]["progress"]["gen"] = 2  # 随后 replay 换代：pause.gen=1 ≠ 任务 gen=2
        async with _api(db, _engine(db, gw, MemorySaver())) as c:
            url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
            r = await c.post(url, json=_CONFIRM)
            assert r.status_code == 202 and r.json()["status"] == "done"
            row = db.pauses[pid]
            assert row["status"] == "done"
            assert row["decision"] == _CONFIRM  # decision 原样保留可审计

    asyncio.run(scenario())


def test_f4_resuming_terminal_task_converges_done(monkeypatch: pytest.MonkeyPatch) -> None:
    """F4-a：claim 后任务走到终态（blocked）→ 同 decision 重试收敛 done。

    对照：任务仍在推进中（running）同 decision 重试仍 409——不能抢在 worker 前面收尾。
    """

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        assert await db.claim_pause(pid, _CONFIRM)
        db.tasks[tid]["status"] = "running"  # 同 gen、推进中 → 维持 409
        async with _api(db, _engine(db, gw, MemorySaver())) as c:
            url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
            r = await c.post(url, json=_CONFIRM)
            assert r.status_code == 409
        db.tasks[tid]["status"] = "blocked"  # 之后走到终态 → 收敛 done
        async with _api(db, _engine(db, gw, MemorySaver())) as c:
            url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
            r = await c.post(url, json=_CONFIRM)
            assert r.status_code == 202 and r.json()["status"] == "done"
        assert db.pauses[pid]["status"] == "done"

    asyncio.run(scenario())


def test_f4_replay_converges_abandoned_resuming_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """F4-b：作废链路 claim→finish 间崩溃残留 resuming——下次 replay 补收尾为 done。

    decision 是 claim 时落库的 abandoned_by_replay，补收尾不改它。
    """

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        assert await db.claim_pause(pid, _ABANDON)  # 崩溃现场：已 claim 未 finish
        async with _api(db, e2) as c:
            r = await c.post(f"/api/tasks/{tid}/replay")
            assert r.status_code == 200 and r.json()["gen"] == 2
        await asyncio.gather(*list(e2.tasks))
        row = db.pauses[pid]
        assert row["status"] == "done"
        assert row["decision"] == _ABANDON  # 不改已落库 decision

    asyncio.run(scenario())


# ── R4：删断点不删台账（两条拆除断点路径都只动断点配置）───────────────────────


def test_r4_delete_breakpoint_keeps_ledger_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """R4：DELETE /api/review-breakpoints 后暂停行原样保留；断点与台账生命周期解耦。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e = _engine(db, gw, saver)
        await db.add_breakpoint(tid, "g2")  # 预置第二个断点：g1 放行后会停在 g2
        await _pause_at(db, e, tid, "g1")
        pid = f"{tid}#1:g1:1"
        e2 = _engine(db, gw, saver)  # 旧 worker 已停在 interrupt，换新引擎挂 RT
        async with _api(db, e2) as c:
            assert (await c.delete(f"/api/review-breakpoints/{tid}/g2")).status_code == 200
            # 二次拆 = 404（软删审计后 standing 才算在岗）
            assert (await c.delete(f"/api/review-breakpoints/{tid}/g2")).status_code == 404
            # 断点拆了两次，台账行一次都没动
            pause = (await c.get(f"/api/review-pauses/{quote(pid, safe='')}")).json()["pause"]
            assert pause["status"] == "waiting" and pause["decision"] is None
        # 放行 g1：g2 已无在岗断点 → 不再产生新暂停，任务直达终态
        assert await db.claim_pause(pid, _CONFIRM)
        await e2.resume_review(tid, _CONFIRM)
        await asyncio.gather(*list(e2.tasks))
        assert (await db.get_task(tid))["status"] == "closed"
        assert len(db.pauses) == 1  # 全程只创建过 g1 一行
        assert db.pauses[pid]["status"] == "done"
        assert db.pauses[pid]["decision"] == _CONFIRM

    asyncio.run(scenario())


# ── R5：重启不丢——同 DB 新 engine + 新 ASGI 实例，行与 decision 原样──────────


def test_r5_restart_keeps_rows_and_decisions(monkeypatch: pytest.MonkeyPatch) -> None:
    """R5：重启恢复语义——重启前已裁决（done）与未裁决（waiting）的行重启后都在。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid_a, tid_b = ulid(), ulid()
        # 两个任务各停一次；b 先裁决成 done，a 留在 waiting 模拟「重启时刻未决」
        await _paused_engine(db, saver, gw, tid_a)
        e2 = await _paused_engine(db, saver, gw, tid_b)
        pid_a, pid_b = f"{tid_a}#1:g1:1", f"{tid_b}#1:g1:1"
        async with _api(db, e2) as c:
            url = f"/api/review-pauses/{quote(pid_b, safe='')}/resume"
            assert (await c.post(url, json=_CONFIRM)).status_code == 202
            await asyncio.gather(*list(e2.tasks))
            assert db.tasks[tid_b]["status"] == "closed"
        # 「重启」：同一 DB / checkpointer 重新实例化 engine；_api 每次进入都是新 ASGI 实例
        e3 = _engine(db, gw, saver)
        async with _api(db, e3) as c:
            items = (await c.get("/api/review-pauses")).json()["items"]
            by_pid = {it["pause_id"]: it for it in items}
            assert set(by_pid) == {pid_a, pid_b}
            assert by_pid[pid_a]["status"] == "waiting" and by_pid[pid_a]["decision"] is None
            assert by_pid[pid_b]["status"] == "done" and by_pid[pid_b]["decision"] == _CONFIRM
            for pid in (pid_a, pid_b):
                one = (await c.get(f"/api/review-pauses/{quote(pid, safe='')}")).json()
                assert one["pause"]["pause_id"] == pid

    asyncio.run(scenario())


# ── R6：by-task 回放——跨 gen 全量、旧→新顺序稳定─────────────────────────────


def test_r6_by_task_view_full_history_stable_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """R6：一个 task 跨 gen 多步暂停 → list_pauses_by_task 全量返回且顺序稳定（旧→新）。

    这是全局列表截断（R8）后的兜底读路径：UI 按 task 查历史必须拿得到含历史 gen 的
    全部行。list_pauses_by_task 自带 (created_at, pause_id) tiebreaker，排序确定。
    """

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e = _engine(db, gw, saver)
        await db.add_breakpoint(tid, "g2")
        await _pause_at(db, e, tid, "g1")
        for pid in (f"{tid}#1:g1:1", f"{tid}#1:g2:1"):
            assert await db.claim_pause(pid, _CONFIRM)
            await e.resume_review(tid, _CONFIRM)
            await asyncio.gather(*list(e.tasks))
        assert (await db.get_task(tid))["status"] == "closed"
        # gen1 留下两行 done；再设断点（软删复活语义）后 replay 造 gen2，又停一次
        await db.add_breakpoint(tid, "g1")
        res = await e.replay_task(tid)
        assert res["ok"] is True and res["gen"] == 2
        await asyncio.gather(*list(e.tasks))
        assert (await db.get_task(tid))["status"] == "waiting_review"
        pid_g2 = f"{tid}#2:g1:1"
        assert db.pauses[pid_g2]["gen"] == 2
        expected = [f"{tid}#1:g1:1", f"{tid}#1:g2:1", pid_g2]
        async with _api(db, e) as c:
            first = (await c.get(f"/api/tasks/{tid}/pauses")).json()
            second = (await c.get(f"/api/tasks/{tid}/pauses")).json()
        for body in (first, second):  # 两次调用同一顺序：回放不依赖查询时机
            assert body["count"] == 3
            assert [it["pause_id"] for it in body["items"]] == expected
            assert [it["gen"] for it in body["items"]] == [1, 1, 2]
            assert all(it["checkpoint_id"] for it in body["items"])  # 交叉视图含快照引用

    asyncio.run(scenario())


# ── R7：limit 边界恰满——一行不少、顺序稳定──────────────────────────────────


def test_r7_limit_boundary_exact_window() -> None:
    """R7：行数恰等于 limit → N 行全可见、最新在前、重复调用完全一致。

    截断缺陷（R8）的对照面：窗口内恰好装得下时不得多删一行——守住「边界不抖动」。
    """

    async def scenario() -> None:
        db = CkptFakeDB()
        n = 50
        for i in range(n):
            await _seed_pause(
                db, f"p{i:02d}", f"t{i:02d}", created_at=_T0 + timedelta(minutes=i)
            )
        async with _api(db, _engine(db, FakeGateway(), MemorySaver())) as c:
            first = (await c.get("/api/review-pauses", params={"limit": n})).json()["items"]
            second = (await c.get("/api/review-pauses", params={"limit": n})).json()["items"]
            wider = (await c.get("/api/review-pauses", params={"limit": 500})).json()["items"]
        assert len(first) == n == len(wider)  # 放宽 limit 也不会凭空多行
        # 最新在前：插入序即 created_at 序，倒序返回
        assert [it["pause_id"] for it in first] == [f"p{i:02d}" for i in range(n - 1, -1, -1)]
        assert first == second  # 窗口边缘不抖动

    asyncio.run(scenario())


# ── R8：limit 截断语义——机制固化（2026-12-10 修复后转正）─────────────────────


def test_r8_global_truncation_hides_old_task_rows() -> None:
    """R8：台账 203 行 > limit 200 → 老任务行跌出全局窗口，但数据没丢（by-task 可回放）。

    修复路径（spec §2 F-A）：前端「全部」tab 已改走 A5 by-task 端点全量回放
    （CheckpointsPage.vue loadTaskPauses），全局窗口不再当回放数据源——所以
    「旧行不在全局窗口内」是后端既定语义（最新 N 行），不再是不变量；数据不丢
    （by-task 可查）与窗口确定性（重复调用一致）仍是不变量，钉在这里防回归。
    全局列表截断语义由 Task 1 的 tiebreaker 保证稳定（同秒行不再抖动）。
    """

    async def scenario() -> None:
        db = CkptFakeDB()
        old_tid, new_tid = "task-old-ledger", "task-new-bulk"
        # 老任务 3 行最早入库；新任务 200 行随后灌入——老任务整段跌出最新 200 窗口
        for i, step in enumerate(("g1", "g2", "g3")):
            await _seed_pause(
                db, f"{old_tid}#1:{step}:1", old_tid, step=step,
                created_at=_T0 + timedelta(minutes=i),
            )
        for i in range(200):
            await _seed_pause(
                db, f"{new_tid}#1:g1:{i + 1}", new_tid, attempt=i + 1,
                created_at=_T0 + timedelta(minutes=10 + i),
            )
        db.tasks[old_tid] = {"task_id": old_tid, "status": "closed", "progress": {"gen": 1}}
        db.tasks[new_tid] = {"task_id": new_tid, "status": "closed", "progress": {"gen": 1}}
        async with _api(db, _engine(db, FakeGateway(), MemorySaver())) as c:
            # 数据没丢：by-task 全量可回放（A5 对无 checkpoint 历史的种子行容忍为 None 交叉）
            by_task = (await c.get(f"/api/tasks/{old_tid}/pauses")).json()
            assert by_task["count"] == 3
            assert {it["step_id"] for it in by_task["items"]} == {"g1", "g2", "g3"}
            # UI 同款口径（待复核收件箱仍走全局 waiting；此处验证全局窗口语义）：
            # 窗口 = 最新 200 行，老任务行落出窗口是既定语义，重复调用必须一致
            items = (await c.get("/api/review-pauses", params={"limit": 200})).json()["items"]
            assert len(items) == 200
            assert {it["task_id"] for it in items} == {new_tid}
            again = (await c.get("/api/review-pauses", params={"limit": 200})).json()["items"]
            assert [it["pause_id"] for it in again] == [it["pause_id"] for it in items]

    asyncio.run(scenario())


# ── R9：created_at 打平排序稳定——已知缺陷固化（strict xfail）────────────────


def test_r9_same_timestamp_ordering_tiebreaker() -> None:
    """R9：created_at 完全相同的多行 → 排序确定（打平时由 pause_id desc 决胜负）。

    真实 db.list_pauses 排序为（created_at desc, pause_id desc），次级键与整体倒序
    同向：列表头部是「最新且 id 最大」；FakeDB 按 (created_at, pause_id) 对齐真库，
    不再用自增 _seq 隐式稳定。构造插入序与 pause_id 序相反的行钉死 tiebreaker 方向。
    """

    async def scenario() -> None:
        db = CkptFakeDB()
        # 插入序刻意与 pause_id 字典序相反；step 必须显式给值——uniq 是
        # (task_id, gen, step_id, attempt)，同 task 两行 step 同值会撞 uniq 被
        # on conflict do nothing 吞掉（台账只剩 2 行，RED 原因就不再是排序）
        rows = [
            ("t-alpha#1:g1:1", "t-alpha", "g1"),
            ("t-beta#1:g1:1", "t-beta", "g1"),
            ("t-alpha#1:g2:1", "t-alpha", "g2"),
        ]
        for pid, tid, step in rows:
            await _seed_pause(db, pid, tid, step=step)  # 三行同一 created_at：真实库会打平
        first = await db.list_pauses()
        second = await db.list_pauses()
        # 确定性底线：重复调用不许抖动
        assert [p["pause_id"] for p in first] == [p["pause_id"] for p in second]
        # 打平时由 pause_id desc 决定稳定次序（与 created_at desc 同向）
        assert [p["pause_id"] for p in first] == sorted(
            (pid for pid, _, _ in rows), reverse=True
        )

    asyncio.run(scenario())


# ── R10：读路径契约防回归——状态机推进后三条路径对同一行口径一致────────────────


def test_r10_read_paths_contract_after_decisions(monkeypatch: pytest.MonkeyPatch) -> None:
    """R10：confirm + reject 两种推进后，各读路径都能取到同一行。

    覆盖：GET /api/review-pauses/{pid} 单查（id 含 # 须 quote 成 %23）、
    GET /api/review-pauses/stats 聚合（两行都进时延样本、hit_rate 分子=台账行数）、
    GET /api/tasks/{tid}/pauses（A5 交叉视图——任务书误写 checkpoints，端点以
    test_checkpoint_api.py A5 节为准），附带 GET /api/tasks/{tid}/checkpoints 快照链。
    """

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = CkptFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e = _engine(db, gw, saver)
        await db.add_breakpoint(tid, "g2")
        await _pause_at(db, e, tid, "g1")
        pid1 = f"{tid}#1:g1:1"
        assert await db.claim_pause(pid1, _CONFIRM)
        await e.resume_review(tid, _CONFIRM)
        await asyncio.gather(*list(e.tasks))
        pid2 = f"{tid}#1:g2:1"
        assert await db.claim_pause(pid2, _REJECT)
        await e.resume_review(tid, _REJECT)
        await asyncio.gather(*list(e.tasks))
        assert (await db.get_task(tid))["status"] == "blocked"
        # stats 的时延口径依赖时间戳：真库由列默认/claim 落 decided_at，FakeDB 不模拟，
        # 这里补 stamp 才能断言「两行都进聚合」
        for pid, lag in ((pid1, 30), (pid2, 90)):
            db.pauses[pid]["created_at"] = _T0
            db.pauses[pid]["decided_at"] = _T0 + timedelta(seconds=lag)
        async with _api(db, e) as c:
            # ① 单查：两条 done 行各自带完整 decision
            one = (await c.get(f"/api/review-pauses/{quote(pid1, safe='')}")).json()
            assert one["pause"]["status"] == "done" and one["pause"]["decision"] == _CONFIRM
            two = (await c.get(f"/api/review-pauses/{quote(pid2, safe='')}")).json()
            assert two["pause"]["decision"] == _REJECT
            # ② stats 聚合：两行都进时延样本，状态机推进不吞行；分子分母同源可对账
            stats = (await c.get("/api/review-pauses/stats")).json()
            assert stats["latency_seconds"]["samples"] == 2
            assert stats["hit_rate"] == 1.0  # 设岗 2（g1/g2）= 实际暂停 2
            # ③ A5 交叉视图：全量两行旧→新，decision 与单查一致
            body = (await c.get(f"/api/tasks/{tid}/pauses")).json()
            assert [it["pause_id"] for it in body["items"]] == [pid1, pid2]
            by_pid = {it["pause_id"]: it for it in body["items"]}
            assert by_pid[pid1]["decision"] == _CONFIRM and by_pid[pid1]["status"] == "done"
            assert by_pid[pid2]["decision"] == _REJECT and by_pid[pid2]["status"] == "done"
            assert all(it["checkpoint_id"] for it in body["items"])  # 交叉出暂停时快照
            # ④ 快照链：终态后历史仍可读（观测面不随业务推进丢历史）
            hist = (await c.get(f"/api/tasks/{tid}/checkpoints")).json()
            assert hist["count"] >= 1 and hist["thread_id"] == f"{tid}#1"

    asyncio.run(scenario())


# ── C1/C2：GET /api/review-pauses/counts —— 任务下拉「暂停×N」徽标数据源 ──────


def test_c1_pause_counts_groups_by_task() -> None:
    """C1：跨 gen 合并进同一 task 行；waiting/done 分口径；按 latest 倒序。

    徽标要一眼定位「哪些任务有台账」：聚合必须按 task 分组（gen 只是 pause_id
    的一段），且不能因台账行数多而漏 task——这正是 R8 截断缺陷的徽标面解药。
    """

    async def scenario() -> None:
        db = CkptFakeDB()
        old_tid, new_tid = "task-old-ledger", "task-new-bulk"
        # 老任务 gen1 三步 + gen2 一步，全部已复核；新任务两行 waiting
        for i, step in enumerate(("g1", "g2", "g3")):
            await _seed_pause(
                db, f"{old_tid}#1:{step}:1", old_tid, step=step,
                created_at=_T0 + timedelta(minutes=i),
            )
        await _seed_pause(
            db, f"{old_tid}#2:g1:1", old_tid, step="g1", gen=2,
            created_at=_T0 + timedelta(minutes=3),
        )
        await _seed_pause(
            db, f"{new_tid}#1:g1:1", new_tid,
            created_at=_T0 + timedelta(minutes=10),
        )
        await _seed_pause(
            db, f"{new_tid}#1:g1:2", new_tid, attempt=2,
            created_at=_T0 + timedelta(minutes=11),
        )
        for pid in (f"{old_tid}#1:g1:1", f"{old_tid}#1:g2:1", f"{old_tid}#1:g3:1"):
            assert await db.claim_pause(pid, _CONFIRM)
            await db.finish_pause(pid)
        assert await db.claim_pause(f"{old_tid}#2:g1:1", _CONFIRM)
        await db.finish_pause(f"{old_tid}#2:g1:1")
        counts = await db.pause_counts_by_task()
        assert [r["task_id"] for r in counts] == [new_tid, old_tid]  # latest 倒序
        by = {r["task_id"]: r for r in counts}
        assert by[old_tid]["done"] == 4 and by[old_tid]["waiting"] == 0  # 跨 gen 合并
        assert by[new_tid]["waiting"] == 2 and by[new_tid]["done"] == 0

    asyncio.run(scenario())


def test_c2_pause_counts_endpoint_shape() -> None:
    """C2：HTTP 契约——{"items":[…]}，latest 序列化为 ISO 串，顺序与直查一致。

    端点必须注册在 /api/review-pauses/{pause_id} 之前：FastAPI 按注册序匹配，
    落在后面会被 {pause_id}="counts" 吞掉变成 404/单查语义。
    """

    async def scenario() -> None:
        db = CkptFakeDB()
        await _seed_pause(db, "t-alpha#1:g1:1", "t-alpha", created_at=_T0)
        await _seed_pause(
            db, "t-beta#1:g1:1", "t-beta", created_at=_T0 + timedelta(minutes=1)
        )
        # t-alpha 推进成 done：done 口径与 waiting 口径各覆盖一行
        assert await db.claim_pause("t-alpha#1:g1:1", _CONFIRM)
        await db.finish_pause("t-alpha#1:g1:1")
        async with _api(db, _engine(db, FakeGateway(), MemorySaver())) as c:
            r = await c.get("/api/review-pauses/counts")
            assert r.status_code == 200
            items = r.json()["items"]
            assert [it["task_id"] for it in items] == ["t-beta", "t-alpha"]
            assert items[0]["waiting"] == 1 and items[0]["done"] == 0
            assert items[1]["waiting"] == 0 and items[1]["done"] == 1
            assert items[0]["latest_created_at"] > items[1]["latest_created_at"]

    asyncio.run(scenario())
