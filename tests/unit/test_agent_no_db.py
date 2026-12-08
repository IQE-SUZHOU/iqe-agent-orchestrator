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


def test_task_report_degrades_without_db():
    """线上实测踩过的坑（2026-12-08）：reporting 剧本原本直读 ctx.db——
    无库时必须走降级路径且输出仍满足 subtask 契约，否则任务停在 blocked。"""
    from iqe_agents.reporting.playbook import handler

    ctx = Ctx(
        stage="reporting",
        env={"task_id": "t-1", "payload": {"mode": "subtask", "input": {"task_id": "t-1", "day": "2026-12-08"}}},
        scenario="default",
        db=None,
        fixtures=Fixtures(),
    )
    out = asyncio.run(handler(ctx))
    assert out["task_id"] == "t-1" and out["day"] == "2026-12-08"
    assert out["kb_writes"] == [] and isinstance(out["metrics"], dict)
    assert "AGENT_NO_DB" in out["report_md"] and out["metrics"]["degraded"] == "agent_no_db"
