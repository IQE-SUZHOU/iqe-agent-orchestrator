"""发布接管 API 测试（doc 03）：草稿 → 编译 → 存版本 → 立即生效 → 回滚/撤下。

用内存 FakeDB 模拟 workflow_revisions 语义（版本自增 + 单一 active），
真实编译器 workflow_compile 与真实端点逻辑都在场。
"""

from __future__ import annotations

import copy
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from iqe_orchestrator import app as app_mod
from iqe_orchestrator.app import app
from iqe_orchestrator import agents_catalog

pytestmark = pytest.mark.unit

client = TestClient(app)
WF_KEY = "orchestration"


def draft_doc() -> dict:
    """拿内置默认流程的节点/边当草稿正文（编译必然过堂）。"""
    flow = agents_catalog.default_flow()
    return {"title": "测试画布", "nodes": copy.deepcopy(flow["nodes"]), "edges": copy.deepcopy(flow["edges"])}


class FakeDB:
    def __init__(self) -> None:
        self.drafts: dict[str, dict] = {}
        self.revs: list[dict] = []
        self.events: list[tuple] = []

    async def config_put(self, *, kind: str, key: str, doc: dict, actor: str) -> dict:
        self.drafts[key] = doc
        return {"sha256": "f" * 64, "version": len(self.drafts)}

    async def config_revision(self, kind: str, key: str) -> dict | None:
        doc = self.drafts.get(key)
        return {"doc": doc, "published_at": "2026-01-01T00:00:00Z"} if doc else None

    async def workflow_revision_put(self, **kw: Any) -> dict:
        row = {
            "id": len(self.revs) + 1,
            "key": kw["key"],
            "version": len(self.revs) + 1,
            "sha256": "a" * 64,
            "status": "draft",
            "active": False,
            "published_at": None,
            **{k: kw.get(k) for k in ("canvas", "steps", "branch_map", "title", "validator", "note", "actor")},
        }
        self.revs.append(row)
        return row

    async def workflow_publish(self, *, key: str, version: int, actor: str | None = None) -> dict:
        hit = [r for r in self.revs if r["key"] == key and r["version"] == version]
        if not hit:
            raise LookupError(version)
        for r in self.revs:
            if r["key"] == key and r["active"] and r["version"] != version:
                r["active"], r["status"] = False, "retired"
        row = hit[0]
        row.update({"active": True, "status": "published", "published_at": "2026-01-01T00:00:00Z"})
        return row

    async def workflow_active(self, key: str) -> dict | None:
        act = [r for r in self.revs if r["key"] == key and r["active"]]
        return act[-1] if act else None

    async def workflow_history(self, key: str | None = None, limit: int = 20) -> list[dict]:
        rows = [r for r in self.revs if not key or r["key"] == key]
        return [
            {k: r.get(k) for k in ("key", "version", "status", "active", "title", "sha256", "note", "step_count")}
            for r in reversed(rows[:limit])
        ]

    async def workflow_deactivate(self, *, key: str, actor: str | None = None) -> int:
        act = [r for r in self.revs if r["key"] == key and r["active"]]
        for r in act:
            r["active"], r["status"] = False, "retired"
        return act[-1]["version"] if act else 0


@pytest.fixture
def db(monkeypatch) -> FakeDB:
    fake = FakeDB()
    monkeypatch.setattr(app_mod.RT, "db", fake, raising=False)
    return fake


def _publish(db: FakeDB, key: str = "my-flow") -> dict:
    save = client.put(f"/api/workflows/drafts/{key}", json=draft_doc())
    assert save.status_code == 200, save.text
    return client.post(f"/api/workflows/drafts/{key}/publish", json={"note": "首轮"})


def test_publish_creates_version_and_takes_over(db: FakeDB) -> None:
    res = _publish(db)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] and body["key"] == WF_KEY and body["version"] == 1
    # 时间戳版本名：vYYYYMMDD-HHMMSS-<version>，同秒发布靠版本号不撞
    assert re.fullmatch(r"v\d{8}-\d{6}-1", body["version_name"]), body["version_name"]
    assert body["step_count"] > 0
    active = db.revs[0]
    assert active["active"] and active["status"] == "published"
    # branch_map 随版本落库（字段驱动分支的执行层原料）
    assert active["branch_map"], "branch_map 必须随版本存储"
    got = client.get("/api/workflows/active").json()
    assert got["version"] == 1 and got["takeover"] is True


def test_publish_builtin_default_allowed(db: FakeDB) -> None:
    """内置 default 画布可直接发布——等价基线灰度的入口。"""
    res = client.post("/api/workflows/drafts/default/publish", json={})
    assert res.status_code == 200, res.text
    assert res.json()["version"] == 1


def test_draft_forward_cycle_rejected_jump_edge_allowed(db: FakeDB) -> None:
    """前向环在草稿校验就被拒；kind=jump 的回炉边合法并能编译发布。"""
    doc = draft_doc()
    doc["edges"].append({"id": "ecycle", "from": "a9", "branch": "ba9", "to": "a2"})
    save = client.put("/api/workflows/drafts/cyc", json=doc)
    assert save.status_code == 422, save.text
    assert any("环" in e["message"] for e in save.json()["errors"])
    assert client.post("/api/workflows/drafts/cyc/publish", json={}).status_code == 404

    doc2 = draft_doc()
    gate2 = next(n for n in doc2["nodes"] if n["mode"] == "reviewer.gate2")
    gate2["branches"].append(
        {"id": "brk", "field": "verdict", "op": "==", "value": "needs_info", "fallback": False}
    )
    doc2["edges"].append({"id": "ejump", "from": gate2["id"], "branch": "brk", "to": "a4a", "kind": "jump"})
    save2 = client.put("/api/workflows/drafts/jmp", json=doc2)
    assert save2.status_code == 200, save2.text
    res = client.post("/api/workflows/drafts/jmp/publish", json={})
    assert res.status_code == 200, res.text
    bm = db.revs[-1]["branch_map"][gate2["id"]]
    jump = [b for b in bm if b.get("jump_to") == "a4a"]
    assert jump and jump[0]["verb"] == "rework"


def test_publish_broken_canvas_422(db: FakeDB) -> None:
    doc = draft_doc()
    # 把 gate1 分支字段改成契约里不存在的字段 → 草稿校验当场拒
    for node in doc["nodes"]:
        if node.get("mode") == "reviewer.gate1":
            node["branches"][0]["field"] = "not_a_field"
    save = client.put("/api/workflows/drafts/bad", json=doc)
    assert save.status_code == 422, save.text
    assert any("not_a_field" in e["message"] for e in save.json()["errors"])
    assert db.revs == [], "编译不过不落库"


def test_publish_missing_draft_404(db: FakeDB) -> None:
    assert client.post("/api/workflows/drafts/nope/publish", json={}).status_code == 404


def test_publish_second_time_new_version_and_single_active(db: FakeDB) -> None:
    _publish(db)
    res = _publish(db)
    assert res.json()["version"] == 2
    assert sum(1 for r in db.revs if r["active"]) == 1, "active 只能有一个"
    assert db.revs[0]["status"] == "retired"


def test_versions_list_and_activate_rollback(db: FakeDB) -> None:
    _publish(db)
    _publish(db)
    lst = client.get("/api/workflows/versions").json()
    assert lst["takeover"] is True and len(lst["items"]) == 2
    res = client.post("/api/workflows/versions/1/activate", json={})
    assert res.status_code == 200 and res.json()["version"] == 1
    assert client.get("/api/workflows/active").json()["version"] == 1
    assert client.post("/api/workflows/versions/99/activate", json={}).status_code == 404


def test_deactivate_releases_takeover(db: FakeDB) -> None:
    _publish(db)
    res = client.post("/api/workflows/deactivate")
    assert res.status_code == 200 and res.json()["retired_version"] == 1
    assert client.get("/api/workflows/active").json()["version"] is None
    assert db.revs[0]["status"] == "retired"


def test_canvas_from_draft_shape_conversion() -> None:
    """草稿形状→编译画布：去向落到分支、jump 合成 rework 动词、无出线→end、值类型还原。"""
    from iqe_orchestrator import workflow_compile as wc

    draft = {
        "nodes": [
            {"id": "t1", "mode": "triage.classify", "branches": [{"id": "b1", "field": "", "op": "exists", "value": "", "fallback": False}]},
            {"id": "g1", "mode": "reviewer.gate1", "branches": [
                {"id": "bi", "field": "decision", "op": "==", "value": "internal", "fallback": False},
                {"id": "bf", "field": "", "op": "exists", "value": "", "fallback": True},
            ]},
            {"id": "f1", "mode": "remediation.fix", "branches": [{"id": "bx", "field": "fixed", "op": "==", "value": "true", "fallback": False, "max_loops": 2, "set_status": "fix_proposed"}]},
            {"id": "r1", "mode": "reporting.subtask", "branches": [{"id": "br", "field": "", "op": "exists", "value": "", "fallback": False}]},
        ],
        "edges": [
            {"id": "e1", "from": "t1", "branch": "b1", "to": "g1"},
            {"id": "e2", "from": "g1", "branch": "bi", "to": "f1"},
            {"id": "e3", "from": "g1", "branch": "bf", "to": "r1"},
            {"id": "e4", "from": "f1", "branch": "bx", "to": "t1", "kind": "jump"},
        ],
    }
    canvas = wc.canvas_from_draft(draft)
    by_id = {n["id"]: n for n in canvas["nodes"]}
    g1 = {b["id"]: b for b in by_id["g1"]["branches"]}
    assert g1["bi"]["when"] == {"field": "decision", "op": "==", "value": "internal"}
    assert g1["bi"]["to"] == "f1" and g1["bi"]["verb"] == "done"
    assert g1["bf"]["fallback"] is True and g1["bf"]["to"] == "r1"
    bx = by_id["f1"]["branches"][0]
    assert bx["jump_to"] == "t1" and bx["verb"] == "rework"
    assert bx["when"]["value"] is True  # "true" → bool
    assert bx["max_loops"] == 2 and bx["set_status"] == "fix_proposed"
    br = by_id["r1"]["branches"][0]
    assert br.get("end") is True and br["verb"] == "done"


def test_endpoints_need_db(monkeypatch) -> None:
    monkeypatch.setattr(app_mod.RT, "db", None, raising=False)
    assert client.post("/api/workflows/drafts/x/publish", json={}).status_code == 503
    assert client.get("/api/workflows/versions").status_code == 503
    assert client.post("/api/workflows/versions/1/activate").status_code == 503
    assert client.post("/api/workflows/deactivate").status_code == 503


def test_fallback_branch_stays_unconditional(db: FakeDB) -> None:
    """回归：合成 verb 曾把 fallback 分支变成 `__verb == done` 条件分支，
    线上 gate1 出 `decision=none` 被卡成「画布分支没有命中」。兜底必须无条件兜。"""
    from iqe_orchestrator import workflow_runtime as wr

    res = client.post("/api/workflows/drafts/default/publish", json={})
    assert res.status_code == 200
    brs = db.revs[-1]["branch_map"]["a3"]
    fb = next(b for b in brs if b.get("fallback"))
    assert "when" not in fb, "fallback 分支不该带合成条件"
    out = {"decision": "none", "verdict": "needs_info", "reason_code": "insufficient_evidence"}
    hit, _ = wr.pick_branch(brs, out, verb="needs_info")
    assert hit and hit["id"] == fb["id"]
    # 对已发布的旧行兼容：fallback 上挂着旧合成 when 也要无条件命中
    legacy = [
        {**b, **({"when": {"field": "__verb", "op": "==", "value": "done"}} if b.get("fallback") else {})}
        for b in brs
    ]
    hit2, _ = wr.pick_branch(legacy, out, verb="needs_info")
    assert hit2 and hit2["id"] == fb["id"]
