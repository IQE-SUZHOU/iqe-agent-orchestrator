"""负向 checkpoint / resume 测试（16 号文档 §5 负向分层的离线落地）。

覆盖四类外部标准场景中**离线可跑**的部分：
- LangGraph 上游 ``test_strict_resume`` 类：未知/已消费 interrupt id 拒绝，且拒绝后
  checkpoint 链逐项不变（上游原测只验拒绝，这里补「不变量」断言）。
- AWS Step Functions 任务令牌类：重复 resume 幂等（done 后 409 / resuming 残留同
  decision 幂等重投）、worker busy 409。
- Conductor 非法决策载荷类：actor 空、shape 不符、reject 带 output、override 缺字段。
- pause_id 四段键越界形态与原始 ``#`` 未编码。

产品缺口（reason 超长、未知字段）按红线**不改源码**，用 ``xfail(strict=False)`` 记录：
修复后自动转绿，缺口清单与修复建议见
docs/architecture/17-负向端到端测试设计与演练计划.md §7（N3 from_checkpoint_id 当日已由
并行工作消解，对应用例转 XPASS 作回归保护）。

端到端与故障注入（kill -9 / 多副本 / 真 MQ 迟到）不在本文件，见 17 号文档 §3/§4。
测试基建复用 test_review_pauses.py（ReviewFakeDB / _api / _paused_engine），
全部离线：MemorySaver + FakeGateway，不起 PG / MQ。
"""

from __future__ import annotations

import asyncio
import operator
from typing import Annotated, Any
from urllib.parse import quote

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from typing_extensions import TypedDict

from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.tools.graph_smoke import FakeGateway

from test_review_pauses import (  # type: ignore[import-not-found]
    ReviewFakeDB,
    _CONFIRM,
    _api,
    _engine,
    _paused_engine,
)

pytestmark = pytest.mark.unit


async def _ckpt_count(saver: MemorySaver, thread: str) -> int:
    """thread 的 checkpoint 版本数（公开 API alist）——「拒绝后 checkpoint 不变」的断言手段。"""
    config = {"configurable": {"thread_id": thread}}
    return len([c async for c in saver.alist(config)])


# ── L1：严格 resume 拒绝后 checkpoint 不变（上游 test_strict_resume 适配 + 不变量补强）──


class _S(TypedDict):
    log: Annotated[list[str], operator.add]


def _strict_graph(saver: MemorySaver) -> Any:
    """双节点并行 interrupt 内联图（a? / b?），与上游 test_strict_resume 同构。"""

    def a(_state: _S) -> dict:
        return {"log": [f"a:{interrupt('a?')}"]}

    def b(_state: _S) -> dict:
        return {"log": [f"b:{interrupt('b?')}"]}

    builder = StateGraph(_S)
    builder.add_node("a", a)
    builder.add_node("b", b)
    builder.add_edge(START, "a")
    builder.add_edge(START, "b")
    builder.add_edge("a", END)
    builder.add_edge("b", END)
    return builder.compile(checkpointer=saver)


def _hist(graph: Any, config: dict) -> list[str]:
    return [c.config["configurable"]["checkpoint_id"] for c in graph.get_state_history(config)]


def test_l1_strict_resume_unknown_id_checkpoint_unchanged() -> None:
    """未知 interrupt id 被拒，且拒绝前后 checkpoint 链、pending 集合、state 值逐项不变。"""
    saver = MemorySaver()
    graph = _strict_graph(saver)
    config = {
        "configurable": {
            "thread_id": "neg-strict-unknown",
            "__pregel_strict_resume": True,
        }
    }
    graph.invoke({"log": []}, config)
    hist_before = _hist(graph, config)
    values_before = graph.get_state(config).values

    with pytest.raises(Exception, match=r"Unknown|not_pending|unknown"):
        graph.invoke(Command(resume={"0" * 32: "x"}), config)

    assert _hist(graph, config) == hist_before  # 拒绝未写入任何新 checkpoint
    assert {i.value for i in graph.get_state(config).interrupts} == {"a?", "b?"}
    assert graph.get_state(config).values == values_before


def test_l1_strict_resume_consumed_id_checkpoint_unchanged() -> None:
    """已消费 id 的二次 resume 被拒且不写 checkpoint；注入值不进 state，另一 pending 照常完成。"""
    saver = MemorySaver()
    graph = _strict_graph(saver)
    config = {
        "configurable": {
            "thread_id": "neg-strict-consumed",
            "__pregel_strict_resume": True,
        }
    }
    graph.invoke({"log": []}, config)
    ids = {i.value: i.id for i in graph.get_state(config).interrupts}
    graph.invoke(Command(resume={ids["a?"]: "yes"}), config)
    hist_before = _hist(graph, config)

    with pytest.raises(Exception, match=r"Unknown|not_pending|consumed"):
        graph.invoke(Command(resume={ids["a?"]: "again"}), config)

    assert _hist(graph, config) == hist_before  # 二次拒绝同样不写 checkpoint
    assert {i.value for i in graph.get_state(config).interrupts} == {"b?"}

    result = graph.invoke(Command(resume={ids["b?"]: "no"}), config)
    assert sorted(result["log"]) == ["a:yes", "b:no"]  # 被拒的 "again" 未进入任何状态


# ── L2：非法决策载荷（Conductor 类）→ 422 且 pause 行 / checkpoint 双冻结 ──────────


def test_resume_invalid_payload_shape_422_freezes_pause_and_checkpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """actor 空/缺失/非 str、action 非法、reason 非 str、output 形状与契约不符 → 全 422。

    不变量：pause 行保持 waiting、decision 不落库、task 停在 waiting_review、
    thread 的 checkpoint 数与请求前一致。
    """

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        thread = f"{tid}#1"
        ckpt_before = await _ckpt_count(saver, thread)
        bad_bodies = [
            {"action": "confirm", "actor": ""},  # actor 空串
            {"action": "confirm", "actor": "   "},  # actor 全空白
            {"action": "confirm"},  # actor 缺失
            {"action": "bogus", "actor": "a"},  # 未知 action
            {"action": "confirm", "actor": 123},  # actor 非 str（决策 shape 不符）
            {"action": "confirm", "actor": "a", "reason": 123},  # reason 非 str
            {
                "action": "reject",
                "actor": "a",
                "output": {"verdict": "approve"},
            },  # reject 带 output
            {"action": "override", "actor": "a"},  # override 缺 output
            {"action": "override", "actor": "a", "output": "not-a-dict"},  # output 非 object
            {"action": "override", "actor": "a", "output": {"verdict": "rework"}},  # 缺必填字段
        ]
        async with _api(db, e2) as c:
            for body in bad_bodies:
                r = await c.post(url, json=body)
                assert r.status_code == 422, (body, r.status_code, r.text)
            pause = db.pauses[pid]
            assert pause["status"] == "waiting"
            assert pause["decision"] is None
            assert len(db.pauses) == 1
            assert db.tasks[tid]["status"] == "waiting_review"
            assert await _ckpt_count(saver, thread) == ckpt_before

    asyncio.run(scenario())


@pytest.mark.xfail(
    reason="产品缺口 N1：ReviewResumeRequest.reason 无 max_length，超长 reason 会被 202 落库；"
    "加限长后此用例自动转绿（docs/architecture/17 §7 待办）",
    strict=False,
)
def test_gap_oversize_reason_rejected_422(monkeypatch: pytest.MonkeyPatch) -> None:
    """reason 超长（Conductor 标准：载荷须限长）→ 期望 422 且 pause 行不动。现状 202，xfail 记录缺口。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            r = await c.post(url, json={"action": "confirm", "actor": "a", "reason": "x" * 20001})
            assert r.status_code == 422, r.status_code
            assert db.pauses[pid]["status"] == "waiting"
        await asyncio.gather(*list(e2.tasks))

    asyncio.run(scenario())


@pytest.mark.xfail(
    reason="产品缺口 N2：ReviewResumeRequest 未配 extra='forbid'，未知顶层字段被静默忽略；"
    "加 forbid 后此用例自动转绿（docs/architecture/17 §7 待办）",
    strict=False,
)
def test_gap_unknown_fields_rejected_422(monkeypatch: pytest.MonkeyPatch) -> None:
    """payload 含未知顶层字段 → 期望 422（Conductor 类 shape 校验）。现状 202，xfail 记录缺口。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            r = await c.post(
                url,
                json={"action": "confirm", "actor": "a", "pause_id": "forged", "decision": "x"},
            )
            assert r.status_code == 422, r.status_code
            assert db.pauses[pid]["status"] == "waiting"
        await asyncio.gather(*list(e2.tasks))

    asyncio.run(scenario())


# ── L2：重复 resume 幂等（Step Functions 任务令牌类）───────────────────────────────


def test_duplicate_resume_after_done_409_decision_not_duplicated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """done 后再投（同/异 decision）→ 409；decision 单份原样、业务写与 checkpoint 均不增。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            assert (await c.post(url, json=_CONFIRM)).status_code == 202
            await asyncio.gather(*list(e2.tasks))
            ckpt_after_done = await _ckpt_count(saver, f"{tid}#1")
            review_writes = len(db.save_calls)
            gate1_dispatches = gw.calls.count("reviewer:gate1")  # 暂停前 1 次 + 续跑重发 1 次

            assert (await c.post(url, json=_CONFIRM)).status_code == 409
            assert (
                await c.post(url, json={"action": "confirm", "actor": "reviewer-b"})
            ).status_code == 409
            assert len(db.pauses) == 1  # 不重复落库
            assert db.pauses[pid]["status"] == "done"
            assert db.pauses[pid]["decision"]["actor"] == "reviewer-a"
            assert len(db.save_calls) == review_writes  # 被拒请求不产生任何业务写
            assert gw.calls.count("reviewer:gate1") == gate1_dispatches
            assert await _ckpt_count(saver, f"{tid}#1") == ckpt_after_done

    asyncio.run(scenario())


def test_resuming_residual_same_decision_redelivers_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """claim 后崩溃残留 resuming：异 decision 409 不可变；同 decision 202 幂等重投恰跑一次。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        assert await db.claim_pause(
            pid, _CONFIRM
        )  # 模拟 claim 后崩溃：decision 已落库、worker 已消失
        async with _api(db, e2) as c:
            assert (
                await c.post(url, json={"action": "confirm", "actor": "reviewer-b"})
            ).status_code == 409
            assert db.pauses[pid]["decision"]["actor"] == "reviewer-a"
            assert (await c.post(url, json=_CONFIRM)).status_code == 202
        await asyncio.gather(*list(e2.tasks))
        assert db.tasks[tid]["status"] == "closed"
        assert db.pauses[pid]["status"] == "done"
        assert len(db.pauses) == 1  # 重投复用同一行，decision 不重复落库
        assert gw.calls.count("triage:classify") == 1  # 前置零重跑
        assert gw.calls.count("reviewer:gate1") == 2  # 暂停前 + 重投续跑，恰各一次
        async with _api(db, e2) as c:
            assert (await c.post(url, json=_CONFIRM)).status_code == 409  # done 后三投 → 409
        assert gw.calls.count("reviewer:gate1") == 2  # 被拒请求不触发任何重发

    asyncio.run(scenario())


def test_concurrent_resume_one_202_one_409_no_double_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """worker busy：同一 pause 并发两路 resume → 恰一 202 一 409，decision 单份、业务写不双写。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        url = f"/api/review-pauses/{quote(pid, safe='')}/resume"
        async with _api(db, e2) as c:
            r1, r2 = await asyncio.gather(
                c.post(url, json=_CONFIRM),
                c.post(url, json={"action": "confirm", "actor": "reviewer-b"}),
            )
        assert sorted([r1.status_code, r2.status_code]) == [202, 409]
        assert len(db.pauses) == 1
        assert db.pauses[pid]["decision"]["actor"] in ("reviewer-a", "reviewer-b")
        await asyncio.gather(*list(e2.tasks))
        assert db.tasks[tid]["status"] == "closed"
        assert db.pauses[pid]["status"] == "done"
        assert gw.calls.count("triage:classify") == 1  # 前置零重跑
        assert gw.calls.count("reviewer:gate1") == 2  # 暂停前 + 胜者续跑：仅一路 worker 在飞

    asyncio.run(scenario())


# ── L2：pause_id 四段键越界形态 ────────────────────────────────────────────────────


def test_unknown_pause_id_shapes_404_no_row_created(monkeypatch: pytest.MonkeyPatch) -> None:
    """缺段/多段/全 #/attempt 越界/不存在 gen → 全 404，不误建行，真暂停原样不动。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        real = f"{tid}#1:g1:1"
        bad_ids = [
            "nope",
            "a#1:g1",
            f"{tid}#1:g1",
            f"{tid}#1:g1:1:extra",
            "###",
            f"{tid}#1:g1:99",
            f"{tid}#2:g1:1",
        ]
        async with _api(db, e2) as c:
            for bad in bad_ids:
                r = await c.post(f"/api/review-pauses/{quote(bad, safe='')}/resume", json=_CONFIRM)
                assert r.status_code == 404, (bad, r.status_code)
            assert len(db.pauses) == 1  # 越界形态没有误建任何 pause 行
            assert db.pauses[real]["status"] == "waiting"
            assert db.pauses[real]["decision"] is None

    asyncio.run(scenario())


def test_raw_hash_pause_id_never_reaches_resume(monkeypatch: pytest.MonkeyPatch) -> None:
    """原始 # 未 percent-encode：被当 URL fragment 剥离，请求到不了 resume 路由 → 4xx，暂停不动。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        async with _api(db, e2) as c:
            r = await c.post(f"/api/review-pauses/{pid}/resume", json=_CONFIRM)  # 故意不编码
            assert 400 <= r.status_code < 500, r.status_code
            assert db.pauses[pid]["status"] == "waiting"
            assert db.pauses[pid]["decision"] is None

    asyncio.run(scenario())


# ── L2：replay 参数形态（未知 task 可拒；from_checkpoint_id 为产品缺口）──────────────


def test_replay_unknown_task_404_no_side_effect(monkeypatch: pytest.MonkeyPatch) -> None:
    """replay 未知 task → 404，不产生任何 task 行、不起任何 worker。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db = ReviewFakeDB()
        e2 = _engine(db, FakeGateway(), MemorySaver())
        async with _api(db, e2) as c:
            r = await c.post("/api/tasks/does-not-exist/replay", json={})
            assert r.status_code == 404
            assert db.tasks == {}
            assert list(e2.workers) == []

    asyncio.run(scenario())


@pytest.mark.xfail(
    reason="产品缺口 N3 当日已由并行工作消解（app.py api_task_replay 三态化：from_checkpoint_id "
    "仅 mode=from_checkpoint 有效，否则 422）：本用例转 XPASS 作回归保护；若实现回退自动转回 xfail"
    "（docs/architecture/17 §7）",
    strict=False,
)
def test_gap_replay_unknown_from_checkpoint_id_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """from_checkpoint_id 不存在 → 期望明确 4xx 且不产生新 gen；现状 200 + gen+1，xfail 记录缺口。"""

    async def scenario() -> None:
        monkeypatch.setattr(cfg, "review_pauses_enabled", True)
        db, saver, gw = ReviewFakeDB(), MemorySaver(), FakeGateway()
        tid = ulid()
        e2 = await _paused_engine(db, saver, gw, tid)
        pid = f"{tid}#1:g1:1"
        async with _api(db, e2) as c:
            r = await c.post(f"/api/tasks/{tid}/replay", json={"from_checkpoint_id": "bogus"})
            assert 400 <= r.status_code < 500, r.status_code
            assert (await db.get_task(tid))["progress"].get("gen", 1) == 1
            assert db.pauses[pid]["status"] == "waiting"
        await asyncio.gather(*list(e2.tasks))

    asyncio.run(scenario())
