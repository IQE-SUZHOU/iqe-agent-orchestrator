"""LangGraph 编排图：resolve_plan → validate_plan → step → advance → finalize。

流程图上的 12 个阶段收敛成 8 个 Agent 的 mode（见 ``common/contracts.py``），
计划层只描述 step，执行期不调用模型：

- ``next``：前向跳转 —— 闸门 1 的 internal / external 双分支、非回归跳过 6c；
- ``jump``：后向回炉 —— 闸门 1/3 的 needs_info 回到上游、闸门 2 的 rework 回到 4a；

step 输出按 **step_id** 存放：reviewer 在一个计划里会跑三道闸门，按 stage 存会互相覆盖。
Dispatch–Await 在 step 节点内完成（发命令 → 等 Future → 超时/重试/blocked）。
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from typing import Any, ClassVar, TypedDict, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.contracts import validate_stage_contract
from iqe_orchestrator.common.db import DB
from iqe_orchestrator.common.envelope import now_iso, ulid
from iqe_orchestrator.common.ids import new_task_id
from iqe_orchestrator.common.kb import normalize_write
from iqe_orchestrator.common.logs import counters, log_with
from iqe_orchestrator.common import contract_versions as contract_ver
from iqe_orchestrator.common import node_registry as node_reg

from .dispatch import BusGateway
from . import workflow_compile as wc
from . import workflow_runtime as wf_rt
from .plan import (
    LLMPlanner,
    Plan,
    PlanResolver,
    PlanStore,
    builtin_key,
    builtin_plan,
    plan_from_dict,
    resolve_start_cursor,
    validate_plan,
)

log = logging.getLogger("orchestrator.graph")

#: 终态词表（_finalize 用；nodes.json 的 terminal_statuses 由此生成，见 doc 09 §3.1）。
#: 这是**内核**语义不是节点语义：图走到头怎么收口，与有几个节点无关。
TERMINAL_STATUSES: tuple[str, ...] = ("blocked", "closed", "closed_rejected")

#: L4 故障注入崩溃点词表（doc 16 §5.1 四观测点）：发命令后 / 落 decision 后 /
#: 业务写入前 / finish_pause 前。与 ``cfg.crash_point``（CRASH_POINT env）配套，
#: 词表放在内核旁边是为了让「能崩在哪」与「崩了怎么恢复」在同一屏里对得上。
CRASH_POINTS: frozenset[str] = frozenset(
    {"after_dispatch", "after_decision", "before_artifacts", "before_finish_pause"}
)


def _crash(point: str) -> None:
    """崩溃注入钩子（L4 故障注入）：``cfg.crash_point`` 命中点名即 SIGKILL 自杀。

    关闭时（默认，env 未设）只是一次字符串比较——不许 try/except 也不许额外 IO，
    这是热路径上的 R0 同款零开销约束。命中用 SIGKILL 而不是 raise：异常会被 ``_run``
    的 graph_crash 分支接住改成 blocked，那是「优雅失败」；故障注入要的是 kill -9 的
    「一切戛然而止」，恢复路径（checkpoint 续跑 / 人工放行）完全不同。
    """
    if cfg.crash_point == point:
        log_with(log, "error", "crash_point_hit", point=point)
        os.kill(os.getpid(), signal.SIGKILL)


class TaskState(TypedDict, total=False):
    task_id: str
    #: 所属的 pipeline 级巡检任务（taskid，巡检拆分时生成）；手工注入/老数据可为 None
    task_id: str | None
    run_id: str
    scan_id: str | None
    job: str
    build: int | None
    signal: str
    signature: str | None
    scenario_hint: str | None
    payload: dict
    plan: dict
    plan_id: str
    plan_source: str
    workflow_key: str | None
    #: 画布接管（doc 03）：钉住版本的 {step_id: [归一化分支...]}；非画布计划为 None/缺省。
    plan_branches: dict[str, list[dict]]
    #: 画布接管：钉住的 workflow_revisions.version（观察与排障用）。
    workflow_version: int | None
    degraded: bool
    plan_violations: list[str]
    cursor: int
    step_status: dict[str, str]
    attempts: dict[str, int]
    outputs: dict[str, dict]
    completed: list[str]
    loops: dict[str, int]
    pending_verb: str | None
    pending_route: dict | None
    loop_count: int
    review_loop_seq: int
    jump_count: int
    requested_focus: str | None
    evidence_count: int
    status: str
    terminated: bool
    blocked_reason: str | None
    trace: list[dict]
    gen: int
    #: 本轮 task 钉住的节点世代（doc 09 决策 D2）：整轮只认这一版配置。
    nodes_version: str
    #: true = 计划由手动触发显式钉住（workflow + 起始节点），_resolve_plan 不再重新匹配。
    plan_pinned: bool


class TaskEngine:
    def __init__(
        self,
        db: DB,
        gateway: BusGateway,
        resolver: PlanResolver,
        planner: LLMPlanner,
        store: PlanStore,
        saver: AsyncPostgresSaver,
    ):
        self.db = db
        self.gw = gateway
        self.resolver = resolver
        self.planner = planner
        self.store = store
        self.saver = saver
        self.sem = asyncio.Semaphore(cfg.max_inflight_tasks)
        self.graph = self._build_graph().compile(checkpointer=saver)
        self.tasks: set[asyncio.Task] = set()
        # 同一 task#gen 至多一个 worker（设计稿 §5.2）：启动扫描据此跳过在跑线程
        self.workers: dict[str, asyncio.Task] = {}

    # ------------------------------------------------------------- 对外入口
    async def start_task(
        self,
        *,
        obs: dict,
        run_id: str,
        scan_id: str | None,
        task_id: str | None = None,
        dispatch_task_id: str | None = None,
        pipeline: str | None = None,
        pipeline_url: str | None = None,
        plan_key: str | None = None,
        start_step: str | None = None,
    ) -> str:
        # taskid 三段式（见 common/ids.py）：巡检链路传入 task_<ts32>_<rand16>_<0|rand16>；未走巡检的入口（注入/冒烟）
        # 退回 ULID，保持 legacy 兼容。
        if not task_id:  # 没走巡检的入口（手动/工具）退回 ULID，legacy 兼容
            task_id = new_task_id(dispatch_task_id, single_job=True) if dispatch_task_id else ulid()
        signal = obs["signal"]
        # 手动触发：显式钉住 workflow 与起始节点（origin_step）。不钉的话 _resolve_plan
        # 会按 signal 重新 match，把「从中间节点起跑」演成整链重跑。
        pinned_plan: Plan | None = None
        pinned_branches: dict[str, list[dict]] = {}
        pinned_version: int | None = None
        pinned_source = "workflow"
        start_cursor = 0
        if plan_key:
            # 手动触发画布：钉当下 active 的画布编译版本（与自动链路口径一致）
            canvas_row = await self._active_canvas() if plan_key == wc.WORKFLOW_KEY else None
            if canvas_row:
                pinned_plan = plan_from_dict(
                    {
                        "plan_id": ulid(),
                        "source": "canvas",
                        "workflow_key": canvas_row["key"],
                        "steps": canvas_row["steps"],
                        "signal": signal,
                        "rationale": f"manual canvas v{canvas_row['version']}",
                        "created_at": now_iso(),
                    }
                )
                pinned_branches = canvas_row.get("branch_map") or {}
                pinned_version = canvas_row["version"]
                pinned_source = "canvas"
            else:
                pinned_plan = self.resolver.plan_by_key(plan_key, signal=signal)
            if pinned_plan is None:
                raise ValueError(f"workflow 不存在或已停用：{plan_key}")
            start_cursor = resolve_start_cursor(pinned_plan, start_step)
        await self.db.create_task(
            task_id=task_id,
            dispatch_task_id=dispatch_task_id,
            pipeline=pipeline,
            pipeline_url=pipeline_url,
            run_id=run_id,
            scan_id=scan_id,
            source=obs.get("source", "mock"),
            job=obs["job"],
            build=obs.get("build"),
            signal=signal,
            signature=obs.get("signature"),
            status="created",
            priority=1 if signal == "error" else 3,
            scenario_hint=(obs.get("context") or {}).get("mock_scenario"),
            payload={"observation": obs},
        )
        state: TaskState = {
            "task_id": task_id,
            "run_id": run_id,
            "scan_id": scan_id,
            "job": obs["job"],
            "build": obs.get("build"),
            "signal": signal,
            "signature": obs.get("signature"),
            "scenario_hint": (obs.get("context") or {}).get("mock_scenario"),
            "payload": obs,
            "cursor": 0,
            "step_status": {},
            "attempts": {},
            "outputs": {},
            "completed": [],
            "loops": {},
            "loop_count": 0,
            "review_loop_seq": 0,
            "jump_count": 0,
            "evidence_count": 0,
            "status": "created",
            "terminated": False,
            "trace": [],
            "gen": 1,
            "plan_violations": [],
            **(
                {
                    "plan": pinned_plan.to_dict(),
                    "plan_id": pinned_plan.plan_id,
                    "plan_source": pinned_source,
                    "workflow_key": pinned_plan.workflow_key,
                    "plan_branches": pinned_branches,
                    "workflow_version": pinned_version,
                    "degraded": False,
                    "plan_pinned": True,
                    "cursor": start_cursor,
                }
                if pinned_plan
                else {}
            ),
        }
        if pinned_plan:
            log_with(
                log,
                "info",
                "workflow_manual_start",
                task_id=task_id,
                workflow_key=plan_key,
                from_step=start_step or "",
                start_step_id=pinned_plan.steps[start_cursor].id,
                start_cursor=start_cursor,
            )
        task = asyncio.create_task(self._run(task_id, state, resume=False))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        self.workers[f"{task_id}#1"] = task
        return task_id

    async def replay_task(self, task_id: str) -> dict:
        row = await self.db.get_task(task_id)
        if not row:
            return {"ok": False, "reason": "task_not_found"}
        progress = row["progress"] or {}
        gen = int(progress.get("gen", 1)) + 1
        payload = row["payload"] or {}
        obs = payload.get("observation") or {
            "job": row["job"],
            "build": row["build"],
            "signal": row["signal"],
            "signature": row["signature"],
            "source": row["source"],
            "context": {},
        }
        seeded_attempts = await self.db.max_attempt_by_step(task_id)
        state: TaskState = {
            "task_id": task_id,
            "run_id": row["run_id"],
            "scan_id": row["scan_id"],
            "job": row["job"],
            "build": row["build"],
            "signal": row["signal"],
            "signature": row["signature"],
            "scenario_hint": row["scenario_hint"],
            "payload": obs,
            "cursor": 0,
            "step_status": {},
            "attempts": dict(seeded_attempts),
            "outputs": {},
            "completed": [],
            "loops": {},
            "loop_count": 0,
            "review_loop_seq": 0,
            "jump_count": 0,
            "evidence_count": 0,
            "status": "created",
            "terminated": False,
            "trace": [],
            "gen": gen,
            "plan_violations": [],
        }
        await self.db.set_task_status(
            task_id, "created", progress={"gen": gen, "replayed_at": now_iso()}, blocked_reason=None
        )
        task = asyncio.create_task(self._run(task_id, state, resume=False))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        self.workers[f"{task_id}#{gen}"] = task
        return {"ok": True, "task_id": task_id, "gen": gen}

    async def replay_from_checkpoint(
        self, task_id: str, checkpoint_id: str, *, include_pauses: bool | None = None
    ) -> dict:
        """A4 时间旅行重放（doc 16 §3.2）：同 gen 从指定 checkpoint 续跑。

        LangGraph 语义（use-time-travel#replay）：以 None 输入 + 带 checkpoint_id 的
        config invoke——checkpoint 之前的节点不重跑（结果已存），之后的所有节点重放，
        interrupt 必然重新触发等新的 Command(resume)。include_pauses 只是显式入参位：
        「继承旧暂停」策略待拍板（doc 16 §6-2），本实现不改变暂停行为。
        """
        row = await self.db.get_task(task_id)
        if not row:
            return {"ok": False, "reason": "task_not_found"}
        gen = int((row.get("progress") or {}).get("gen", 1))
        thread = f"{task_id}#{gen}"
        busy = self.workers.get(thread)
        if busy is not None and not busy.done():
            return {"ok": False, "reason": "busy"}
        config: RunnableConfig = {
            "configurable": {"thread_id": thread, "checkpoint_id": checkpoint_id}
        }
        snap = await self.graph.aget_state(config)
        # 查无此 checkpoint 时 aget_state 回显请求 config，以 created_at 为空判不存在
        if snap.created_at is None:
            return {"ok": False, "reason": "checkpoint_not_found"}
        # 续跑输入是 None：状态全部来自 checkpoint；这份 state 只供日志与 pin
        state = cast(TaskState, {
            "task_id": task_id,
            "run_id": row.get("run_id"),
            "scan_id": row.get("scan_id"),
            "signal": row.get("signal") or "error",
            "gen": gen,
        })
        task = asyncio.create_task(
            self._run(task_id, state, resume=True, from_checkpoint_id=checkpoint_id)
        )
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        self.workers[thread] = task
        log_with(
            log,
            "info",
            "replay_from_checkpoint",
            task_id=task_id,
            thread=thread,
            gen=gen,
            checkpoint_id=checkpoint_id,
            include_pauses=include_pauses,
        )
        return {
            "ok": True,
            "task_id": task_id,
            "gen": gen,
            "mode": "from_checkpoint",
            "checkpoint_id": checkpoint_id,
        }

    #: 不参与启动恢复扫描的状态：终态（closed/closed_rejected）+ 恢复失败；
    #: waiting_external 是设计内等待而非中断；waiting_review 只能由人工放行
    #: （resume_review），重启不得自动续跑。blocked 不在此列——由 resume_incomplete
    #: 按 blocked_reason 细分：graph_crash 崩溃现场可续跑，业务终态（human rejected /
    #: 路由缺失）跳过，重放会把人工裁决或错误再执行一遍。
    _SCAN_EXCLUDE: ClassVar[frozenset[str]] = frozenset(
        {
            "closed",
            "closed_rejected",
            "recovery_failed",
            "waiting_external",
            "waiting_review",
        }
    )

    async def _resume_scan_row(self, row: dict, summary: dict) -> None:
        """处理启动恢复扫描的单行：排除/细分/续跑（summary 原地累计）。"""
        status = row.get("status") or ""
        if status in self._SCAN_EXCLUDE:
            return
        # blocked 按 blocked_reason 细分（终态语义 F1）：graph_crash 是崩溃现场，
        # checkpoint 续跑安全；human rejected / 路由缺失是业务终态，重放会再次
        # 执行人工裁决过的错误——跳过且不计入 scanned。
        if status == "blocked" and not str(row.get("blocked_reason") or "").startswith(
            "graph_crash"
        ):
            return
        summary["scanned"] += 1
        counters.inc("tasks_resume_scanned_total")
        task_id = row["task_id"]
        progress = row.get("progress") or {}
        gen = int(progress.get("gen", 1))
        thread = f"{task_id}#{gen}"
        busy = self.workers.get(thread)
        if busy is not None and not busy.done():
            summary["skipped_busy"] += 1
            return
        snap = await self.saver.aget_tuple({"configurable": {"thread_id": thread}})
        reason = None
        if snap is None:
            reason = "no_checkpoint"
        else:
            pinned = progress.get("nodes_version")
            if pinned and pinned != node_reg.current().version:
                reason = "nodes_version_mismatch"
        if reason:
            await self.db.set_task_status(task_id, "recovery_failed", blocked_reason=reason)
            summary["recovery_failed"] += 1
            counters.inc("tasks_recovery_failed_total")
            log_with(
                log,
                "warning",
                "resume_recovery_failed",
                task_id=task_id,
                gen=gen,
                reason=reason,
            )
            return
        # 续跑输入是 None：状态全部来自 checkpoint；这份 state 只供日志与 pin 检查
        state = cast(TaskState, {
            "task_id": task_id,
            "run_id": row.get("run_id"),
            "scan_id": row.get("scan_id"),
            "signal": row.get("signal") or "error",
            "gen": gen,
        })
        task = asyncio.create_task(self._run(task_id, state, resume=True))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        self.workers[thread] = task
        summary["resumed"] += 1
        counters.inc("tasks_resume_resumed_total")
        log_with(log, "info", "resume_started", task_id=task_id, thread=thread)

    async def resume_incomplete(self) -> dict:
        """A3 启动恢复扫描（设计稿 §5.2）。resume_on_start=False 时 no-op（R0）。"""
        summary = {
            "enabled": cfg.resume_on_start,
            "scanned": 0,
            "resumed": 0,
            "recovery_failed": 0,
            "skipped_busy": 0,
        }
        if not cfg.resume_on_start:
            return summary
        # 分页翻全量（F3）：单次 limit=500 在任务数破千后会静默截断，最旧的
        # 未完成任务反而永远扫不到。按 created_at desc 翻页直到短页；页内行
        # 稳定（created_at + 主键在事务内一致），翻页间新任务落到更前面的页，
        # 不影响本页游标。
        page_size = 500
        page = 0
        while True:
            rows = await self.db.list_tasks(limit=page_size, offset=page * page_size)
            if not rows:
                break
            page += 1
            for row in rows:
                await self._resume_scan_row(row, summary)
            if len(rows) < page_size:
                break
        # 持久化口径（migrations/011）：进程内计数器只覆盖本进程最近一次扫描，重启丢历史；
        # 落一行审计，stats 端 SUM 全表累计
        await self.db.record_recovery_scan(
            scanned=summary["scanned"],
            resumed=summary["resumed"],
            recovery_failed=summary["recovery_failed"],
            skipped_busy=summary["skipped_busy"],
        )
        log_with(log, "info", "resume_scan", **summary)
        return summary

    async def resume_review(self, task_id: str, decision: dict) -> dict:
        """人工放行入口（设计稿 §6.2）：同 gen 从 checkpoint 断点续跑。

        decision 已由 API 层 claim_pause 原子落库；这里只管 worker 单飞与启动。
        """
        row = await self.db.get_task(task_id)
        if not row:
            raise RuntimeError("task_not_found")
        gen = int((row.get("progress") or {}).get("gen", 1))
        thread = f"{task_id}#{gen}"
        busy = self.workers.get(thread)
        if busy is not None and not busy.done():
            raise RuntimeError("busy")
        state = cast(TaskState, {
            "task_id": task_id,
            "run_id": row.get("run_id"),
            "scan_id": row.get("scan_id"),
            "signal": row.get("signal") or "error",
            "gen": gen,
        })
        task = asyncio.create_task(
            self._run(task_id, state, resume=True, review_decision=decision)
        )
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        self.workers[thread] = task
        parts = str(decision.get("pause_id") or "").split(":")
        log_with(
            log,
            "info",
            "review_resume_started",
            task_id=task_id,
            thread=thread,
            gen=gen,
            step_id=parts[1] if len(parts) > 1 else "",
            attempt=int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0,
            pause_id=str(decision.get("pause_id") or ""),
        )
        return {"ok": True, "thread": thread}

    async def _run(
        self,
        task_id: str,
        state: TaskState,
        *,
        resume: bool,
        review_decision: dict | None = None,
        from_checkpoint_id: str | None = None,
    ) -> dict:
        async with self.sem:
            thread = f"{task_id}#{state.get('gen', 1)}"
            # task 级 pin（doc 09 D2）：整轮只认这一代节点配置。中途发布新版本只影响
            # 之后新起的 task；replay 是新一轮，所以会钉上当下生效的那一版。
            if not state.get("nodes_version"):
                state["nodes_version"] = node_reg.current().version
            log_with(
                log,
                "info",
                "case_graph_start",
                task_id=task_id,
                signal=state["signal"],
                thread=thread,
                from_checkpoint_id=from_checkpoint_id or "",
            )
            try:
                # 四态输入：人工放行 Command(resume) / 时间旅行（None + checkpoint 配置）/
                # 崩溃续跑 None / 首跑初始 state
                graph_input: Any = (
                    Command(resume=review_decision)
                    if review_decision is not None
                    else (None if resume or from_checkpoint_id else dict(state))
                )
                configurable: dict[str, Any] = {"thread_id": thread}
                if from_checkpoint_id:
                    configurable["checkpoint_id"] = from_checkpoint_id
                run_config: RunnableConfig = {
                    "configurable": configurable,
                    "recursion_limit": cfg.recursion_limit,
                }
                final = await self.graph.ainvoke(graph_input, config=run_config)
            except Exception as exc:
                counters.inc("ci_case_graph_crashes_total")
                log_with(log, "error", "case_graph_crash", task_id=task_id, err=repr(exc)[:400])
                await self.db.set_task_status(
                    task_id, "blocked", blocked_reason=f"graph_crash: {exc}"[:300]
                )
                return {"status": "blocked"}
            plan_dict = final.get("plan") or {}
            progress = {
                "cursor": final.get("cursor", 0),
                "plan_steps": [
                    {
                        "id": st["id"],
                        "stage": st["stage"],
                        "mode": st["mode"],
                        "timeout_s": st.get("timeout_s"),
                    }
                    for st in plan_dict.get("steps", [])
                ],
                "step_status": final.get("step_status", {}),
                "attempts": final.get("attempts", {}),
                "completed": final.get("completed", []),
                "loops": final.get("loops", {}),
                "review_loop_seq": final.get("review_loop_seq", 0),
                "jump_count": final.get("jump_count", 0),
                "gen": final.get("gen", 1),
                "plan_id": final.get("plan_id"),
                "plan_source": final.get("plan_source"),
                "workflow_key": final.get("workflow_key"),
                "workflow_version": final.get("workflow_version"),
                "degraded": final.get("degraded", False),
                "terminal_from": final.get("terminal_from"),
                "nodes_version": final.get("nodes_version") or node_reg.current().version,
                "finished_at": now_iso(),
            }
            if "__interrupt__" in final:
                # 原生 interrupt：暂停态已落 checkpoint；不标终态、不发完成事件
                progress.pop("finished_at", None)
                await self.db.set_task_status(
                    task_id, "waiting_review", progress=progress
                )
                # 日志五字段（§12/§22）：从 interrupt 载荷取 pause_id/step_id，
                # 供重启/多 gen 时把暂停与恢复串成一条因果链；DB 仍是裁决事实源。
                ivals = final.get("__interrupt__") or []
                ipayload = getattr(ivals[0], "value", {}) if ivals else {}
                ipayload = ipayload if isinstance(ipayload, dict) else {}
                pause_id = str(ipayload.get("pause_id") or "")
                parts = pause_id.split(":")
                log_with(
                    log,
                    "info",
                    "review_paused",
                    task_id=task_id,
                    thread=thread,
                    gen=int(final.get("gen", 1)),
                    step_id=str(ipayload.get("step_id") or (parts[1] if len(parts) > 1 else "")),
                    attempt=int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0,
                    pause_id=pause_id,
                )
                return {"status": "waiting_review"}
            await self.db.set_task_status(
                task_id,
                final.get("status", "closed"),
                progress=progress,
                blocked_reason=final.get("blocked_reason"),
            )
            log_with(
                log,
                "info",
                "case_graph_done",
                task_id=task_id,
                status=final.get("status"),
                steps=len(final.get("trace", [])),
            )
            counters.inc("ci_tasks_finished_total", status=final.get("status", "unknown"))
            return final

    # ------------------------------------------------------------- 图
    def _build_graph(self) -> StateGraph:
        b = StateGraph(TaskState)
        b.add_node("resolve_plan", self._resolve_plan)
        b.add_node("validate_plan", self._validate_plan)
        b.add_node("step", self._step)
        b.add_node("advance", self._advance)
        b.add_node("finalize", self._finalize)
        b.add_edge(START, "resolve_plan")
        b.add_conditional_edges(
            "resolve_plan",
            lambda s: "finalize" if s.get("plan_violations") else "validate_plan",
            {"validate_plan": "validate_plan", "finalize": "finalize"},
        )
        b.add_conditional_edges(
            "validate_plan",
            lambda s: "finalize" if s.get("plan_violations") else "step",
            {"step": "step", "finalize": "finalize"},
        )
        b.add_edge("step", "advance")
        b.add_conditional_edges(
            "advance",
            lambda s: "finalize" if s.get("terminated") else "step",
            {"step": "step", "finalize": "finalize"},
        )
        b.add_edge("finalize", END)
        return b

    # ------------------------------------------------------------- 节点
    async def _active_canvas(self) -> dict | None:
        """当下生效的画布编译版本（workflow_revisions）。没库/没 active 版本 → None。

        查询失败只降级不炸：画布接管是计划来源之一，不是链路的前提条件。
        """
        if self.db is None:
            return None
        try:
            row = await self.db.workflow_active(wc.WORKFLOW_KEY)
        except Exception as exc:
            log.warning("workflow_active_query_failed err=%s", str(exc)[:200])
            return None
        return row if row and row.get("steps") else None

    async def _resolve_plan(self, s: TaskState) -> dict:
        if s.get("plan_pinned") and s.get("plan"):
            # 手动触发显式钉住的计划：起始节点由调用方指定，这里不再按 signal 重新匹配
            log_with(
                log,
                "info",
                "plan_pinned_skip",
                task_id=s["task_id"],
                workflow_key=s.get("workflow_key"),
                cursor=s.get("cursor", 0),
            )
            return {}
        signal, job, sig = s["signal"], s["job"], s.get("signature")
        # 画布接管（doc 03）：任务创建时钉住当下 active 的画布编译版本；此后发布/回滚
        # 只影响之后新建的 case（本任务在内存里跑完自己钉的那一版）。
        canvas_row = await self._active_canvas() if cfg.canvas_takeover else None
        if canvas_row:
            plan = plan_from_dict(
                {
                    "plan_id": ulid(),
                    "source": "canvas",
                    "workflow_key": canvas_row["key"],
                    "steps": canvas_row["steps"],
                    "signal": signal,
                    "rationale": f"canvas active v{canvas_row['version']}",
                    "created_at": now_iso(),
                }
            )
            log_with(
                log,
                "info",
                "plan_resolved",
                task_id=s["task_id"],
                source="canvas",
                workflow_key=canvas_row["key"],
                workflow_version=canvas_row["version"],
                steps=[x.id for x in plan.steps],
            )
            return {
                "plan": plan.to_dict(),
                "plan_id": plan.plan_id,
                "plan_source": "canvas",
                "workflow_key": canvas_row["key"],
                "workflow_version": canvas_row["version"],
                "plan_branches": canvas_row.get("branch_map") or {},
                "degraded": False,
            }
        wf = self.resolver.match(signal=signal, job=job, signature=sig)
        if wf and cfg.plan_mode != "llm_only":
            plan = self.resolver.plan_for(signal=signal, job=job, signature=sig)
            log_with(
                log,
                "info",
                "plan_resolved",
                task_id=s["task_id"],
                source="workflow",
                workflow_key=wf.key,
                steps=[x["id"] for x in wf.steps],
            )
            return {
                "plan": plan.to_dict(),
                "plan_id": plan.plan_id,
                "plan_source": "workflow",
                "workflow_key": wf.key,
                "degraded": False,
            }
        if cfg.plan_mode == "strict":
            key = builtin_key(signal)
            plan = builtin_plan(key, signal)
            log_with(log, "warn", "plan_degraded_strict", task_id=s["task_id"], builtin=key)
            return {
                "plan": plan.to_dict(),
                "plan_id": plan.plan_id,
                "plan_source": "workflow",
                "workflow_key": key,
                "degraded": True,
            }
        plan, violations = self.planner.build(
            signal=signal, job=job, signature=sig, hint=s.get("scenario_hint")
        )
        if plan is None:
            key = builtin_key(signal)
            plan = builtin_plan(key, signal)
            log_with(
                log,
                "warn",
                "plan_degraded_llm",
                task_id=s["task_id"],
                builtin=key,
                violations="; ".join(violations)[:200],
            )
            return {
                "plan": plan.to_dict(),
                "plan_id": plan.plan_id,
                "plan_source": "workflow",
                "workflow_key": key,
                "degraded": True,
                "trace": [
                    *s.get("trace", []),
                    {"at": now_iso(), "event": f"llm_plan_degraded:{key}"},
                ],
            }
        log_with(
            log,
            "info",
            "plan_llm_generated",
            task_id=s["task_id"],
            steps=[x.id for x in plan.steps],
            model=plan.model,
            rationale=(plan.rationale or "")[:120],
        )
        return {
            "plan": plan.to_dict(),
            "plan_id": plan.plan_id,
            "plan_source": "llm",
            "workflow_key": None,
            "degraded": False,
        }

    async def _validate_plan(self, s: TaskState) -> dict:
        plan_dict = s["plan"]
        # 画布计划：运行期与编译期同一豁免口径（V4/V9 设计规则不吃 on 表，执行吃 branch_map）
        violations = validate_plan(plan_dict, canvas_exempt=s.get("plan_source") == "canvas")
        if violations:
            counters.inc("ci_plan_rejected_total")
            log_with(
                log,
                "error",
                "plan_validation_failed",
                task_id=s["task_id"],
                violations="; ".join(violations)[:400],
            )
            return {"plan_violations": violations}
        plan = plan_from_dict(plan_dict)
        self.store.seal(plan, s["task_id"])
        await self.db.upsert_plan(
            plan_id=plan.plan_id,
            task_id=s["task_id"],
            source=plan.source,
            workflow_key=plan.workflow_key,
            degraded=plan.degraded,
            path=plan.file_path or "",
            sha256=plan.sha256 or "",
            validator="plan-validator/v1",
            steps=plan_dict["steps"],
            rationale=plan.rationale,
            model=plan.model,
        )
        await self.db.set_task_status(
            s["task_id"],
            s["status"],
            workflow_key=plan.workflow_key,
            plan_id=plan.plan_id,
            plan_source=plan.source,
            priority=1 if s["signal"] == "error" else 3,
        )
        await self._persist(
            {
                **dict(s),
                "plan": plan_dict,
                "plan_id": plan.plan_id,
                "plan_source": plan.source,
                "workflow_key": plan.workflow_key,
                "degraded": plan.degraded,
            }
        )
        log_with(
            log,
            "info",
            "plan_sealed",
            task_id=s["task_id"],
            plan_id=plan.plan_id,
            source=plan.source,
            file=plan.file_path,
            steps=len(plan.steps),
        )
        return {
            "plan_violations": [],
            "plan": plan_dict,
            "plan_id": plan.plan_id,
            "plan_source": plan.source,
            "workflow_key": plan.workflow_key,
            "degraded": plan.degraded,
            "trace": [
                *s.get("trace", []),
                {"at": now_iso(), "event": f"plan_sealed:{plan.source}"},
            ],
        }

    async def _step(self, s: TaskState) -> dict:
        plan = s["plan"]
        idx = s["cursor"]
        if idx >= len(plan["steps"]):
            return {"terminated": True}
        raw = plan["steps"][idx]
        step_id, stage, mode = raw["id"], raw["stage"], raw["mode"]
        # 节点语义全部来自注册表（doc 09 P3）：这里只拿声明，不解释 stage/mode。
        node = self._nodes(s).must_node(stage, mode)
        if not node.get("enabled", True):
            return {
                "terminated": True,
                "status": "blocked",
                "cursor": idx,
                "blocked_reason": f"{stage}:{mode} 已在节点配置中停用（enabled=false）",
                "pending_verb": None,
                "pending_route": None,
            }
        # attempt 在 Case 生命周期内单调递增（保证幂等键唯一）；
        # max_attempts 只限制“本次访问”内的重试次数（回炉后会再次进入同一步）。
        attempt_prev = int(s.get("attempts", {}).get(step_id, 0))
        max_attempts = int(
            self._dispatch_param(
                raw,
                "max_attempts",
                (node["dispatch"] or {}).get("max_attempts"),
                cfg.stage_max_attempts,
            )
        )
        outputs = dict(s.get("outputs", {}))
        attempts = dict(s.get("attempts", {}))
        trace = list(s.get("trace", []))
        step_status = dict(s.get("step_status", {}))
        verb: str | None = None
        status = s["status"]

        # 慢动作旋钮（demo 用）：派发前留时间窗，让人手来得及在检查点页给未跑的步骤挂断点。
        # 0 = 完全不动（R0）；只在每步首次进入时停一次，重试与恢复重放由 A1 缓存吸收、不额外加窗。
        if cfg.review_step_delay_s > 0:
            await asyncio.sleep(cfg.review_step_delay_s)
        for attempt in range(attempt_prev + 1, attempt_prev + max_attempts + 1):
            attempts[step_id] = attempt
            payload = await self._build_input(s, node)
            res = await self.gw.dispatch(
                stage=stage,
                mode=mode,
                payload=payload,
                run_id=s["run_id"],
                step_id=step_id,
                attempt=attempt,
                task_id=s["task_id"],
                scan_id=s.get("scan_id"),
                scenario_hint=s.get("scenario_hint"),
                # signal 不进命令信封（schema 没这个字段），只给大屏埋点染色用：
                # 驿使的包裹按案件信号上色，值域与 cases.signal 一致（none|error）。
                signal=s.get("signal"),
                timeout_s=self._dispatch_param(
                    raw, "timeout_s", (node["dispatch"] or {}).get("timeout_s"), cfg.stage_timeout_s
                ),
            )
            # L4 注入点 a（发命令后）：命令已发出、回执可能已回，本步的业务写入与
            # checkpoint 都还没落——崩溃续跑必须靠同幂等键重发被 A1 缓存吸收。
            _crash("after_dispatch")
            trace.append(
                {
                    "at": now_iso(),
                    "event": f"{stage}:{mode}:{step_id}:attempt{attempt}:{res.status}",
                }
            )
            if res.status == "ok":
                outputs[step_id] = res.output
                self._check_output(stage, mode, res.output, s["task_id"])
                drift = self._pin_guard(raw, stage, mode, res.output, s["task_id"])
                if drift:
                    # 契约漂移：这一步的产物不再可信（agent 可能删了路由字段）。
                    # 直接阻断，既不重试也不回落 default —— 回落会把漂移演成「走错分支」。
                    step_status[step_id] = "blocked"
                    counters.inc("ci_steps_blocked_total", stage=stage, mode=mode)
                    merged = {
                        **self._progress(s, outputs, attempts, step_status, trace),
                        "terminated": True,
                        "status": "blocked",
                        "cursor": idx,
                        "blocked_reason": drift[:300],
                        "pending_verb": None,
                        "pending_route": None,
                    }
                    await self._persist({**dict(s), **merged})
                    return merged
                verb = node_reg.resolve_verb(node, res.output)
                step_status[step_id] = "done"
                if s.get("plan_source") == "canvas":
                    # 画布接管模式（doc 03）：按钉住版本的 branch_map 求值，产出与
                    # on 查表同形的 route；jump/回炉/invalidation 全走 _advance 原机制。
                    branches = (s.get("plan_branches") or {}).get(step_id)
                    if branches:
                        branch, eval_notes = wf_rt.pick_branch(branches, res.output, verb)
                        for n in eval_notes:
                            trace.append(
                                {
                                    "at": now_iso(),
                                    "event": f"canvas_eval:{step_id}:{n['branch']}:{n['note']}",
                                }
                            )
                        if branch is None:
                            # 出参合法但没有 when 命中且无 fallback：阻断（不进 DLQ 不重试）
                            step_status[step_id] = "blocked"
                            counters.inc("ci_canvas_branch_unmatched_total", stage=stage, mode=mode)
                            counters.inc("ci_steps_blocked_total", stage=stage, mode=mode)
                            merged = {
                                **self._progress(s, outputs, attempts, step_status, trace),
                                "terminated": True,
                                "status": "blocked",
                                "cursor": idx,
                                "blocked_reason": f"画布分支没有命中 step={step_id}（{mode} 出参"
                                "不满足任何 when 条件，也没有 fallback 分支）"[:300],
                                "pending_verb": None,
                                "pending_route": None,
                            }
                            await self._persist({**dict(s), **merged})
                            return merged
                        route = wf_rt.route_from_branch(branch) or {}
                        trace.append(
                            {
                                "at": now_iso(),
                                "event": f"canvas_route:{step_id}:{branch.get('id') or 'uncond'}",
                            }
                        )
                        # 同一步多条分支的回炉预算要可区分：动词缺失时用分支 id 顶位
                        verb = verb or str(branch.get("id") or "canvas")
                    else:
                        route = {}  # 画布线性步：顺序前进（_advance 的 cursor+1 支路）
                else:
                    route = self._route_for(raw, verb)
                status = (route or {}).get("set_status") or node["status_on_success"] or s["status"]
                break
            if res.status in ("retryable", "timeout") and attempt < max_attempts:
                log_with(
                    log,
                    "warn",
                    "step_retry",
                    task_id=s["task_id"],
                    stage=stage,
                    mode=mode,
                    step_id=step_id,
                    attempt=attempt,
                    reason=(res.error or {}).get("code"),
                )
                continue
            step_status[step_id] = "blocked"
            counters.inc("ci_steps_blocked_total", stage=stage, mode=mode)
            merged = {
                **self._progress(s, outputs, attempts, step_status, trace),
                "terminated": True,
                "status": "blocked",
                "cursor": idx,
                "blocked_reason": f"{stage}:{mode} 第 {attempt} 次仍失败: "
                f"{(res.error or {}).get('code')} {(res.error or {}).get('detail', '')}"[:300],
                "pending_verb": None,
                "pending_route": None,
            }
            await self._persist({**dict(s), **merged})
            return merged

        # 评审暂停（设计稿 §6）：ok 后、业务写入前；原生 interrupt 存进度下班，
        # 重入重发 dispatch 由 A1 缓存吸收；开关关或无断点 = 零变化（R0）。
        pause_id = None
        decision = None
        candidate = (
            f"{s['task_id']}#{s.get('gen', 1)}:{step_id}:{attempts[step_id]}"
        )
        existing = await self.db.get_pause(candidate)
        # 新断点命中受开关管（R0）；存量 waiting/resuming/done+override 不受
        # 开关影响（§11/R1：中途关开关不得静默丢弃已裁决 decision）。
        has_api = (
            await self.db.get_breakpoint(s["task_id"], step_id)
            if cfg.review_pauses_enabled
            else None
        )
        declared = bool((node.get("dispatch") or {}).get("review_pause"))
        # 声明式岗哨常驻（危险工序每次 attempt 都要人看）；API 断点一次性。
        # 两种语义刻意不同，但共用同一总开关与同一台账。
        has_bp = cfg.review_pauses_enabled and (declared or has_api is not None)
        # 重入守卫：断点已删但 pause 还在 waiting/resuming → 仍须进 interrupt
        # 才能收到 Command(resume) 的 decision；done+override/reject 的崩溃重入（P7）
        # 直接复用已落库 decision，不再暂停。
        if has_bp or (existing and existing["status"] in ("waiting", "resuming")):
            pause_id = candidate
            if existing is None:
                await self.db.create_pause(
                    pause_id=pause_id,
                    task_id=s["task_id"],
                    gen=s.get("gen", 1),
                    step_id=step_id,
                    attempt=attempts[step_id],
                    mode=f"{stage}:{mode}",
                    agent_output=outputs[step_id],
                )
            if has_api is not None:
                # API 断点一次性（用户拍板 2026-12-09）：命中即拆，重试/回环再进同一步不再停。
                # 声明式岗哨常驻不拆；同一次暂停不重复由重入守卫 + pause_id 含 attempt 吸收。
                # create 与 delete 之间崩溃由重投递的下一轮在这里补删（幂等）。
                await self.db.delete_breakpoint(s["task_id"], step_id, reason="hit")
            log_with(
                log,
                "info",
                "review_pause_waiting",
                task_id=s["task_id"],
                gen=s.get("gen", 1),
                step_id=step_id,
                attempt=attempts[step_id],
                pause_id=pause_id,
            )
            decision = interrupt(
                {
                    "pause_id": pause_id,
                    "task_id": s["task_id"],
                    "step_id": step_id,
                    "agent_output": outputs[step_id],
                    "verb": verb,
                }
            )
            # L4 注入点 b（落 decision 后）：decision 已由 API claim 原子落库（resuming），
            # 崩溃后不丢 decision，恢复走幂等重投递（同 decision 复用，不同 decision 409）。
            _crash("after_decision")
        elif (
            existing
            and existing["status"] == "done"
            and (existing.get("decision") or {}).get("action") in ("override", "reject")
        ):
            decision = existing["decision"]
        if decision is not None and decision.get("action") == "reject":
            # 人工废弃：不写业务产物、不发事件、不推进路由；图按 blocked 终态收尾。
            # pause 仍落 done，复用统一 _persist + finish_pause 出口。
            reason = str(decision.get("reason") or "")
            merged = {
                **self._progress(s, outputs, attempts, step_status, trace),
                "terminated": True,
                "status": "blocked",
                "blocked_reason": f"human rejected: {reason}"[:300],
                "pending_verb": None,
                "pending_route": None,
                "cursor": idx,
            }
            await self._persist(cast(TaskState, {**dict(s), **merged}))
            if pause_id:
                await self.db.finish_pause(pause_id)
            log_with(
                log,
                "info",
                "review_rejected",
                task_id=s["task_id"],
                gen=s.get("gen", 1),
                step_id=step_id,
                attempt=attempts[step_id],
                pause_id=pause_id or "",
            )
            return merged
        if decision is not None and decision.get("action") == "override":
            outputs[step_id] = decision["output"]
            self._check_output(stage, mode, outputs[step_id], s["task_id"])
            verb = node_reg.resolve_verb(node, outputs[step_id])
            route = self._route_for(raw, verb)
            status = (
                (route or {}).get("set_status")
                or node["status_on_success"]
                or s["status"]
            )

        evidence_count = len(await self.db.evidence(s["task_id"]))
        await self._store_artifacts(s, node, outputs.get(step_id) or {}, status)
        completed = [sid for sid in s.get("completed", []) if sid != step_id] + [step_id]
        await self.gw.publish_event(
            rk=f"ci.event.task.{status}",
            correlation_id=s["task_id"],
            data={"stage": stage, "mode": mode, "step_id": step_id, "verb": verb},
        )
        if s.get("plan_source") != "canvas":
            route = self._route_for(raw, verb or "")
        log_with(
            log,
            "info",
            "step_ok",
            task_id=s["task_id"],
            stage=stage,
            mode=mode,
            step_id=step_id,
            verb=verb,
            evidence_count=evidence_count,
        )
        merged = {
            **self._progress(s, outputs, attempts, step_status, trace),
            "completed": completed,
            "status": status,
            "evidence_count": evidence_count,
            "pending_verb": verb,
            "pending_route": route,
        }
        if route is None:
            merged.update(
                {
                    "terminated": True,
                    "status": "blocked",
                    "blocked_reason": f"{stage}:{mode}（step={step_id}）返回了 {verb!r}，"
                    "但计划没有对应的 on 路由"[:300],
                    "cursor": idx,
                }
            )
        await self._persist({**dict(s), **merged})
        if pause_id:
            # L4 注入点 d（finish_pause 前）：业务写入与 _persist 已落库、台账还是
            # resuming——只在真实 pause 收尾前可达，恢复重放会再走一次本步写入
            # （writer 幂等性由此处实测检验，doc 16 §5.2 L4）。
            _crash("before_finish_pause")
            await self.db.finish_pause(pause_id)
        return merged

    async def _advance(self, s: TaskState) -> dict:
        if s.get("terminated"):
            # _step 已经把本步判为 blocked（或已终止）：保持终态，不再前进
            return {
                "terminated": True,
                "status": s.get("status") or "blocked",
                "blocked_reason": s.get("blocked_reason"),
                "pending_route": None,
                "pending_verb": None,
                "trace": list(s.get("trace", [])),
            }
        plan = s["plan"]
        route = s.get("pending_route") or {}
        cursor = s["cursor"]
        step_status = dict(s.get("step_status", {}))
        outputs = dict(s.get("outputs", {}))
        completed = list(s.get("completed", []))
        loops = dict(s.get("loops", {}))
        trace = list(s.get("trace", []))
        status = s["status"]
        loop_count = int(s.get("review_loop_seq", 0))
        requested_focus = s.get("requested_focus")

        if "jump" in route:
            target = route["jump"]
            loops_limit = int(route.get("max_loops", cfg.max_review_loops))
            key = f"{plan['steps'][cursor]['id']}:{s.get('pending_verb') or 'jump'}"
            used = int(loops.get(key, 0))
            if used + 1 > loops_limit:  # 预算已用尽：这次跳转不会发生，计数也不加
                counters.inc("ci_review_loop_exhausted_total", step=key)
                return {
                    "terminated": True,
                    "status": "blocked",
                    "review_loop_seq": loop_count,
                    "jump_count": loop_count,
                    "loops": loops,
                    "blocked_reason": f"{key} 回炉超过 {loops_limit} 轮仍未通过",
                    "trace": [*trace, {"at": now_iso(), "event": f"loop_exhausted:{key}"}],
                }
            loops[key] = used + 1  # 只有真正发生的跳转才计数
            loop_count += 1
            tgt_idx = next((i for i, st in enumerate(plan["steps"]) if st["id"] == target), None)
            if tgt_idx is None:
                return {
                    "terminated": True,
                    "status": "blocked",
                    "blocked_reason": f"jump 目标 {target} 不存在",
                }
            trigger = outputs.get(plan["steps"][cursor]["id"]) or {}
            requested_focus = (
                "; ".join(str(x) for x in (trigger.get("requested_info") or []))[:400]
                or requested_focus
            )
            # 回炉：target 及其之后的输出/状态全部作废（reviewer 三道闸门按 step_id 存，逐个清）
            future_ids = {st["id"] for st in plan["steps"][tgt_idx:]}
            for sid in future_ids:
                outputs.pop(sid, None)
                step_status.pop(sid, None)
            completed = [sid for sid in completed if sid not in future_ids]
            status = route.get("set_status") or "triaged"
            log_with(
                log,
                "info",
                "plan_jump",
                task_id=s["task_id"],
                target=target,
                loop_key=key,
                loop_seq=loops[key],
                requested_focus=(requested_focus or "")[:120],
            )
            return {
                "cursor": tgt_idx,
                "outputs": outputs,
                "step_status": step_status,
                "completed": completed,
                "status": status,
                "loops": loops,
                "review_loop_seq": loop_count,
                "jump_count": loop_count,
                "requested_focus": requested_focus,
                "terminated": False,
                "pending_route": None,
                "pending_verb": None,
                "trace": [*trace, {"at": now_iso(), "event": f"jump:{target}:loop{loops[key]}"}],
            }

        if route.get("end"):
            return {
                "terminated": True,
                "status": route.get("set_status") or status,
                "loops": loops,
                "pending_route": None,
                "trace": [*trace, {"at": now_iso(), "event": "plan_end"}],
            }
        if "next" in route:
            nxt = next((i for i, st in enumerate(plan["steps"]) if st["id"] == route["next"]), None)
            if nxt is None:
                return {
                    "terminated": True,
                    "status": "blocked",
                    "blocked_reason": f"next 目标不存在: {route['next']}",
                }
            cursor = nxt
        else:
            cursor += 1
        if cursor >= len(plan["steps"]):
            return {
                "cursor": cursor,
                "terminated": True,
                "status": route.get("set_status") or "closed",
                "loops": loops,
                "pending_route": None,
                "trace": [*trace, {"at": now_iso(), "event": "plan_exhausted"}],
            }
        merged = {
            "cursor": cursor,
            "terminated": False,
            "pending_route": None,
            "pending_verb": None,
            "loops": loops,
            "trace": trace,
        }
        await self._persist({**dict(s), **merged})
        return merged

    async def _persist(self, s: TaskState, **extra) -> None:
        plan = s.get("plan") or {}
        progress = {
            "cursor": s.get("cursor", 0),
            "plan_steps": [
                {"id": st["id"], "stage": st["stage"], "mode": st["mode"]}
                for st in plan.get("steps", [])
            ],
            "step_status": s.get("step_status", {}),
            "attempts": s.get("attempts", {}),
            "completed": s.get("completed", []),
            "loops": s.get("loops", {}),
            "review_loop_seq": s.get("review_loop_seq", 0),
            "jump_count": s.get("jump_count", 0),
            "requested_focus": s.get("requested_focus"),
            "gen": s.get("gen", 1),
            "plan_id": s.get("plan_id"),
            "plan_source": s.get("plan_source"),
            "workflow_key": s.get("workflow_key"),
            "workflow_version": s.get("workflow_version"),
            "degraded": s.get("degraded", False),
            "updated_at": now_iso(),
        }
        progress.update(extra)
        await self.db.set_task_status(s["task_id"], s.get("status", "created"), progress=progress)

    async def _finalize(self, s: TaskState) -> dict:
        live = s.get("status") or "closed"
        reason = s.get("blocked_reason")
        violations = s.get("plan_violations") or []
        if violations:
            live, reason = "blocked", "计划校验失败: " + "; ".join(violations)[:250]
        # 终态词表收敛：closed（正常走完，closed_reason 记录最后活状态）/ closed_rejected / blocked
        status = live if live in ("blocked", "closed", "closed_rejected") else "closed"
        trace = [*list(s.get("trace", [])), {"at": now_iso(), "event": f"finalize:{status}:{live}"}]
        await self.gw.publish_event(
            rk=f"ci.event.task.{status}",
            correlation_id=s["task_id"],
            data={"status": status, "terminal_from": live, "blocked_reason": reason},
        )
        log_with(
            log,
            "info",
            "case_finalize",
            task_id=s["task_id"],
            status=status,
            terminal_from=live,
            blocked_reason=(reason or "")[:200],
        )
        return {
            "terminated": True,
            "status": status,
            "blocked_reason": reason,
            "terminal_from": live,
            "trace": trace,
        }

    # ------------------------------------------------------------- 落库
    async def _store_artifacts(
        self, s: TaskState, node: dict, output: dict, status: str
    ) -> None:
        """按节点声明落库：Agent 只写 evidence，业务表归编排层。

        声明只说「这一步要落哪张表、参数从哪来」（nodes.json 的 artifacts）；
        每种 writer 具体怎么调 DB 仍然是内核能力，写在下面这个分派表里。
        """
        task_id = s["task_id"]
        ctx = self._resolve_ctx(s)
        for art in node_reg.enabled_artifacts(node, output):
            # L4 注入点 c（业务写入前）：只在确实有产物要落库时可达（空声明的步如
            # triage 不触发）——崩溃点语义是「产物一行未写，续跑重放恰好写一次」。
            _crash("before_artifacts")
            writer = art["writer"]
            args = {
                name: node_reg.resolve_artifact_arg(ref, node, ctx)
                for name, ref in (art.get("args") or {}).items()
            }
            if writer == "review":
                await self.db.save_review(
                    task_id=task_id,
                    output=output,
                    loop_seq=int(args["loop_seq"]),
                    gate=str(args["gate"]),
                )
            elif writer == "remediation":
                await self.db.save_remediation(task_id=task_id, output=output)
            elif writer == "verification":
                await self.db.save_verification(task_id=task_id, output=output)
            elif writer == "regression":
                await self.db.save_regression(task_id=task_id, output=output)
            elif writer == "ticket":
                await self.db.save_ticket(
                    task_id=task_id,
                    backend=str(output.get("backend") or cfg.ticket_backend),
                    output=output,
                )
            elif writer == "daily_report":
                metrics = output.get("metrics") or {}
                await self.db.save_daily_report(
                    day=output.get("day") or _today(),
                    report_md=output.get("report_md") or "",
                    metrics=metrics,
                    tasks=metrics.get("tasks") or [],
                )
            elif writer == "kb_write":
                # 阶段 9 把结论回写共享知识库（写权仍在编排层）
                for raw in output.get("kb_writes") or []:
                    await self.db.kb_write(
                        normalize_write({**raw, "task_id": raw.get("task_id") or task_id})
                    )
            elif writer == "task_report":
                limit = int(args.get("truncate") or 4000)
                await self.db.set_task_status(
                    task_id,
                    status,
                    task_report={
                        "report_md": (output.get("report_md") or "")[:limit],
                        "written_at": now_iso(),
                    },
                )
            else:  # 装载期已按白名单拦过，这里只防运行期换入脏世代
                counters.inc(
                    "ci_artifact_writer_unknown_total", stage=node["stage"], mode=node["mode"]
                )

    @staticmethod
    def _check_output(stage: str, mode: str, output: dict, task_id: str) -> None:
        """出参软校验：不合契约只告警（Agent 侧已经校验过，这里防的是版本漂移）。"""
        try:
            import jsonschema

            jsonschema.validate(
                instance=dict(output), schema=validate_stage_contract(stage, "output", mode)
            )
        except Exception as exc:
            counters.inc("ci_stage_output_violations_total", stage=stage, mode=mode)
            log_with(
                log,
                "warn",
                "stage_output_contract_violation",
                task_id=task_id,
                stage=stage,
                mode=mode,
                err=str(exc)[:300],
            )

    @staticmethod
    def _pin_guard(raw: dict, stage: str, mode: str, output: dict, task_id: str) -> str | None:
        """契约 pin 校验：返回阻断原因，``None`` = 放行（落后但兼容只告警）。

        「agent 删字段 → workflow 静默走错分支」的硬闸（doc 10 §3.2/§3.3），两层：

        1. **契约层**：pin 的版本到现在有没有 breaking 变更（契约文件被改）——
           ``drift`` 阻断、``minor_behind`` 只告警、没 pin 只计数（推荐但不强制）；
        2. **出参层**：拿 pin 时的字段定义查这次 output（agent 实现漂了但契约没改）——
           缺必填 / 类型不符 / 枚举越界都算 ``output_contract_drift``。

        绝不因为校验失败而回落 default 分支：回落会把「漂移」演成「走错分支」。
        """
        pin = raw.get("contract_pin") or None
        verdict = contract_ver.check_pin(pin, stage, mode)
        status = verdict["status"]
        if status in (contract_ver.PIN_UNPINNED, contract_ver.PIN_UNVERSIONED):
            counters.inc(f"ci_contract_{status}_total", stage=stage, mode=mode)
            return None
        if status == contract_ver.PIN_MINOR_BEHIND:
            counters.inc("ci_contract_minor_behind_total", stage=stage, mode=mode)
            log_with(
                log,
                "warn",
                "contract_minor_behind",
                task_id=task_id,
                stage=stage,
                mode=mode,
                pinned=verdict.get("pinned"),
                current=verdict.get("version"),
                detail=verdict.get("detail"),
            )
        elif status == contract_ver.PIN_DRIFT:
            counters.inc("ci_contract_drift_total", stage=stage, mode=mode)
            log_with(
                log,
                "error",
                "contract_drift",
                task_id=task_id,
                stage=stage,
                mode=mode,
                pinned=verdict.get("pinned"),
                current=verdict.get("version"),
                reason=verdict.get("reason"),
                detail=verdict.get("detail"),
            )
            return (
                f"{stage}:{mode} 契约漂移（output_contract_drift）：pin {verdict.get('pinned')} -> "
                f"当前 {verdict.get('version')}，{verdict.get('detail')}"
            )

        bad = contract_ver.check_output(pin, stage, mode, output or {})
        if bad:
            counters.inc("ci_contract_output_drift_total", stage=stage, mode=mode)
            log_with(
                log,
                "error",
                "stage_output_drift",
                task_id=task_id,
                stage=stage,
                mode=mode,
                pin=(pin or {}).get("version"),
                violations=bad[:5],
            )
            detail = "；".join(f"{b['field']} {b['kind']}: {b['detail']}" for b in bad[:4])
            return f"{stage}:{mode} 出参与 pin 契约不符（output_contract_drift）：{detail}"
        return None

    # ------------------------------------------------------------- 辅助
    @staticmethod
    def _progress(s: TaskState, outputs, attempts, step_status, trace) -> dict:
        return {
            "outputs": outputs,
            "attempts": attempts,
            "step_status": step_status,
            "trace": trace,
            "loops": s.get("loops", {}),
            "review_loop_seq": int(s.get("review_loop_seq", 0)),
            "jump_count": int(s.get("jump_count", 0)),
        }

    # ------------------------------------------------- 节点注册表接入
    @staticmethod
    def _nodes(s: TaskState) -> node_reg.Snapshot:
        """取这一轮 task 钉住的节点世代。

        正常路径一定命中（`_run` 开头就钉了，快照也留在进程内的历史里）。
        只有「进程重启 + 那一版已被裁掉」才会落空——这时用当前生效世代继续跑，
        比把 task 卡死好，但必须留下计数，否则排障时分不清跑的是哪一版。
        """
        want = str(s.get("nodes_version") or "")
        if not want:
            return node_reg.current()
        snap = node_reg.by_version(want)
        if snap is None:
            counters.inc("ci_nodes_pin_fallback_total", want=want)
            return node_reg.current()
        return snap

    @staticmethod
    def _dispatch_param(raw: dict, key: str, node_value: Any, default: float) -> float:
        """分派参数的三层优先级：计划显式写了 > 节点声明 > 全局默认。

        plan.parse 会把计划里没写的字段预先填成全局默认，所以「值等于默认」
        就当它没写——这时节点声明才轮得上。
        """
        plan_value = raw.get(key)
        if plan_value is not None and float(plan_value) != float(default):
            return float(plan_value)
        if node_value is not None:
            return float(node_value)
        return float(default)

    def _resolve_ctx(self, s: TaskState) -> node_reg.ResolveContext:
        """给 provider 求值用的上下文：state / 上游产物 / 证据条数 / 今天。"""
        task_id = s["task_id"]
        state: dict[str, Any] = dict(s)

        async def _evidence_count() -> int:
            return len(await self.db.evidence(task_id))

        def _latest(stage: str, mode: str | None = None) -> dict[str, Any]:
            return self._latest(s, stage, mode)

        return node_reg.ResolveContext(
            state=state,
            latest=_latest,
            evidence_count=_evidence_count,
            today=_today,
        )

    @staticmethod
    def _route_for(raw: dict, verb: str) -> dict | None:
        """取这一步的路由；返回 None 表示「计划没写这个动词的路由」（视为计划缺陷）。"""
        on = raw.get("on") or {}
        if not on:  # 没写 on：顺序执行下一步
            return {}
        if verb in on:
            return on[verb] or {}
        if "done" in on:
            return on["done"] or {}
        return None

    @staticmethod
    def _latest(s: TaskState, stage: str, mode: str | None = None) -> dict:
        """按执行顺序取某个 stage（可指定 mode）最近一次成功的输出。"""
        steps = {st["id"]: st for st in (s.get("plan") or {}).get("steps", [])}
        outputs = s.get("outputs") or {}
        for sid in reversed(s.get("completed") or []):
            st = steps.get(sid)
            if not st or st["stage"] != stage:
                continue
            if mode and st["mode"] != mode:
                continue
            out = outputs.get(sid)
            if out is not None:
                return dict(out)
        return {}

    async def _build_input(self, s: TaskState, node: dict) -> dict:
        """按节点声明拼 Agent 的 input：字段清单与兜底语义都在 nodes.json 里。

        这里不再认识 stage/mode，只提供三样东西——当前状态、上游产物、证据条数
        （见 _resolve_ctx），剩下交给 node_registry.resolve_input。
        """
        return await node_reg.resolve_input(node, self._resolve_ctx(s))

    async def drain(self) -> None:
        if self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)


#: 「任务不再推进」状态全集（app.py 断点守卫用）＝ 终态词表 ∪ 启动扫描排除表。
#: 与 _SCAN_EXCLUDE 的差别是 blocked：设断点是给未来的运行设岗，终态任务（含
#: human rejected 的 blocked）不该再收新断点，直接 409；graph_crash 的 blocked
#: 虽可被启动扫描续跑，但那是内核恢复语义，不是「任务还在推进」。
NON_ADVANCING_STATUSES: frozenset[str] = (
    frozenset(TERMINAL_STATUSES) | TaskEngine._SCAN_EXCLUDE
)


def _today() -> str:
    from iqe_orchestrator.common.dates import today_str

    return today_str()
