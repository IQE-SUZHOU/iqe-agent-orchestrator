"""monitor playbook：watch 分支（{url,build} → building 进度位）与 scan 分支 url 输入。

契约 2026.12.09.102904：input.url 必填、build 正整数=watch；output anyOf 里
watch 分支 required=[url, build, building]。这里全部走假 Jenkins 会话，不碰网络。
"""

from __future__ import annotations

import asyncio
import types

import pytest

from iqe_agents.monitor import playbook as pb
from iqe_agents.runtime import Blocked

JOB = "http://j.example:8080/job/Orchestrator_debugging/job/trigger/"


class FakeResp:
    def __init__(self, doc=None, code: int = 200, text: str = "") -> None:
        self._doc = doc or {}
        self.status_code = code
        self.text = text

    def raise_for_status(self) -> None:
        if self.status_code != 200:
            raise RuntimeError(f"HTTP Error {self.status_code}")

    def json(self) -> dict:
        return self._doc


class FakeSess:
    """按 URL 子串路由；先插入的先匹配。"""

    def __init__(self, routes: dict[str, FakeResp]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url, params=None, timeout=None) -> FakeResp:
        self.calls.append(url)
        for pat, resp in self.routes.items():
            if pat in url:
                return resp
        raise AssertionError(f"unexpected url: {url}")


def _install(monkeypatch, sess: FakeSess) -> None:
    monkeypatch.setattr(
        pb, "_jenkins_session", lambda env=None, **kw: (sess, "http://j.example:8080")
    )


def test_watch_building_true(monkeypatch):
    sess = FakeSess({"api/json": FakeResp({"building": True, "result": None, "duration": 0, "url": JOB + "9/"})})
    _install(monkeypatch, sess)
    out = pb._watch_build(JOB, 9, None)
    assert out["url"] == JOB  # normalize_base 已补尾斜杠
    assert out["build"] == 9
    assert out["building"] is True
    assert out["result"] is None  # 契约：building=true 时 result 必须 null
    assert out["job"] == "Orchestrator_debugging/trigger"
    assert "log_excerpt" not in out
    assert any("/9/api/json" in c for c in sess.calls)


def test_watch_failure_carries_console_tail(monkeypatch):
    sess = FakeSess(
        {
            "consoleText": FakeResp(text="x" * 6000),
            "api/json": FakeResp({"building": False, "result": "failure", "duration": 12345, "url": JOB + "9/"}),
        }
    )
    _install(monkeypatch, sess)
    out = pb._watch_build(JOB, 9, None)
    assert out["building"] is False
    assert out["result"] == "FAILURE"
    assert out["duration_ms"] == 12345
    assert len(out["log_excerpt"]) <= pb.WATCH_LOG_TAIL  # 契约 maxLength 4000


def test_watch_missing_build_number_is_blocked(monkeypatch):
    sess = FakeSess({"api/json": FakeResp({}, code=404)})
    _install(monkeypatch, sess)
    with pytest.raises(Blocked) as e:
        pb._watch_build(JOB, 999, None)
    assert e.value.code == "source_unavailable"


def test_full_url_works_anonymously_without_base(monkeypatch):
    """无环境凭据且无 JENKINS_URL：全 URL 场景匿名放行；名字拼接才拦。"""
    for k in ("JENKINS_URL", "JENKINS_USER", "JENKINS_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    sess, base = pb._jenkins_session(None, allow_anon=True)
    assert base == "" and sess is not None
    with pytest.raises(Blocked) as e:
        pb._jenkins_session(None)
    assert e.value.code == "source_unavailable"
    with pytest.raises(Blocked) as e2:
        pb._pipeline_api("", "Orchestrator_debugging/trigger", None)
    assert "base" in e2.value.detail


def _ctx(src: dict) -> types.SimpleNamespace:
    async def ev(kind, body, meta):
        return "ev-test"

    return types.SimpleNamespace(
        env={"payload": {"input": src}, "run_id": "run-test"},
        scenario="default",
        fixtures=types.SimpleNamespace(exists=lambda *a: False, json=lambda *a: {}),
        evidence=ev,
    )


def test_handler_watch_branch_returns_no_observations(monkeypatch):
    sess = FakeSess({"api/json": FakeResp({"building": True, "result": None, "duration": 5, "url": JOB + "11/"})})
    _install(monkeypatch, sess)
    out = asyncio.run(pb.handler(_ctx({"scan_id": "s1", "lookback": "24h", "url": JOB, "build": 11})))
    assert out["building"] is True
    assert out["build"] == 11
    assert "observations" not in out  # watch 分支形状：不产观测


def test_handler_scan_branch_consumes_url(monkeypatch):
    seen: dict = {}

    def fake_fetch(pipeline, pipeline_url, lookback, jenkins_env=None):
        seen["pipeline"] = pipeline
        seen["pipeline_url"] = pipeline_url
        return []

    monkeypatch.setattr(pb, "_fetch_jenkins_builds", fake_fetch)
    out = asyncio.run(pb.handler(_ctx({"scan_id": "s2", "lookback": "24h", "url": JOB, "build": None})))
    assert seen["pipeline_url"] == JOB  # 新形状 url 直接当 job 基址，不再落 mock feed
    assert out["scan_id"] == "s2"
    assert "building" not in out  # 窗口扫描分支形状
