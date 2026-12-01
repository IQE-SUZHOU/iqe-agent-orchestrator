"""为什么这组测试存在：Monitor 现在有两份数据源，选错源比取不到数更糟。

同一套签名/降噪/合并算法，喂夹具就是 `source: "mock-jenkins"`，喂 Jenkins 就是 `source: "jenkins"`。
最坏的两件事：

1) 命令明明要求「去 Jenkins 巡检这几条 pipeline」，Agent 却悄悄回落到夹具 —— 观测、案件、日报
   全都看起来正常，但数字是编的；
2) Jenkins 连不上时交一份空观测 —— 编排层会把它当「这一轮 CI 很干净」，于是没有任何案件被立起来。

所以规则钉在这里：走哪条路由**命令内容**决定（有没有 `input.inspection` + `jobs_filter`），
Jenkins 配了却没连上必须 Blocked，夹具路径必须把来源标成 mock。

离线测试：不真连 Jenkins —— `jenkins.job_recent_builds` / `console_tail` 都换成假的。
"""

from __future__ import annotations

import asyncio

import pytest

from iqe_agents.common.config import cfg
from iqe_agents.common.mock import Fixtures
from iqe_agents.monitor import jenkins_feed, playbook
from iqe_agents.runtime import Blocked


class FakeEvidenceDB:
    def __init__(self) -> None:
        self.saved: list[dict] = []

    async def save_evidence(self, **kw) -> str:
        self.saved.append(kw)
        return "evidence://fake/" + str(len(self.saved))


def make_ctx(payload: dict, scenario: str = "default"):
    from iqe_agents.runtime import Ctx

    return Ctx(
        stage="monitor",
        env={"payload": {"mode": "scan", "input": payload}, "run_id": "run-1", "case_id": None},
        scenario=scenario,
        db=FakeEvidenceDB(),
        fixtures=Fixtures(),
    )


def jenkins_build(number: int, result: str, job: str = "ci-infra") -> dict:
    return {
        "job": job,
        "number": number,
        "result": result,
        "started_at": "2026-12-01T09:00:00+00:00",
        "duration_s": 42.0,
        "branch": None,
        "log_excerpt": "",
        "context": {"display_name": f"#{number}", "causes": [], "changes": []},
    }


@pytest.mark.unit
def test_no_jenkins_config_means_blocked_never_a_quiet_fixture(monkeypatch):
    """巡检计划要求真取数，但 JENKINS_URL 没配：必须 blocked，不能拿夹具冒充一轮好 CI。"""
    monkeypatch.setattr(cfg, "jenkins_url", "")

    async def go():
        with pytest.raises(Blocked) as exc:
            await jenkins_feed.load_feed(["ci-infra"], "24h", 20)
        assert exc.value.code == "jenkins_not_configured"
        assert "夹具" in exc.value.detail

    asyncio.run(go())


@pytest.mark.unit
def test_named_pipelines_missing_on_jenkins_blocks_with_names(monkeypatch):
    """点名的 pipeline 在 Jenkins 上一条都不存在：交空观测会让编排层以为 CI 很干净。"""
    monkeypatch.setattr(cfg, "jenkins_url", "http://jenkins.invalid")

    async def fake_builds(job, *, lookback, limit):
        raise jenkins_feed.jenkins.JenkinsError("not_found", f"没有 {job}")

    monkeypatch.setattr(jenkins_feed.jenkins, "job_recent_builds", fake_builds)

    async def go():
        with pytest.raises(Blocked) as exc:
            await jenkins_feed.load_feed(["ghost-job"], "24h", 20)
        assert exc.value.code == "jenkins_no_pipeline_readable"
        assert "ghost-job" in exc.value.detail

    asyncio.run(go())


@pytest.mark.unit
def test_feed_rows_keep_the_shape_the_playbook_signs(monkeypatch):
    """行形状与夹具一致：签名算法一行都不用改，这是「换数据源不换算法」的证明。"""
    monkeypatch.setattr(cfg, "jenkins_url", "http://jenkins.invalid")
    console_calls: list[tuple[str, int]] = []

    async def fake_builds(job, *, lookback, limit):
        assert lookback == "6h" and limit == 20
        return [
            jenkins_build(101, "SUCCESS", job),
            jenkins_build(102, "FAILURE", job),
            {
                "job": job,
                "number": 103,
                "result": "RUNNING",
                "started_at": None,
                "duration_s": 0,
                "branch": None,
                "log_excerpt": "",
                "context": {},
            },
        ]

    async def fake_console(job, number, max_chars=4000):
        console_calls.append((job, number))
        return "Traceback ... AssertionError: expected 1 == 2"

    monkeypatch.setattr(jenkins_feed.jenkins, "job_recent_builds", fake_builds)
    monkeypatch.setattr(jenkins_feed.jenkins, "console_tail", fake_console)

    async def go():
        feed = await jenkins_feed.load_feed(["ci-infra", "team/folder/job-a"], "6h", 20)
        assert feed["source"] == "jenkins"
        # 在跑的构建不进观测（日志没写完，签名会漂），但要如实报数
        assert [b["number"] for b in feed["builds"]] == [101, 102, 101, 102]
        assert all(b["result"] != "RUNNING" for b in feed["builds"])
        assert console_calls == [
            ("ci-infra", 102),
            ("team/folder/job-a", 102),
        ], "只有失败的才取日志"
        assert feed["builds"][1]["log_excerpt"].startswith("Traceback")
        for status in feed["source_status"]:
            assert status["ok"] and status["observed"] == 2 and status["running_skipped"] == 1
            assert "jenkins.invalid" in status["server"] and "user" not in status["server"].lower()

    asyncio.run(go())


@pytest.mark.unit
def test_inspection_command_switches_the_source_and_labels_it(monkeypatch):
    """命令里有 inspection + jobs_filter：走 Jenkins，并且观测行带 source=jenkins。"""
    seen: dict = {}

    async def fake_load(pipelines, lookback, builds_per_job):
        seen["pipelines"] = pipelines
        seen["lookback"] = lookback
        seen["limit"] = builds_per_job
        return {
            "builds": [jenkins_build(7, "FAILURE")],
            "job_default": "jenkins",
            "source_status": [{"name": "ci-infra", "ok": True, "observed": 1}],
            "source": "jenkins",
        }

    monkeypatch.setattr(jenkins_feed, "load_feed", fake_load)
    ctx = make_ctx(
        {
            "scan_id": "scan-real",
            "lookback": "6h",
            "jobs_filter": ["ci-infra", "team/folder/job-a"],
            "inspection": {"plan_id": "plan-1", "strategy": "daily", "fire_reason": "schedule"},
        }
    )

    async def go():
        out = await playbook.handler(ctx)
        assert seen["pipelines"] == ["ci-infra", "team/folder/job-a"]
        assert seen["lookback"] == "6h"
        assert out["scan_id"] == "scan-real"
        assert out["source_status"][0]["name"] == "ci-infra"
        signed = [o for o in out["observations"] if o["build"] == 7]
        assert signed and signed[0]["source"] == "jenkins", "真取数的观测必须标成 jenkins"
        assert signed[0]["signal"] == "error" and signed[0]["promoted_reason"]

    asyncio.run(go())


@pytest.mark.unit
def test_plain_scan_stays_on_the_fixture_and_says_mock(monkeypatch):
    """手工 POST /api/scan（没有 inspection 块）：继续吃夹具，来源必须写 mock-jenkins。"""
    called: list[str] = []

    async def fake_load(*a, **kw):  # 一旦被调用就是「偷偷换源」，测试要炸
        called.append("called")
        raise AssertionError("没有 inspection 块却走了 Jenkins 路径")

    monkeypatch.setattr(jenkins_feed, "load_feed", fake_load)
    ctx = make_ctx({"scan_id": "scan-mock", "lookback": "24h"})

    async def go():
        out = await playbook.handler(ctx)
        assert not called
        assert out["source_status"][0]["name"] == "mock-jenkins"
        assert all(o["source"] == "mock-jenkins" for o in out["observations"])
        assert out["observations"], "夹具路径本来就该有观测（否则演示场景全空）"

    asyncio.run(go())


@pytest.mark.unit
def test_jenkins_path_and_fixture_path_share_the_signature(monkeypatch):
    """同一条失败，两份源签出来的 signature 必须一致 —— 否则降噪与已知问题家族会裂开。"""
    builds = [jenkins_build(500, "FAILURE")]
    excerpt = "ERROR in module/drivers/gpu.c: segfault at 0x0 in function probe_pci"
    builds[0]["log_excerpt"] = excerpt

    async def fake_load(pipelines, lookback, limit):
        return {
            "builds": [dict(builds[0], job="ci-infra")],
            "job_default": "jenkins",
            "source_status": [{"name": "ci-infra", "ok": True}],
            "source": "jenkins",
        }

    monkeypatch.setattr(jenkins_feed, "load_feed", fake_load)
    out_jenkins = asyncio.run(
        playbook.handler(
            make_ctx(
                {
                    "scan_id": "s-j",
                    "lookback": "1h",
                    "jobs_filter": ["ci-infra"],
                    "inspection": {"plan_id": "p", "strategy": "interval"},
                }
            )
        )
    )

    # 夹具路径：把同一行喂进夹具读取函数（不改算法，只改来源）
    real_load = playbook._load_feed

    def fake_fixture_load(ctx):
        return {"builds": [dict(builds[0], source="mock-jenkins")], "job_default": "mock-jenkins"}

    monkeypatch.setattr(playbook, "_load_feed", fake_fixture_load)
    monkeypatch.setattr(jenkins_feed, "load_feed", fake_load)
    ctx_mock = make_ctx({"scan_id": "s-m", "lookback": "1h"})
    out_mock = asyncio.run(playbook.handler(ctx_mock))
    monkeypatch.setattr(playbook, "_load_feed", real_load)

    a = next(o for o in out_jenkins["observations"] if o["build"] == 500)
    b = next(o for o in out_mock["observations"] if o["build"] == 500)
    assert a["signature"] == b["signature"], "签名不能因为数据源不同而漂移"
    assert a["source"] == "jenkins" and b["source"] == "mock-jenkins"
