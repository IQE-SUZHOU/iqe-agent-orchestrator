"""AGENT_NO_DB 契约（2026-12-08 裁决：mock agent 只连 MQ）。

要守住的事实：
1. 默认开——agent 启动不起 DB 连接池（显式 AGENT_NO_DB=0 才回到旧行为）；
2. 无库时 evidence 正文随 evidence_refs 内联回传（≤16KB、带 scan_id），不写 evidence 表；
3. 有库时行为不变——正文落库、refs 只带 uri（真实团队接入仍可用 DB 模式）。
"""
import asyncio
import json

import pytest

from iqe_agents.common.config import Config
from iqe_agents.common.mock import Fixtures
from iqe_agents.runtime import Ctx

pytestmark = pytest.mark.unit


def test_agent_no_db_on_by_default(monkeypatch):
    monkeypatch.delenv("AGENT_NO_DB", raising=False)
    assert Config().agent_no_db is True


def test_agent_no_db_off_switch(monkeypatch):
    monkeypatch.setenv("AGENT_NO_DB", "0")
    assert Config().agent_no_db is False


class _FakeDB:
    def __init__(self):
        self.calls = []

    async def save_evidence(self, **kw):
        self.calls.append(kw)
        return "ev-1"


def _ctx(db):
    return Ctx(
        stage="monitor",
        env={"task_id": "t-1", "payload": {"mode": "scan", "input": {"scan_id": "sc-1"}}},
        scenario="default",
        db=db,
        fixtures=Fixtures(),
    )


def test_evidence_inline_without_db():
    ctx = _ctx(None)
    body = json.dumps({"files": ["a.py"]})
    uri = asyncio.run(ctx.evidence("scan_result", body, {"note": "n1"}))
    assert uri == "inline:scan_result"
    (ref,) = ctx.refs
    assert ref["body"] == body and ref["scan_id"] == "sc-1" and ref["truncated"] is False


def test_evidence_truncated_without_db():
    ctx = _ctx(None)
    asyncio.run(ctx.evidence("blob", "x" * 20000))
    (ref,) = ctx.refs
    assert len(ref["body"]) == 16384 and ref["truncated"] is True


def test_evidence_still_writes_db_when_db_present():
    db = _FakeDB()
    ctx = _ctx(db)
    uri = asyncio.run(ctx.evidence("scan_result", "b", {"note": "n2"}))
    assert uri == "ev-1"
    assert db.calls[0]["kind"] == "scan_result" and db.calls[0]["scan_id"] == "sc-1"
    assert "body" not in ctx.refs[0]
