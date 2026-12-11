"""monitor playbook：watch 分支（{url,build} → building 进度位）与 scan 分支 url 输入。

契约 2026.12.09.102904：input.url 必填、build 正整数=watch；output anyOf 里
watch 分支 required=[url, build, building]。这里全部走假 Jenkins 会话，不碰网络。
"""

from __future__ import annotations

import asyncio
import types
from datetime import UTC, datetime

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


# ── lookback 窗口过滤（2026-12-11 手动 run 空观测回归）────────────────────────
# 根因现场（生产实测）：demo job 只有一条失败构建，24h 窗口滑过它之后每次手动
# run 都是 observed=0 / tasks_created=0——scan 照样 done，前端「静默成功」，
# Checkpoints 页永远等不到新任务。这组用例钉住窗口过滤的三条行为契约。


def _doc(ts_ms) -> dict:
    return {
        "name": "demo",
        "builds": [
            {"number": 1, "result": "FAILURE", "timestamp": ts_ms, "duration": 60_000, "url": JOB + "1/"}
        ],
    }


def _fetch(monkeypatch, doc: dict) -> list[dict]:
    sess = FakeSess({"api/json": FakeResp(doc), "consoleText": FakeResp(text="FAIL TAIL")})
    _install(monkeypatch, sess)
    return pb._fetch_jenkins_builds(None, JOB, "24h")


def test_lookback_inside_window_keeps_build(monkeypatch):
    """构建在窗口内（1h 前 < 24h）：保留，供下游升级建 task。"""
    rows = _fetch(monkeypatch, _doc(int(datetime.now(UTC).timestamp() * 1000) - 3_600_000))
    assert len(rows) == 1
    assert rows[0]["result"] == "FAILURE"


def test_lookback_outside_window_drops_build(monkeypatch):
    """构建滑出窗口（25h 前 > 24h）：丢弃 → observed=0（根因语义固化）。

    这正是「每天手动 run 都空」的机制：固定失败构建必然老化出窗。预防不在
    monitor 改窗口语义，而在 UI 空观测告警 + 更大的 lookback 档位（见 ScansPage）。
    """
    rows = _fetch(monkeypatch, _doc(int(datetime.now(UTC).timestamp() * 1000) - 25 * 3_600_000))
    assert rows == []


def test_lookback_window_accepts_days(monkeypatch):
    """7d 档位（UI 新增）：3 天前的构建在 7d 窗口内可见。"""
    sess = FakeSess({"api/json": FakeResp(_doc(int(datetime.now(UTC).timestamp() * 1000) - 3 * 86_400_000))})
    _install(monkeypatch, sess)
    rows = pb._fetch_jenkins_builds(None, JOB, "7d")
    assert len(rows) == 1


def test_lookback_unparseable_started_at_kept(monkeypatch):
    """started_at 存在但解析失败：不许静默丢弃（与「缺 started_at 保留」同一语义）。

    _row_epoch 解析失败回 0.0 会让 0.0 < cutoff 把行当「1970 年的老构建」丢掉，
    观测凭空消失——修复后解析失败按 None 处理，行保留。
    """
    doc = _doc(int(datetime.now(UTC).timestamp() * 1000) - 3_600_000)
    doc["builds"][0]["timestamp"] = None  # _iso_ms → started_at=None → 行本应保留
    doc["builds"].append(
        {"number": 2, "result": "FAILURE", "timestamp": "not-a-number", "duration": 0, "url": JOB + "2/"}
    )
    rows = _fetch(monkeypatch, doc)
    assert [r["build"] for r in rows] == [1, 2]  # 两行都在，不因时间戳坏而蒸发
