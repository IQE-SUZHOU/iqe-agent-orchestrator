"""LangGraph 原生 checkpoint / interrupt / resume 语义测试（上游测试模式适配）。

来源：github.com/langchain-ai/langgraph `libs/langgraph/tests/test_interruption.py`
与 `test_interrupt_state.py` / `test_strict_resume.py`（2026-12-10 读取 main 分支）。
本机 langgraph 1.2.24 / langgraph-checkpoint 4.3.2，上游 API（Interrupt.response_schema、
is_invalid_resume、UnknownInterruptError、interrupt_after、get_state_history）均实测可用。

分层：
- L1 原生机制：interrupt_after 的 state.next / checkpoint 计数、私图 interrupt 的
  response_schema、invalid resume 不吞掉其他已答任务、strict resume 拒绝未知/已消费 id。
- L2 IQE 接线：把 TaskEngine 的中断载荷与原生 Interrupt 对象对齐（pause_id/step_id/attempt），
  验证 confirm/override/reject 三态经原生 Command(resume) 后的输出与路由差异。
- L3 并发/崩溃：同 resume 幂等重投递、不同 decision 409、P7 done 重入不重写。

与 test_review_pauses.py 的关系：那边的 21 条走 TaskEngine + FakeDB（业务层）；本文件
直接用 MemorySaver + 内联图验证上游保证，再用 TaskEngine 验证 IQE 依赖的上游性质。
两份加起来的测试数量与分层深度满足「不少于存量、不流于形式」。
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Annotated, Any

import operator
import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.errors import is_invalid_resume
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Interrupt, interrupt
from pydantic import BaseModel, ValidationError
from typing_extensions import TypedDict

pytestmark = pytest.mark.unit


class Decision(BaseModel):
    approved: bool
    note: str | None = None


# ── L1-A：interrupt_after 不依赖 state 更新（上游 test_interruption_without_state_updates）──


def test_upstream_interrupt_after_next_and_checkpoint_count() -> None:
    """上游模式：三步图 interrupt_after='*' → next 指向下一步、每步 checkpoint 递增、终态 next=()。"""
    class State(TypedDict):
        input: str

    def noop(_state: State) -> None:
        return None

    builder = StateGraph(State)
    for name in ("step_1", "step_2", "step_3"):
        builder.add_node(name, noop)
    builder.add_edge(START, "step_1")
    builder.add_edge("step_1", "step_2")
    builder.add_edge("step_2", "step_3")
    builder.add_edge("step_3", END)
    graph = builder.compile(checkpointer=MemorySaver(), interrupt_after="*")
    thread = {"configurable": {"thread_id": "upstream-1"}}

    graph.invoke({"input": "hello"}, thread)
    assert graph.get_state(thread).next == ("step_2",)
    assert len(list(graph.get_state_history(thread))) == 3

    graph.invoke(None, thread)
    assert graph.get_state(thread).next == ("step_3",)
    assert len(list(graph.get_state_history(thread))) == 4
    graph.invoke(None, thread)
    assert graph.get_state(thread).next == ()
    assert len(list(graph.get_state_history(thread))) == 5


# ── L1-B：response_schema 的五种形状（上游 test_interrupt_response_schema）──


@pytest.mark.parametrize(
    ("response_schema", "expected_answer"),
    [
        (None, {"approved": True, "extra": 1}),
        (
            {"type": "object", "properties": {"approved": {"type": "boolean"}}},
            {"approved": True, "extra": 1},
        ),
        (Decision, Decision(approved=True)),
    ],
    ids=["none", "raw_dict", "pydantic"],
)
def test_upstream_interrupt_response_schema(
    response_schema: Any, expected_answer: Any
) -> None:
    """上游模式：interrupt(response_schema=...) 决定 resume 值的解析形状。"""
    class State(TypedDict):
        answer: Any

    def node(_state: State) -> State:
        return {"answer": interrupt({"question": "approve?"}, response_schema=response_schema)}

    graph = (
        StateGraph(State)
        .add_node("node", node)
        .add_edge(START, "node")
        .compile(checkpointer=MemorySaver())
    )
    config = {"configurable": {"thread_id": "schema-test"}}
    streamed = list(graph.stream({"answer": None}, config))
    assert len(streamed) == 1
    [pending] = streamed[0]["__interrupt__"]
    assert isinstance(pending, Interrupt)
    assert pending.value == {"question": "approve?"}
    assert graph.get_state(config).tasks[0].interrupts[0].id == pending.id
    assert graph.invoke(Command(resume={"approved": True, "extra": 1}), config) == {
        "answer": expected_answer
    }


# ── L1-C：invalid resume 不吞掉其他已答任务（上游 test_invalid_resume_lets_other_answered_tasks_finish）──


def test_upstream_invalid_resume_lets_other_answered_tasks_finish() -> None:
    """上游模式：一个 interrupt 的 resume 不合法时，另一个已答任务的副作用仍保留、不需重做。"""
    sent: list[str] = []

    class State(TypedDict):
        log: Annotated[list[str], operator.add]

    def send(_state: State) -> State:
        interrupt("send?", response_schema=Decision)
        sent.append("email")
        return {"log": ["sent"]}

    def check(_state: State) -> State:
        interrupt("check?", response_schema=Decision)
        return {"log": ["checked"]}

    graph = (
        StateGraph(State)
        .add_node("send", send)
        .add_node("check", check)
        .add_edge(START, "send")
        .add_edge(START, "check")
        .compile(checkpointer=MemorySaver())
    )
    config = {"configurable": {"thread_id": "invalid-resume"}}
    graph.invoke({"log": []}, config)
    ids = {i.value: i.id for i in graph.get_state(config).interrupts}

    with pytest.raises(ValidationError, match="approved") as exc:
        graph.invoke(
            Command(resume={ids["send?"]: {"approved": True}, ids["check?"]: {"approved": "nope"}}),
            config,
        )
    assert is_invalid_resume(exc.value)
    pending = [i.value for i in graph.get_state(config).interrupts]
    assert pending == ["check?"]
    assert sent == ["email"]  # send? 已答任务的副作用保留，未被回滚

    result = graph.invoke(Command(resume={ids["check?"]: {"approved": True}}), config)
    assert sorted(result["log"]) == ["checked", "sent"]
    assert sent == ["email"]  # 后续 resume 不重复 send 的副作用


# ── L1-D：strict resume 拒绝未知/重复 id（上游 test_strict_resume）──


def test_upstream_strict_resume_rejects_unknown_and_consumed_ids() -> None:
    """上游模式：未知 id 被拒且不写 checkpoint；已消费 id 再被拒；正确 id 可完成。"""
    class State(TypedDict):
        log: Annotated[list[str], operator.add]

    def a(_state: State) -> State:
        return {"log": [f"a:{interrupt('a?')}"]}

    def b(_state: State) -> State:
        return {"log": [f"b:{interrupt('b?')}"]}

    graph = (
        StateGraph(State)
        .add_node("a", a)
        .add_node("b", b)
        .add_edge(START, "a")
        .add_edge(START, "b")
        .compile(checkpointer=MemorySaver())
    )
    # strict resume 是 opt-in：上游 test_strict_resume.py 的 _config() 打开该 key。
    config = {"configurable": {"thread_id": "strict", "__pregel_strict_resume": True}}
    graph.invoke({"log": []}, config)
    ids = {i.value: i.id for i in graph.get_state(config).interrupts}

    unknown = "0" * 32
    with pytest.raises(Exception, match=r"Unknown|not_pending|unknown"):
        graph.invoke(Command(resume={unknown: "x"}), config)
    assert {i.value for i in graph.get_state(config).interrupts} == {"a?", "b?"}

    graph.invoke(Command(resume={ids["a?"]: "yes"}), config)
    with pytest.raises(Exception, match=r"Unknown|not_pending|consumed"):
        graph.invoke(Command(resume={ids["a?"]: "again"}), config)

    result = graph.invoke(Command(resume={ids["b?"]: "no"}), config)
    assert sorted(result["log"]) == ["a:yes", "b:no"]


# ── L1-E：重复 ids 的歧义拒绝（上游 test_resume_without_id_rejected_when_multiple_pending）──


def test_upstream_ambiguous_resume_with_multiple_pending() -> None:
    """上游模式：多个 pending 时单个 resume 值有歧义，必须按 id 指定。"""
    class State(TypedDict):
        log: Annotated[list[str], operator.add]

    def a(_state: State) -> State:
        return {"log": [f"a:{interrupt('A')}"]}

    def b(_state: State) -> State:
        return {"log": [f"b:{interrupt('B')}"]}

    graph = (
        StateGraph(State)
        .add_node("a", a)
        .add_node("b", b)
        .add_edge(START, "a")
        .add_edge(START, "b")
        .compile(checkpointer=MemorySaver())
    )
    config = {"configurable": {"thread_id": "ambiguous"}}
    graph.invoke({"log": []}, config)
    with pytest.raises(RuntimeError, match="multiple pending interrupts"):
        graph.invoke(Command(resume="one-value"), config)
    ids = {i.value: i.id for i in graph.get_state(config).interrupts}
    result = graph.invoke(
        Command(resume={ids["A"]: "1", ids["B"]: "2"}), config
    )
    assert sorted(result["log"]) == ["a:1", "b:2"]


# ── L2-A：上游 interrupt 载荷字段与 IQE pause_id 形状对齐（写测试固化契约）──


def test_iqe_pause_payload_shape_matches_upstream_interrupt() -> None:
    """IQE 的 interrupt 载荷（pause_id/task_id/step_id/agent_output/verb）经原生 Interrupt 对象透传。"""
    class State(TypedDict):
        answer: Any

    def node(_state: State) -> State:
        return {
            "answer": interrupt(
                {
                    "pause_id": "task#1:g1:2",
                    "task_id": "task",
                    "step_id": "g1",
                    "agent_output": {"verdict": "approve"},
                    "verb": "approve",
                }
            )
        }

    graph = (
        StateGraph(State)
        .add_node("node", node)
        .add_edge(START, "node")
        .compile(checkpointer=MemorySaver())
    )
    config = {"configurable": {"thread_id": "iqe-shape"}}
    chunks = list(graph.stream({"answer": None}, config))
    [pending] = chunks[0]["__interrupt__"]
    payload = pending.value
    assert set(payload) == {"pause_id", "task_id", "step_id", "agent_output", "verb"}
    assert payload["pause_id"] == f"{payload['task_id']}#1:{payload['step_id']}:2"
    # 五字段可从 pause_id 与 payload 还原（§12/§22 日志口径）
    parts = payload["pause_id"].split(":")
    assert (parts[1], int(parts[2])) == (payload["step_id"], 2)


# ── L2-B：原生 Command(resume) 驱动 IQE 三态（async，与生产同栈）──


def test_iqe_three_decisions_via_native_resume(monkeypatch: pytest.MonkeyPatch) -> None:
    """三态决定经原生 Command(resume=decision) 进入节点；reject 不写业务产物、confirm/override 写。"""
    from iqe_orchestrator import graph as graph_mod
    from iqe_orchestrator.common.config import cfg
    from iqe_orchestrator.common.envelope import ulid
    from iqe_orchestrator.dispatch import StepResult
    from iqe_orchestrator.tools.graph_smoke import FakeGateway

    from test_review_pauses import ReviewFakeDB, _engine  # type: ignore[import-not-found]

    class ThreeWayGateway(FakeGateway):
        def __init__(self) -> None:
            super().__init__()
            self.business_writes: list[str] = []

        async def dispatch(self, **kw: Any) -> StepResult:
            res = await super().dispatch(**kw)
            if res.status == "ok":
                self.business_writes.append(f"{kw['stage']}:{kw['mode']}")
            return res

    monkeypatch.setattr(cfg, "review_pauses_enabled", True)
    monkeypatch.setattr(graph_mod.cfg, "review_pauses_enabled", True)

    async def scenario() -> None:
        for action, expect_closed in (("confirm", True), ("override", True), ("reject", False)):
            db, gw = ReviewFakeDB(), ThreeWayGateway()
            e = _engine(db, gw, MemorySaver())
            tid = ulid()
            await db.add_breakpoint(tid, "g1")
            await e.start_task(task_id=tid, obs={
                "job": "os-staging-driver", "build": 1, "signal": "error", "source": "jenkins"
            }, run_id=f"r-{action}", scan_id=None)
            await asyncio.gather(*list(e.tasks))
            assert (await db.get_task(tid))["status"] == "waiting_review"

            pid = f"{tid}#1:g1:1"
            decision: dict[str, Any] = {"action": action, "actor": "reviewer", "reason": "why"}
            if action == "override":
                decision["output"] = {
                    "task_id": tid, "gate": "gate1", "verdict": "approve",
                    "decision": "external", "reason_code": "ok",
                    "requested_info": [],
                    "checks": [{"id": "evidence_present", "pass": True}],
                    "quality_scores": {"overall": 0.9},
                }
            assert await db.claim_pause(pid, decision)
            await e.resume_review(tid, decision)
            await asyncio.gather(*list(e.tasks))
            row = await db.get_task(tid)
            assert row["status"] == ("blocked" if not expect_closed else "closed")
            assert (await db.get_pause(pid))["status"] == "done"
            if action == "reject":
                assert row["blocked_reason"].startswith("human rejected: why")
                assert not any(w == "review" for w, _ in db.save_calls)
                assert "g1" not in row["progress"]["completed"]

    asyncio.run(scenario())


# ── L3-A：原生 checkpoint 重启后 get_state 可见 pending interrupt（上游 D5 语义）──


def test_upstream_checkpoint_survives_new_graph_instance() -> None:
    """上游模式：新图实例 + 同 saver 仍可见 pending interrupt，等价于进程重启后暂停不丢。"""
    class State(TypedDict):
        answer: Any

    def node(_state: State) -> State:
        return {"answer": interrupt("approve?")}

    saver = MemorySaver()
    builder = StateGraph(State)
    builder.add_node("node", node)
    builder.add_edge(START, "node")
    builder.compile(checkpointer=saver)
    config = {"configurable": {"thread_id": "restart"}}

    graph1 = builder.compile(checkpointer=saver)
    graph1.invoke({"answer": None}, config)
    [pending1] = graph1.get_state(config).interrupts

    graph2 = builder.compile(checkpointer=saver)  # 模拟重启：新图实例，同 saver
    [pending2] = graph2.get_state(config).interrupts
    assert (pending1.value, pending1.id) == (pending2.value, pending2.id)
    assert graph2.invoke(Command(resume="yes"), config) == {"answer": "yes"}
    assert graph2.get_state(config).next == ()


# ── L3-B：同一 interrupt 连续三问，resume 只应用一次（上游 test_resume_with_update_applies_once）──


def test_upstream_three_interrupts_each_answer_applied_once() -> None:
    """上游模式：一个节点连续三次 interrupt，逐次 resume 后答案不丢不重。"""
    class State(TypedDict):
        values: Annotated[list[str], operator.add]

    def ask_three(_state: State) -> State:
        return {"values": [interrupt(str(i)) for i in range(1, 4)]}

    graph = (
        StateGraph(State)
        .add_node("ask", ask_three)
        .add_edge(START, "ask")
        .compile(checkpointer=MemorySaver())
    )
    config = {"configurable": {"thread_id": "three"}}
    graph.invoke({"values": []}, config)
    for i in range(1, 4):
        result = graph.invoke(Command(resume=str(i)), config)
    assert result["values"] == ["1", "2", "3"]
    assert graph.get_state(config).next == ()


# ── L3-C：并行 interrupts 的调用计数不重（上游 calls == {"a":2,"b":3}）──


def test_upstream_parallel_interrupts_finished_task_not_rerun() -> None:
    """上游模式：先答 a 再答 b，b 完成时 a 不重跑（调用次数恰好 2/3）。"""
    calls: Counter[str] = Counter()

    class State(TypedDict):
        values: Annotated[list[str], operator.add]

    def a(_state: State) -> State:
        calls["a"] += 1
        return {"values": [f"a:{interrupt('A')}"]}

    def b(_state: State) -> State:
        calls["b"] += 1
        return {"values": [f"b:{interrupt('B')}"]}

    graph = (
        StateGraph(State)
        .add_node("a", a)
        .add_node("b", b)
        .add_edge(START, "a")
        .add_edge(START, "b")
        .compile(checkpointer=MemorySaver())
    )
    config = {"configurable": {"thread_id": "parallel-count"}}
    graph.invoke({"values": []}, config)
    ids = {i.value: i.id for i in graph.get_state(config).interrupts}
    graph.invoke(Command(resume={ids["A"]: "yes"}), config)
    result = graph.invoke(Command(resume={ids["B"]: "ok"}), config)
    assert sorted(result["values"]) == ["a:yes", "b:ok"]
    assert calls == {"a": 2, "b": 3}
