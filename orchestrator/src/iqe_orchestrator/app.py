"""编排层服务入口：LangGraph 引擎 + 总线网关 + Admin API + Web UI（Vue SPA 托管）。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager

import jsonschema
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from iqe_orchestrator.common import bus as bus_mod
from iqe_orchestrator.common import bus_config
from iqe_orchestrator.common import contract_versions as contract_ver
from iqe_orchestrator.common import jenkins
from iqe_orchestrator.common import llm_config as llmc
from iqe_orchestrator.common import node_registry as node_reg
from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.contracts import (
    STAGES,
    agent_input_schema,
    is_valid_mode,
    is_wire_input,
    mode_authority,
    path_matrix,
    stage_modes,
    validate_stage_contract,
)
from iqe_orchestrator.common.db import DB
from iqe_orchestrator.common.dates import now
from iqe_orchestrator.common.envelope import make_command, now_iso, ulid
from iqe_orchestrator.common.ids import (
    dispatch_id_of,
    new_dispatch_task_id,
    new_task_id,
    trigger_rand,
)
from iqe_orchestrator.common.logs import counters, log_with, setup_logging
from iqe_orchestrator.common.mock import Fixtures

from . import agents_catalog
from . import bigscreen
from . import bigscreen_hub
from . import buildinfo
from . import bus_api
from . import chat_api
from . import llm_gateway
from . import jenkins_env_api
from .common.jenkins import JenkinsError
from .common.jenkins_read import recent_builds
from .common.jenkins_url import normalize_base
from . import workflow_compile as wc
from . import llm_publish
from . import llm_probe
from .dispatch import BusGateway, UnroutableCommand
from .graph import NON_ADVANCING_STATUSES, TERMINAL_STATUSES, TaskEngine
from .inspection import (
    InspectionRunner,
    StrategyError,
    STRATEGIES,
    watch_signature,
)
from .plan import LLMPlanner, PlanResolver, PlanStore, resolve_start_cursor
from .reporting import trigger_daily
from .scan import ScanRunner, parse_scan_entry
from .scheduler import Scheduler
from .web import mount_bigscreen3d, mount_web_ui

log = logging.getLogger("orchestrator.app")

#: UI/运维面板展示夹具时用的目录（一个 Agent 一个目录，里面按场景分文件）。
AGENT_FIXTURES = (
    ("triage", "triage"),
    ("reviewer", "reviewer"),
    ("remediation", "remediation"),
    ("reproduction", "repro"),
    ("regression", "regression"),
    ("ticketing", "ticketing"),
)


def _fixture_names(folder: str) -> list[str]:
    fx = Fixtures()
    return sorted(p.stem for p in fx.path(folder).glob("*.json")) if fx.exists(folder) else []


class ScanRequest(BaseModel):
    scenario: str | None = None
    lookback: str = "24h"
    #: 统一下发型条目 [{url, build?, env_id?}]：url 硬性必填；旧字符串形状与 mock 兜底已作废（v1.5）
    pipelines: list[dict] | None = None
    wait: bool = True


class WorkflowRunRequest(BaseModel):
    """手动触发一条 workflow：从首节点或指定中间节点一路跑到末节点。

    这是「试跑」而不是新调度入口：task 照常落库，命令信封照常带 task_id，
    链路与调度器触发时完全一致。

    任务标识只有一把尺：taskid 三段式（见 common/ids.py）。手动触发没有 monitor
    下发，编排层自己造一次下发（``new_dispatch_task_id()``），再按「只回一个 job」
    生成 ``task_<ts32>_<rand16>_0`` 落 tasks 表；调用方也可以直接指定完整 taskid。
    """

    #: 调用方指定的任务唯一标识（三段式 taskid）；缺省由编排层生成
    task_id: str | None = None
    #: 起始节点：step id / stage / stage.mode；缺省从计划第一步开始
    from_step: str | None = None
    job: str | None = None
    build: int | None = None
    signal: str = "error"  # none | error
    #: 染色/夹具场景：写进 observation.context.mock_scenario
    scenario: str | None = None
    wait: bool = False
    timeout_s: float = 900.0


class InspectionPlanRequest(BaseModel):
    """建一条巡检计划：选哪些 pipeline（{url, build?, env_id?}）+ 用什么策略跑。"""

    name: str
    #: 严格新形状：只收对象，url 必填；带 build 的 watch 条目每计划恰好 1 条（校验在 normalize_plan）
    pipelines: list[dict]
    strategy: str
    params: dict | None = None
    lookback: str = "24h"
    scenario: str | None = None
    enabled: bool = True


class InspectionPlanPatch(BaseModel):
    """改计划：只改传上来的字段（启停就是把 enabled 传进来）。"""

    name: str | None = None
    pipelines: list[dict] | None = None
    strategy: str | None = None
    params: dict | None = None
    lookback: str | None = None
    scenario: str | None = None
    enabled: bool | None = None


class DailyRequest(BaseModel):
    day: str | None = None


class AgentContractBody(BaseModel):
    """面板保存的一份契约：``content`` 就是编辑器里的 JSON 对象。"""

    content: dict
    note: str | None = None


class AgentContractValidateBody(BaseModel):
    mode_key: str
    direction: str
    content: dict


class WorkflowDraftBody(BaseModel):
    nodes: list[dict]
    edges: list[dict]
    title: str | None = None


class WorkflowPublishBody(BaseModel):
    note: str | None = None
    actor: str | None = None


class InjectRequest(BaseModel):
    kind: str  # bad_command | bad_payload | duplicate_command
    stage: str = "triage"
    mode: str = "classify"
    task_id: str | None = None
    step_id: str = "x1"
    attempt: int = 1
    publish_times: int = 2


class ReviewBreakpointRequest(BaseModel):
    task_id: str
    step_id: str


class ReviewResumeRequest(BaseModel):
    """人工决定：confirm 确认 / override 覆盖（须过契约）/ reject 废弃任务。"""

    action: str
    output: dict | None = None
    actor: str
    reason: str | None = None


class TaskReplayRequest(BaseModel):
    """A4 replay 三态（doc 16 §3.2，契约 IC-D-02）：mode 显式区分，不共用参数空间。

    new_gen = 现状默认（gen+1）；from_checkpoint = 同 gen 时间旅行重放；
    golden_dataset 归 D2 未实现。暂停中任务的 replay 策略（拒绝/继承/放行）
    待拍板（doc 16 §6-2），当前一律 409 拒绝；include_pauses 仅显式入参位。
    """

    mode: str = "new_gen"
    from_checkpoint_id: str | None = None
    include_pauses: bool | None = None


class Runtime:
    def __init__(self) -> None:
        self.db: DB | None = None
        self.bus: bus_mod.Bus | None = None
        self.gw: BusGateway | None = None
        self.resolver: PlanResolver | None = None
        self.planner: LLMPlanner | None = None
        self.store: PlanStore | None = None
        self.engine: TaskEngine | None = None
        self.runner: ScanRunner | None = None
        self.inspections: InspectionRunner | None = None
        self.scheduler: Scheduler | None = None
        self.saver: AsyncPostgresSaver | None = None
        self.ckpt_pool: AsyncConnectionPool | None = None
        self.started_at = now_iso()
        #: hotreload.startup() 的结果：生效的节点配置世代摘要。
        self.nodes_config: dict[str, object] = {}

    @property
    def insp(self) -> InspectionRunner:
        """巡检路由的统一取法。

        ``inspections`` 在 startup 里才建起来，直接 ``RT.inspections.xxx()`` 有两个毛病：
        mypy 只能看到 ``InspectionRunner | None``；更早的请求会拿到 AttributeError →
        一个没头没尾的 500。这里给 503 + 一句话，前端能直接显示。
        """
        if self.inspections is None:
            raise HTTPException(status_code=503, detail="巡检执行器还没就绪（编排层正在启动）")
        return self.inspections


RT = Runtime()

#: 手动触发的 task 收口协程：持住引用，避免被 GC 提前回收（RUF006）
_BG_TASKS: set[asyncio.Task] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    from . import hotreload
    from .migrate import ensure_ready

    RT.db = await DB.create()
    await RT.db.init_schema()
    await ensure_ready(RT.db)
    # 节点配置世代：库里 published 的那一版换掉镜像内基线（PG 不可用则退回基线并标 degraded）。
    RT.nodes_config = await hotreload.startup(RT.db)
    # LLM 配置世代：库里有就换上指针，没有就空着（agent 沿用环境变量，推送是增益不是依赖）。
    await llm_publish.startup(RT.db)
    await bus_mod.wait_ready(timeout=90)
    RT.bus = await bus_mod.connect(declare=True, prefetch=cfg.orch_prefetch)
    RT.gw = BusGateway(RT.bus, RT.db)
    await RT.gw.start()
    RT.resolver = PlanResolver()
    n = RT.resolver.load_registry()
    for wf in RT.resolver.workflows.values():
        await RT.db.upsert_workflow(
            key=wf.key,
            title=wf.title,
            enabled=wf.enabled,
            priority=wf.priority,
            match=wf.match,
            steps=wf.steps,
            source="file",
            version=wf.version,
        )
    await RT.db.prune_workflows(sorted(RT.resolver.workflows))
    RT.planner = LLMPlanner()
    RT.store = PlanStore()
    RT.ckpt_pool = AsyncConnectionPool(
        conninfo=cfg.pg_dsn,
        min_size=1,
        max_size=6,
        open=False,
        name="langgraph-checkpoint",
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await RT.ckpt_pool.open(wait=True, timeout=30)
    RT.saver = AsyncPostgresSaver(RT.ckpt_pool)
    await RT.saver.setup()
    RT.engine = TaskEngine(RT.db, RT.gw, RT.resolver, RT.planner, RT.store, RT.saver)
    # A3 启动恢复扫描（设计稿 §5.2）：默认关闭；开启时续跑有 checkpoint 的非终态 task
    if cfg.resume_on_start:
        await RT.engine.resume_incomplete()
    RT.runner = ScanRunner(RT.db, RT.gw, RT.engine)
    RT.inspections = InspectionRunner(RT.db, RT.runner)
    RT.scheduler = Scheduler(RT.runner, RT.db, RT.inspections)
    await RT.scheduler.start()
    # 大屏冷启动：库里还挂在 ``dispatched`` 的 step 就是「此刻正在跑」的活。不灌这一份，
    # 重启后办公室要等到下一个事件才亮灯，而画面上一秒前还亮着——看起来像丢了数据。
    try:
        async with RT.db.pool.acquire() as conn:
            # task_id 一起带上：大屏的帧要标「这一跳属于哪个 task」，而 task 只在编排层
            # 落库时生成、信封里没有，所以只能从 tasks 表 join 出来（004 迁移后 tasks.task_id 可空，
            # legacy 行给 null，前端显示「未归属」而不是拿 task 号顶替）。
            rows = await conn.fetch(
                "select r.stage, r.mode, r.task_id, r.started_at, s.task_id"
                " from stage_runs r left join tasks s on s.task_id = r.task_id"
                " where r.status = 'dispatched'"
            )
        bigscreen_hub.HUB.prime_processing([dict(r) for r in rows])
    except Exception:
        log.warning("bigscreen_prime_failed", exc_info=True)
    RT.ready = True  # /readyz 的门闩：k8s readinessProbe 打的就是 /readyz
    log_with(
        log,
        "info",
        "orchestrator_ready",
        workflows=n,
        plan_mode=cfg.plan_mode,
        pg=cfg.pg_dsn.split("@")[-1],
        amqp=cfg.amqp_url.split("@")[-1],
        mq_mgmt=cfg.mq_mgmt_url,
    )
    # 大屏「不同机器看到的队列数不一样」的第一嫌疑就是管理口指到了另一个 broker：
    # 环境里有三个 RabbitMQ（本机 dev 容器 / 集群 allinone 内嵌 / 第三方旁路 port-forward），
    # 而 15672 恰好是 port-forward 最爱占的端口。启动时自证一次，比事后翻聊天记录猜便宜得多。
    await _mq_mgmt_selfcheck()
    yield
    await RT.scheduler.stop_all()
    await bigscreen_hub.HUB.stop()
    await RT.engine.drain()
    await RT.gw.stop()
    await RT.bus.close()
    await RT.ckpt_pool.close()
    await RT.db.close()


app = FastAPI(
    title="CI Triage Orchestrator",
    # version 来自仓库根的 VERSION（镜像里则由 build_info.json / 环境变量指认）：
    # /openapi.json 的 info.version 与设置页「关于」读的是同一个数，不是另写死的字符串。
    version=buildinfo.version(),
    lifespan=lifespan,
)

# Event Bus 配置页（GET /api/bus/topology · PUT /api/bus/agents/{stage} …）单独一个模块，
# 它要读 RabbitMQ 管理 API，与主编排链路互不相干。见 bus_api.py 头部说明。
app.include_router(bus_api.router)
# Jenkins 环境 CRUD + 连通性测试（巡检三层的第一层），见 jenkins_env_api.py。
app.include_router(jenkins_env_api.router)
# 大屏实时通道 ``WS /ws/bigscreen`` + 一次性快照 ``GET /api/bigscreen/snapshot``（2D/3D 共用）。
# 同样必须排在 ``mount_web_ui`` 之前：静态托管带 SPA 回落，会把没注册的路径当前端路由回 HTML。
app.include_router(bigscreen.router)
# 自然语言入口 ``POST /api/chat``（事件流）与 ``GET /api/chat/health``：转发到助手服务，
# 凭据只在服务端注入。没配助手时这两个路由也在，只是明确回答「未启用」，
# 让聊天页能退回本地演练而不是挂着转圈。见 chat_api.py 头部说明。
app.include_router(chat_api.router)
# LLM 模型网关：把已发布的那一代配置变成可直接当 provider 用的 OpenAI 兼容端点
app.include_router(llm_gateway.router)


# --------------------------------------------------------------------------- 健康
@app.get("/healthz")
async def healthz():
    return {
        "status": "ok",
        "svc": "orchestrator",
        "started_at": RT.started_at,
        "plan_mode": cfg.plan_mode,
        "scheduler_enabled": cfg.scheduler_enabled,
    }


@app.get("/readyz")
async def readyz():
    """readiness：队列声明完成、DB 迁移完成、网关与计划层就位才算 ready。

    k8s 的 readinessProbe 与 tools/run_local.sh 都依赖这个端点；缺它会让
    Deployment 永远不 Ready（历史坑：app.py 早先只有 /healthz）。
    """
    wired = (
        bool(getattr(RT, "ready", False))
        and bool(getattr(RT, "engine", None))
        and bool(getattr(RT, "gw", None))
        and bool(getattr(RT, "bus", None))
    )
    if not wired:
        return JSONResponse(status_code=503, content={"status": "starting", "svc": "orchestrator"})
    return {
        "status": "ready",
        "svc": "orchestrator",
        "workflows": await RT.db.count_workflows(),
        "plan_mode": cfg.plan_mode,
        # 生效的节点配置世代（doc 09 §6.1）：degraded_config=true 说明跑的是镜像基线，不是库里的版本。
        "nodes_version": RT.nodes_config.get("nodes_version"),
        "degraded_config": bool(RT.nodes_config.get("degraded_config")),
    }


@app.get("/metrics")
async def metrics():
    body = counters.render()
    waiting, oldest = 0, 0.0
    if RT.db is not None:
        try:
            waiting, oldest = await RT.db.pause_waiting_stats()
        except Exception:
            # 指标端点不可用不该拖垮 DB 查询失败：降级成 0，其余计数照常暴露。
            log_with(log, "warning", "metrics_pause_stats_failed")
    body += (
        f"review_pauses_waiting {waiting}\n"
        f"review_pauses_oldest_waiting_seconds {oldest:.3f}\n"
    )
    return PlainTextResponse(body, media_type="text/plain")


# --------------------------------------------------------------------------- 扫描 / 日报
@app.post("/api/scan")
async def api_scan(req: ScanRequest):
    # v1.5 统一形状：条目必填且必须能解析成 {url, build:null, env_id?}，没有 mock 兜底
    if not req.pipelines:
        raise HTTPException(
            status_code=422,
            detail='pipelines 必填：[{"url": "http://…/", "env_id"?}]，url 硬性必填（v1.5 起无兜底扫描）',
        )
    try:
        entries = [parse_scan_entry(p) for p in req.pipelines]
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    res = await RT.runner.run_scan(
        scenario=req.scenario,
        lookback=req.lookback,
        pipelines=entries,
        wait_tasks=req.wait,
    )
    return res


@app.get("/api/scans")
async def api_scans(limit: int = 30):
    return {"items": await RT.db.list_scans(limit)}


# --------------------------------------------------------------------------- 巡检计划（到点把 JSON 任务推给 Monitor）
def _plan_public(plan: dict) -> dict:
    """计划出到 UI 的形状，外加一句人话说明「按这个策略下一次什么时候跑」。"""
    strategy = plan.get("strategy") or ""
    params = plan.get("params") or {}
    tzname = params.get("tz") or cfg.report_tz
    if strategy == "once":
        text = "跑一轮就停（不会自动再跑）"
    elif strategy == "at":
        text = f"只在 {params.get('at')} 跑一轮（{tzname}）"
    elif strategy == "interval":
        secs = int(params.get("interval_s") or 0)
        mins, hrs = secs // 60, secs // 3600
        unit = (
            f"{hrs} 小时"
            if hrs >= 1 and secs % 3600 == 0
            else (f"{mins} 分钟" if mins >= 1 else f"{secs} 秒")
        )
        text = f"每 {unit}一轮"
    elif strategy == "daily":
        text = f"每天 {params.get('daily_at')}（{tzname}）"
    elif strategy == "cron":
        text = f"cron {params.get('cron')}（{tzname}）"
    else:
        text = strategy
    return {
        "plan_id": plan["plan_id"],
        "name": plan["name"],
        "pipelines": plan.get("pipelines") or [],
        # watch 计划（条目带 build）+ 进行中的会话摘要：列表徽章「盯 #2312 · 第 5 轮」吃这个
        "watched": watch_signature(plan.get("pipelines")) is not None,
        "watch_state": plan.get("watch_state") or None,
        "strategy": strategy,
        "params": params,
        "strategy_text": text,
        "lookback": plan["lookback"],
        "scenario": plan.get("scenario"),
        "enabled": bool(plan["enabled"]),
        "next_run_at": plan.get("next_run_at"),
        "last_run_at": plan.get("last_run_at"),
        "last_scan_id": plan.get("last_scan_id"),
        "last_error": plan.get("last_error"),
        "run_count": int(plan.get("run_count") or 0),
        "created_at": plan.get("created_at"),
    }


@app.get("/api/inspections")
async def api_inspections(limit: int = 50):
    """巡检计划列表。Jenkins 的可达性走 /api/jenkins/status，这里不顺手查（列表要便宜）。"""
    plans = await RT.insp.list_plans(limit)
    return {
        "items": [_plan_public(p) for p in plans],
        "strategies": list(STRATEGIES),
        "inspection_tick_s": cfg.inspection_tick_s,
        "scheduler_enabled": cfg.scheduler_enabled,
    }


@app.post("/api/inspections", status_code=201)
async def api_inspection_create(req: InspectionPlanRequest):
    try:
        plan = await RT.insp.create_plan(
            name=req.name,
            pipelines=req.pipelines,
            strategy=req.strategy,
            params=req.params,
            lookback=req.lookback,
            scenario=req.scenario,
            enabled=req.enabled,
        )
    except StrategyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    log_with(
        log,
        "info",
        "inspection_plan_created",
        plan_id=plan["plan_id"],
        plan_name=plan["name"],
        strategy=plan["strategy"],
        pipelines=len(plan.get("pipelines") or []),
    )
    return _plan_public(plan)


@app.put("/api/inspections/{plan_id}")
async def api_inspection_update(plan_id: str, req: InspectionPlanPatch):
    fields = {k: v for k, v in req.model_dump().items() if k in req.model_fields_set}
    if not fields:
        raise HTTPException(status_code=422, detail="没有任何要改的字段")
    try:
        plan = await RT.insp.update_plan(plan_id, **fields)
    except StrategyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if plan is None:
        raise HTTPException(status_code=404, detail=f"没有这条巡检计划：{plan_id}")
    return _plan_public(plan)


@app.delete("/api/inspections/{plan_id}")
async def api_inspection_delete(plan_id: str):
    if not await RT.insp.delete_plan(plan_id):
        raise HTTPException(status_code=404, detail=f"没有这条巡检计划：{plan_id}")
    log_with(log, "info", "inspection_plan_deleted", plan_id=plan_id)
    return {"deleted": plan_id}


@app.post("/api/inspections/{plan_id}/run")
async def api_inspection_run(plan_id: str, wait: bool = False):
    """立即执行一条计划（人工触发）。它不挪计划自己的下次时刻——按点跑的是策略，不是这个按钮。"""
    plan = await RT.insp.get_plan(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"没有这条巡检计划：{plan_id}")
    try:
        res = await RT.insp.run_plan(plan, fire_reason="manual", reschedule=False, wait=wait)
    except StrategyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return res


@app.get("/api/inspections/{plan_id}/execs")
async def api_inspection_execs(plan_id: str, limit: int = 20):
    return {"items": await RT.db.list_inspection_execs(plan_id, limit)}


@app.get("/api/inspection-executions")
async def api_inspection_execs_all(limit: int = 30):
    """跨计划的巡检执行台账（巡检页下面的「最近执行」用）。"""
    return {"items": await RT.db.list_inspection_execs(None, limit)}


# --------------------------------------------------------------------------- Jenkins（巡检的对象）
@app.get("/api/jenkins/status")
async def api_jenkins_status():
    """Jenkins 到底配了没、连得上没。读不到就说读不到，不拿夹具冒充。"""
    return await jenkins.status()


@app.get("/api/scenarios")
async def api_scenarios():
    fx = Fixtures()
    names = (
        sorted(p.stem for p in fx.path("ci_feed").glob("*.json")) if fx.exists("ci_feed") else []
    )
    return {
        "feed_scenarios": names,
        "agent_scenarios": {stage: _fixture_names(folder) for stage, folder in AGENT_FIXTURES},
        "plans": _fixture_names("plans"),
        "note": "source_unavailable 场景故意没有夹具文件，用于验证 Monitor 的 blocked 路径",
    }


@app.post("/api/report/daily")
async def api_daily(req: DailyRequest):
    return await trigger_daily(RT.gw, RT.db, day=req.day)


@app.get("/api/daily-report")
async def api_daily_get(day: str | None = None):
    from iqe_orchestrator.common.dates import today_str

    day = day or today_str()  # 缺省取 REPORT_TZ 下的今天
    row = await RT.db.get_daily_report(day)
    if not row:
        raise HTTPException(404, f"没有 {day} 的日报")
    return row


# --------------------------------------------------------------------------- 下发（dispatch）/ 触发反查
@app.get("/api/dispatches")
async def api_dispatches(limit: int = 50):
    """一次「下发给 monitor 的触发」的聚合台账（旧 pipeline 级 task 由这里承接）。

    下发 id 本身不占 tasks 行，聚合来自它派生出的 task：``trigger_rand``（16 位随机段）、
    ``dispatch_task_id``、``task_count``、``closed_count``、``first_at``、``last_at``。
    """
    items = await RT.db.list_dispatches(limit)
    return {"items": items, "count": len(items)}


@app.get("/api/trigger/{rand16}")
async def api_trigger_rand(rand16: str):
    """「只记得 taskid 最后 16 位」时的反查：回到当时触发的下发 id 与它派生的 task。

    SQL 侧走表达式索引 ``idx_tasks_trigger on tasks ((split_part(task_id, '_', 3)))``。
    """
    if not re.fullmatch(r"[0-9a-f]{16}", rand16 or ""):
        raise HTTPException(422, "rand16 需要 16 位十六进制小写")
    rows = await RT.db.find_by_trigger_rand(rand16)
    if not rows:
        raise HTTPException(404, "trigger_rand_not_found")
    return {
        "trigger_rand": rand16,
        "dispatch_task_id": dispatch_id_of(rows[0]["task_id"]),
        "task_count": len(rows),
        "items": rows,
    }


@app.get("/api/scans/{scan_id}")
async def api_scan_detail(scan_id: str):
    """一次巡检批次：scans 行 + 它的 dispatch_task_ids + 这批 dispatch 派生出的 task。

    dispatch 段的权威来源是 tasks 表（下发不占行）；scans.dispatch_task_ids 是 007 之后
    补的列，有值就一并给出，便于对账。
    """
    async with RT.db.pool.acquire() as conn:
        row = await conn.fetchrow("select * from scans where scan_id=$1", scan_id)
        derived = [
            dict(r)
            for r in await conn.fetch(
                "select distinct dispatch_task_id from tasks where scan_id=$1"
                " and dispatch_task_id is not null order by dispatch_task_id",
                scan_id,
            )
        ]
    if row is None:
        raise HTTPException(404, "scan_not_found")
    scan = dict(row)
    stored = [str(x) for x in (scan.get("dispatch_task_ids") or [])]
    tasks = await RT.db.list_tasks(scan_id=scan_id, limit=200)
    for t in tasks:
        t["progress"] = t.get("progress") or {}
    dispatch_ids = stored or [d["dispatch_task_id"] for d in derived]
    return {
        "scan": scan,
        "dispatch_task_ids": dispatch_ids,
        "trigger_rands": [trigger_rand(d) for d in dispatch_ids],
        "tasks": tasks,
        "count": len(tasks),
    }


@app.get("/api/jenkins/pipelines")
async def api_jenkins_pipelines(limit: int = 300, env_id: str | None = None):
    """从 Jenkins 拉 pipeline（job）清单供前端选择：folders 展开两层。

    带 ``env_id`` 时用该 Jenkins 环境的库内凭据（见 jenkins_env_api）；不带时
    保持旧行为——凭据只来自环境变量（JENKINS_URL/JENKINS_USER/JENKINS_TOKEN），
    未配置返回 configured=false，老前端不受影响。手填 URL 与拉取列表共用
    POST /api/scan 的 pipelines 参数，走同一编排逻辑。
    """
    import os

    if env_id:
        env = await RT.db.jenkins_env_get(env_id)
        if env is None:
            raise HTTPException(404, f"没有这个 Jenkins 环境：{env_id}")
        try:
            items = await asyncio.to_thread(
                jenkins_env_api.fetch_job_tree,
                env["base_url"],
                env.get("username") or "",
                env.get("token") or "",
            )
        except jenkins_env_api.JenkinsEnvFetchError as exc:
            return {"configured": True, "env_id": env_id, "items": [], "error": str(exc)}
        items = items[: max(1, min(int(limit), 300))]
        return {"configured": True, "env_id": env_id, "items": items, "count": len(items)}

    base = (os.environ.get("JENKINS_URL") or "").rstrip("/")
    user, token = os.environ.get("JENKINS_USER") or "", os.environ.get("JENKINS_TOKEN") or ""
    if not base:
        return {
            "configured": False,
            "message": "未配置 JENKINS_URL/JENKINS_USER/JENKINS_TOKEN，请直接手填 pipeline URL",
            "items": [],
        }

    def _fetch() -> list[dict]:
        import requests

        resp = requests.get(
            f"{base}/api/json",
            params={"tree": "jobs[name,url,color,jobs[name,url,color]]"},
            auth=(user, token) if user else None,
            timeout=10,
        )
        resp.raise_for_status()
        items: list[dict] = []
        for job in resp.json().get("jobs") or []:
            if job.get("jobs"):  # folder：子 job 以 Jenkins 路径名展开一层
                for sub in job["jobs"] or []:
                    items.append(
                        {
                            "name": f"{job['name']}/{sub['name']}",
                            "url": sub.get("url"),
                            "color": sub.get("color"),
                        }
                    )
            else:
                items.append({"name": job["name"], "url": job.get("url"), "color": job.get("color")})
        return items

    try:
        items = await asyncio.to_thread(_fetch)
    except Exception as exc:
        return {"configured": True, "items": [], "error": f"拉取 Jenkins job 树失败: {exc}"}
    items = items[: max(1, min(int(limit), 300))]
    return {"configured": True, "items": items, "count": len(items)}


@app.get("/api/jenkins/builds")
async def api_jenkins_builds(url: str, env_id: str | None = None, limit: int = 50):
    """triager「刷新构建号」：按用户手填的 job 地址拉最近构建，倒序返回。

    地址是用户手填的，坏地址不抛 4xx：返回 ``ok=false`` + 人话 error，
    前端展示提示、仍允许直接手填构建号（没拉到数据允许输入）。
    凭据：带 env_id 用库内环境凭据；不带用 JENKINS_USER/JENKINS_TOKEN（空=匿名）。
    """
    try:
        base = normalize_base(url)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "builds": []}
    creds: dict | None
    if env_id:
        env = await RT.db.jenkins_env_get(env_id)
        if env is None:
            raise HTTPException(404, f"没有这个 Jenkins 环境：{env_id}")
        creds = {"username": env.get("username") or "", "token": env.get("token") or ""}
    else:
        import os

        user, token = os.environ.get("JENKINS_USER") or "", os.environ.get("JENKINS_TOKEN") or ""
        creds = {"username": user, "token": token} if (user or token) else None
    try:
        builds = await recent_builds(base, creds, limit=limit)
    except JenkinsError as exc:
        return {"ok": False, "url": base, "error": exc.detail, "builds": []}
    return {"ok": True, "url": base, "builds": builds}


@app.get("/api/tasks")
async def api_tasks(
    status: str | None = None,
    signal: str | None = None,
    plan_source: str | None = None,
    scan_id: str | None = None,
    dispatch_task_id: str | None = None,
    limit: int = 100,
):
    """唯一 task 台账：库里 tasks 表只有 job 级这一级，一行就是一条任务。

    按下发对账用 ``dispatch_task_id=task_<ts32>_<rand16>``；按批次对账用 ``scan_id``。
    """
    items = await RT.db.list_tasks(
        status=status,
        signal=signal,
        plan_source=plan_source,
        scan_id=scan_id,
        dispatch_task_id=dispatch_task_id,
        limit=limit,
    )
    for c in items:
        c["progress"] = c.get("progress") or {}
    return {"items": items, "count": len(items)}


@app.get("/api/tasks/{task_id}")
async def api_task(task_id: str):
    """单条 task：行 + progress + trace（不再挂二级清单——只有一把 taskid）。"""
    task = await RT.db.get_task(task_id)
    if not task:
        raise HTTPException(404, "task_not_found")
    task["progress"] = task.get("progress") or {}
    plan = await RT.db.get_plan(task_id)
    trace = await RT.db.trace(task_id)
    ev = await RT.db.evidence(task_id)
    return {
        "task": task,
        "dispatch_task_id": task.get("dispatch_task_id"),
        "trigger_rand": trigger_rand(task_id),
        "plan": plan,
        "trace": trace,
        "evidence": ev,
    }


@app.get("/api/tasks/{task_id}/trace")
async def api_task_trace(task_id: str):
    if not await RT.db.get_task(task_id):
        raise HTTPException(404, "task_not_found")
    return {"items": await RT.db.trace(task_id)}


@app.get("/api/tasks/{task_id}/plan")
async def api_task_plan(task_id: str):
    row = await RT.db.get_plan(task_id)
    if not row:
        raise HTTPException(404, "plan_not_found")
    return row


@app.get("/api/tasks/{task_id}/plan.yaml", response_class=PlainTextResponse)
async def api_task_plan_yaml(task_id: str):
    row = await RT.db.get_plan(task_id)
    if not row:
        raise HTTPException(404, "plan_not_found")
    text = RT.store.read(task_id, row["plan_id"])
    if text is None:
        raise HTTPException(404, "plan_file_missing")
    return PlainTextResponse(text, media_type="application/yaml")


@app.post("/api/tasks/{task_id}/replay")
async def api_task_replay(task_id: str, req: TaskReplayRequest | None = None):
    """A4 三态 replay（doc 16 §3.2）。不带 body 的老调用方 = mode=new_gen，行为零变化。

    暂停中任务（waiting_review）默认放行（2026-12-10 拍板，doc 16 §6-2）：
    mode=new_gen 直通换代，旧 gen 的等待中暂停一并作废（pause 行走终态 done +
    作废决定落库，堵住 replay 后跨 gen claim/resume 注入）；
    mode=from_checkpoint 仍 409——同 gen 续跑会与在途 interrupt 抢状态，须先裁决。
    """
    body = req or TaskReplayRequest()
    if body.mode not in ("new_gen", "from_checkpoint", "golden_dataset"):
        raise HTTPException(422, "mode 须为 new_gen / from_checkpoint / golden_dataset")
    if body.mode == "golden_dataset":
        raise HTTPException(422, "golden_dataset 归 D2 批量评测，未实现（契约 IC-D-02）")
    if body.mode == "from_checkpoint":
        if not (body.from_checkpoint_id or "").strip():
            raise HTTPException(422, "mode=from_checkpoint 必须携带 from_checkpoint_id")
    else:
        if body.from_checkpoint_id:
            raise HTTPException(422, "from_checkpoint_id 仅在 mode=from_checkpoint 时有效")
    task = await RT.db.get_task(task_id) if RT.db is not None else None
    if not task:
        raise HTTPException(404, "task_not_found")
    db = RT.db
    if db is None:  # 不可达（db 缺席时上面已 404），仅供类型收窄
        raise HTTPException(503, "review_not_ready")
    if task.get("status") == "waiting_review":
        if body.mode != "new_gen":
            raise HTTPException(
                409,
                "paused_task_replay: 暂停中任务仅放行 mode=new_gen（换代作废旧暂停）；"
                "from_checkpoint 与在途 interrupt 冲突，请先裁决（doc 16 §6-2）",
            )
        # 放行副作用：作废旧 gen 等待中的暂停。claim+finish 走原子状态机，
        # 并发裁决天然互斥；决定落库不可改，审计可见。
        for p in await db.list_pauses_by_task(task_id):
            if p.get("status") == "waiting":
                claimed = await db.claim_pause(
                    p["pause_id"],
                    {
                        "action": "abandoned_by_replay",
                        "actor": "system",
                        "reason": "replay 放行换代，旧 gen 暂停作废",
                    },
                )
                if claimed:
                    await db.finish_pause(p["pause_id"])
            elif (
                # F4 收敛：作废链路 claim→finish 之间崩溃会残留 resuming +
                # abandoned_by_replay 行，下次 replay 补收尾（不改已落库 decision）。
                p.get("status") == "resuming"
                and (p.get("decision") or {}).get("action") == "abandoned_by_replay"
            ):
                await db.finish_pause(p["pause_id"])
    if body.mode == "from_checkpoint":
        res = await RT.engine.replay_from_checkpoint(
            task_id, body.from_checkpoint_id or "", include_pauses=body.include_pauses
        )
        if not res.get("ok"):
            reason = res.get("reason", "replay_failed")
            raise HTTPException(404 if reason == "checkpoint_not_found" else 409, reason)
        await asyncio.sleep(0.2)
        await RT.engine.drain()
        return res
    res = await RT.engine.replay_task(task_id)
    if not res.get("ok"):
        raise HTTPException(404, res.get("reason", "replay_failed"))
    await asyncio.sleep(0.2)
    await RT.engine.drain()
    return res


@app.get("/api/tasks/{task_id}/evidence")
async def api_task_evidence(task_id: str):
    return {"items": await RT.db.evidence(task_id)}


# --------------------------------------------------------------------------- 评审暂停
# 设计与状态码矩阵见 app.md「评审暂停 API」节（设计稿 §6/§7）。


def _review_ready() -> tuple[DB, TaskEngine]:
    if RT.db is None or RT.engine is None:
        # detail 一律用稳定错误码（中英展示由前端 i18n 按 code 映射，app 不背文案）
        raise HTTPException(503, "review_not_ready")
    return RT.db, RT.engine


@app.post("/api/review-breakpoints", status_code=201)
async def api_add_review_breakpoint(req: ReviewBreakpointRequest):
    db, _ = _review_ready()
    task = await db.get_task(req.task_id)
    if not task:
        raise HTTPException(404, "task_not_found")
    # 真终态守卫（终态词表 ∪ 扫描排除表）：blocked 属于终态（human rejected 等
    # 业务终态不该再收新断点），只看 _SCAN_EXCLUDE 会漏掉它。
    if (task.get("status") or "") in NON_ADVANCING_STATUSES:
        raise HTTPException(409, {"code": "task_not_advancing", "status": task["status"]})
    progress = task.get("progress") or {}
    if req.step_id not in {st["id"] for st in progress.get("plan_steps", [])}:
        raise HTTPException(422, "step_not_in_plan")
    if req.step_id in (progress.get("completed") or []):
        raise HTTPException(409, "step_already_completed")
    await db.add_breakpoint(req.task_id, req.step_id)
    return {"ok": True, "task_id": req.task_id, "step_id": req.step_id}


@app.get("/api/review-breakpoints")
async def api_list_review_breakpoints(task_id: str | None = None):
    db, _ = _review_ready()
    return {"items": await db.list_breakpoints(task_id)}


@app.delete("/api/review-breakpoints/{task_id}/{step_id}")
async def api_delete_review_breakpoint(task_id: str, step_id: str):
    db, _ = _review_ready()
    # 软删留痕（N5，migrations/009）：manual 与流程命中拆（reason=hit）区分审计
    if not await db.delete_breakpoint(task_id, step_id, reason="manual"):
        raise HTTPException(404, "breakpoint_not_found")
    return {"ok": True}


@app.get("/api/review-pauses")
async def api_list_review_pauses(status: str | None = None, limit: int = 50):
    db, _ = _review_ready()
    # limit 夹取 [1,500]：负数/0 会让 SQL LIMIT 行为未定义（负数在 PG 里是「不限」，
    # 等于全表泄漏），超大值拖垮台账查询；与 /api/tasks/{id}/checkpoints 同范式。
    return {"items": await db.list_pauses(status=status, limit=max(min(limit, 500), 1))}


@app.post("/api/review-pauses/{pause_id}/resume", status_code=202)
async def api_resume_review(pause_id: str, req: ReviewResumeRequest):
    db, engine = _review_ready()
    pause = await db.get_pause(pause_id)
    if not pause:
        raise HTTPException(404, "pause_not_found")
    if req.action not in ("confirm", "override", "reject") or not req.actor.strip():
        raise HTTPException(422, "invalid_resume_request")
    if req.action == "reject" and req.output is not None:
        raise HTTPException(422, "reject_no_output")
    if req.action == "override":
        if not req.output:
            raise HTTPException(422, "override_requires_output")
        stage, _, mode = pause["mode"].partition(":")
        try:
            # 硬校验：_check_output 是软校验只告警，API 门口必须真拦（422）
            jsonschema.validate(
                instance=dict(req.output),
                schema=validate_stage_contract(stage, "output", mode),
            )
        except jsonschema.ValidationError as exc:
            raise HTTPException(
                422, f"output_schema_violation: {exc.message[:200]}"
            ) from exc
    decision: dict = {"action": req.action, "actor": req.actor, "reason": req.reason}
    if req.action == "override":
        decision["output"] = req.output
    if pause["status"] == "resuming":
        # 幂等重投递（设计稿 §6.3）：claim 后投递中断/崩溃，同 decision 重试
        # 用已落库 decision 续跑；不同 decision 409（不可变）。
        if decision != (pause.get("decision") or {}):
            raise HTTPException(409, "decision_immutable")
        task = await db.get_task(pause["task_id"])
        current_gen = int((task.get("progress") or {}).get("gen", 1)) if task else 0
        # F4 收敛：claim 后任务已换代（replay 开新 gen）或走到终态，这个 pause
        # 永远等不到 waiting_review——同 decision 重试直接收尾为 done（台账闭合），
        # 不再 409 永久卡死；decision 原样保留可审计。
        if (
            task is None
            or pause.get("gen") != current_gen
            or task.get("status") in TERMINAL_STATUSES
        ):
            await db.finish_pause(pause_id)
            return {"status": "done", "pause_id": pause_id}
        if task.get("status") != "waiting_review":
            raise HTTPException(409, "task_not_waiting_review")
        try:
            await engine.resume_review(pause["task_id"], pause["decision"])
        except RuntimeError as exc:
            raise HTTPException(409 if str(exc) == "busy" else 404, str(exc)) from exc
        return {"status": "resuming", "pause_id": pause_id}
    task = await db.get_task(pause["task_id"])
    if not task or task.get("status") != "waiting_review":
        raise HTTPException(409, "task_not_waiting_review")
    if not await db.claim_pause(pause_id, decision):
        raise HTTPException(409, {"code": "pause_not_waiting", "status": pause["status"]})
    try:
        await engine.resume_review(pause["task_id"], decision)
    except RuntimeError as exc:
        raise HTTPException(409 if str(exc) == "busy" else 404, str(exc)) from exc
    counters.inc("review_pauses_decisions_total", action=req.action)
    return {"status": "resuming", "pause_id": pause_id}


@app.get("/api/review-pauses/counts")
async def api_review_pause_counts():
    """按 task 聚合暂停台账（waiting/done/latest）：任务下拉「暂停×N」徽标数据源。

    必须注册在 /api/review-pauses/{pause_id} 之前——FastAPI 按注册序匹配，
    落在后面 "counts" 会被当 pause_id 吞掉。
    """
    return {"items": await RT.db.pause_counts_by_task()}


@app.get("/api/review-pauses/stats")
async def api_review_pause_stats():
    """效能口径（doc 16 §5.3），供检查点页副标题行内联展示。

    - latency：已裁决暂停的响应时延 P50/P90（排除 replay 作废行，见 db.pause_decided_lags）
    - recovery：resume_incomplete 每次启动扫描落一行（migrations/011），SUM 全表持久累计
    - hit_rate：命中率 = 实际暂停（review_pauses 行数）÷ 设岗次数（review_breakpoints 全表，
      N5 软删审计后可回溯，见 db.breakpoint_hit_stats）；仅 API 一次性断点，声明式岗哨不计入
    """
    bs = await RT.db.breakpoint_hit_stats() if RT.db is not None else None
    lags = sorted(await RT.db.pause_decided_lags()) if RT.db is not None else []
    rec = (
        await RT.db.recovery_scan_totals()
        if RT.db is not None
        else {"scanned": 0, "resumed": 0}
    )

    def _pct(vals: list[float], q: float) -> float | None:
        if not vals:
            return None
        idx = min(len(vals) - 1, round(q * (len(vals) - 1)))
        return round(vals[idx], 1)

    scanned = rec["scanned"]
    resumed = rec["resumed"]
    return {
        "hit_rate": round(bs["hits"] / bs["placed"], 4) if bs and bs["placed"] else None,
        # 分子/分母原样下发：前端 hover 口径气泡展示真实命中/设岗数，不必再查台账
        "hit_rate_factors": ({"placed": bs["placed"], "hits": bs["hits"]} if bs else None),
        "latency_seconds": {
            "p50": _pct(lags, 0.5),
            "p90": _pct(lags, 0.9),
            "samples": len(lags),
        },
        "recovery": {
            "scanned": scanned,
            "resumed": resumed,
            "success_rate": round(resumed / scanned, 4) if scanned else None,
        },
    }


# ------------------------------------------------------- checkpoint 标准 API（观测面）
# doc 16 §3.2：以 LangGraph 原语为准（get_state_history / get_state / checkpoint_id），
# 不自造 second source of truth——快照链从 checkpointer 读，业务表只做索引与审计。
# 契约冻结：thread_id = task_id#gen，pause_id = task_id#gen:step_id:attempt；
# checkpoint_id 由 checkpointer 生成，业务侧只存引用。


def _ckpt_ready() -> tuple[DB, TaskEngine]:
    if RT.db is None or RT.engine is None:
        raise HTTPException(503, "编排层未就绪（checkpoint 观测面依赖 engine/checkpointer）")
    return RT.db, RT.engine


def _jsonable(x: object) -> object:
    """checkpoint 值经 serde 往返可能带非 JSON 对象，统一 default=str 兜底。"""
    try:
        return json.loads(json.dumps(x, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return str(x)


def _cfg_of(config: dict | RunnableConfig | None) -> dict:
    return (config or {}).get("configurable") or {}


def _snapshot_to_dict(snap: object, thread_id: str) -> dict:
    """StateSnapshot → 可 JSON 化的快照字典（A1/A2 同形状）。

    字段语义见官方 checkpointers 文档：values=状态通道、next=待执行节点、
    metadata={source,writes,step}、tasks[].interrupts=待裁决 interrupt。
    """
    tasks = []
    for t in snap.tasks or ():  # type: ignore[attr-defined]
        tasks.append(
            {
                "id": t.id,
                "name": t.name,
                "error": t.error,
                "interrupts": [
                    {"id": getattr(iv, "id", None), "value": _jsonable(iv.value)}
                    for iv in (t.interrupts or ())
                ],
            }
        )
    return {
        "checkpoint_id": _cfg_of(snap.config).get("checkpoint_id"),  # type: ignore[attr-defined]
        "thread_id": thread_id,
        "parent_checkpoint_id": _cfg_of(snap.parent_config).get("checkpoint_id"),  # type: ignore[attr-defined]
        "next": list(snap.next or ()),  # type: ignore[attr-defined]
        "metadata": _jsonable(snap.metadata),  # type: ignore[attr-defined]
        "created_at": snap.created_at,  # type: ignore[attr-defined]
        "values": _jsonable(snap.values),  # type: ignore[attr-defined]
        "tasks": tasks,
    }


async def _interrupt_at(engine: TaskEngine, thread_id: str, pause_id: str) -> dict | None:
    """从该线程最新快照的 tasks[].interrupts 里找 pause_id 匹配的待裁决 interrupt。"""
    snap = await engine.graph.aget_state({"configurable": {"thread_id": thread_id}})
    for t in snap.tasks or ():
        for iv in t.interrupts or ():
            payload = iv.value if isinstance(iv.value, dict) else {}
            if payload.get("pause_id") == pause_id:
                return {
                    "checkpoint_id": _cfg_of(snap.config).get("checkpoint_id"),
                    "langgraph_task_id": t.id,
                    "task_name": t.name,
                    "interrupt_id": getattr(iv, "id", None),
                    "payload": _jsonable(payload),
                }
    return None


async def _history_interrupt_map(
    engine: TaskEngine, task_id: str, gens: list[int]
) -> dict[str, dict]:
    """扫各 gen 的快照历史，把 interrupt 载荷里的 pause_id 映到 checkpoint_id（A5）。

    倒序遍历（新→旧），setdefault 保留含该 interrupt 的最新一份快照；
    已裁决的 pause 仍能从历史快照交叉出当初暂停时的 checkpoint。
    """
    out: dict[str, dict] = {}
    for gen in gens:
        thread = f"{task_id}#{gen}"
        async for snap in engine.graph.aget_state_history(
            {"configurable": {"thread_id": thread}}
        ):
            cid = _cfg_of(snap.config).get("checkpoint_id")
            for t in snap.tasks or ():
                for iv in t.interrupts or ():
                    payload = iv.value if isinstance(iv.value, dict) else {}
                    pid = str(payload.get("pause_id") or "")
                    if pid:
                        out.setdefault(pid, {"checkpoint_id": cid, "thread_id": thread})
    return out


@app.get("/api/tasks/{task_id}/checkpoints")
async def api_task_checkpoints(task_id: str, gen: int | None = None, limit: int = 100):
    """A1 状态快照链（trace 页数据源）：get_state_history(thread_id=task_id#gen)。

    倒序（最新在前）；``?gen=`` 选代，缺省取 progress.gen；与 stage_runs 按
    (task_id, gen, step_id, attempt) 对齐。
    """
    db, engine = _ckpt_ready()
    task = await db.get_task(task_id)
    if not task:
        raise HTTPException(404, "task_not_found")
    g = gen if gen is not None else int((task.get("progress") or {}).get("gen", 1))
    thread = f"{task_id}#{g}"
    items = []
    async for snap in engine.graph.aget_state_history(
        {"configurable": {"thread_id": thread}}, limit=max(min(limit, 500), 1)
    ):
        items.append(_snapshot_to_dict(snap, thread))
    return {
        "task_id": task_id,
        "gen": g,
        "thread_id": thread,
        "count": len(items),
        "items": items,
    }


@app.get("/api/tasks/{task_id}/checkpoints/{checkpoint_id}")
async def api_task_checkpoint(task_id: str, checkpoint_id: str, gen: int | None = None):
    """A2 时间旅行查看任意快照：get_state(config with checkpoint_id)。"""
    db, engine = _ckpt_ready()
    task = await db.get_task(task_id)
    if not task:
        raise HTTPException(404, "task_not_found")
    g = gen if gen is not None else int((task.get("progress") or {}).get("gen", 1))
    thread = f"{task_id}#{g}"
    snap = await engine.graph.aget_state(
        {"configurable": {"thread_id": thread, "checkpoint_id": checkpoint_id}}
    )
    # 查无此 checkpoint 时 aget_state 回显请求 config（checkpoint_id 恒非空），
    # 以 created_at 为空判「不存在」，不能比 config 里的 id。
    if snap.created_at is None:
        raise HTTPException(404, "checkpoint_not_found")
    return _snapshot_to_dict(snap, thread)


@app.get("/api/review-pauses/{pause_id}")
async def api_get_review_pause(pause_id: str):
    """A3 待裁决卡片完整上下文：业务表行 + interrupt 载荷 + 节点声明 + 断点来源。"""
    db, engine = _review_ready()
    pause = await db.get_pause(pause_id)
    if not pause:
        raise HTTPException(404, "pause_not_found")
    thread = f"{pause['task_id']}#{int(pause.get('gen', 1))}"
    task = await db.get_task(pause["task_id"])
    interrupt = await _interrupt_at(engine, thread, pause_id)
    stage, _, mode_name = (pause.get("mode") or "").partition(":")
    node_decl = node_reg.current().node(stage, mode_name)
    src = {
        # 声明式岗哨（nodes.json dispatch.review_pause）常驻；API 断点命中即拆，
        # 所以 waiting 行的 api_breakpoint 多半已是 None——「命中即拆」是设计内事实。
        "declarative": bool(((node_decl or {}).get("dispatch") or {}).get("review_pause")),
        "api_breakpoint": await db.get_breakpoint(pause["task_id"], pause["step_id"]),
        "reentry": pause.get("status") in ("waiting", "resuming"),
    }
    return {
        "pause_id": pause_id,
        "thread_id": thread,
        "pause": pause,
        "task": task,
        "interrupt": interrupt,
        "node_decl": node_decl,
        "breakpoint_source": src,
    }


@app.get("/api/tasks/{task_id}/pauses")
async def api_task_pauses(task_id: str):
    """A5 业务表 review_pauses 交叉视图：每次暂停交叉出 checkpoint_id 与决定。

    checkpoint_id 来自快照历史的 interrupt 载荷（get_state_history），业务表只存
    pause 引用——「checkpoints 历史从 checkpointer 读，不从业务表推断」（doc 16 §3.2）。
    """
    db, engine = _review_ready()
    task = await db.get_task(task_id)
    if not task:
        raise HTTPException(404, "task_not_found")
    rows = await db.list_pauses_by_task(task_id)
    ckpt = await _history_interrupt_map(
        engine, task_id, sorted({int(r.get("gen", 1)) for r in rows})
    )
    items = [
        {
            **r,
            "checkpoint_id": (ckpt.get(str(r["pause_id"])) or {}).get("checkpoint_id"),
            "checkpoint_thread_id": (ckpt.get(str(r["pause_id"])) or {}).get("thread_id"),
        }
        for r in rows
    ]
    return {"task_id": task_id, "count": len(items), "items": items}


# --------------------------------------------------------------------------- 计划 / workflow / DLQ
@app.get("/api/plans")
async def api_plans(limit: int = 50):
    return {"items": await RT.db.list_plans(limit)}


@app.get("/api/workflows")
async def api_workflows():
    return {
        "items": await RT.db.list_workflows(),
        "registry_dir": cfg.workflows_dir,
        "mode_rules": {stage: list(modes) for stage, modes in mode_authority().items()},
        "path_matrix": path_matrix(),
    }


async def _watch_manual_task(task_id: str) -> None:
    """手动触发的 task 没有 scan 收口，这里跟着 task 终态补一笔。

    巡检链路由 scan 汇总后写 task 状态；手动触发只有一条 task，
    不补的话 task 台账会一直停在 running。
    """
    for _ in range(1800):  # 最多盯 1 小时（2s 一次）
        row = await RT.db.get_task(task_id)
        if row and row.get("status") in ("closed", "closed_rejected", "blocked"):
            await RT.db.set_task_status(
                task_id,
                "done" if row["status"] == "closed" else row["status"],
                counts={"tasks_created": 1},
            )
            return
        await asyncio.sleep(2)


@app.post("/api/workflows/{key}/run")
async def api_workflow_run(key: str, req: WorkflowRunRequest):
    """手动触发一条已注册 workflow：显式起始节点 + 可选 task_id，跑到末节点。

    与 ``/api/scan`` 的分工：scan 从调度器视角推 monitor（首节点）；
    本接口直接在计划层起跑，用于「从中间节点验证剩余链路」。

    id 口径与巡检一致：调用方没给 task_id 时，先造一次下发 id（``task_<ts32>_<rand16>``，
    不占 tasks 行），手动触发只会产出一条 task，所以第三段固定 ``0``。调用方给了就照用，
    归属从这把 id 自己算；形状不是三段式时 ``dispatch_task_id`` 为 null —— 凭空造一个下发 id
    等于给这条任务安上一次没有发生过的 monitor 触发。
    """
    if RT.engine is None or RT.db is None or RT.resolver is None:
        raise HTTPException(503, "编排层尚未就绪（计划层/引擎未初始化）")
    if req.signal not in ("none", "error"):
        raise HTTPException(422, "signal 只能是 none 或 error")
    plan = RT.resolver.plan_by_key(key, signal=req.signal)
    if plan is None:
        raise HTTPException(404, f"没有可运行的 workflow：{key}")
    try:
        start_cursor = resolve_start_cursor(plan, req.from_step)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    caller_task_id = (req.task_id or "").strip()
    dispatch_id = dispatch_id_of(caller_task_id) if caller_task_id else new_dispatch_task_id()
    task_id = caller_task_id or new_task_id(dispatch_id, single_job=True)
    run_id = ulid()
    obs = {
        "job": (req.job or f"{key}-manual").strip(),
        "build": req.build,
        "signal": req.signal,
        "source": "manual",
        "signature": f"{key}:{task_id[-8:]}",
        "context": {"mock_scenario": req.scenario} if req.scenario else {},
    }
    sid = await RT.engine.start_task(
        obs=obs,
        run_id=run_id,
        scan_id=None,
        task_id=task_id,
        dispatch_task_id=dispatch_id,
        pipeline=f"workflow:{key}",
        pipeline_url=None,
        plan_key=key,
        start_step=req.from_step,
    )
    watcher = asyncio.create_task(_watch_manual_task(sid))
    _BG_TASKS.add(watcher)
    watcher.add_done_callback(_BG_TASKS.discard)
    log_with(
        log,
        "info",
        "workflow_run_triggered",
        workflow_key=key,
        task_id=sid,
        dispatch_task_id=dispatch_id,
        from_step=req.from_step or "",
        start_step_id=plan.steps[start_cursor].id,
        start_cursor=start_cursor,
    )
    result = {
        "ok": True,
        "workflow_key": key,
        "task_id": sid,
        "dispatch_task_id": dispatch_id,
        "trigger_rand": trigger_rand(sid),
        "run_id": run_id,
        "from_step": req.from_step,
        "start_cursor": start_cursor,
        "start_step_id": plan.steps[start_cursor].id,
        "status": "started",
    }
    if req.wait:
        try:
            await asyncio.wait_for(RT.engine.drain(), timeout=max(float(req.timeout_s), 1.0))
        except TimeoutError:
            result["status"] = "running"
            result["detail"] = f"等待超过 {req.timeout_s:.0f}s，任务仍在跑；请轮询 /api/tasks/{sid}"
            return result
        row = await RT.db.get_task(sid) or {}
        result["status"] = row.get("status") or "unknown"
        result["trace"] = await RT.db.trace(sid)
    return result


# --------------------------------------------------------------------------- Agent 契约 / 编排草稿
async def _agent_overrides() -> dict:
    """面板保存过的定制（没有 PG 或还没存过 → 空，页面照常显示默认字段）。"""
    if RT.db is None:
        return {}
    row = await RT.db.config_published(agents_catalog.AGENT_CONFIG_KIND)
    return ((row or {}).get("doc") or {}).get("overrides") or {}


@app.get("/api/agents/contracts")
async def api_agent_contracts():
    """12 个 agent 的默认输入/输出字段：契约字段表 + demos 样例 + 面板定制。

    字段清单来自 stage-contracts.json，字段来源来自 nodes.json 的 input 声明，
    职责与编号来自 agents_catalog.AGENT_SPECS —— 三处都不在这里手写。
    """
    data = agents_catalog.build_contracts(await _agent_overrides())
    # PG 没起来时默认值照样能看，只是存不住；前端据 storage 把保存按钮降级成只读
    data["storage"] = "config_revisions" if RT.db else "none"
    return data


@app.put("/api/agents/contracts/{mode_key}/{direction}")
async def api_agent_contract_put(mode_key: str, direction: str, body: AgentContractBody):
    """保存某个 mode 某个方向的契约。硬校验（两段式结构 + orchestrator.task_id）不过返回 422；
    业务字段偏离不拦保存，随 200 返回 ``advisory_warnings``（运行时仍按 stage-contracts.json 检测）。"""
    hard, advisory = agents_catalog.validate_content(mode_key, direction, body.content)
    if hard:
        return JSONResponse(status_code=422, content={"ok": False, "errors": hard})
    if RT.db is None:
        raise HTTPException(503, "db_not_ready")
    at = now_iso()
    kind = agents_catalog.AGENT_CONFIG_KIND
    prev = await RT.db.config_published(kind)
    version = contract_ver.now_version((prev or {}).get("version"))
    merged = agents_catalog.merge_override(
        await _agent_overrides(), mode_key, direction, body.content, at
    )
    saved = await RT.db.config_patch(
        kind=kind,
        version=version,
        patch=lambda doc: doc.update({"overrides": merged}),
        note=body.note,
        actor="web",
    )
    return {
        "ok": True,
        "mode_key": mode_key,
        "direction": direction,
        "updated_at": at,
        "version": saved["version"],
        "sha256": saved["sha256"],
        "advisory_warnings": advisory,
    }


@app.post("/api/agents/contracts/validate")
async def api_agent_contract_validate(body: AgentContractValidateBody):
    """干跑保存门：返回 {ok, errors, advisory_warnings}（ok 只看 hard 错误）。"""
    hard, advisory = agents_catalog.validate_content(body.mode_key, body.direction, body.content)
    return {"ok": not hard, "errors": hard, "advisory_warnings": advisory}


@app.get("/api/workflows/modes")
async def api_workflow_modes():
    """编排画布的 palette：12 个 mode、各自输出端口与建议分支 + 内置默认流程。"""
    return agents_catalog.modes_payload()


@app.get("/api/workflows/drafts/{key}")
async def api_workflow_draft(key: str):
    """读草稿；``default`` 是内置的图片流程（只读，不在库里）。"""
    if key == agents_catalog.DEFAULT_DRAFT_KEY:
        return agents_catalog.default_flow()
    if RT.db is None:
        raise HTTPException(404, "draft_not_found")
    row = await RT.db.config_revision(agents_catalog.DRAFT_CONFIG_KIND, key)
    if not row:
        raise HTTPException(404, "draft_not_found")
    doc = dict(row.get("doc") or {})
    doc.update({"key": key, "source": "db", "saved_at": row.get("published_at")})
    return doc


@app.put("/api/workflows/drafts/{key}")
async def api_workflow_draft_put(key: str, body: WorkflowDraftBody):
    """保存草稿：服务端复核环/引用/分支唯一，不信任前端已校验过的结论。"""
    if key == agents_catalog.DEFAULT_DRAFT_KEY:
        raise HTTPException(403, "builtin_draft_readonly")
    draft = {"title": body.title, "nodes": body.nodes, "edges": body.edges}
    errors = agents_catalog.validate_draft(draft)
    if errors:
        return JSONResponse(status_code=422, content={"ok": False, "errors": errors})
    if RT.db is None:
        raise HTTPException(503, "db_not_ready")
    doc = agents_catalog.normalize_draft(draft, key=key, source="db")
    saved = await RT.db.config_put(
        kind=agents_catalog.DRAFT_CONFIG_KIND, key=key, doc=doc, actor="web"
    )
    return {"ok": True, "key": key, "sha256": saved["sha256"], "draft": doc}


# --------------------------------------------------------------------------- 画布接管执行（doc 03）


@app.post("/api/workflows/drafts/{key}/publish")
async def api_workflow_draft_publish(key: str, body: WorkflowPublishBody):
    """发布草稿为新的 workflow 版本，并立即接管执行（此后新任务钉住这一版）。

    版本号由库内序列自增；同时生成时间戳版本名 ``vYYYYMMDD-HHMMSS-<version>``
    （版本号保证同秒发布也不撞名）。内置 default 画布也可直接发布（等价基线灰度用）。
    编译不过（画布级 + plan V0–V12 双重违规）→ 422 逐条回显，不落库。
    """
    if RT.db is None:
        raise HTTPException(503, "db_not_ready")
    if key == agents_catalog.DEFAULT_DRAFT_KEY:
        canvas_doc = agents_catalog.default_flow()
    else:
        row = await RT.db.config_revision(agents_catalog.DRAFT_CONFIG_KIND, key)
        if not row:
            raise HTTPException(404, "draft_not_found")
        canvas_doc = dict(row.get("doc") or {})
    compiled_canvas = wc.canvas_from_draft(canvas_doc)
    result = wc.compile_canvas(compiled_canvas, key=wc.WORKFLOW_KEY, canvas_exempt=True)
    if not result["ok"]:
        errors = [
            *result["canvas_violations"],
            *[{"path": "$.plan", "message": v} for v in result["violations"]],
        ]
        return JSONResponse(status_code=422, content={"ok": False, "errors": errors})
    stamp = now().strftime("%Y%m%d-%H%M%S")
    actor = body.actor or "web"
    saved = await RT.db.workflow_revision_put(
        key=wc.WORKFLOW_KEY,
        canvas=result["canvas"],
        steps=result["steps"],
        branch_map=wc.branch_map_from_canvas(compiled_canvas),
        title=result["title"],
        validator="publish/web",
        note=body.note or f"publish@{stamp}",
        actor=actor,
    )
    await RT.db.workflow_publish(key=wc.WORKFLOW_KEY, version=saved["version"], actor=actor)
    version_name = f"v{stamp}-{saved['version']}"
    log_with(
        log,
        "info",
        "workflow_published",
        key=wc.WORKFLOW_KEY,
        version=saved["version"],
        version_name=version_name,
        steps=result["step_count"],
        sha=str(saved["sha256"])[:12],
        actor=actor,
    )
    counters.inc("ci_workflow_publish_total")
    return {
        "ok": True,
        "key": wc.WORKFLOW_KEY,
        "version": saved["version"],
        "version_name": version_name,
        "sha256": saved["sha256"],
        "step_count": result["step_count"],
        "active": True,
    }


@app.get("/api/workflows/versions")
async def api_workflow_versions(limit: int = 50):
    """版本清单（含 active 标记与接管开关状态）。"""
    if RT.db is None:
        raise HTTPException(503, "db_not_ready")
    rows = await RT.db.workflow_history(wc.WORKFLOW_KEY, limit=limit)
    return {"key": wc.WORKFLOW_KEY, "takeover": cfg.canvas_takeover, "items": rows}


@app.post("/api/workflows/versions/{version}/activate")
async def api_workflow_activate(version: int, body: WorkflowPublishBody | None = None):
    """把历史版本重新置为生效（回滚）：此后新任务钉住这一版。"""
    if RT.db is None:
        raise HTTPException(503, "db_not_ready")
    try:
        pub = await RT.db.workflow_publish(
            key=wc.WORKFLOW_KEY, version=version, actor=(body.actor if body else None) or "web"
        )
    except LookupError:
        raise HTTPException(404, "version_not_found") from None
    log_with(log, "info", "workflow_activated", key=wc.WORKFLOW_KEY, version=version)
    return {"ok": True, "key": wc.WORKFLOW_KEY, "version": pub["version"], "active": True}


@app.post("/api/workflows/deactivate")
async def api_workflow_deactivate():
    """撤下画布接管：新任务回落 registry/builtin 链路（版本保留，可再激活）。"""
    if RT.db is None:
        raise HTTPException(503, "db_not_ready")
    retired = await RT.db.workflow_deactivate(key=wc.WORKFLOW_KEY, actor="web")
    log_with(log, "info", "workflow_deactivated", key=wc.WORKFLOW_KEY, retired_version=retired)
    return {"ok": True, "retired_version": retired}


@app.get("/api/workflows/active")
async def api_workflow_active():
    """当前接管状态（WorkflowPage 徽标与任务详情核对的数据源）。"""
    row = await RT.db.workflow_active(wc.WORKFLOW_KEY) if RT.db is not None else None
    return {
        "takeover": cfg.canvas_takeover,
        "key": wc.WORKFLOW_KEY,
        "version": (row or {}).get("version"),
        "sha256": (row or {}).get("sha256"),
        "title": (row or {}).get("title"),
        "step_count": (row or {}).get("step_count"),
        "published_at": (row or {}).get("published_at"),
    }


@app.get("/api/dlq")
async def api_dlq(limit: int = 20):
    async with RT.db.pool.acquire() as conn:
        rows = await conn.fetch(
            "select id, stage, idempotency_key, task_id, reason, left(body,600) as body,"
            " created_at from dlq order by id desc limit $1",
            limit,
        )
    return {"items": [dict(r) for r in rows]}


@app.get("/api/stats")
async def api_stats():
    async with RT.db.pool.acquire() as conn:
        tasks = await conn.fetch(
            "select status, signal, plan_source, count(*) n from tasks group by 1,2,3"
        )
        stages = await conn.fetch(
            "select stage, status, count(*) n, avg(latency_ms) avg_ms from stage_runs"
            " group by 1,2 order by 1"
        )
        tickets = await conn.fetch("select ticket_status, count(*) n from tickets group by 1")
        reviews = await conn.fetch("select gate, verdict, count(*) n from reviews group by 1,2")
        plans = await conn.fetch("select source, degraded, count(*) n from plans group by 1,2")
        fixes = await conn.fetch("select change_type, count(*) n from remediations group by 1")
        regressions = await conn.fetch(
            "select mode, is_regression, count(*) n from regressions group by 1,2"
        )
        kb = await conn.fetch("select kind, count(*) n from kb_entries group by 1")
    return {
        "tasks": [dict(r) for r in tasks],
        "stages": [dict(r) for r in stages],
        "tickets": [dict(r) for r in tickets],
        "reviews": [dict(r) for r in reviews],
        "remediations": [dict(r) for r in fixes],
        "regressions": [dict(r) for r in regressions],
        "kb_entries": [dict(r) for r in kb],
        "plans": [dict(r) for r in plans],
        "counters": counters.render(),
    }


# --------------------------------------------------------------------------- 故障注入（演示幂等与 DLQ）
@app.post("/api/ops/inject")
async def api_inject(req: InjectRequest):
    task_id = req.task_id or f"inject-{ulid()[:12]}"
    # 三种注入各有去向，拆开是因为**队列按 mode 拆了之后**（docs/architecture/12 D5）：
    #
    # * ``bad_command``：mode 不存在 → broker 无绑定可路由 → Basic.Return，编排层补死信行
    #   （``reason=unroutable_command``）。消息**不会**进 q.dlq，这是 L1。
    # * ``bad_payload``：mode 真实存在、input 给成 orchestrator.task_id 故意不一致的两段式
    #   → agent 侧硬拒收（防串线条款，方案 §6.3）→ nacked → q.dlq
    #   （``reason=orchestrator_task_mismatch``）。v3 起业务字段是 advisory，
    #   空对象不再进死信——演练必须用硬类，这条继续演 L3。
    # * ``duplicate_command``：真 mode + 完整 input，同 ``idempotency_key`` 投多次，演幂等。
    bad_payload = req.kind == "bad_payload"
    mode = (
        (
            req.mode
            if is_valid_mode(req.stage, req.mode)
            else (stage_modes(req.stage) or ["unknown"])[0]
        )
        if bad_payload
        else (req.mode if req.kind == "duplicate_command" else "bogus_mode")
    )
    payload = {
        "mode": mode,
        "input": (
            {"orchestrator": {"task_id": f"mismatch-{task_id[-6:]}"}, "agent": {}}
            if bad_payload
            else {
                "task_id": task_id,
                "source": "mock",
                "job": "inject-job",
                "signal": "error",
                "rca": "test",
                "confidence": 0.7,
                "key_frames": ["frame-1"],
                # reviewer.gate1 的 hint 契约里有这三个「上游产物」字段（值可空，但键要给齐）。
                # v3 起缺键不再拒收，但剧本会拿 garbage 当输入、出参契约告警，
                # 「必然被拒收」就测不到幂等了——duplicate_command 演练要保证字段完整。
                "component": "driver",
                "path": "/var/log/kern.log",
                "signature": f"driver:crash:{task_id[-6:]}",
                "repro_attempted": False,
                "evidence_count": 1,
                "loop_seq": 1,
            }
        ),
    }
    env = make_command(
        stage=req.stage,
        action=payload["mode"],
        task_id=task_id,
        run_id=f"inject-{ulid()[:8]}",
        step_id=req.step_id,
        attempt=req.attempt,
        payload=payload,
        mode=payload["mode"],
        scenario_hint="default",
    )
    env["idempotency_key"] = f"{task_id}:{req.step_id}:{req.attempt}"
    times = req.publish_times if req.kind == "duplicate_command" else 1
    try:
        await RT.gw.publish_command_only(env)
        for _ in range(times - 1):
            await RT.gw.publish_command_only(env)
    except UnroutableCommand as exc:
        # L1：broker 把消息直接退给生产者（Basic.Return），它不会进 q.dlq；
        # 死信台账那一行由编排层在 _archive_unroutable 里补，所以这里照样查得到 dlq_rows。
        # 回 200 而不是 500：这条接口本来就是「故意投坏消息」，投不出去正是预期结果。
        async with RT.db.pool.acquire() as conn:
            dlq0 = await conn.fetchval(
                "select count(*) from dlq where idempotency_key=$1", env["idempotency_key"]
            )
        return {
            "status": "unroutable",
            "idempotency_key": env["idempotency_key"],
            "task_id": task_id,
            "published": 0,
            "routing_key": exc.routing_key,
            "mode_key": exc.mode_key,
            "reason": str(exc)[:300],
            "evidence_rows": 0,
            "dlq_rows": dlq0,
        }
    await asyncio.sleep(2.5)
    async with RT.db.pool.acquire() as conn:
        ev = await conn.fetchval("select count(*) from evidence where task_id=$1", task_id)
        dlq = await conn.fetchval(
            "select count(*) from dlq where idempotency_key=$1", env["idempotency_key"]
        )
    return {
        "status": "published",
        "idempotency_key": env["idempotency_key"],
        "task_id": task_id,
        "published": times,
        "evidence_rows": ev,
        "dlq_rows": dlq,
    }


# --------------------------------------------------------------------------- 模拟投递（「点我试试」页）
class MockSendRequest(BaseModel):
    """调用方自己指定一条模拟数据投给某个 agent（契约：web-ui/docs/debug-send-api.md）。"""

    mode: str  # 模式短名（scan / classify / gate1…），全名 monitor.scan 会被契约拒收
    input: dict | None = None
    task_id: str | None = None
    scenario: str | None = None
    #: true = 跳过 advisory 业务对照（硬类——mode 归属/契约可用性——不受豁免）
    skip_validation: bool = False
    #: 等 agent 回结果的上限（秒）；被拒收时不会等满（见 dispatch.send_probe）
    timeout_s: float | None = None


def _mock_contract_problems(stage: str, mode: str, data: dict) -> tuple[list[dict], list[dict]]:
    """v3 预检分两类：返回 ``(hard, advisory)``，形状都是前端用的 ``{path, message}``。

    * hard（→ 422，一条都不发）：mode 归属、契约文档不可用——这是「连投给谁都不知道」
      的错误，投递出去只会变成 unroutable/DLQ 噪声；``skip_validation`` 也不救这类。
    * advisory（→ 200，照常投递）：业务区形状偏差——v3 起业务字段按需填写，
      服务端不再替 agent 拒收，只把问题回显给页面标黄。
      两段式 input（含 orchestrator/agent 区）只校验其 agent 区；orchestrator 区原样透传，
      可以故意与信封不一致，演练 agent 侧硬拒收（进 DLQ 的合法路径，见 inject）。

    ``agent_input_schema`` 给的是 wire ``input.agent`` 业务区的 schema（原 stage/mode
    input 契约剥掉 ``{mode, input}`` 信封那一层），``$defs`` 已带上，``$ref`` 可解析。
    """
    if not is_valid_mode(stage, mode):
        return (
            [
                {
                    "path": "mode",
                    "message": f"{stage} 没有 {mode or '（空）'} 这个模式，可用：{'、'.join(stage_modes(stage))}",
                }
            ],
            [],
        )
    try:
        schema = agent_input_schema(stage, mode)
    except Exception as exc:  # 契约文档本身出问题（stage 不存在 / 文档坏了）
        return [{"path": "mode", "message": f"取不到 {stage}.{mode} 的 input 契约：{str(exc)[:200]}"}], []
    business = (data.get("agent") or {}) if is_wire_input(data) else data
    validator = jsonschema.validators.validator_for(schema)(schema)
    advisories = []
    for err in sorted(validator.iter_errors(business), key=lambda e: list(e.absolute_path))[:8]:
        path = ".".join(str(p) for p in err.absolute_path) or "input"
        advisories.append({"path": path, "message": str(err.message)[:300]})
    return [], advisories


@app.post("/api/dev/agents/{stage}/send")
async def api_mock_send(stage: str, req: MockSendRequest):
    """发一条调用方指定的模拟数据给某个 agent，并把这一趟的产出读回来。

    与 ``/api/ops/inject`` 的分工（别混用）：inject 是「故意发坏消息，演练 DLQ 与幂等」，
    payload 由后端写死；本接口是「发一条**你给的**合法数据，看 agent 接不接、接了产出什么」。
    两者互不影响，inject 的回归测试不受这里牵连。

    只由页面点击触发，不接进 PlanResolver / 调度器 —— 它不是编排的一部分。
    """
    if stage not in STAGES:
        raise HTTPException(404, f"未知的 stage：{stage}（可用：{'、'.join(STAGES)}）")
    data = req.input or {}
    hard, advisories = _mock_contract_problems(stage, req.mode, data)
    if hard:
        # 硬类不过一条都不发：mode 归属错误投出去只会变成 unroutable/DLQ 噪声。
        # 业务字段（agent 区）v3 起不再拦——advisory 只回显，页面标黄。
        return JSONResponse(
            status_code=422,
            content={"detail": "硬校验未通过，未投递", "contract_errors": hard},
        )
    if req.skip_validation:
        advisories = []  # 跳过的是 advisory 对照；硬类不受 skip_validation 豁免
    if RT.gw is None or RT.bus is None:
        raise HTTPException(503, "编排层尚未连上消息总线，无法投递（/readyz 现在应该也是未通过）")
    if RT.db is None:
        raise HTTPException(503, "数据库未连接：mock task 与证据回读都不可用")

    task_id = req.task_id or f"mock-{ulid()[:12]}"
    run_id = f"mock-run-{ulid()[:8]}"
    # stage_runs.task_id 有外键指向 tasks：不先落一行 tasks，这条投递记录根本写不进去，
    # 台账也搜不到这次点击。signal 的 CHECK 只允许 none|error；status 用 mock
    # 让这些演示数据在按状态过滤时天然分在一堆（task_id 也统一 mock- 前缀，方便批量清）。
    await RT.db.create_task(
        task_id=task_id,
        run_id=run_id,
        source="mock",
        job=f"mock-{stage}",
        build=None,
        signal="error",
        status="mock",
        scenario_hint=req.scenario or "default",
        payload={
            "mode": req.mode,
            "input": data,
            "via": "dev_send",
            "skip_validation": req.skip_validation,
        },
    )
    env = make_command(
        stage=stage,
        action=req.mode,
        task_id=task_id,
        run_id=run_id,
        step_id="s1",
        attempt=1,
        payload={"mode": req.mode, "input": data},
        mode=req.mode,
        scenario_hint=req.scenario or "default",
    )
    try:
        probe = await RT.gw.send_probe(env, timeout_s=min(max(req.timeout_s or 20.0, 1.0), 120.0))
    except Exception as exc:
        log_with(log, "error", "mock_send_failed", stage=stage, task_id=task_id, err=str(exc)[:300])
        raise HTTPException(502, f"投递失败：{str(exc)[:300]}") from exc

    evidence_rows = await RT.db.evidence(task_id)
    trace = [
        r for r in await RT.db.trace(task_id) if r.get("idempotency_key") == env["idempotency_key"]
    ]
    status = probe["status"]
    await RT.db.set_task_status(
        task_id,
        (
            "mock_done"
            if status == "ok"
            else "mock_rejected" if status == "rejected" else "mock_timeout"
        ),
        progress={
            "via": "dev_send",
            "mode": req.mode,
            "status": status,
            "latency_ms": probe["latency_ms"],
            "evidence_rows": len(evidence_rows),
        },
    )
    return {
        "task_id": task_id,
        "idempotency_key": env["idempotency_key"],
        "stage": stage,
        "mode": req.mode,
        "published": 1,
        "status": status,
        "latency_ms": probe["latency_ms"],
        "evidence_rows": len(evidence_rows),
        "evidence": [
            {
                "id": e["id"],
                "stage": e["stage"],
                "kind": e["kind"],
                "excerpt": (e.get("excerpt") or "")[:200],
            }
            for e in evidence_rows[:10]
        ],
        "dlq_rows": probe["dlq_rows"],
        "dlq_reason": probe["dlq_reason"],
        # v3：业务字段按需填写——这里回显 advisory（agent 侧也计同样的数），页面标黄不拦
        "advisory_warnings": advisories,
        "stage_runs": [
            {
                "stage": r.get("stage") or stage,
                "mode": r.get("mode") or req.mode,
                "status": r.get("status") or status,
                "detail": (
                    (r.get("error") or {}).get("detail")
                    if isinstance(r.get("error"), dict)
                    else None
                ),
            }
            for r in trace
        ],
        "output": probe["output"],
    }


# --------------------------------------------------------------------------- 聚合查询（Vue SPA 专用）
@app.get("/api/tasks/{task_id}/detail")
async def api_task_detail(task_id: str):
    """Task 详情页一次取齐的聚合视图（旧 Jinja 详情页的服务端拼装搬进 JSON API）。"""
    task = await RT.db.get_task(task_id)
    if not task:
        raise HTTPException(404, "task_not_found")
    plan = await RT.db.get_plan(task_id)
    trace = await RT.db.trace(task_id)
    ev = await RT.db.evidence(task_id)
    async with RT.db.pool.acquire() as conn:
        tickets = [
            dict(r) for r in await conn.fetch("select * from tickets where task_id=$1", task_id)
        ]
        reviews = [
            dict(r)
            for r in await conn.fetch("select * from reviews where task_id=$1 order by id", task_id)
        ]
        remediations = [
            dict(r)
            for r in await conn.fetch("select * from remediations where task_id=$1", task_id)
        ]
        verifications = [
            dict(r)
            for r in await conn.fetch("select * from verifications where task_id=$1", task_id)
        ]
        regressions = [
            dict(r) for r in await conn.fetch("select * from regressions where task_id=$1", task_id)
        ]
        kb_entries = [
            dict(r)
            for r in await conn.fetch(
                "select * from kb_entries where task_id=$1 order by id desc", task_id
            )
        ]
    plan_yaml = RT.store.read(task_id, plan["plan_id"]) if plan else None
    return {
        "task": task,
        "plan": plan,
        "plan_yaml": plan_yaml,
        "trace": trace,
        "evidence": ev,
        "tickets": tickets,
        "reviews": reviews,
        "remediations": remediations,
        "verifications": verifications,
        "regressions": regressions,
        "kb_entries": kb_entries,
    }


async def _mq_mgmt_selfcheck() -> None:
    """启动时回显「队列数据到底从哪个 broker 读」，并把与拓扑表不符的部分点名。

    只打日志、不拦启动：管理口挂了 / 指错了，业务投递（AMQP 口）照样能跑，
    这时把进程拉起来反而会把一个「页面数字不对」升级成「服务起不来」。
    """
    from .broker_mgmt import BrokerError, MgmtClient, summarize_queues

    client = MgmtClient()
    try:
        rows = await client.queues()
        ident = await client.identity()
    except BrokerError as exc:
        log_with(
            log, "warn", "mq_mgmt_unreachable", mgmt=client.base, kind=exc.kind, err=str(exc)[:160]
        )
        return
    except Exception:
        log.warning("mq_mgmt_selfcheck_failed", exc_info=True)
        return
    counts = summarize_queues([r.get("name") for r in rows if r.get("name")])
    level = "info" if counts["consistency"] in ("ok", "partial") else "warn"
    log_with(
        log,
        level,
        "mq_mgmt_selfcheck",
        mgmt=client.base,
        node=ident.get("node"),
        cluster=ident.get("cluster_name"),
        amqp=cfg.amqp_url.split("@")[-1],
        queues=counts["total"],
        expected=f'{counts["expected"]}/{counts["expected_total"]}',
        stale=len(counts["unexpected"]),
        consistency=counts["consistency"],
    )
    if counts["unexpected"]:
        log_with(
            log, "info", "mq_mgmt_stale_queues",
            names=",".join(counts["unexpected"][:12]), more=max(0, len(counts["unexpected"]) - 12),
        )


@app.get("/api/totals")
async def api_totals():
    """首页 KPI 计数。

    ``e2e_avg_ms`` / ``e2e_n`` 是给大屏顶栏的端到端平均时延：案件从建行（``created_at``）到
    最后一次状态更新（``updated_at``，关单那次就是它）的毫秒均值。口径两条：

    * 只统计 ``closed`` 与 ``closed_rejected``——``blocked`` 的案件是**停在人工/等资源门口**，
      挂几个小时甚至几天，算进平均值会把「系统跑多久」变成「人多久回来」。
    * 没有关单子任务时给 ``null``，不给 0：大屏要把「还没数据」和「快到 0 毫秒」分开显示。
    """
    async with RT.db.pool.acquire() as conn:
        tasks_n = await conn.fetchval("select count(*) from tasks")
        runs_n = await conn.fetchval("select count(*) from stage_runs")
        plans_n = await conn.fetchval("select count(*) from plans")
        ev_n = await conn.fetchval("select count(*) from evidence")
        dlq_n = await conn.fetchval("select count(*) from dlq")
        e2e = await conn.fetchrow(
            "select round(avg(extract(epoch from (updated_at - created_at)) * 1000)) as avg_ms,"
            " count(*) as n from tasks where status in ('closed','closed_rejected')"
        )
    avg_ms = e2e["avg_ms"] if e2e else None
    return {
        # 键名保持大屏 wire 契约的 "cases"（backend-api.md §2.4）；数据源已是 tasks 表，
        # 只有一级 task，所以 cases 与 tasks 同值：老前端继续读 cases，新读者读 tasks。
        "cases": tasks_n,
        "tasks": tasks_n,
        "stage_runs": runs_n,
        "plans": plans_n,
        "evidence": ev_n,
        "dlq": dlq_n,
        "e2e_avg_ms": int(avg_ms) if avg_ms is not None else None,
        "e2e_n": int(e2e["n"]) if e2e else 0,
    }


@app.get("/api/counters", response_class=PlainTextResponse)
async def api_counters():
    """进程内计数器（Prometheus 文本的独立取用口，运行状态页用）。"""
    return PlainTextResponse(counters.render())


# --------------------------------------------------------------------------- LLM 配置推送
#
# 语义（docs/architecture/02 与 llm_publish 的文档字符串）：**PG 是这一代的真源，
# GET 永远返回 published 的最新一代**；总线（ci.cfg → q.cfg.<mode_key>）只是把
# 「变新了」快一步送到，agent 按内容指纹收敛，两条通道等价。
# api_key 原值只在本 GET 与总线消息里出现；/api/config 摘要与 history 一律打码。


class LlmConfigRequest(BaseModel):
    doc: dict
    note: str = ""
    actor: str = "ops"


class LlmProbeRequest(BaseModel):
    """要探的草稿（和发布用的同一个 doc 形状）。``deep=false`` 只探清单不占推理槽。"""

    doc: dict
    deep: bool = True


class LlmRollbackRequest(BaseModel):
    version: str
    actor: str = "ops"


@app.get("/api/llm/config")
async def api_llm_config(agent: str | None = None):
    """最新发布的一代 LLM 配置；``?agent=<mode_key>`` 附带为该 agent 解析好的 effective。

    一代都没发布过时 ``published=false``、``doc=null`` —— 这是事实而不是错误，
    所以回 200 不回 404：agent 拿到这个形状就知道该沿用自己的环境变量。
    """
    if agent is not None and agent not in bus_config.modes():
        raise HTTPException(400, f"没有这个 agent：{agent}（写法是 stage.mode，如 monitor.scan）")
    ptr = llm_publish.current()
    doc = ptr["doc"] if ptr else None
    body = {
        "published": ptr is not None,
        "version": ptr["version"] if ptr else None,
        "sha": ptr["sha"] if ptr else None,
        "published_at": ptr["published_at"] if ptr else None,
        "actor": ptr["actor"] if ptr else None,
        "note": ptr["note"] if ptr else None,
        "doc": doc,
        "degraded": llm_publish.degraded,
    }
    if agent:
        body["effective"] = llmc.resolve(doc, agent)
    return body


@app.post("/api/llm/config")
async def api_llm_config_publish(req: LlmConfigRequest):
    """发布一代 LLM 配置：校验 → 落库 → 物化 → 换指针 → 逐 agent 总线通知。

    返回的 ``mq`` 逐 mode 给出送达结果（ok / unroutable / error），
    ``noop=true`` 表示内容与库里 published 那版相同 —— 没有新世代，也没推总线。
    """
    if RT.db is None:
        raise HTTPException(503, "编排层还没就绪（数据库还没起来）")
    try:
        return await llm_publish.publish(
            RT.db, req.doc, note=req.note, actor=req.actor, bus=RT.bus
        )
    except llm_publish.LlmPublishError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/llm/config/probe")
async def api_llm_config_probe(req: LlmProbeRequest):
    """发布前探一遍连通性：上游清单里有没有你写的那个 ``model``，再真跑一小口。

    只读——不落库、不换指针、不推总线，探十次也不会多出一个世代。草稿形状不合法
    也**不回 422**：错误进 ``doc_errors``，能探的照探（设置页要的正是「现在这份行不行」）。
    上游失败同样不回错误码，只给逐份的 ``level``（ok／warn／fail）与原因。
    """
    try:
        return await llm_probe.probe(req.doc, deep=req.deep)
    except llm_probe.ProbeError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/llm/config/history")
async def api_llm_config_history(limit: int = 20):
    """发布历史（新→旧）。``doc`` 是打码版：api_key 在这里永远是 ``***``。"""
    if RT.db is None:
        raise HTTPException(503, "编排层还没就绪（数据库还没起来）")
    rows = await RT.db.config_history(
        llm_publish.KIND, limit=max(1, min(limit, 100)), include_doc=True
    )
    return {
        "kind": llm_publish.KIND,
        "count": len(rows),
        "items": [
            {
                "version": r["version"],
                "sha": str(r.get("sha256") or "")[:12],
                "status": r.get("status"),
                "note": r.get("note"),
                "actor": r.get("actor"),
                "created_at": r.get("created_at"),
                "published_at": r.get("published_at"),
                "doc": llmc.mask_doc(r.get("doc")),
            }
            for r in rows
        ],
    }


@app.post("/api/llm/config/rollback")
async def api_llm_config_rollback(req: LlmRollbackRequest):
    """回滚 = 把历史那版的**内容**作为**新世代**重新发布（走全部门，不就地翻指针）。"""
    if RT.db is None:
        raise HTTPException(503, "编排层还没就绪（数据库还没起来）")
    try:
        return await llm_publish.rollback(
            RT.db, req.version, actor=req.actor, bus=RT.bus
        )
    except llm_publish.LlmPublishError as exc:
        raise HTTPException(404 if "库里没有" in str(exc) else 422, str(exc)) from exc


@app.get("/api/config")
async def api_config():
    """UI 面板只读配置快照（含「我是哪一版、哪一次构建」的自述，设置页「关于」用）。"""
    from . import hotreload

    return {
        "plan_mode": cfg.plan_mode,
        "scan_interval_s": cfg.monitor_scan_interval_s,
        "inspection_tick_s": cfg.inspection_tick_s,
        "jenkins_configured": bool(cfg.jenkins_url),
        "repro_enabled": cfg.repro_enabled,
        "ticket_autocreate": cfg.ticket_autocreate,
        # L4 故障注入崩溃点（doc 16 §5）：空串 = 未武装。运维要能一眼看出这个进程
        # 是带著「随时会自杀」的旋钮在跑的——它只该出现在演练实例上。
        "crash_point": cfg.crash_point,
        "nodes": hotreload.status(),
        # LLM 配置世代摘要（打码：api_key 不在这里出现），完整文档走 GET /api/llm/config
        "llm": llm_publish.status(),
        # 构建指纹：version 手动维护（仓库根 VERSION），build_number 就是那次构建的镜像 tag
        # 去掉 v<version>- 之后那一段，所以拿它去 Harbor 按 tag 搜就能定位镜像。
        "build": buildinfo.snapshot(),
    }


# --------------------------------------------------------------------------- Web UI（Vue SPA 托管）
# 必须最后注册：/api/* 与探活端点先匹配，其余 /ui/* 由静态文件 + SPA 回落接管。
mount_bigscreen3d(app)  # 大屏 = IQE 同源子路径 /bigscreen3d/（SPA 挂载仍然最后注册）
mount_web_ui(app)
