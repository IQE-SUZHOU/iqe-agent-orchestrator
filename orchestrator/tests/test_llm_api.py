"""LLM 配置一族 HTTP 路由的离线薄测：db 缺席与入参拒绝的形状。

完整发布/回滚语义在 test_llm_publish.py（假库）与 api_contract_check（真库）；
这里只钉「编排层还没就绪」和「参数写错」时页面拿到的形状 —— agent 启动路径
对 ``published=false`` 的依赖全押在 GET 的空态形状上，必须离线可验。
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from iqe_orchestrator import app as A
from iqe_orchestrator import llm_publish

pytestmark = pytest.mark.unit


@pytest.fixture()
def no_db(monkeypatch):
    monkeypatch.setattr(A.RT, "db", None)
    monkeypatch.setattr(llm_publish, "_pointer", None)
    monkeypatch.setattr(llm_publish, "degraded", False)


def test_get_empty_state_is_200_not_404(no_db):
    body = asyncio.run(A.api_llm_config(agent=None))
    assert body["published"] is False and body["doc"] is None and body["degraded"] is False
    assert set(body) == {
        "published",
        "version",
        "sha",
        "published_at",
        "actor",
        "note",
        "doc",
        "degraded",
    }


def test_get_unknown_agent_400(no_db):
    with pytest.raises(HTTPException) as ei:
        asyncio.run(A.api_llm_config(agent="nobody.here"))
    assert ei.value.status_code == 400
    assert "monitor.scan" in str(ei.value.detail), "报错要教写法"


def test_get_effective_none_when_unpublished(no_db):
    body = asyncio.run(A.api_llm_config(agent="monitor.scan"))
    assert body["effective"] == {"enabled": False, "source": "none"}, (
        "没发布过时 effective 也要在场且诚实：agent 靠它决定沿用环境变量"
    )


def test_writes_without_db_are_503(no_db):
    for coro in (
        A.api_llm_config_publish(A.LlmConfigRequest(doc={"defaults": {}})),
        A.api_llm_config_history(limit=5),
        A.api_llm_config_rollback(A.LlmRollbackRequest(version="2026-01-01.1")),
    ):
        with pytest.raises(HTTPException) as ei:
            asyncio.run(coro)
        assert ei.value.status_code == 503


def test_publish_invalid_doc_maps_to_422(monkeypatch):
    """过得了路由、过不了发布门禁 → 422，detail 就是拒绝原因。"""
    from iqe_orchestrator.common.db import DB

    class AnyDB(DB):  # 只为过 ``RT.db is None`` 这一眼
        pass

    monkeypatch.setattr(A.RT, "db", AnyDB.__new__(AnyDB))
    with pytest.raises(HTTPException) as ei:
        asyncio.run(A.api_llm_config_publish(A.LlmConfigRequest(doc={"defaults": {}})))
    assert ei.value.status_code == 422


def test_get_returns_whole_model_pool(no_db, monkeypatch):
    """页面编辑依赖 GET 原样给整份文档：模型池与 active 不许被裁剪。"""
    doc = {
        "defaults": {"base_url": "http://x/v1", "model": "m"},
        "models": {"a": {"base_url": "http://x/v1", "model": "m"}},
        "active": "a",
    }
    monkeypatch.setattr(
        llm_publish,
        "_pointer",
        {"version": "1", "sha": "s", "doc": doc, "published_at": None, "actor": None, "note": None},
    )
    body = asyncio.run(A.api_llm_config(agent=None))
    assert body["doc"]["models"]["a"]["model"] == "m" and body["doc"]["active"] == "a"
