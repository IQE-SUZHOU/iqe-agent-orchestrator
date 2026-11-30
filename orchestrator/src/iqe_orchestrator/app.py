"""编排层服务入口：LangGraph 引擎 + 总线网关 + Admin API + Web UI（Vue SPA 托管）。"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from iqe_orchestrator.common import bus as bus_mod
from iqe_orchestrator.common import contract_versions as contract_ver
from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.contracts import mode_authority, path_matrix
from iqe_orchestrator.common.db import DB
from iqe_orchestrator.common.envelope import make_command, now_iso, ulid
from iqe_orchestrator.common.logs import counters, log_with, setup_logging
from iqe_orchestrator.common.mock import Fixtures

from . import agents_catalog
from .dispatch import BusGateway
from .graph import CaseEngine
from .plan import LLMPlanner, PlanResolver, PlanStore
from .reporting import trigger_daily
from .scan import ScanRunner
from .scheduler import Scheduler
from .web import mount_web_ui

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
    jobs_filter: list[str] | None = None
    wait: bool = True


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


class InjectRequest(BaseModel):
    kind: str  # bad_command | duplicate_command
    stage: str = "triage"
    mode: str = "classify"
    case_id: str | None = None
    step_id: str = "x1"
    attempt: int = 1
    publish_times: int = 2


class Runtime:
    def __init__(self) -> None:
        self.db: DB | None = None
        self.bus: bus_mod.Bus | None = None
        self.gw: BusGateway | None = None
        self.resolver: PlanResolver | None = None
        self.planner: LLMPlanner | None = None
        self.store: PlanStore | None = None
        self.engine: CaseEngine | None = None
        self.runner: ScanRunner | None = None
        self.scheduler: Scheduler | None = None
        self.saver: AsyncPostgresSaver | None = None
        self.ckpt_pool: AsyncConnectionPool | None = None
        self.started_at = now_iso()
        #: hotreload.startup() 的结果：生效的节点配置世代摘要。
        self.nodes_config: dict[str, object] = {}


RT = Runtime()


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
    RT.engine = CaseEngine(RT.db, RT.gw, RT.resolver, RT.planner, RT.store, RT.saver)
    RT.runner = ScanRunner(RT.db, RT.gw, RT.engine)
    RT.scheduler = Scheduler(RT.runner, RT.db)
    await RT.scheduler.start()
    RT.ready = True  # /readyz 的门闩：k8s readinessProbe 打的就是 /readyz
    log_with(
        log,
        "info",
        "orchestrator_ready",
        workflows=n,
        plan_mode=cfg.plan_mode,
        pg=cfg.pg_dsn.split("@")[-1],
        amqp=cfg.amqp_url.split("@")[-1],
    )
    yield
    await RT.scheduler.stop_all()
    await RT.engine.drain()
    await RT.gw.stop()
    await RT.bus.close()
    await RT.ckpt_pool.close()
    await RT.db.close()


app = FastAPI(title="CI Triage Orchestrator", lifespan=lifespan)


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
    return PlainTextResponse(counters.render(), media_type="text/plain")


# --------------------------------------------------------------------------- 扫描 / 日报
@app.post("/api/scan")
async def api_scan(req: ScanRequest):
    res = await RT.runner.run_scan(
        scenario=req.scenario,
        lookback=req.lookback,
        jobs_filter=req.jobs_filter,
        wait_cases=req.wait,
    )
    return res


@app.get("/api/scans")
async def api_scans(limit: int = 30):
    return {"items": await RT.db.list_scans(limit)}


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


# --------------------------------------------------------------------------- Case 查询
@app.get("/api/cases")
async def api_cases(
    status: str | None = None,
    signal: str | None = None,
    plan_source: str | None = None,
    limit: int = 100,
):
    items = await RT.db.list_cases(
        status=status, signal=signal, plan_source=plan_source, limit=limit
    )
    for c in items:
        c["progress"] = c.get("progress") or {}
    return {"items": items, "count": len(items)}


@app.get("/api/cases/{case_id}")
async def api_case(case_id: str):
    case = await RT.db.get_case(case_id)
    if not case:
        raise HTTPException(404, "case_not_found")
    plan = await RT.db.get_plan(case_id)
    trace = await RT.db.trace(case_id)
    ev = await RT.db.evidence(case_id)
    return {"case": case, "plan": plan, "trace": trace, "evidence": ev}


@app.get("/api/cases/{case_id}/trace")
async def api_case_trace(case_id: str):
    if not await RT.db.get_case(case_id):
        raise HTTPException(404, "case_not_found")
    return {"items": await RT.db.trace(case_id)}


@app.get("/api/cases/{case_id}/plan")
async def api_case_plan(case_id: str):
    row = await RT.db.get_plan(case_id)
    if not row:
        raise HTTPException(404, "plan_not_found")
    return row


@app.get("/api/cases/{case_id}/plan.yaml", response_class=PlainTextResponse)
async def api_case_plan_yaml(case_id: str):
    row = await RT.db.get_plan(case_id)
    if not row:
        raise HTTPException(404, "plan_not_found")
    text = RT.store.read(case_id, row["plan_id"])
    if text is None:
        raise HTTPException(404, "plan_file_missing")
    return PlainTextResponse(text, media_type="application/yaml")


@app.post("/api/cases/{case_id}/replay")
async def api_case_replay(case_id: str):
    res = await RT.engine.replay_case(case_id)
    if not res.get("ok"):
        raise HTTPException(404, res.get("reason", "replay_failed"))
    await asyncio.sleep(0.2)
    await RT.engine.drain()
    return res


@app.get("/api/cases/{case_id}/evidence")
async def api_case_evidence(case_id: str):
    return {"items": await RT.db.evidence(case_id)}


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
    """保存某个 mode 某个方向的契约。校验不过返回 422 + 字段级错误。"""
    errors = agents_catalog.validate_content(mode_key, direction, body.content)
    if errors:
        return JSONResponse(status_code=422, content={"ok": False, "errors": errors})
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
    }


@app.post("/api/agents/contracts/validate")
async def api_agent_contract_validate(body: AgentContractValidateBody):
    errors = agents_catalog.validate_content(body.mode_key, body.direction, body.content)
    return {"ok": not errors, "errors": errors}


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


@app.get("/api/dlq")
async def api_dlq(limit: int = 20):
    async with RT.db.pool.acquire() as conn:
        rows = await conn.fetch(
            "select id, stage, idempotency_key, case_id, reason, left(body,600) as body,"
            " created_at from dlq order by id desc limit $1",
            limit,
        )
    return {"items": [dict(r) for r in rows]}


@app.get("/api/stats")
async def api_stats():
    async with RT.db.pool.acquire() as conn:
        cases = await conn.fetch(
            "select status, signal, plan_source, count(*) n from cases group by 1,2,3"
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
        "cases": [dict(r) for r in cases],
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
    case_id = req.case_id or f"inject-{ulid()[:12]}"
    payload = {
        "mode": req.mode if req.kind == "duplicate_command" else "bogus_mode",
        "input": {
            "case_id": case_id,
            "source": "mock",
            "job": "inject-job",
            "signal": "error",
            "rca": "test",
            "confidence": 0.7,
            "key_frames": ["frame-1"],
            "repro_attempted": False,
            "evidence_count": 1,
            "loop_seq": 1,
        },
    }
    env = make_command(
        stage=req.stage,
        action=payload["mode"],
        case_id=case_id,
        run_id=f"inject-{ulid()[:8]}",
        step_id=req.step_id,
        attempt=req.attempt,
        payload=payload,
        mode=payload["mode"],
        scenario_hint="default",
    )
    env["idempotency_key"] = f"{case_id}:{req.step_id}:{req.attempt}"
    await RT.gw.publish_command_only(env)
    times = req.publish_times if req.kind == "duplicate_command" else 1
    for _ in range(times - 1):
        await RT.gw.publish_command_only(env)
    await asyncio.sleep(2.5)
    async with RT.db.pool.acquire() as conn:
        ev = await conn.fetchval("select count(*) from evidence where case_id=$1", case_id)
        dlq = await conn.fetchval(
            "select count(*) from dlq where idempotency_key=$1", env["idempotency_key"]
        )
    return {
        "idempotency_key": env["idempotency_key"],
        "case_id": case_id,
        "published": times,
        "evidence_rows": ev,
        "dlq_rows": dlq,
    }


# --------------------------------------------------------------------------- 聚合查询（Vue SPA 专用）
@app.get("/api/cases/{case_id}/detail")
async def api_case_detail(case_id: str):
    """Case 详情页一次取齐的聚合视图（旧 Jinja 详情页的服务端拼装搬进 JSON API）。"""
    case = await RT.db.get_case(case_id)
    if not case:
        raise HTTPException(404, "case_not_found")
    plan = await RT.db.get_plan(case_id)
    trace = await RT.db.trace(case_id)
    ev = await RT.db.evidence(case_id)
    async with RT.db.pool.acquire() as conn:
        tickets = [
            dict(r) for r in await conn.fetch("select * from tickets where case_id=$1", case_id)
        ]
        reviews = [
            dict(r)
            for r in await conn.fetch("select * from reviews where case_id=$1 order by id", case_id)
        ]
        remediations = [
            dict(r)
            for r in await conn.fetch("select * from remediations where case_id=$1", case_id)
        ]
        verifications = [
            dict(r)
            for r in await conn.fetch("select * from verifications where case_id=$1", case_id)
        ]
        regressions = [
            dict(r) for r in await conn.fetch("select * from regressions where case_id=$1", case_id)
        ]
        kb_entries = [
            dict(r)
            for r in await conn.fetch(
                "select * from kb_entries where case_id=$1 order by id desc", case_id
            )
        ]
    plan_yaml = RT.store.read(case_id, plan["plan_id"]) if plan else None
    return {
        "case": case,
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


@app.get("/api/totals")
async def api_totals():
    """首页 KPI 计数。"""
    async with RT.db.pool.acquire() as conn:
        cases_n = await conn.fetchval("select count(*) from cases")
        runs_n = await conn.fetchval("select count(*) from stage_runs")
        plans_n = await conn.fetchval("select count(*) from plans")
        ev_n = await conn.fetchval("select count(*) from evidence")
        dlq_n = await conn.fetchval("select count(*) from dlq")
    return {
        "cases": cases_n,
        "stage_runs": runs_n,
        "plans": plans_n,
        "evidence": ev_n,
        "dlq": dlq_n,
    }


@app.get("/api/counters", response_class=PlainTextResponse)
async def api_counters():
    """进程内计数器（Prometheus 文本的独立取用口，运行状态页用）。"""
    return PlainTextResponse(counters.render())


@app.get("/api/config")
async def api_config():
    """UI 面板只读配置快照。"""
    from . import hotreload

    return {
        "plan_mode": cfg.plan_mode,
        "scan_interval_s": cfg.monitor_scan_interval_s,
        "repro_enabled": cfg.repro_enabled,
        "ticket_autocreate": cfg.ticket_autocreate,
        "nodes": hotreload.status(),
    }


# --------------------------------------------------------------------------- Web UI（Vue SPA 托管）
# 必须最后注册：/api/* 与探活端点先匹配，其余 /ui/* 由静态文件 + SPA 回落接管。
mount_web_ui(app)
