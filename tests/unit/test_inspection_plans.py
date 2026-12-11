"""为什么这组测试存在：巡检改成「计划驱动」以后，最容易坏的是三件事，全都不能靠肉眼确认。

1) **排期算错**：策略 daily/cron 的时刻是按 `params.tz` 判定的。编排层跑在 UTC 的 Pod 里，
   用户在 UI 里写「每天 09:30」想的是本地时间 —— 一旦时区口径飘了，计划会在 17:30 跑，
   而且看起来完全正常。所以这里把「哪个时区的 09:30」钉成断言。
2) **下发的 JSON 不合法**：编排层是总线上唯一的写方，命令进 `ci.cmd.monitor.scan` 前会按
   `schemas/stage-contracts.json` 校验；形状错了不会报错，会被丢进 `q.dlq`，
   巡检页上只看得到「blocked」。所以这里用**同一份契约**（validate_stage_contract）验一遍。
3) **排期被错误挪动**：「立即执行」按钮不该把「每天 09:30」挪成「按下的那一刻 +1 天」；
   `once` 跑完必须排空（否则每 15 秒一轮 tick 会把它反复触发）。

离线测试：不连 broker、不连库 —— Gateway / DB / Engine 都用假的，只验编排层自己的逻辑。
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import jsonschema
import pytest

from iqe_orchestrator.common.contracts import validate_stage_contract
from iqe_orchestrator.common.ids import dispatch_id_of, segments, trigger_rand
from iqe_orchestrator.dispatch import StepResult
from iqe_orchestrator.inspection import (
    InspectionRunner,
    StrategyError,
    next_run_at,
    normalize_plan,
)
from iqe_orchestrator.scan import ScanRunner

SH = ZoneInfo("Asia/Shanghai")
TZ = {"tz": "Asia/Shanghai"}


def _job_suffix(task_id: str, dispatch_task_id: str) -> str:
    """取 taskid 的第三段（下发 id 之后那截）：单 job 是 "0"，多 job 是新的 16 位随机。"""
    prefix = f"{dispatch_task_id}_"
    return task_id[len(prefix) :] if task_id.startswith(prefix) else ""


def at(text: str) -> datetime:
    """测试里的「after」一律给 Asia/Shanghai 的时刻，跟 UI 上用户看到的对齐。"""
    return datetime.fromisoformat(text).replace(tzinfo=SH)


# ───────────────────────────────── 排期 ─────────────────────────────────

SCHEDULE_CASES = [
    # (策略, params, after, 期望的下次时刻) —— 全部按 Asia/Shanghai 表述
    ("once", {}, "2026-12-01T10:00:00", "2026-12-01T10:00:00"),
    ("interval", {"interval_s": 3600}, "2026-12-01T10:00:00", "2026-12-01T11:00:00"),
    (
        "interval",
        {"interval_s": 900},
        "2026-12-01T23:30:00",
        "2026-12-01T23:45:00",
    ),  # 900 秒 = 15 分钟，跨不过分钟，也不跨日
    ("at", {"at": "2026-12-05T07:30", **TZ}, "2026-12-01T10:00:00", "2026-12-05T07:30:00"),
    # 带偏移的时间串照它自己：07:30Z == 15:30 上海
    ("at", {"at": "2026-12-05T07:30:00+00:00", **TZ}, "2026-12-01T10:00:00", "2026-12-05T15:30:00"),
    ("daily", {"daily_at": "09:30", **TZ}, "2026-12-01T08:00:00", "2026-12-01T09:30:00"),
    # 正好落在当下这一刻：不算「已到点」，排到明天，避免同一分钟跑两轮
    ("daily", {"daily_at": "09:30", **TZ}, "2026-12-01T09:30:00", "2026-12-02T09:30:00"),
    # 同一个 09:30，换成 UTC 口径就是上海的 17:30 —— 时区必须参与计算
    ("daily", {"daily_at": "09:30", "tz": "UTC"}, "2026-12-01T08:00:00", "2026-12-01T17:30:00"),
    # 2026-12-05 是周六：工作日 cron 必须跳到周一
    ("cron", {"cron": "30 9 * * 1-5", **TZ}, "2026-12-05T12:00:00", "2026-12-07T09:30:00"),
    ("cron", {"cron": "*/15 * * * *", **TZ}, "2026-12-01T10:07:00", "2026-12-01T10:15:00"),
    ("cron", {"cron": "0 12 1,15 * *", **TZ}, "2026-12-01T13:00:00", "2026-12-15T12:00:00"),
    ("cron", {"cron": "0 0 1 1 *", **TZ}, "2026-12-01T00:00:00", "2027-01-01T00:00:00"),
    # cron 里 0 和 7 都是周日
    ("cron", {"cron": "0 0 * * 0", **TZ}, "2026-12-01T00:00:00", "2026-12-06T00:00:00"),
    ("cron", {"cron": "0 0 * * 7", **TZ}, "2026-12-01T00:00:00", "2026-12-06T00:00:00"),
    # 标准 cron：日与周都限定时，满足其一即可（13 号 / 每周一）
    ("cron", {"cron": "0 0 13 * 1", **TZ}, "2026-12-01T00:00:00", "2026-12-07T00:00:00"),
]


@pytest.mark.unit
@pytest.mark.parametrize("strategy,params,after,want", SCHEDULE_CASES)
def test_next_run_at_is_the_time_the_user_meant(strategy, params, after, want):
    got = next_run_at(strategy, params, after=at(after)).astimezone(SH)
    assert got.isoformat().startswith(want), f"{strategy} {params} → {got.isoformat()}，期望 {want}"
    assert got.tzinfo is not None, "排期时刻必须带时区，否则落库和显示都会飘"


BAD = [
    ("interval", {"interval_s": 5}, "间隔太短"),
    ("interval", {}, "缺 interval_s"),
    ("interval", {"interval_s": 40 * 24 * 3600}, "间隔超过 30 天"),
    ("daily", {"daily_at": "9:75", **TZ}, "分钟越界"),
    ("daily", {}, "缺 daily_at"),
    ("cron", {"cron": "* * *", **TZ}, "段数不对"),
    ("cron", {"cron": "0 0 32 * *", **TZ}, "日越界"),
    ("cron", {"cron": "0 0 * 13 *", **TZ}, "月越界"),
    ("cron", {"cron": "0 0 * * 1-9", **TZ}, "周越界"),
    ("cron", {"cron": "0 0 * * mon", **TZ}, "不认英文星期名"),
    ("cron", {"cron": "0 0 * * 1-5", "tz": "Mars/Olympus"}, "时区名不存在"),
    ("weekly", {}, "策略不存在"),
]


@pytest.mark.unit
@pytest.mark.parametrize("strategy,params,why", BAD)
def test_bad_strategy_input_is_rejected(strategy, params, why):
    with pytest.raises(StrategyError):
        next_run_at(strategy, params, after=at("2026-12-01T10:00:00"))


@pytest.mark.unit
def test_plan_pipelines_are_strict_unified_entries():
    """统一形状 {url, build?, env_id?}：url 必填、尾斜杠补齐、去重；旧形状一律 422。"""
    plan = normalize_plan(
        name="unified entries",
        pipelines=[
            {"url": "http://h/job/a/", "build": None, "env_id": "01ENV"},
            {"url": "http://h/job/a", "build": None, "env_id": "01ENV"},  # 与上一条归一后重复
            {"url": "http://h/job/b", "env_id": ""},
        ],
        strategy="interval",
        params={"interval_s": 600},
        lookback="24h",
        scenario=None,
        enabled=True,
    )
    assert plan["pipelines"] == [
        {"url": "http://h/job/a/", "build": None, "env_id": "01ENV"},
        {"url": "http://h/job/b/", "build": None},
    ], "归一去重；空 env_id 不落键"
    for bad in (
        ["legacy-plain"],  # 旧字符串形状
        [{"name": "jobA"}],  # 缺 url
        [{"url": "not-a-url"}],
        [{"url": "http://h/a", "build": 0}],
        [{"url": "http://h/a", "build": False}],
        [{"url": "http://h/a", "build": 3}, {"url": "http://h/a", "build": 4}],  # 两个 watch
        [{"url": "http://h/a", "build": 3}, {"url": "http://h/b"}],  # watch 混扫描
    ):
        with pytest.raises(StrategyError):
            normalize_plan(
                name="bad",
                pipelines=bad,
                strategy="interval",
                params={"interval_s": 600},
                lookback="24h",
                scenario=None,
                enabled=True,
            )


@pytest.mark.unit
def test_watch_entry_accepts_manual_and_auto_build_and_max_watch_s():
    for build in (2312, "auto"):
        plan = normalize_plan(
            name="watch",
            pipelines=[{"url": "http://h/trigger/", "build": build}],
            strategy="interval",
            params={"interval_s": 300, "max_watch_s": 7200},
            lookback="24h",
            scenario=None,
            enabled=True,
        )
        assert plan["pipelines"][0]["build"] == build
        assert plan["params"]["max_watch_s"] == 7200
    for bad_watch_s in (60, 30 * 24 * 3600, "1h"):
        with pytest.raises(StrategyError):
            normalize_plan(
                name="watch",
                pipelines=[{"url": "http://h/trigger/", "build": "auto"}],
                strategy="interval",
                params={"interval_s": 300, "max_watch_s": bad_watch_s},
                lookback="24h",
                scenario=None,
                enabled=True,
            )


@pytest.mark.unit
def test_plan_validation_is_strict_where_silence_would_be_expensive():
    plan = normalize_plan(
        name="  SUT 每日巡检  ",
        pipelines=[{"url": "http://h/job/ci-infra"}, {"url": "http://h/team/folder/job-a"}],
        strategy="cron",
        params={"cron": "30 9 * * 1-5"},
        lookback="6h",
        scenario=None,
        enabled=True,
    )
    assert plan["name"] == "SUT 每日巡检"
    assert [p["url"] for p in plan["pipelines"]] == [
        "http://h/job/ci-infra/",
        "http://h/team/folder/job-a/",
    ], "尾斜杠补齐，文件夹路径原样保留"
    # 没写 tz 就补服务器的时区，并且把它写进 params：UI 之后能显示「每天 09:30（UTC）」这种话
    assert plan["params"]["tz"]

    for kw, _why in [
        (
            {
                "name": "",
                "pipelines": [{"url": "http://h/a"}],
                "strategy": "once",
                "params": {},
                "lookback": "24h",
                "scenario": None,
                "enabled": True,
            },
            "计划名不能空",
        ),
        (
            {
                "name": "x",
                "pipelines": [],
                "strategy": "once",
                "params": {},
                "lookback": "24h",
                "scenario": None,
                "enabled": True,
            },
            "至少一条 pipeline",
        ),
        (
            {
                "name": "x",
                "pipelines": [{"url": f"http://h/j{i}"} for i in range(21)],
                "strategy": "once",
                "params": {},
                "lookback": "24h",
                "scenario": None,
                "enabled": True,
            },
            "pipeline 数量超契约上限",
        ),
        (
            {
                "name": "x",
                "pipelines": [{"url": "http://h/a"}],
                "strategy": "once",
                "params": {"cron": "0 0 * * *"},
                "lookback": "24h",
                "scenario": None,
                "enabled": True,
            },
            "once 不接受 cron（存下来不生效最坑）",
        ),
        (
            {
                "name": "x",
                "pipelines": [{"url": "http://h/a"}],
                "strategy": "interval",
                "params": {"interval_s": 60, "tz": "UTC"},
                "lookback": "24h",
                "scenario": None,
                "enabled": True,
            },
            "interval 不接受 tz",
        ),
        (
            {
                "name": "x",
                "pipelines": [{"url": "http://h/a"}],
                "strategy": "daily",
                "params": {"daily_at": "09:30", **TZ},
                "lookback": "169h",
                "scenario": None,
                "enabled": True,
            },
            "lookback 超过 168h",
        ),
        (
            {
                "name": "x",
                "pipelines": [{"url": "http://h/a"}],
                "strategy": "daily",
                "params": {"daily_at": "09:30", **TZ},
                "lookback": "24x",
                "scenario": None,
                "enabled": True,
            },
            "lookback 形状",
        ),
    ]:
        with pytest.raises(StrategyError):
            normalize_plan(**kw)


@pytest.mark.unit
def test_lookback_upper_bound_is_measured_in_seconds():
    """上限按秒算：正好一周放行，"8d"（=192h）挡住。

    早先拿字符串比："168h" 这个合法上限自己被拒，"8d" 反倒漏过去。
    """
    ok = normalize_plan(
        name="x",
        pipelines=[{"url": "http://h/a"}],
        strategy="once",
        params={},
        lookback="168h",
        scenario=None,
        enabled=True,
    )
    assert ok["lookback"] == "168h"
    for too_long in ("169h", "8d", "9999h"):
        with pytest.raises(StrategyError):
            normalize_plan(
                name="x",
                pipelines=["a"],
                strategy="once",
                params={},
                lookback=too_long,
                scenario=None,
                enabled=True,
            )


@pytest.mark.unit
def test_params_can_be_omitted_but_must_be_an_object():
    """`once` 没有参数：不传 / 传 null 都要能建（HTTP 模型里 params 就是 dict|None）。"""
    for omitted in (None, {}):
        plan = normalize_plan(
            name="跑一轮",
            pipelines=[{"url": "http://h/a"}],
            strategy="once",
            params=omitted,
            lookback="24h",
            scenario=None,
            enabled=True,
        )
        assert plan["params"] == {}
    # 非对象的 params 仍然要挡住（否则 set(raw_params) 会拿到字符）
    with pytest.raises(StrategyError):
        normalize_plan(
            name="x",
            pipelines=[{"url": "http://h/a"}],
            strategy="once",
            params="cron",
            lookback="24h",
            scenario=None,
            enabled=True,
        )


# ───────────────────── 到点下发：假总线 / 假库 / 假引擎 ─────────────────────

MONITOR_OUTPUT = {
    "scan_id": "s1",
    "observations": [
        {
            "source": "jenkins",
            "job": "ci-infra",
            "build": 42,
            "result": "FAILURE",
            "signal": "error",
        },
        {
            "source": "jenkins",
            "job": "ci-infra",
            "build": 43,
            "result": "SUCCESS",
            "signal": "none",
        },
    ],
    "counts": {"observed": 2, "promoted": 1, "suppressed": 0},
}


class FakeGateway:
    """只记录「编排层要往总线发什么」，不真的连 RabbitMQ。"""

    def __init__(self, status="ok", output=None, error=None):
        self.status, self.output, self.error = status, output or MONITOR_OUTPUT, error
        self.dispatched: list[dict] = []
        self.events: list[dict] = []

    async def dispatch(self, **kw) -> StepResult:
        self.dispatched.append(kw)
        return StepResult(
            stage=kw["stage"],
            step_id=kw["step_id"],
            attempt=kw["attempt"],
            key="k-" + str(len(self.dispatched)),
            status=self.status,
            output=self.output if self.status == "ok" else {},
            error=self.error,
            latency_ms=7,
        )

    async def publish_event(self, **kw) -> None:
        self.events.append(kw)


class FakeEngine:
    """替身引擎：只记「编排层让我起跑的是哪条 task、它是哪一次下发派生的」。

    签名必须跟 :meth:`iqe_orchestrator.graph.TaskEngine.start_task` 一致 —— 取消 subtask
    之后这里只有一把 task_id，外加 dispatch_task_id（哪次 monitor 触发）。
    """

    def __init__(self):
        self.tasks: list[dict] = []
        self.drained = 0

    async def start_task(
        self,
        *,
        obs,
        run_id,
        scan_id,
        task_id=None,
        dispatch_task_id=None,
        pipeline=None,
        pipeline_url=None,
        plan_key=None,
        start_step=None,
    ) -> str:
        self.tasks.append(
            {
                "obs": obs,
                "run_id": run_id,
                "scan_id": scan_id,
                "task_id": task_id,
                "dispatch_task_id": dispatch_task_id,
                "pipeline": pipeline,
                "pipeline_url": pipeline_url,
            }
        )
        return task_id or ""

    async def drain(self) -> None:
        self.drained += 1


class FakeDB:
    def __init__(self, plans=None):
        self.plans = {p["plan_id"]: dict(p) for p in (plans or [])}
        self.execs: list[dict] = []
        self.scans: list[dict] = []
        self.tasks: list[dict] = []
        self.due_queue: list[str] = []

    # —— ScanRunner 用的两张表 ——
    async def scan_open(self, scan_id, run_id, scenario):
        self.scans.append({"scan_id": scan_id, "scenario": scenario, "status": "running"})

    async def scan_close(self, scan_id, status, counts, error, dispatch_task_ids=None):
        for s in self.scans:
            if s["scan_id"] == scan_id:
                s.update(status=status, counts=counts, error=error)

    # —— tasks 表：巡检链路不再在这里建行（下发不占行，行由引擎按 job 建）——

    async def set_task_status(self, task_id, status, counts=None, error=None):
        for t in self.tasks:
            if t["task_id"] == task_id:
                t.update(status=status, counts=counts, error=error)

    # —— 巡检计划与台账 ——
    async def inspection_plan_get(self, plan_id):
        return dict(self.plans[plan_id]) if plan_id in self.plans else None

    async def inspection_plan_upsert(
        self,
        *,
        plan_id,
        name,
        pipelines,
        strategy,
        params,
        lookback,
        scenario,
        enabled,
        next_run_at,
    ):
        row = {
            "plan_id": plan_id,
            "name": name,
            "pipelines": list(pipelines),
            "strategy": strategy,
            "params": dict(params),
            "lookback": lookback,
            "scenario": scenario,
            "enabled": enabled,
            "next_run_at": next_run_at,
            "last_run_at": None,
            "last_scan_id": None,
            "last_error": None,
            "run_count": 0,
            "watch_state": None,
        }
        self.plans[plan_id] = row
        return dict(row)

    async def inspection_plan_update(self, plan_id, **fields):
        if plan_id not in self.plans:
            return None
        self.plans[plan_id].update(fields)
        return dict(self.plans[plan_id])

    async def due_inspection_plans(self, limit=10):
        return [dict(self.plans[i]) for i in self.due_queue[:limit]]

    async def list_inspection_plans(self, limit=50):
        return [dict(p) for p in self.plans.values()][:limit]

    async def delete_inspection_plan(self, plan_id):
        return self.plans.pop(plan_id, None) is not None

    async def inspection_exec_open(
        self, *, exec_id, plan_id, scan_id, fire_reason, pipelines, watched=False
    ):
        self.execs.append(
            {
                "exec_id": exec_id,
                "plan_id": plan_id,
                "scan_id": scan_id,
                "fire_reason": fire_reason,
                "pipelines": list(pipelines),
                "watched": watched,
                "status": "running",
                "started_at": datetime.now(UTC),
                "finished_at": None,
            }
        )

    async def inspection_exec_close(self, exec_id, status, counts, error):
        for e in self.execs:
            if e["exec_id"] == exec_id:
                e.update(status=status, counts=counts, error=error, finished_at=datetime.now(UTC))

    async def list_inspection_execs(self, plan_id=None, limit=20):
        # 与 db.py 的语义一致：plan_id 为 None = 跨计划台账，按开始时间倒序
        rows = [e for e in self.execs if plan_id is None or e["plan_id"] == plan_id]
        rows.sort(key=lambda e: e["started_at"], reverse=True)
        return [dict(e) for e in rows[:limit]]


def make_runner(plan=None, gateway=None, plans=None):
    db = FakeDB(plans or ([plan] if plan else []))
    gw = gateway or FakeGateway()
    engine = FakeEngine()
    runner = InspectionRunner(db, ScanRunner(db, gw, engine))
    return runner, db, gw, engine


def sample_plan(**over) -> dict:
    base = {
        "plan_id": "plan-1",
        "name": "SUT 每日巡检",
        "pipelines": [
            {"url": "http://h/job/ci-infra/", "build": None},
            {"url": "http://h/job/os-build/", "build": None},
        ],
        "strategy": "daily",
        "params": {"daily_at": "09:30", "tz": "Asia/Shanghai"},
        "lookback": "6h",
        "scenario": None,
        "enabled": True,
        "next_run_at": at("2026-12-01T09:30:00"),
        "last_run_at": None,
        "last_scan_id": None,
        "last_error": None,
        "run_count": 0,
    }
    base.update(over)
    return base


@pytest.mark.unit
def test_firing_pushes_a_contract_valid_json_command_to_monitor():
    # dev 依赖里没有 pytest-asyncio：测试入口保持同步，异步在下面跑
    asyncio.run(_firing_pushes_a_contract_valid_json_command_to_monitor())


async def _firing_pushes_a_contract_valid_json_command_to_monitor():
    """巡检到点做的事：把 JSON 任务发到 Monitor 订阅的队列。这里验形状。"""
    runner, db, gw, engine = make_runner(sample_plan())
    res = await runner.run_plan(sample_plan(), fire_reason="schedule")

    assert len(gw.dispatched) == 2, "每个条目一次下发（一次 monitor 触发）"
    assert [d["payload"]["url"] for d in gw.dispatched] == [
        "http://h/job/ci-infra/",
        "http://h/job/os-build/",
    ], "计划选中的条目就是拆分对象"
    assert all(d["payload"]["build"] is None for d in gw.dispatched), "窗口扫描：build 恒 null"
    assert len({d["payload"]["task_id"] for d in gw.dispatched}) == len(
        gw.dispatched
    ), "taskid 逐 pipeline 唯一"
    cmd = gw.dispatched[0]
    assert cmd["stage"] == "monitor" and cmd["mode"] == "scan"
    # v2：monitor 命令必须带任务标识，这里带的是**下发 id**（task_<ts32>_<rand16>，不占 tasks 行）
    did = cmd["task_id"]
    assert did and did == cmd["payload"]["task_id"], "信封与 payload 带同一个下发 id"
    assert dispatch_id_of(did) == did, "下发 id 本身就是前两截"
    assert segments(did)[0] == "task" and len(segments(did)) == 3, "下发 id 只有两截（无第三段）"
    assert cmd["scan_id"] == res["scan_id"]
    dispatch_ids = [d["payload"]["task_id"] for d in gw.dispatched]
    assert len(set(dispatch_ids)) == 2, "逐 pipeline 一次下发，触发随机段不许撞车"
    assert cmd["payload"]["lookback"] == "6h"
    insp = cmd["payload"]["inspection"]
    assert (
        insp["plan_id"] == "plan-1"
        and insp["strategy"] == "daily"
        and insp["fire_reason"] == "schedule"
    )

    # dispatch() 把 payload 包成 {"mode":…, "input":…} 再校验发布（dispatch.py:118）。
    # 校验不过的命令不会报错，而是进 q.dlq —— 所以这里用同一份契约先验一遍。
    envelope_payload = {"mode": cmd["mode"], "input": cmd["payload"]}
    jsonschema.validate(
        instance=envelope_payload, schema=validate_stage_contract("monitor", "input", "scan")
    )

    # 台账：先开（running）后关（done），并且带 scan_id 关联回 scans；tasks 逐 pipeline 一条
    assert db.execs[0]["status"] == "done"
    assert db.execs[0]["scan_id"] == res["scan_id"] == db.scans[0]["scan_id"]
    assert db.execs[0]["counts"]["promoted"] == 2, "两个 pipeline 各提升一条失败观测"
    assert db.execs[0]["counts"]["tasks_created"] == 4, "error+none 观测各建一个 task"
    assert [p["url"] for p in db.execs[0]["pipelines"]] == [
        "http://h/job/ci-infra/",
        "http://h/job/os-build/",
    ], "计划后来被改也不影响这轮的历史"
    assert db.execs[0]["watched"] is False, "扫描轮不打 watch 标"
    assert db.scans[0]["counts"]["plan_id"] == "plan-1"
    # 起跑的是 job 级 task（每 pipeline 两条观测 → 4 条），每条都挂得到一个下发 id
    assert [x["pipeline"] for x in engine.tasks] == [
        "ci-infra",
        "ci-infra",
        "ci-infra",
        "ci-infra",
    ], "job 口径优先采信 agent 回填的 obs.job（夹具两条下发回同一 job）"
    assert [x["pipeline_url"] for x in engine.tasks] == [
        "http://h/job/ci-infra/",
        "http://h/job/ci-infra/",
        "http://h/job/os-build/",
        "http://h/job/os-build/",
    ], "pipeline_url 记下发条目的 url，反查不丢"
    assert {x["dispatch_task_id"] for x in engine.tasks} == set(dispatch_ids)
    for x in engine.tasks:
        tail = _job_suffix(x["task_id"], x["dispatch_task_id"])
        assert re.fullmatch(r"[0-9a-f]{16}", tail), "这次下发有 2 个 job：第三段必须是新的 16 位随机"
    assert len({x["task_id"] for x in engine.tasks}) == 4, "taskid 逐 job 唯一"


@pytest.mark.unit
def test_schedule_advances_after_a_run_once_runs_once():
    asyncio.run(_schedule_advances_after_a_run_once_runs_once())


async def _schedule_advances_after_a_run_once_runs_once():
    runner, db, _gw, _e = make_runner(sample_plan(strategy="interval", params={"interval_s": 3600}))
    await runner.run_plan(db.plans["plan-1"], fire_reason="schedule")
    after = db.plans["plan-1"]
    assert after["run_count"] == 1 and after["last_scan_id"]
    assert after["next_run_at"] is not None and after["next_run_at"] > after["last_run_at"]

    once = make_runner(sample_plan(strategy="once", params={}))[0]
    plan = sample_plan(strategy="once", params={})
    await once.run_plan(plan, fire_reason="schedule")
    assert await once.get_plan("plan-1") is not None
    assert (
        once.db.plans["plan-1"]["next_run_at"] is None
    ), "once 跑完必须排空，否则 tick 会反复触发它"


@pytest.mark.unit
def test_manual_run_does_not_move_the_plans_own_schedule():
    asyncio.run(_manual_run_does_not_move_the_plans_own_schedule())


async def _manual_run_does_not_move_the_plans_own_schedule():
    plan = sample_plan()
    scheduled = plan["next_run_at"]
    runner, db, _gw, _e = make_runner(plan)
    await runner.run_plan(db.plans["plan-1"], fire_reason="manual", reschedule=False)
    assert db.plans["plan-1"]["next_run_at"] == scheduled, "「立即执行」不该改计划自己的下次时刻"
    assert db.plans["plan-1"]["run_count"] == 1
    assert db.execs[0]["fire_reason"] == "manual"


@pytest.mark.unit
def test_blocked_round_is_recorded_and_the_loop_keeps_running():
    asyncio.run(_blocked_round_is_recorded_and_the_loop_keeps_running())


async def _blocked_round_is_recorded_and_the_loop_keeps_running():
    gw = FakeGateway(
        status="blocked",
        output={},
        error={"code": "jenkins_not_configured", "detail": "没配 JENKINS_URL"},
    )
    runner, db, _gw, _e = make_runner(
        sample_plan(strategy="interval", params={"interval_s": 60}), gateway=gw
    )
    res = await runner.run_plan(db.plans["plan-1"], fire_reason="schedule")
    assert res["status"] == "blocked"
    assert db.execs[0]["status"] == "blocked"
    assert db.execs[0]["error"]["code"] == "jenkins_not_configured"
    assert db.plans["plan-1"]["last_error"]["code"] == "jenkins_not_configured"
    assert (
        db.plans["plan-1"]["next_run_at"] is not None
    ), "一轮失败不能让循环停摆，但失败要留在计划上"


@pytest.mark.unit
def test_tick_fires_each_due_plan_once_and_postpones_overlaps():
    asyncio.run(_tick_fires_each_due_plan_once_and_postpones_overlaps())


async def _tick_fires_each_due_plan_once_and_postpones_overlaps():
    plans = [
        sample_plan(plan_id="p-a"),
        sample_plan(plan_id="p-b", strategy="interval", params={"interval_s": 60}),
    ]
    runner, db, gw, _e = make_runner(plans=plans)
    db.due_queue = ["p-a", "p-b"]
    fired = await runner.tick()
    assert fired == 2 and len(gw.dispatched) == 4, "每条计划两条 pipeline 各一条命令"
    assert db.plans["p-a"]["run_count"] == 1 and db.plans["p-b"]["run_count"] == 1

    # 上一轮还在跑（手工触发的情况）：不排队堆命令，往后推一段宽限
    db.due_queue = ["p-b"]
    before = db.plans["p-b"]["next_run_at"]
    runner._inflight.add("p-b")  # 模拟「手工触发还没跑完」：真正的清除在 run_plan 的 finally 里
    assert await runner.tick() == 0
    assert len(gw.dispatched) == 4, "被跳过的那一轮不应该往总线补发命令"
    pushed = db.plans["p-b"]["next_run_at"]
    assert pushed > before, "跳过的计划要往后推，否则每个 tick 都堆在到期队列里"
    assert db.plans["p-b"]["run_count"] == 1, "跳过就是没跑，别把计数也记上去"


@pytest.mark.unit
def test_changing_strategy_rebooks_the_plan():
    asyncio.run(_changing_strategy_rebooks_the_plan())


async def _changing_strategy_rebooks_the_plan():
    """改策略必须重排下次时刻：否则「每 1 小时」改成「每天 09:30」后，旧时刻还会先跑一轮。"""
    plan = sample_plan(
        strategy="interval", params={"interval_s": 3600}, next_run_at=at("2026-12-01T11:00:00")
    )
    runner, db, _gw, _e = make_runner(plan)
    updated = await runner.update_plan(
        "plan-1", strategy="daily", params={"daily_at": "09:30", "tz": "Asia/Shanghai"}
    )
    assert updated["strategy"] == "daily"
    assert updated["next_run_at"].astimezone(SH).strftime("%H:%M") == "09:30"

    with pytest.raises(StrategyError):
        await runner.update_plan(
            "plan-1", strategy="at", params={"at": "2020-01-01T09:00", "tz": "Asia/Shanghai"}
        )

    # 只改名字不动排期
    before = db.plans["plan-1"]["next_run_at"]
    renamed = await runner.update_plan("plan-1", name="换个名字")
    assert renamed["name"] == "换个名字" and renamed["next_run_at"] == before
    assert renamed["next_run_at"].astimezone(SH).strftime("%H:%M") == "09:30"
    assert renamed["params"] == {"daily_at": "09:30", "tz": "Asia/Shanghai"}


@pytest.mark.unit
def test_interval_of_a_day_is_not_allowed():
    asyncio.run(_interval_of_a_day_is_not_allowed())


async def _interval_of_a_day_is_not_allowed():
    """MIN_INTERVAL_S 挡住「每 5 秒巡检一次」：那会把 Jenkins 与 Monitor 一起打爆。"""
    runner, _db, _gw, _e = make_runner()
    with pytest.raises(StrategyError):
        await runner.create_plan(
            name="太密",
            pipelines=[{"url": "http://h/job/ci-infra"}],
            strategy="interval",
            params={"interval_s": 5},
            lookback="24h",
            scenario=None,
            enabled=True,
        )
    plan = await runner.create_plan(
        name="每天",
        pipelines=[{"url": "http://h/job/ci-infra"}],
        strategy="daily",
        params={"daily_at": "09:30"},
        lookback="24h",
        scenario=None,
        enabled=True,
    )
    assert plan["params"]["tz"], "没写时区时补服务器时区，并且把它写进 params 让 UI 能说明白"
    assert plan["next_run_at"].tzinfo is not None
    assert (plan["next_run_at"] - datetime.now(UTC)).total_seconds() < 24 * 3600 + 60


@pytest.mark.unit
def test_lookback_and_pipelines_survive_a_round_as_json():
    asyncio.run(_lookback_and_pipelines_survive_a_round_as_json())


async def _lookback_and_pipelines_survive_a_round_as_json():
    """命令里必须看得到「这轮巡检到底查了哪些 pipeline」——台账与命令不能各说各话。"""
    runner, db, gw, _e = make_runner()
    plan = await runner.create_plan(
        name="文件夹任务",
        pipelines=[{"url": "http://h/team/folder/job-a/"}, {"url": "http://h/job/ci-infra"}],
        strategy="once",
        params={},
        lookback="15m",
        scenario=None,
        enabled=True,
    )
    await runner.run_plan(plan, fire_reason="schedule")
    assert len(gw.dispatched) == 2
    sent = gw.dispatched[0]["payload"]
    assert sent["url"] == "http://h/team/folder/job-a/", "第一条命令就是第一个条目"
    assert sent["lookback"] == "15m"
    assert (
        json.loads(json.dumps(sent, ensure_ascii=False))["inspection"]["plan_name"] == "文件夹任务"
    )
    assert db.execs[0]["pipelines"][0]["url"] == sent["url"]
    assert [x["pipeline_url"] for x in _e.tasks] == [
        "http://h/team/folder/job-a/",
        "http://h/team/folder/job-a/",
        "http://h/job/ci-infra/",
        "http://h/job/ci-infra/",
    ], "task 只按 job 建行，pipeline_url 记条目地址"


@pytest.mark.unit
def test_next_run_at_stays_in_the_future_for_recurring_plans():
    asyncio.run(_next_run_at_stays_in_the_future_for_recurring_plans())


async def _next_run_at_stays_in_the_future_for_recurring_plans():
    """每轮的下次时刻 = 这一轮真正跑掉的那一刻 + 间隔。

    刻意用「实际跑的时刻」而不是「计划上的时刻」做基准：编排层停机 5 小时以后回来，
    正确行为是下一轮在 now+interval，而不是把欠下的 5 轮一次性补跑。
    """
    plan = sample_plan(strategy="interval", params={"interval_s": 3600})
    runner, db, _gw, _e = make_runner(plan)
    counts = []
    for _ in range(3):
        current = db.plans["plan-1"]
        await runner.run_plan(current, fire_reason="schedule")
        row = db.plans["plan-1"]
        counts.append(row["run_count"])
        gap = row["next_run_at"] - row["last_run_at"]
        assert abs(gap - timedelta(seconds=3600)) < timedelta(
            seconds=5
        ), f"下次时刻不是 +1 小时：{gap}"
        assert row["next_run_at"] > row["last_run_at"], "下次必须在过去之后，否则会原地打转"
    assert counts == [1, 2, 3]


@pytest.mark.unit
def test_single_job_dispatch_pins_third_segment_to_zero():
    """第三段规则（钉死）：一次下发只回来一个 job → task id 第三段固定 ``0``。

    与上面那条多 job 的断言配成一对：``_0`` 与 ``_<16 位随机>`` 不能互相冒名。
    """
    asyncio.run(_single_job_dispatch_pins_third_segment_to_zero())


async def _single_job_dispatch_pins_third_segment_to_zero():
    one_job = {
        "scan_id": "s1",
        "observations": [
            {
                "source": "jenkins",
                "job": "ci-infra",
                "build": 7,
                "result": "FAILURE",
                "signal": "error",
            }
        ],
        "counts": {"observed": 1, "promoted": 1, "suppressed": 0},
    }
    runner, _db, gw, engine = make_runner(sample_plan(pipelines=[{"url": "http://h/job/ci-infra", "build": None}]), gateway=FakeGateway(output=one_job))
    res = await runner.run_plan(
        sample_plan(pipelines=[{"url": "http://h/job/ci-infra", "build": None}]), fire_reason="schedule"
    )

    did = gw.dispatched[0]["payload"]["task_id"]
    assert len(engine.tasks) == 1 and res["counts"]["tasks_created"] == 1
    tid = engine.tasks[0]["task_id"]
    assert tid == f"{did}_0", "单 job 的第三段必须是 0，不是随机数"
    assert _job_suffix(tid, did) == "0"
    assert segments(tid)[0] == "task" and len(segments(tid)) == 4
    assert dispatch_id_of(tid) == did, "从 task 反推回当时的下发 id"
    assert engine.tasks[0]["dispatch_task_id"] == did


@pytest.mark.unit
def test_task_created_event_carries_trigger_rand():
    """反查入口的数据来源：``ci.event.task.created`` 里必须带 dispatch 与它的 16 位触发随机段。"""
    asyncio.run(_task_created_event_carries_trigger_rand())


async def _task_created_event_carries_trigger_rand():
    runner, _db, gw, _engine = make_runner(sample_plan(pipelines=[{"url": "http://h/job/ci-infra", "build": None}]))
    res = await runner.run_plan(
        sample_plan(pipelines=[{"url": "http://h/job/ci-infra", "build": None}]), fire_reason="schedule"
    )

    ev = [e for e in gw.events if e.get("rk") == "ci.event.task.created"]
    assert ev, "起跑出 task 就必须发一条 task.created 事件"
    did = gw.dispatched[0]["payload"]["task_id"]
    data = ev[0]["data"]  # publish_event(rk=…, correlation_id=…, data={…})
    assert ev[0]["rk"] == "ci.event.task.created" and ev[0]["correlation_id"] == res["scan_id"]
    assert data["dispatch_task_id"] == did
    assert data["trigger_rand"] == trigger_rand(did) == did.rsplit("_", 1)[1]
    assert data["tasks"] == len(_engine.tasks)
