"""LLM 配置发布流水单测：发布顺序、幂等、回滚、逐 mode 通知、启动三条退路。

离线跑：PG 用 dict 假身（只实现 llm_publish 用到的四个方法），bus 用记录型假身，
``<PLANS_DIR>/llm/`` 指到 tmp_path。要守住的纪律与 nodes hotreload 同构，
外加两条由「消费者在进程外」派生的：通知失败不算发布失败；一代都没发布过
指针就该是空的（published=false 是事实，不是错误）。
"""

from __future__ import annotations

import asyncio
import copy
import json
from typing import Any

import pytest

from iqe_orchestrator import llm_publish as lp
from iqe_orchestrator.common import bus_config
from iqe_orchestrator.common import llm_config as llmc
from iqe_orchestrator.common.logs import counters

pytestmark = pytest.mark.unit


def _doc(model: str = "qwen-max") -> dict[str, Any]:
    return {
        "defaults": {
            "provider": "openai-compatible",
            "base_url": "http://llm.internal:8000/v1",
            "model": model,
            "api_key": "sk-live-secret",
        },
        "agents": {"triage.classify": {"model": "qwen-turbo"}},
    }


# ----------------------------------------------------------------------- 假身
class FakeDB:
    """``config_revisions`` 的内存替身（带 kind 维度）。"""

    def __init__(self, *, fail_publish: bool = False, probe: Any = None) -> None:
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}
        self.order: list[tuple[str, str]] = []
        self.fail_publish = fail_publish
        self.probe = probe

    async def config_published(self, kind: str = "nodes") -> dict[str, Any] | None:
        hit = [k for k in self.order if self.rows[k]["status"] == "published"]
        return copy.deepcopy(self.rows[hit[-1]]) if hit else None

    async def config_publish(
        self, *, kind: str, version: str, sha256: str, doc: dict, note: str | None, actor: str | None
    ) -> None:
        if self.fail_publish:
            raise RuntimeError("pg: connection refused")
        if self.probe:
            self.probe()
        for row in self.rows.values():
            if (row["kind"], row["version"]) != (kind, version):
                row["status"] = "retired"
        self.rows[(kind, version)] = {
            "kind": kind,
            "version": version,
            "sha256": sha256,
            "doc": copy.deepcopy(doc),
            "status": "published",
            "note": note,
            "actor": actor,
            "published_at": None,
        }
        self.order.append((kind, version))

    async def config_revision(self, kind: str, version: str) -> dict[str, Any] | None:
        row = self.rows.get((kind, version))
        return copy.deepcopy(row) if row else None

    async def config_history(
        self, kind: str = "nodes", limit: int = 20, *, include_doc: bool = False
    ) -> list[dict[str, Any]]:
        keys = [k for k in reversed(self.order) if k[0] == kind][:limit]
        return [
            {k: v for k, v in self.rows[key].items() if include_doc or k != "doc"}
            for key in keys
        ]


class DeadDB:
    async def config_published(self, kind: str = "nodes") -> dict:
        raise ConnectionRefusedError("5432 没人听")


class FakeBus:
    """记录逐 mode 投递的假总线：返回 None ≈ Basic.Ack（可达）。"""

    def __init__(self, fail_modes: tuple[str, ...] = ()) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.fail_modes = set(fail_modes)

    async def publish_config(self, mode_key: str, body: dict) -> Any:
        if mode_key in self.fail_modes:
            raise RuntimeError("channel closed")
        self.sent.append((mode_key, body))
        return None


# ----------------------------------------------------------------------- 夹具
@pytest.fixture()
def iso(tmp_path, monkeypatch):
    """隔离 PLANS_DIR 与进程指针：每个用例从「一代都没发布过」出发。"""
    monkeypatch.setenv("PLANS_DIR", str(tmp_path / "plans"))
    lp._pointer = None
    lp.degraded = False
    yield tmp_path / "plans"
    lp._pointer = None
    lp.degraded = False


def _count(name: str) -> float:
    return sum(v for (n, _), v in counters.c.items() if n == name)


def _file_version(plans) -> str | None:
    p = plans / "llm" / "current.json"
    if not p.exists():
        return None
    return str(json.loads(p.read_text(encoding="utf-8"))["meta"]["version"])


# ----------------------------------------------------------------------- 发布
def test_publish_writes_pg_before_materializing(iso):
    seen: list[str | None] = []
    db = FakeDB(probe=lambda: seen.append(_file_version(iso)))
    res = asyncio_run_pub(db, _doc(), note="首发", bus=None)
    v = res["version"]
    assert seen == [None], "写库那一刻磁盘上还不该有 current.json（PG 必须领先于物化）"
    assert _file_version(iso) == v
    assert (iso / "llm" / f"{v}.json").is_file(), "按版本号留一份：那是回滚的原材料"
    assert db.rows[(lp.KIND, v)]["status"] == "published"
    row_doc = db.rows[(lp.KIND, v)]["doc"]
    assert row_doc["meta"]["sha"] == llmc.doc_sha(row_doc), "库里那版的 meta.sha 必须与内容自洽"
    assert lp.current()["version"] == v
    assert res["noop"] is False and res["mq"] == {"skipped": "bus 未就绪"}


def test_publish_bumps_same_day_and_rejects_invalid(iso):
    db = FakeDB()
    a = asyncio_run_pub(db, _doc("m-a"), note="一")
    b = asyncio_run_pub(db, _doc("m-b"), note="二")
    n_a, n_b = int(a["version"].split(".")[1]), int(b["version"].split(".")[1])
    assert n_b == n_a + 1, "同日序号要连续"
    before = _count("ci_llm_config_publish_rejected_total")
    with pytest.raises(lp.LlmPublishError):
            asyncio.run(lp.publish(db, {"defaults": {}}, note="坏", actor="t"))
    assert _count("ci_llm_config_publish_rejected_total") == before + 1
    assert db.rows[(lp.KIND, b["version"])]["status"] == "published", "坏配置不许动到当前代"


def test_publish_same_content_is_noop_without_db_write(iso):
    db = FakeDB()
    first = asyncio_run_pub(db, _doc(), note="首发")
    again = asyncio_run_pub(db, _doc(), note="重放同一份")
    assert again == {
        "version": first["version"],
        "sha": first["sha"],
        "noop": True,
        "materialized": None,
        "mq": {},
    }, "同内容既不写库也不推总线：agent 按指纹收敛，重复推送只会白占最新位"
    assert len(db.rows) == 1, "历史不许被无意义版本灌满"


def test_publish_adopts_pg_published_content(iso):
    """另一个副本已经把内容写进库了：本进程要追上真源，而不是再造一版。"""
    db = FakeDB()
    doc = _doc("peer-model")
    body = llmc.validate_doc(doc)
    sha = llmc.doc_sha(body)
    stamped = dict(body, meta={"version": "2026-02-02.1", "sha": sha})
    asyncio.run(
        db.config_publish(
            kind=lp.KIND, version="2026-02-02.1", sha256=sha, doc=stamped, note="对端发布", actor="peer"
        )
    )
    res = asyncio.run(lp.publish(db, doc, note="本进程发同一份", actor="amd"))
    assert res["noop"] is True and res["version"] == "2026-02-02.1"
    assert lp.current()["version"] == "2026-02-02.1", "内存指针要追上 PG"
    assert _file_version(iso) == "2026-02-02.1"


def test_publish_inherits_key_when_ui_sends_masked_placeholder(iso):
    """设置页只发回 ``***``（它从不回显也不发送真实密钥）：发布必须换回真密钥，且不许顺手造一个空密钥世代。"""
    db = FakeDB()
    first = asyncio_run_pub(db, _doc(), note="首发（带真密钥）")
    assert first["noop"] is False
    masked = copy.deepcopy(_doc())
    masked["defaults"]["api_key"] = llmc.KEEP_KEY
    masked["defaults"]["temperature"] = 0.9  # 只改了这一处
    second = asyncio_run_pub(db, masked, note="只改温度，密钥留空")
    assert second["noop"] is False and second["version"] != first["version"]
    live = asyncio.run(db.config_published(lp.KIND))
    assert live["doc"]["defaults"]["api_key"] == "sk-live-secret", "密钥不许被 *** 擦成空串"
    assert live["doc"]["defaults"]["temperature"] == 0.9
    third = asyncio_run_pub(db, masked, note="同一份再发一次")
    assert third["noop"] is True, "继承之后指纹稳定：同内容重发仍然是幂等"


def test_publish_aborts_when_pg_fails(iso):
    db = FakeDB(fail_publish=True)
    with pytest.raises(RuntimeError):
        asyncio.run(lp.publish(db, _doc(), note="库写不进去", actor="t"))
    assert lp.current() is None
    assert _file_version(iso) is None, "库没落成就不能物化，否则文件比真源新"


# ----------------------------------------------------------------------- 通知
def test_notify_pushes_each_mode_independently(iso):
    db = FakeDB()
    bus = FakeBus()
    res = asyncio.run(lp.publish(db, _doc(), note="首发", actor="t", bus=bus))
    assert res["noop"] is False
    assert set(res["mq"]) == set(bus_config.mode_keys())
    assert all(v == "ok" for v in res["mq"].values())
    assert [k for k, _ in bus.sent] == bus_config.mode_keys(), "逐 mode 单发：谁没收到能被点名"
    # 一次发布 = 同一条消息的 12 份投递：内容一致，差异发生在消费侧 resolve
    msg_ids = {m["msg_id"] for _, m in bus.sent}
    assert len(msg_ids) == 1
    first = bus.sent[0][1]
    assert first["msg_type"] == "control"
    assert first["payload"]["doc"]["defaults"]["model"] == "qwen-max"
    assert first["payload"]["sha"] == res["sha"]


def test_notify_failure_is_reported_not_fatal(iso):
    """通知失败 ≠ 发布失败：落库那一瞬间「最新一代」已成立，HTTP 拉取是兜底。"""
    db = FakeDB()
    bus = FakeBus(fail_modes=("monitor.scan",))
    res = asyncio.run(lp.publish(db, _doc(), note="首发", actor="t", bus=bus))
    assert res["noop"] is False and lp.current() is not None, "总线坏了发布照样成立"
    assert res["mq"]["monitor.scan"].startswith("error:")
    assert res["mq"]["triage.classify"] == "ok"
    assert _count("ci_llm_config_notify_failed_total") >= 1


# ----------------------------------------------------------------------- 回滚
def test_rollback_republishes_old_content(iso):
    db = FakeDB()
    v1 = asyncio.run(lp.publish(db, _doc("m-1"), note="一", actor="t"))
    v2 = asyncio.run(lp.publish(db, _doc("m-2"), note="二", actor="t"))
    back = asyncio.run(lp.rollback(db, v1["version"], actor="amd"))
    assert back["noop"] is False and back["version"] not in (v1["version"], v2["version"])
    assert back["sha"] == v1["sha"], "内容要回到第一版"
    assert "回滚" in str(db.rows[(lp.KIND, back["version"])]["note"])
    assert lp.current()["version"] == back["version"]


def test_rollback_unknown_version(iso):
    db = FakeDB()
    with pytest.raises(lp.LlmPublishError, match="库里没有"):
        asyncio.run(lp.rollback(db, "1999-01-01.1", actor="t"))
    assert lp.current() is None


# ------------------------------------------------------------------- 启动装载
def test_startup_empty_pg(iso):
    st = asyncio.run(lp.startup(FakeDB()))
    assert st["published"] is False and lp.current() is None
    assert st["degraded"] is False, "没发布过是常态，不是退化"


def test_startup_loads_pg_generation(iso):
    db = FakeDB()
    pub = asyncio.run(lp.publish(db, _doc("m-x"), note="重启前发的", actor="t"))
    lp._pointer = None  # 模拟进程重启
    st = asyncio.run(lp.startup(db))
    assert st["published"] is True and st["version"] == pub["version"]
    assert _file_version(iso) == pub["version"]


def test_startup_recomputes_sha_ignoring_stale_meta(iso):
    db = FakeDB()
    body = llmc.validate_doc(_doc("m-y"))
    fake = dict(body, meta={"version": "2026-03-03.1", "sha": "0" * 64})
    asyncio.run(
        db.config_publish(
            kind=lp.KIND, version="2026-03-03.1", sha256="0" * 64, doc=fake, note=None, actor="t"
        )
    )
    st = asyncio.run(lp.startup(db))
    assert st["sha"] == llmc.doc_sha(body)[:12], "指纹永远由内容重算，不采信库里 meta 的旧值"


def test_startup_pg_down_degrades(iso):
    st = asyncio.run(lp.startup(DeadDB()))
    assert st["degraded"] is True and lp.current() is None
    assert _count("ci_llm_config_degraded_total") >= 1


def test_startup_bad_pg_revision_degrades(iso):
    db = FakeDB()
    bad = {"defaults": {"provider": "openai-compatible", "base_url": "http://x/v1"}}  # 缺 model
    asyncio.run(
        db.config_publish(
            kind=lp.KIND, version="2026-03-04.1", sha256="f" * 64, doc=bad, note=None, actor="t"
        )
    )
    st = asyncio.run(lp.startup(db))
    assert st["degraded"] is True and lp.current() is None, (
        "库里那版校验不过宁可 published=false（agent 用环境变量），不能端着坏配置上岗"
    )


# --------------------------------------------------------------------- 摘要
def test_status_shape_and_no_secret(iso):
    db = FakeDB()
    asyncio.run(lp.publish(db, _doc(), note="首发", actor="t"))
    st = lp.status()
    assert set(st) == {
        "published",
        "version",
        "sha",
        "published_at",
        "actor",
        "agents_overridden",
        "models",
        "active",
        "degraded",
    }
    assert st["agents_overridden"] == 1
    assert st["models"] == [] and st["active"] is None, "没有模型池时摘要如实给空"
    assert "sk-live-secret" not in json.dumps(st, default=str), "摘要永远不许带 api_key"


def asyncio_run_pub(db, doc, *, note, bus=None):
    return asyncio.run(lp.publish(db, doc, note=note, actor="t", bus=bus))


# ------------------------------------------------------- 多份模型（models + active）
def _pool_doc() -> dict[str, Any]:
    doc = _doc()
    doc["models"] = {
        "qwen": {"base_url": "http://qwen.internal:8000/v1", "model": "qwen-max", "api_key": "sk-qwen"},
        "deepseek": {"base_url": "http://ds.internal/v1", "model": "ds-v3", "api_key": "sk-ds"},
    }
    doc["active"] = "deepseek"
    return doc


def test_publish_pushes_whole_model_pool_to_every_mode(iso):
    db, bus = FakeDB(), FakeBus()
    res = asyncio.run(lp.publish(db, _pool_doc(), note="多模型", actor="t", bus=bus))
    assert res["noop"] is False
    doc = bus.sent[0][1]["payload"]["doc"]
    assert set(doc["models"]) == {"qwen", "deepseek"}, "整份文档全量下发，不裁剪成 active 一份"
    assert doc["active"] == "deepseek"
    assert doc["defaults"]["model"] == "ds-v3", "defaults 是 active 的快照：只认 defaults 的老消费方照样可用"
    assert all(m["payload"]["doc"] == doc for _, m in bus.sent), "每个 mode 收到的都是同一份完整文档"
    st = lp.status()
    assert st["models"] == ["qwen", "deepseek"] and st["active"] == "deepseek"
    assert "sk-ds" not in json.dumps(st, default=str), "摘要永远不带密钥"


def test_rollback_restores_whole_model_pool(iso):
    db = FakeDB()
    v1 = asyncio.run(lp.publish(db, _pool_doc(), note="多模型", actor="t"))
    asyncio.run(lp.publish(db, _doc("m-2"), note="单模型", actor="t"))
    back = asyncio.run(lp.rollback(db, v1["version"], actor="t"))
    assert back["sha"] == v1["sha"], "回滚回到含模型池的那一版"
    assert set(lp.current()["doc"]["models"]) == {"qwen", "deepseek"}
    assert lp.status()["active"] == "deepseek"
