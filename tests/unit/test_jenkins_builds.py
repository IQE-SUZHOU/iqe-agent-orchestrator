"""triager「刷新构建号」：recent_builds 拉最近构建、倒序、坏数据兜底。

对齐需求：用户填 job 地址 → 拉 build 号 → 倒序 → 默认展示最新一个（前端取 [0]）。
不连真 Jenkins：fetch_json 用假数据替身。
"""

from __future__ import annotations

import asyncio

import pytest

from iqe_orchestrator.common import jenkins_read as jr
from iqe_orchestrator.common.jenkins import JenkinsError


@pytest.mark.unit
def test_url_api_builds_shape():
    u = jr.url_api_builds("http://h/job/x")
    assert u == "http://h/job/x/api/json?tree=builds%5Bnumber,building,result%5D%7B0%2C50%7D"


@pytest.mark.unit
def test_recent_builds_desc_and_defaults_latest():
    async def fake(url, creds=None, *, timeout_s=None):
        assert "%7B0%2C5%7D" in url, "limit 要透传到 range"
        return {
            "builds": [
                {"number": 9, "building": False, "result": "SUCCESS"},
                {"number": 12, "building": True},
                {"number": 10, "building": False, "result": "FAILURE"},
            ]
        }

    jr_fetch = jr.fetch_json
    try:
        jr.fetch_json = fake
        got = asyncio.run(jr.recent_builds("http://h/job/x/", limit=5))
    finally:
        jr.fetch_json = jr_fetch
    assert [b["number"] for b in got] == [12, 10, 9], "倒序"
    assert got[0]["building"] is True and got[0]["result"] is None, "building 归一 bool、缺 result=None"


@pytest.mark.unit
def test_recent_builds_empty_and_junk_rows():
    async def fake(url, creds=None, *, timeout_s=None):
        return {"builds": [None, {"number": 3}, "垃圾", {"no_number": 1}]}

    jr_fetch = jr.fetch_json
    try:
        jr.fetch_json = fake
        got = asyncio.run(jr.recent_builds("http://h/job/x/"))
    finally:
        jr.fetch_json = jr_fetch
    assert got == [{"number": 3, "building": False, "result": None}], "只留有 number 的行"


@pytest.mark.unit
def test_recent_builds_propagates_jenkins_error():
    async def boom(url, creds=None, *, timeout_s=None):
        raise JenkinsError("auth", "凭据缺失")

    jr_fetch = jr.fetch_json
    try:
        jr.fetch_json = boom
        with pytest.raises(JenkinsError):
            asyncio.run(jr.recent_builds("http://h/job/x/"))
    finally:
        jr.fetch_json = jr_fetch


# ────────────────────────────── 端点 GET /api/jenkins/builds ──────────────────────────────

from iqe_orchestrator import app as app_mod  # noqa: E402


@pytest.mark.unit
def test_endpoint_bad_url_is_named_not_4xx():
    """手填空洞地址：不 4xx，返回 ok=false + 人话，前端照样让用户手填构建号。"""
    res = asyncio.run(app_mod.api_jenkins_builds("172.31.0.3/job/x"))
    assert res["ok"] is False and res["builds"] == [] and res["error"]


@pytest.mark.unit
def test_endpoint_success_desc(monkeypatch):
    async def fake(base, creds, *, limit=50):
        assert base == "http://h/job/x/"
        return [{"number": 7, "building": False, "result": "SUCCESS"}]

    monkeypatch.setattr(app_mod, "recent_builds", fake)
    res = asyncio.run(app_mod.api_jenkins_builds("http://h/job/x"))
    assert res["ok"] is True and res["builds"][0]["number"] == 7


@pytest.mark.unit
def test_endpoint_jenkins_error_reported(monkeypatch):
    async def boom(base, creds, *, limit=50):
        raise JenkinsError("not_found", "地址不存在（HTTP 404）")

    monkeypatch.setattr(app_mod, "recent_builds", boom)
    res = asyncio.run(app_mod.api_jenkins_builds("http://h/job/ghost/"))
    assert res["ok"] is False and "404" in res["error"] and res["builds"] == []


@pytest.mark.unit
def test_endpoint_env_creds_from_db(monkeypatch):
    captured = {}

    class FakeDB:
        async def jenkins_env_get(self, env_id):
            return {"name": "e", "base_url": "http://h", "username": "u", "token": "t"}

    async def fake(base, creds, *, limit=50):
        captured["creds"] = creds
        return []

    monkeypatch.setattr(app_mod.RT, "db", FakeDB())
    monkeypatch.setattr(app_mod, "recent_builds", fake)
    res = asyncio.run(app_mod.api_jenkins_builds("http://h/job/x/", env_id="01ENV"))
    assert res["ok"] is True
    assert captured["creds"] == {"username": "u", "token": "t"}


@pytest.mark.unit
def test_endpoint_env_missing_is_404(monkeypatch):
    from fastapi import HTTPException

    class FakeDB:
        async def jenkins_env_get(self, env_id):
            return None

    monkeypatch.setattr(app_mod.RT, "db", FakeDB())
    with pytest.raises(HTTPException):
        asyncio.run(app_mod.api_jenkins_builds("http://h/job/x/", env_id="nope"))
