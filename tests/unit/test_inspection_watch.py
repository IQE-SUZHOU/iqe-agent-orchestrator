"""watch 状态机（方案 §4）离线回归：一轮一个快照，全部用契约桩输出驱动。

被钉住的行为，一条都不能飘：

1) building=true → exec 记 done（本轮检查完成）、会话推进（watch_state.round+1）、按计划排复查；
2) building=false → 收口：FAILURE/ABORTED 提升建 task 进 triage 链路，SUCCESS 只收口；
   两种都让计划自动停（enabled=false + next_run_at=null + 清会话，可复活）；
3) "auto" 只在**新会话第一轮**解析 lastBuild；续盯绝不换号；解析失败 blocked 一轮不建会话；
4) 401/404/网络类失败：本轮 blocked，会话保留，照策略重试；超 max_watch_s → blocked(watch_timeout) 同样停；
5) 回执 ok 但缺 building（不是 watch 契约分支）→ blocked(watch_bad_output)，不猜。

命令与回执都用 stage-contracts 的 mode 级 schema 验一遍：契约即验收边界。
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import jsonschema
import pytest

import iqe_orchestrator.inspection as insp
from iqe_orchestrator.common.contracts import validate_stage_contract
from iqe_orchestrator.dispatch import StepResult
from iqe_orchestrator.inspection import InspectionRunner
from iqe_orchestrator.scan import ScanRunner

URL = "http://10.67.69.190:8080/job/compute/job/ROR/job/wsl/job/rocr-runtime_rocdxg_develop/trigger/"


def watch_out(building: bool, result: str | None = None, **extra) -> dict:
    return {
        "url": URL,
        "build": 2312,
        "building": building,
        "result": result,
        "duration_ms": 1012400 if not building else None,
        "build_url": f"{URL}2312/",
        **extra,
    }


class WatchDB:
    def __init__(self, plan: dict):
        self.plans = {plan["plan_id"]: dict(plan)}
        self.execs: list[dict] = []
        self.scans: list[dict] = []
        self.envs: dict = {}

    async def inspection_exec_open(
        self, *, exec_id, plan_id, scan_id, fire_reason, pipelines, watched=False
    ):
        self.execs.append(
            {
                "exec_id": exec_id,
                "plan_id": plan_id,
                "scan_id": scan_id,
                "pipelines": json.loads(json.dumps(pipelines)),
                "watched": watched,
                "status": "running",
                "counts": {},
                "error": None,
            }
        )

    async def inspection_exec_close(self, exec_id, status, counts, error):
        for e in reversed(self.execs):
            if e["exec_id"] == exec_id:
                e.update(status=status, counts=counts, error=error)

    async def inspection_plan_get(self, plan_id):
        return self.plans.get(plan_id)

    async def inspection_plan_update(self, plan_id, **fields):
        row = self.plans[plan_id]
        row.update(fields)
        return row

    async def jenkins_env_get(self, env_id):
        return self.envs.get(env_id)

    async def scan_open(self, scan_id, run_id, scenario):
        self.scans.append({"scan_id": scan_id, "scenario": scenario, "status": "running"})

    async def scan_close(self, scan_id, status, counts, error, dispatch_task_ids=None):
        for s in self.scans:
            if s["scan_id"] == scan_id:
                s.update(status=status, counts=counts, error=error)


class WatchGW:
    """假网关：按脚本序列回放回执；序列耗尽沿用最后一个。"""

    def __init__(self, results: list[StepResult]):
        self.results = results
        self.dispatched: list[dict] = []
        self.events: list[dict] = []
        self.n = 0

    async def dispatch(self, **kw) -> StepResult:
        self.dispatched.append(kw)
        res = self.results[min(self.n, len(self.results) - 1)]
        self.n += 1
        return res

    async def publish_event(self, *, rk: str, correlation_id: str, data: dict):
        self.events.append({"rk": rk, "data": data})


def ok(out: dict) -> StepResult:
    return StepResult(
        stage="monitor", step_id="w", attempt=1, key="k", status="ok", output=out, error=None,
        latency_ms=100,
    )


def err(code: str) -> StepResult:
    return StepResult(
        stage="monitor", step_id="w", attempt=1, key="k", status="blocked", output={},
        error={"code": code, "detail": code}, latency_ms=50,
    )


class WatchEngine:
    def __init__(self):
        self.tasks: list[dict] = []

    async def start_task(self, **kw) -> str:
        self.tasks.append(kw)
        return kw.get("task_id") or "t-1"

    async def drain(self):
        return None


def watch_plan(**over) -> dict:
    row = {
        "plan_id": "plan-watch",
        "name": "盯 2312",
        "pipelines": [{"url": URL, "build": 2312}],
        "strategy": "interval",
        "params": {"interval_s": 600},
        "lookback": "24h",
        "scenario": None,
        "enabled": True,
        "next_run_at": datetime.now(UTC),
        "last_run_at": None,
        "last_scan_id": None,
        "last_error": None,
        "run_count": 0,
        "watch_state": None,
    }
    row.update(over)
    return row


def make(results: list[StepResult], plan: dict):
    db = WatchDB(plan)
    gw = WatchGW(results)
    engine = WatchEngine()
    runner = InspectionRunner(db, ScanRunner(db, gw, engine))
    return runner, db, gw, engine


# ────────────────────────────── 进行中 ──────────────────────────────


@pytest.mark.unit
def test_running_round_keeps_session_and_reschedules():
    runner, db, gw, engine = make([ok(watch_out(True))], watch_plan())
    res = asyncio.run(runner.run_plan(db.plans["plan-watch"], fire_reason="schedule"))
    assert res["status"] == "watching"
    cmd = gw.dispatched[0]
    assert cmd["step_id"] == "watch1" and cmd["payload"]["build"] == 2312
    # 命令与回执都必须是契约内的形状
    jsonschema.validate(
        instance={"mode": "scan", "input": cmd["payload"]},
        schema=validate_stage_contract("monitor", "input", "scan"),
    )
    jsonschema.validate(instance=watch_out(True), schema=validate_stage_contract("monitor", "output", "scan"))
    e = db.execs[0]
    assert e["watched"] is True and e["status"] == "done"
    assert e["counts"] == {
        "round": 1, "build": 2312, "build_resolved": False, "tasks_created": 0,
        "building": True, "result": None,
    }
    ws = db.plans["plan-watch"]["watch_state"]
    assert ws["build"] == 2312 and ws["round"] == 1
    assert db.plans["plan-watch"]["enabled"] is True
    assert db.plans["plan-watch"]["next_run_at"] is not None, "还在盯：照策略排复查"
    assert engine.tasks == [], "进行中不建 task"


# ────────────────────────────── 收口 ──────────────────────────────


@pytest.mark.unit
def test_finished_failure_promotes_task_and_auto_stops():
    db_plan = watch_plan(
        watch_state={
            "build": 2312, "round": 4, "session": "S1",
            "started_at": (datetime.now(UTC) - timedelta(minutes=30)).isoformat(),
            "dispatch_task_id": "d0",
        }
    )
    out = watch_out(False, "FAILURE", log_excerpt="Finished: FAILURE")
    runner, db, gw, engine = make([ok(out)], db_plan)
    res = asyncio.run(runner.run_plan(db.plans["plan-watch"], fire_reason="schedule"))
    assert res["status"] == "done" and res["counts"]["tasks_created"] == 1
    assert gw.dispatched[0]["step_id"] == "watch5", "续盯第 5 轮，号不换"
    assert gw.dispatched[0]["payload"]["build"] == 2312
    assert len(engine.tasks) == 1
    t = engine.tasks[0]
    assert t["pipeline"] == "compute/ROR/wsl/rocr-runtime_rocdxg_develop", "job 口径：url 解析兜底"
    assert t["pipeline_url"] == URL and t["obs"]["result"] == "FAILURE"
    assert db.execs[0]["status"] == "done" and db.execs[0]["counts"]["result"] == "FAILURE"
    row = db.plans["plan-watch"]
    assert row["enabled"] is False and row["next_run_at"] is None
    assert row["watch_state"] is None, "会话收口即清"
    ev = [e for e in gw.events if e["rk"] == "ci.event.task.created"]
    assert ev and ev[0]["data"]["watch"] is True


@pytest.mark.unit
def test_finished_success_closes_without_task():
    runner, db, _gw, engine = make([ok(watch_out(False, "SUCCESS"))], watch_plan())
    res = asyncio.run(runner.run_plan(db.plans["plan-watch"], fire_reason="schedule"))
    assert res["status"] == "done" and engine.tasks == []
    row = db.plans["plan-watch"]
    assert row["enabled"] is False and row["watch_state"] is None


# ────────────────────────────── auto 定号 ──────────────────────────────


@pytest.mark.unit
def test_auto_resolves_last_build_once_per_session(monkeypatch):
    calls = {"n": 0}

    async def fake_last(url, creds=None):
        calls["n"] += 1
        return 2312

    monkeypatch.setattr(insp, "last_build_number", fake_last)
    plan = watch_plan(pipelines=[{"url": URL, "build": "auto"}])
    runner, db, gw, _engine = make([ok(watch_out(True)), ok(watch_out(True))], plan)
    asyncio.run(runner.run_plan(db.plans["plan-watch"], fire_reason="schedule"))
    assert gw.dispatched[0]["payload"]["build"] == 2312
    assert calls["n"] == 1
    db.plans["plan-watch"]["next_run_at"] = datetime.now(UTC)
    asyncio.run(runner.run_plan(db.plans["plan-watch"], fire_reason="schedule"))
    assert calls["n"] == 1, "续盯绝不重新定号"
    assert gw.dispatched[1]["payload"]["build"] == 2312


@pytest.mark.unit
def test_auto_resolve_failure_blocks_round_without_session(monkeypatch):
    from iqe_orchestrator.common.jenkins import JenkinsError

    async def nope(url, creds=None):
        raise JenkinsError("not_found", "还没有任何构建")

    monkeypatch.setattr(insp, "last_build_number", nope)
    plan = watch_plan(pipelines=[{"url": URL, "build": "auto"}])
    runner, db, gw, _engine = make([ok(watch_out(True))], plan)
    res = asyncio.run(runner.run_plan(db.plans["plan-watch"], fire_reason="schedule"))
    assert res["status"] == "blocked" and res["error"]["code"] == "not_found"
    assert gw.dispatched == [], "没定出号就不下发"
    assert db.plans["plan-watch"]["watch_state"] is None
    assert db.plans["plan-watch"]["enabled"] is True, "定号失败只是这轮 blocked，计划照排重试"


# ────────────────────────────── 失败与超时 ──────────────────────────────


@pytest.mark.unit
def test_round_error_keeps_session_for_retry():
    runner, db, _gw, _engine = make([err("auth")], watch_plan())
    res = asyncio.run(runner.run_plan(db.plans["plan-watch"], fire_reason="schedule"))
    assert res["status"] == "blocked"
    ws = db.plans["plan-watch"]["watch_state"]
    assert ws and ws["build"] == 2312 and ws["round"] == 1, "会话保留，下一轮盯同一个号"
    assert db.plans["plan-watch"]["enabled"] is True
    assert db.execs[0]["status"] == "blocked" and db.execs[0]["error"]["code"] == "auth"


@pytest.mark.unit
def test_bad_output_without_building_is_named_not_guessed():
    runner, db, _gw, _engine = make([ok({"scan_id": "01X", "observations": [], "counts": {}})], watch_plan())
    res = asyncio.run(runner.run_plan(db.plans["plan-watch"], fire_reason="schedule"))
    assert res["status"] == "blocked" and res["error"]["code"] == "watch_bad_output"
    assert db.plans["plan-watch"]["watch_state"] is not None, "形状不对不结束会话，重试并看时限"


@pytest.mark.unit
def test_watch_timeout_blocks_and_stops():
    stale = watch_plan(
        params={"interval_s": 600, "max_watch_s": 3600},
        watch_state={
            "build": 2312, "round": 9, "session": "S1",
            "started_at": (datetime.now(UTC) - timedelta(hours=2)).isoformat(),
            "dispatch_task_id": "d0",
        }
    )
    runner, db, gw, _engine = make([ok(watch_out(True))], stale)
    res = asyncio.run(runner.run_plan(db.plans["plan-watch"], fire_reason="schedule"))
    assert res["status"] == "blocked" and res["error"]["code"] == "watch_timeout"
    assert gw.dispatched == [], "超时轮不再下发"
    row = db.plans["plan-watch"]
    assert row["enabled"] is False and row["watch_state"] is None


# ────────────────────────────── 改目标即换会话 ──────────────────────────────


@pytest.mark.unit
def test_update_watch_target_resets_session():
    plan = watch_plan(
        watch_state={"build": 2312, "round": 3, "session": "S1",
                     "started_at": datetime.now(UTC).isoformat(), "dispatch_task_id": "d0"}
    )
    db = WatchDB(plan)
    runner = InspectionRunner(db, ScanRunner(db, WatchGW([]), WatchEngine()))
    updated = asyncio.run(runner.update_plan("plan-watch", pipelines=[{"url": URL, "build": 2313}]))
    assert updated["watch_state"] is None, "换号即换会话：绝不拿旧会话盯新构建"
    updated = asyncio.run(runner.update_plan("plan-watch", enabled=False))
    assert updated["watch_state"] is None and updated["pipelines"][0]["build"] == 2313
