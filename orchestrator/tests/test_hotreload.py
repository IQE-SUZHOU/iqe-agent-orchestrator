"""节点配置热更新单测（doc 09 P4）：发布顺序、世代钉住、重启复原。

全部离线：PG 用一个 dict 假身（只实现 `hotreload` 用到的那五个方法），
`<PLANS_DIR>/nodes/` 指到 `tmp_path`。真库上的行为在集成测试里另测。

要守住的三条不变量：

1. **PG 先落库，再物化，最后换指针**——顺序错了就会出现「内存里新配置、库里查不到」；
2. 任何一步失败都**停在旧世代**，不落半截文件；
3. 在飞 subtask 认自己钉住的那一版，新配置只影响之后的 subtask。
"""

from __future__ import annotations

import asyncio
import copy
import json
from datetime import date
from typing import Any

import pytest

from iqe_orchestrator import hotreload
from iqe_orchestrator.common import node_registry as nr
from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.logs import counters

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------- 假库
class FakeDB:
    """``config_revisions`` 的内存替身。

    ``probe`` 在**写库的那一刻**被回调，用来断言「此刻磁盘上的 current.json 还是旧版」，
    这是发布顺序唯一需要机器把关的地方。
    """

    def __init__(self, *, fail_publish: bool = False, probe: Any = None) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.order: list[str] = []
        self.fail_publish = fail_publish
        self.probe = probe

    async def config_published(self, kind: str = "nodes") -> dict[str, Any] | None:
        hit = [r for r in self.order if self.rows[r]["status"] == "published"]
        return dict(self.rows[hit[-1]]) if hit else None

    async def config_seed(
        self, *, kind: str, version: str, sha256: str, doc: dict, actor: str = "image"
    ) -> bool:
        if version in self.rows:
            return False
        self._put(kind, version, sha256, doc, note="镜像基线", actor=actor)
        return True

    async def config_publish(
        self,
        *,
        kind: str,
        version: str,
        sha256: str,
        doc: dict,
        note: str | None,
        actor: str | None,
    ) -> None:
        if self.fail_publish:
            raise RuntimeError("pg: connection refused")
        if self.probe:
            self.probe()
        for row in self.rows.values():
            if row["version"] != version:
                row["status"] = "retired"
        self._put(kind, version, sha256, doc, note=note, actor=actor)

    async def config_revision(self, kind: str, version: str) -> dict[str, Any] | None:
        row = self.rows.get(version)
        return dict(row) if row else None

    async def config_history(self, kind: str = "nodes", limit: int = 20) -> list[dict[str, Any]]:
        return [
            {k: v for k, v in self.rows[v].items() if k != "doc"}
            for v in reversed(self.order[-limit:])
        ]

    def _put(self, kind, version, sha256, doc, *, note, actor) -> None:
        self.rows[version] = {
            "kind": kind,
            "version": version,
            "sha256": sha256,
            "doc": copy.deepcopy(doc),
            "status": "published",
            "note": note,
            "actor": actor,
        }
        self.order.append(version)


class DeadDB:
    async def config_published(self, kind: str = "nodes") -> dict[str, Any]:
        raise ConnectionRefusedError("5432 没人听")


# -------------------------------------------------------------------- 夹具
@pytest.fixture()
def iso(tmp_path, monkeypatch):
    """隔离 PLANS_DIR 与世代指针：每个用例从镜像基线出发，跑完复位。"""
    monkeypatch.setattr(cfg, "plans_dir", str(tmp_path / "plans"))
    hotreload.degraded = False
    base = nr.load()
    nr.set_current_for_test(base)
    yield base
    nr.set_current_for_test(None)
    hotreload.degraded = False


def _tweak(timeout_s: int) -> dict[str, Any]:
    """改一处 dispatch 参数造出「内容不同」的配置，其余保持原样以通过校验。"""
    doc = copy.deepcopy(nr.load().doc)
    doc["nodes"]["triage.classify"]["dispatch"]["timeout_s"] = timeout_s
    return doc


def _current_file_version() -> str | None:
    p = nr.export_dir() / "current.json"
    if not p.exists():
        return None
    return str(json.loads(p.read_text(encoding="utf-8"))["meta"]["version"])


# ---------------------------------------------------------------- 启动装载
def test_startup_seeds_image_baseline(iso):
    db = FakeDB()
    st = asyncio.run(hotreload.startup(db))
    assert st["nodes_version"] == iso.version
    assert st["degraded_config"] is False
    assert iso.version in db.rows, "库里一版都没有时应把镜像基线登记进去，后续发布才有历史"


def test_startup_pg_down_degrades_but_loads(iso):
    st = asyncio.run(hotreload.startup(DeadDB()))
    assert st["degraded_config"] is True, "PG 不可用要显式报 degraded，不能假装一切正常"
    assert st["nodes_version"] == iso.version, "退回镜像内 v1，服务照起"


def test_startup_prefers_pg_revision(iso):
    db = FakeDB()
    doc = _tweak(1234)
    asyncio.run(
        db.config_publish(
            kind="nodes",
            version="2026-01-01.7",
            sha256=nr.doc_sha(doc),
            doc=doc,
            note=None,
            actor="t",
        )
    )
    st = asyncio.run(hotreload.startup(db))
    assert st["nodes_version"] == "2026-01-01.7"
    assert nr.current().must_node("triage", "classify")["dispatch"]["timeout_s"] == 1234
    assert (nr.export_dir() / "2026-01-01.7.json").exists(), "启动装载也要物化，排障才有文件可看"


def test_startup_rejects_corrupt_pg_revision(iso):
    db = FakeDB()
    bad = _tweak(5)
    bad["nodes"]["triage.classify"]["topic"] = "q.agent.triage"  # N5 黑名单
    db.rows["2026-01-01.9"] = {
        "kind": "nodes",
        "version": "2026-01-01.9",
        "sha256": "0" * 64,
        "doc": bad,
        "status": "published",
        "note": None,
        "actor": "t",
    }
    db.order.append("2026-01-01.9")
    st = asyncio.run(hotreload.startup(db))
    assert st["nodes_version"] == iso.version, "库里那版校验不过就退回基线，绝不能起不来"
    assert st["degraded_config"] is True


# -------------------------------------------------------------------- 发布
def test_publish_writes_pg_before_swapping(iso):
    seen: list[str | None] = []
    db = FakeDB(probe=lambda: seen.append(_current_file_version()))
    asyncio.run(hotreload.startup(db))  # 先把镜像基线登记进库，才有「旧版被退位」可看
    snap = asyncio.run(hotreload.publish(db, _tweak(321), note="调大 triage 超时", actor="amd"))

    assert snap.version != iso.version
    assert seen == [None], "写库那一刻磁盘上还不该有 current.json（PG 必须领先于物化）"
    assert _current_file_version() == snap.version
    assert (nr.export_dir() / f"{snap.version}.json").exists()
    assert db.rows[snap.version]["status"] == "published"
    assert db.rows[iso.version]["status"] == "retired"
    assert nr.current().version == snap.version
    assert nr.current().must_node("triage", "classify")["dispatch"]["timeout_s"] == 321
    assert snap.doc["meta"]["sha"] == nr.doc_sha({k: v for k, v in snap.doc.items() if k != "meta"})


def test_publish_bumps_same_day_sequence(iso):
    db = FakeDB()
    first = asyncio.run(hotreload.publish(db, _tweak(11), note="一", actor="amd"))
    second = asyncio.run(hotreload.publish(db, _tweak(22), note="二", actor="amd"))
    today = date.today().isoformat()
    assert first.version.startswith(today) and second.version.startswith(today)
    a, b = int(first.version.split(".")[1]), int(second.version.split(".")[1])
    assert b == a + 1, f"同日序号要连续：{first.version} → {second.version}"


def test_publish_noop_when_content_unchanged(iso):
    db = FakeDB()
    again = asyncio.run(hotreload.publish(db, iso.doc, note="重放同一版", actor="amd"))
    assert again.version == iso.version
    assert db.order == [], "内容没变不该写库，否则历史会被无意义的版本灌满"


def test_publish_rejects_invalid_doc(iso):
    db = FakeDB()
    bad = _tweak(7)
    del bad["nodes"]["triage.classify"]["verb"]
    with pytest.raises(hotreload.HotReloadError):
        asyncio.run(hotreload.publish(db, bad, note="坏配置", actor="amd"))
    assert nr.current().version == iso.version, "校验不过必须停在旧世代"
    assert db.order == [], "坏配置不该进库"
    assert _current_file_version() is None, "坏配置不该落文件"


def test_publish_aborts_when_pg_fails(iso):
    db = FakeDB(fail_publish=True)
    with pytest.raises(RuntimeError):
        asyncio.run(hotreload.publish(db, _tweak(9), note="库写不进去", actor="amd"))
    assert nr.current().version == iso.version
    assert _current_file_version() is None, "库没落成就不能物化，否则文件比真源新"


def test_rollback_republishes_old_content(iso):
    db = FakeDB()
    v1 = asyncio.run(hotreload.publish(db, _tweak(101), note="第一版", actor="amd"))
    v2 = asyncio.run(hotreload.publish(db, _tweak(202), note="第二版", actor="amd"))
    back = asyncio.run(hotreload.rollback(db, v1.version, actor="amd"))

    assert back.version not in (v1.version, v2.version), "回滚也是一次发布，要留新版本号"
    assert back.sha == v1.sha, "内容要回到第一版"
    assert nr.current().version == back.version
    assert "回滚" in str(db.rows[back.version]["note"])
    assert nr.current().must_node("triage", "classify")["dispatch"]["timeout_s"] == 101


def test_rollback_to_target_content_makes_new_version(iso):
    """回滚到「内容确实不同」的旧版：算一次新发布，库里要留痕。"""
    db = FakeDB()
    asyncio.run(hotreload.startup(db))
    newer = asyncio.run(hotreload.publish(db, _tweak(707), note="改一版", actor="amd"))
    back = asyncio.run(hotreload.rollback(db, iso.version, actor="amd"))
    assert back.sha == iso.sha, "内容要回到基线"
    assert back.version not in (iso.version, newer.version), "回滚也占一个新版本号"
    assert db.rows[iso.version]["status"] == "retired"
    assert db.rows[back.version]["status"] == "published"
    assert _current_file_version() == back.version


def test_rollback_to_published_content_is_noop(iso):
    """要回的目标就是当前生效内容时，什么都不该发生（幂等）。"""
    db = FakeDB()
    asyncio.run(hotreload.publish(db, _tweak(501), note="甲", actor="amd"))
    current = asyncio.run(hotreload.publish(db, _tweak(502), note="乙", actor="amd"))
    again = asyncio.run(hotreload.rollback(db, current.version, actor="amd"))
    assert again.version == current.version
    assert len(db.rows) == 2, "同内容不该再造版本，历史会被灌水"


def test_publish_adopts_pg_published_content(iso):
    """发布脚本 / 另一个副本已经把内容写进库了：本进程要追上真源，而不是再造一版。"""
    db = FakeDB()
    asyncio.run(hotreload.startup(db))  # 本进程停在镜像基线
    doc = _tweak(606)
    asyncio.run(
        db.config_publish(
            kind="nodes",
            version="2026-02-02.1",
            sha256=nr.doc_sha(doc),
            doc=doc,
            note="对端发布",
            actor="peer",
        )
    )
    snap = asyncio.run(hotreload.publish(db, doc, note="本进程发同一份", actor="amd"))
    assert snap.version == "2026-02-02.1"
    assert len(db.rows) == 2, "库里已有同内容，不该多出一条版本"
    assert nr.current().version == "2026-02-02.1", "内存指针要追上 PG"
    assert _current_file_version() == "2026-02-02.1"


def test_rollback_unknown_version(iso):
    db = FakeDB()
    with pytest.raises(hotreload.HotReloadError):
        asyncio.run(hotreload.rollback(db, "1999-01-01.1", actor="amd"))
    assert nr.current().version == iso.version


# -------------------------------------------------------------- 重启与 pin
def test_restart_uses_latest_published_not_image(iso):
    db = FakeDB()
    published = asyncio.run(hotreload.publish(db, _tweak(777), note="重启后还要在", actor="amd"))
    nr.set_current_for_test(None)  # 模拟进程重启
    st = asyncio.run(hotreload.startup(db))
    assert st["nodes_version"] == published.version
    assert st["nodes_origin"].startswith("pg:")


def test_history_holds_previous_generation(iso):
    db = FakeDB()
    first = asyncio.run(hotreload.publish(db, _tweak(31), note="一", actor="amd"))
    asyncio.run(hotreload.publish(db, _tweak(32), note="二", actor="amd"))
    versions = [s.version for s in nr.history()]
    assert versions[0] == nr.current().version, "历史按新→旧排"
    assert first.version in versions
    assert nr.by_version(iso.version) is not None, "镜像基线也该能被 pin 找到"


def test_case_pin_uses_pinned_generation_not_current(iso):
    from iqe_orchestrator.graph import SubtaskEngine

    db = FakeDB()
    published = asyncio.run(hotreload.publish(db, _tweak(456), note="在飞期间发布", actor="amd"))

    pinned = SubtaskEngine._nodes({"subtask_id": "c1", "nodes_version": iso.version})
    fresh = SubtaskEngine._nodes({"subtask_id": "c2"})
    assert pinned.version == iso.version, "在飞 subtask 下一步仍要用它开跑时那一版"
    assert fresh.version == published.version, "没带 pin 的新 subtask 用当前生效世代"
    assert pinned.must_node("triage", "classify")["dispatch"]["timeout_s"] != 456


def test_case_pin_falls_back_with_counter(iso):
    from iqe_orchestrator.graph import SubtaskEngine

    snap = SubtaskEngine._nodes({"subtask_id": "c3", "nodes_version": "1999-01-01.1"})
    assert snap.version == iso.version
    assert any(name == "ci_nodes_pin_fallback_total" for (name, _) in counters.c), "回落必须打点"


def test_status_shape(iso):
    st = hotreload.status()
    assert set(st) == {
        "nodes_version",
        "nodes_sha",
        "nodes_origin",
        "degraded_config",
        "nodes_history",
    }
    assert st["nodes_version"] == iso.version
