"""巡检 Jenkins 环境分层（环境 → pipeline → 地址）的回归钉。

这个特性是从一个线上 bug 长出来的：计划把手填的完整 URL 存成了纯字符串，
下发链路把 URL 塞进 name 字段、url 恒为 null，Monitor 再按 job 名拼接，产出
``{base}/job/http:/job/...`` 的坏地址，整轮 blocked·source_unavailable。
所以这里的断言全部围绕三件事：

1) **归一化**：无论条目是字符串、dict 还是新对象的 {env_id,name,url}，URL 必须
   落在 url 通道上（scan._normalize_pipeline + agent 侧 _pipeline_api 双保险）；
2) **凭据注入**：带 env_id 的 pipeline 在下发时实时查库解析成 payload.jenkins，
   命令形状仍通过 stage-contracts 校验（可选字段 compatible 发版）；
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
from iqe_orchestrator.dispatch import StepResult
from iqe_orchestrator.inspection import InspectionRunner, _pipeline_label
from iqe_orchestrator.scan import ScanRunner, _normalize_pipeline, _pipeline_manifest
from iqe_orchestrator.common.mock import Fixtures


# ───────────────────────────────── 归一化（bug 修复本体） ─────────────────────────────────


@pytest.mark.unit
@pytest.mark.parametrize(
    "item, want_name, want_url",
    [
        # 旧计划形状：纯字符串，且内容其实是完整 URL —— 曾经的坏地址之源
        (
            "http://172.31.0.3:30080/job/iqe-agent-orchestrator_allinone-image",
            "http://172.31.0.3:30080/job/iqe-agent-orchestrator_allinone-image",
            "http://172.31.0.3:30080/job/iqe-agent-orchestrator_allinone-image",
        ),
        ("https://j.example.com/job/a", "https://j.example.com/job/a", "https://j.example.com/job/a"),
        # 纯 job 名：url 必须保持 None，由 agent 按 base 拼
        ("ci-infra", "ci-infra", None),
        # dict 形状：name 里藏着 URL 也要把 url 补上
        ({"name": "http://h/job/x"}, "http://h/job/x", "http://h/job/x"),
        ({"name": "a/b", "url": "http://h/job/a/job/b"}, "a/b", "http://h/job/a/job/b"),
        # 新形状：env_id 引用 + 名字，凭据在 agent 侧按环境拼，url 仍为 None
        ({"env_id": "E1", "name": "jobA"}, "jobA", None),
    ],
)
def test_normalize_pipeline_keeps_url_on_the_url_channel(item, want_name, want_url):
    got = _normalize_pipeline(item)
    assert got["name"] == want_name
    assert got["url"] == want_url


@pytest.mark.unit
def test_normalize_pipeline_carries_env_id_and_manifest_keeps_it():
    got = _normalize_pipeline({"env_id": "E1", "name": "jobA", "url": "http://h/job/jobA"})
    assert got["env_id"] == "E1"
    manifest = _pipeline_manifest([{"env_id": "E1", "name": "jobA"}], Fixtures(), "default")
    entry = next(m for m in manifest if m["pipeline"] == "jobA")
    assert entry["env_id"] == "E1"
    # 旧字符串条目：env_id 缺省 None，行为与从前一致
    legacy = next(m for m in _pipeline_manifest(["plain-job"], Fixtures(), "default") if m["pipeline"] == "plain-job")
    assert legacy["env_id"] is None


@pytest.mark.unit
def test_pipeline_label_reads_new_and_legacy_shapes():
    assert _pipeline_label("ci-infra") == "ci-infra"
    assert _pipeline_label({"env_id": "E1", "name": "jobA"}) == "jobA"
    assert _pipeline_label({"url": "http://h/job/x"}) == "http://h/job/x"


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
        "pipelines": [{"env_id": "E1", "name": "jobA", "url": None}],  # 新形状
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
    cmd = next(d for d in gw.dispatched if d["payload"].get("pipeline") == "jobA")
    assert cmd["payload"]["jenkins"] == {
        "name": "内网Jenkins",
        "base_url": "http://172.31.0.3:30080",
        "username": "ci-bot",
        "token": "tok-secret",
    }, "凭据按 env_id 实时解析注入，不落进计划本身"
    assert cmd["payload"]["jobs_filter"] == ["jobA"], "dict 形状也能出人类可读的巡检对象名"
    # 新命令形状必须过 stage 契约（jenkins 是已发版的可选字段）
    jsonschema.validate(
        instance={"mode": "scan", "input": cmd["payload"]},
        schema=validate_stage_contract("monitor", "input"),
    )


@pytest.mark.unit
def test_missing_env_degrades_to_no_jenkins_key():
    db = ScanFakeDB(env=None)  # 库里没有这条环境（被删了）
    gw = FakeGW()
    runner = ScanRunner(db, gw, FakeEngine())
    asyncio.run(
        runner.run_scan(
            pipelines=[{"env_id": "GONE", "name": "jobA"}],
            lookback="6h",
            jobs_filter=["jobA"],
        )
    )
    cmd = next(d for d in gw.dispatched if d["payload"].get("pipeline") == "jobA")
    assert "jenkins" not in cmd["payload"], "环境解析不到时不塞 null，agent 退回旧行为"
    # 无 env_id 的旧条目同样不带 jenkins 键
    old = next(d for d in gw.dispatched if d["payload"].get("pipeline") == "jobA")
    assert old["payload"]["pipeline_url"] is None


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
