"""巡检 Jenkins 环境分层（环境 → pipeline 条目 {url, env_id}）的回归钉。

v1.5 统一下发型后，条目就是 ``{url, build?, env_id?}``：url 硬性必填（归一化补齐尾斜杠），
env_id 只是凭据引用。围绕三件事：

1) **形状严格**：坏条目（字符串旧形状、缺 url、非 http 头）一律 ValueError/StrategyError 点名；
2) **凭据注入**：带 env_id 的条目在下发时实时查库解析成 agent.jenkins，
   命令形状仍通过 stage-contracts 校验；
3) **环境 API**：token 永不回显、更新留空=不改、删除查引用、base_url 拒绝内嵌凭据。

离线测试：不连库、不连 Jenkins —— DB 与 job 树拉取都用假的。
"""

from __future__ import annotations

import asyncio
import re

import jsonschema
import pytest
from fastapi import HTTPException

from iqe_agents.monitor import playbook as pb
from iqe_orchestrator import jenkins_env_api as jea
from iqe_orchestrator.common.contracts import validate_stage_contract
from iqe_orchestrator.common.jenkins_url import normalize_base
from iqe_orchestrator.dispatch import StepResult
from iqe_orchestrator.inspection import InspectionRunner
from iqe_orchestrator.scan import ScanRunner, parse_scan_entry


# ───────────────────────────────── 条目形状（url 唯一地址通道） ─────────────────────────────────


@pytest.mark.unit
@pytest.mark.parametrize(
    "item, want_url",
    [
        ({"url": "http://172.31.0.3:30080/job/a/job/b"}, "http://172.31.0.3:30080/job/a/job/b/"),
        ({"url": "http://h/job/x/"}, "http://h/job/x/"),
        ({"url": "http://h/trigger/", "build": None, "env_id": "E1"}, "http://h/trigger/"),
    ],
)
def test_parse_scan_entry_normalizes_url(item, want_url):
    got = parse_scan_entry(item)
    assert got["url"] == want_url
    assert got["build"] is None
    assert got.get("env_id") == (item.get("env_id") or None) or "env_id" not in got


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad",
    [
        "ci-infra",  # 旧字符串形状：作废
        {"name": "jobA"},  # 缺 url：v1.5 硬性必填
        {"url": "job/a"},  # 不是绝对地址
        {"url": "http://h/job/a", "build": 5},  # watch 条目不走扫描通道
        {"url": ""},
    ],
)
def test_parse_scan_entry_rejects_old_and_broken_shapes(bad):
    with pytest.raises(ValueError):
        parse_scan_entry(bad)


@pytest.mark.unit
def test_normalize_base_is_the_single_url_channel():
    assert normalize_base("http://h/job/a") == "http://h/job/a/"
    with pytest.raises(ValueError):
        normalize_base("https://" + "x" * 600)


# ───────────────────────────────── agent 侧：拼址 / 覆盖 / 脱敏 ─────────────────────────────────


@pytest.mark.unit
def test_pipeline_api_three_shapes():
    # 1) 只有名字：按 base 拼 job 路径
    assert pb._pipeline_api("http://j.base", "a/b", None) == "http://j.base/job/a/job/b/api/json"
    # 2) 手填完整 URL 走 pipeline_url：原样拼接，不再套 /job/
    assert pb._pipeline_api("http://j.base", None, "http://h/job/x") == "http://h/job/x/api/json"
    # 3) URL 落在名字字段（旧计划的坏形状）：agent 侧兜底，双保险
    assert pb._pipeline_api("http://j.base", "http://h/job/x", None) == "http://h/job/x/api/json"


@pytest.mark.unit
def test_jenkins_session_prefers_command_env_over_process(monkeypatch):
    monkeypatch.setenv("JENKINS_URL", "http://process.env")
    monkeypatch.setenv("JENKINS_USER", "pu")
    monkeypatch.setenv("JENKINS_TOKEN", "pt")
    sess, base = pb._jenkins_session(
        {"base_url": "http://env-row/", "username": "eu", "token": "et"}
    )
    assert base == "http://env-row"  # 尾斜杠吃掉
    assert sess.auth == ("eu", "et")
    # 命令没带环境：退回进程 env（旧行为）
    sess2, base2 = pb._jenkins_session(None)
    assert base2 == "http://process.env" and sess2.auth == ("pu", "pt")


@pytest.mark.unit
def test_redact_masks_userinfo_everywhere_in_message():
    msg = "Jenkins 请求失败 http://admin:sec@h/api/json: 401 http://u2@h2/x"
    out = pb._redact(msg)
    assert "admin:sec@" not in out and "u2@" not in out
    assert re.search(r"http://\*\*\*@h", out)


# ───────────────────────────────── 下发注入：env_id → payload.jenkins ─────────────────────────────────

MON_OUT = {
    "observations": [
        {"job": "jobA", "build": 1, "signal": "none", "suppressed": False, "context": {}},
    ],
    "counts": {"observed": 1, "promoted": 0, "suppressed": 0},
}

ENV_ROW = {
    "env_id": "E1",
    "name": "内网Jenkins",
    "base_url": "http://172.31.0.3:30080",
    "username": "ci-bot",
    "token": "tok-secret",
}


class ScanFakeDB:
    def __init__(self, env=None, plans=None):
        self.env = dict(env) if env else None
        self.plans = {p["plan_id"]: dict(p) for p in (plans or [])}
        self.scans, self.tasks, self.execs = [], [], []

    async def jenkins_env_get(self, env_id):
        return dict(self.env) if self.env and env_id == self.env["env_id"] else None

    async def scan_open(self, scan_id, run_id, scenario):
        self.scans.append({"scan_id": scan_id, "status": "running"})

    async def scan_close(self, scan_id, status, counts, error, dispatch_task_ids=None):
        for s in self.scans:
            if s["scan_id"] == scan_id:
                s.update(status=status, counts=counts, error=error)

    async def create_task(self, *, task_id, scan_id, pipeline, pipeline_url, source):
        self.tasks.append({"task_id": task_id, "pipeline": pipeline, "status": "running"})

    async def set_task_status(self, task_id, status, counts=None, error=None):
        for t in self.tasks:
            if t["task_id"] == task_id:
                t.update(status=status)

    # —— InspectionRunner 侧 ——
    async def inspection_plan_get(self, plan_id):
        return dict(self.plans[plan_id]) if plan_id in self.plans else None

    async def inspection_plan_update(self, plan_id, **fields):
        self.plans[plan_id].update(fields)
        return dict(self.plans[plan_id])

    async def inspection_exec_open(self, *, exec_id, plan_id, scan_id, fire_reason, pipelines):
        self.execs.append({"exec_id": exec_id, "scan_id": scan_id, "pipelines": list(pipelines)})

    async def inspection_exec_close(self, exec_id, status, counts, error):
        for e in self.execs:
            if e["exec_id"] == exec_id:
                e.update(status=status, counts=counts)


class FakeGW:
    def __init__(self):
        self.dispatched = []

    async def dispatch(self, **kw) -> StepResult:
        self.dispatched.append(kw)
        return StepResult(
            stage=kw["stage"], step_id=kw["step_id"], attempt=kw["attempt"],
            key="k", status="ok", output=MON_OUT, error=None, latency_ms=1,
        )

    async def publish_event(self, **kw) -> None:
        pass


class FakeEngine:
    async def start_task(self, **kw):
        return kw["task_id"]

    async def drain(self) -> None:
        pass


@pytest.mark.unit
def test_run_plan_injects_resolved_env_creds_and_contract_validates():
    plan = {
        "plan_id": "plan-env",
        "name": "分层巡检",
        # 统一形状：url 必填 + env_id 凭据引用
        "pipelines": [{"url": "http://172.31.0.3:30080/job/jobA/", "build": None, "env_id": "E1"}],
        "strategy": "once",
        "params": {},
        "lookback": "6h",
        "scenario": None,
        "enabled": True,
        "next_run_at": None,
        "last_run_at": None,
        "last_scan_id": None,
        "last_error": None,
        "run_count": 0,
    }
    db = ScanFakeDB(env=ENV_ROW, plans=[plan])
    gw = FakeGW()
    runner = InspectionRunner(db, ScanRunner(db, gw, FakeEngine()))
    res = asyncio.run(runner.run_plan(plan, fire_reason="manual", reschedule=False))
    assert res["status"] == "done"
    cmd = next(d for d in gw.dispatched if d["payload"].get("url", "").endswith("/job/jobA/"))
    assert cmd["payload"]["jenkins"] == {
        "name": "内网Jenkins",
        "base_url": "http://172.31.0.3:30080",
        "username": "ci-bot",
        "token": "tok-secret",
    }, "凭据按 env_id 实时解析注入，不落进计划本身"
    assert cmd["payload"]["build"] is None, "窗口扫描条目：build 恒 null"
    # 新命令形状必须过 stage 契约（url 必填、jenkins 可选）
    jsonschema.validate(
        instance={"mode": "scan", "input": cmd["payload"]},
        schema=validate_stage_contract("monitor", "input", "scan"),
    )


@pytest.mark.unit
def test_missing_env_degrades_to_no_jenkins_key():
    db = ScanFakeDB(env=None)  # 库里没有这条环境（被删了）
    gw = FakeGW()
    runner = ScanRunner(db, gw, FakeEngine())
    asyncio.run(
        runner.run_scan(
            pipelines=[{"url": "http://h/job/jobA/", "build": None, "env_id": "GONE"}],
            lookback="6h",
        )
    )
    cmd = gw.dispatched[0]
    assert "jenkins" not in cmd["payload"], "环境解析不到时不塞 null，agent 按 url 直连"
    assert cmd["payload"]["url"] == "http://h/job/jobA/"


# ───────────────────────────────── 环境 API：CRUD / 掩码 / 引用 ─────────────────────────────────


class EnvFakeDB:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.refs: list[str] = []
        self._n = 0

    async def jenkins_env_upsert(self, *, env_id, name, base_url, username, token):
        row = {
            "env_id": env_id, "name": name, "base_url": base_url,
            "username": username, "token": token,
            "created_at": "now", "updated_at": "now",
        }
        self.rows[env_id] = row
        return dict(row)

    async def list_jenkins_envs(self):
        return [dict(r) for r in self.rows.values()]

    async def jenkins_env_get(self, env_id):
        return dict(self.rows[env_id]) if env_id in self.rows else None

    async def jenkins_env_find_by_name(self, name):
        return next((dict(r) for r in self.rows.values() if r["name"] == name), None)

    async def jenkins_env_update(self, env_id, **fields):
        self.rows[env_id].update(fields)
        return dict(self.rows[env_id])

    async def jenkins_env_delete(self, env_id):
        return self.rows.pop(env_id, None) is not None

    async def jenkins_env_referenced(self, env_id):
        return list(self.refs)


class _StubRT:
    def __init__(self, db):
        self.db = db


def env_api(monkeypatch, db):
    monkeypatch.setattr(jea, "_rt", lambda: _StubRT(db))
    return db


@pytest.mark.unit
def test_env_create_masks_token_and_strips_slash(monkeypatch):
    env_api(monkeypatch, EnvFakeDB())
    out = asyncio.run(
        jea.api_env_create(
            jea.JenkinsEnvBody(
                name="内网", base_url="http://172.31.0.3:30080/", user="ci", token="sec"
            )
        )
    )
    assert out["has_token"] is True and "token" not in out
    assert out["base_url"] == "http://172.31.0.3:30080", "尾斜杠吃掉，拼 /job/ 不翻倍"


@pytest.mark.unit
@pytest.mark.parametrize("bad_url", ["http://u:p@h", "h.example.com", "ftp://h", ""])
def test_env_create_rejects_bad_base_url(monkeypatch, bad_url):
    env_api(monkeypatch, EnvFakeDB())
    with pytest.raises(HTTPException) as exc:
        asyncio.run(jea.api_env_create(jea.JenkinsEnvBody(name="坏", base_url=bad_url)))
    assert exc.value.status_code == 422


@pytest.mark.unit
def test_env_duplicate_name_conflicts(monkeypatch):
    env_api(monkeypatch, EnvFakeDB())
    asyncio.run(jea.api_env_create(jea.JenkinsEnvBody(name="A", base_url="http://h1")))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(jea.api_env_create(jea.JenkinsEnvBody(name="A", base_url="http://h2")))
    assert exc.value.status_code == 409


@pytest.mark.unit
def test_env_update_blank_token_keeps_old(monkeypatch):
    db = env_api(monkeypatch, EnvFakeDB())
    created = asyncio.run(
        jea.api_env_create(jea.JenkinsEnvBody(name="A", base_url="http://h", user="u", token="old"))
    )
    out = asyncio.run(
        jea.api_env_update(created["env_id"], jea.JenkinsEnvBody(name="A2", token="", user="u2"))
    )
    assert out["name"] == "A2" and out["user"] == "u2" and out["has_token"] is True
    assert db.rows[created["env_id"]]["token"] == "old", "编辑留空 = 保留原 token"
    asyncio.run(jea.api_env_update(created["env_id"], jea.JenkinsEnvBody(token="new")))
    assert db.rows[created["env_id"]]["token"] == "new"
    with pytest.raises(HTTPException) as exc:
        asyncio.run(jea.api_env_update("nope", jea.JenkinsEnvBody(name="x")))
    assert exc.value.status_code == 404


@pytest.mark.unit
def test_env_delete_checks_plan_references(monkeypatch):
    db = env_api(monkeypatch, EnvFakeDB())
    created = asyncio.run(jea.api_env_create(jea.JenkinsEnvBody(name="A", base_url="http://h")))
    db.refs = ["plan-1", "plan-2"]
    with pytest.raises(HTTPException) as exc:
        asyncio.run(jea.api_env_delete(created["env_id"]))
    assert exc.value.status_code == 409 and "plan-1" in exc.value.detail
    db.refs = []
    assert asyncio.run(jea.api_env_delete(created["env_id"])) == {"deleted": created["env_id"]}


@pytest.mark.unit
def test_env_test_endpoint_reports_jobs_or_error(monkeypatch):
    env_api(monkeypatch, EnvFakeDB())
    created = asyncio.run(
        jea.api_env_create(jea.JenkinsEnvBody(name="A", base_url="http://h", user="u", token="t"))
    )
    monkeypatch.setattr(
        jea, "fetch_job_tree", lambda base, user, token: [{"name": "j1"}, {"name": "j2"}]
    )
    out = asyncio.run(jea.api_env_test(created["env_id"]))
    assert out == {"ok": True, "jobs": 2, "names": ["j1", "j2"]}

    def boom(base, user, token):
        raise jea.JenkinsEnvFetchError("连不上 http://***@h：401")

    monkeypatch.setattr(jea, "fetch_job_tree", boom)
    out = asyncio.run(jea.api_env_test(created["env_id"]))
    assert out["ok"] is False and "401" in out["error"]
