"""Agent 侧 LLM 配置消费单测：应用、幂等、坏消息进死信、乱序靠拉取纠偏。

不连 broker：``_handle_cfg`` 直接喂假消息对象，``pull_latest_blocking`` 打桩。
要钉住的行为（docs/architecture/02 消费侧口径）：

- 按**内容指纹**收敛：同 sha 跳过（幂等），不同 sha 应用；
- 坏的（信封/载荷/文档）一律 nack 进死信，**好的重复的 ack** ——
  q.cfg 只留一条，坏消息赖在原地等于挡真正要来的一代；
- kind 不是 llm_config 的 ack 忽略：不认识 ≠ 坏消息；
- 推送与拉取谁先到都一样：拉取永远把 agent 拉回 PG published 那一版。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from iqe_agents.common import llm_config as llmc
from iqe_agents.runtime import AgentRuntime

pytestmark = pytest.mark.unit


def _doc(model: str = "qwen-max") -> dict:
    return {
        "defaults": {
            "provider": "openai-compatible",
            "base_url": "http://llm.internal:8000/v1",
            "model": model,
            "api_key": "sk-live-secret",
        },
        "agents": {"triage.classify": {"model": "qwen-turbo"}},
    }


class FakeMsg:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.acked = False
        self.nacked: bool | None = None

    async def ack(self) -> None:
        self.acked = True

    async def nack(self, *, requeue: bool = True) -> None:
        self.nacked = requeue


def _rt() -> AgentRuntime:
    async def handler(ctx):  # pragma: no cover
        return {}

    return AgentRuntime("triage", handler, mode="classify")


def _env_for(doc: dict, version: str):
    body = llmc.validate_doc(doc)
    sha = llmc.doc_sha(body)
    stamped = dict(body, meta={"version": version, "sha": sha})
    msg = llmc.make_config_message(kind=llmc.KIND_LLM, version=version, sha=sha, doc=stamped)
    return msg, sha


@pytest.fixture()
def iso(tmp_path, monkeypatch):
    monkeypatch.setenv("PLANS_DIR", str(tmp_path / "plans"))
    llmc._applied.clear()
    yield tmp_path
    llmc._applied.clear()


# ------------------------------------------------------------------- 应用逻辑
def test_apply_new_generation(iso):
    rt = _rt()
    rt._probes = {"stage": "triage"}
    env, sha = _env_for(_doc("m-1"), "2026-01-01.1")
    got = rt._apply_llm("2026-01-01.1", sha, env["payload"]["doc"], via="mq")
    assert got == "applied"
    applied = llmc.get_applied("triage.classify")
    assert applied["version"] == "2026-01-01.1" and applied["sha"] == sha
    assert rt._probes["llm_config_version"] == "2026-01-01.1", "健康页版本跟着生效代走"


def test_apply_same_sha_is_noop(iso):
    rt = _rt()
    env, sha = _env_for(_doc("m-1"), "2026-01-01.1")
    rt._apply_llm("2026-01-01.1", sha, env["payload"]["doc"], via="mq")
    again = rt._apply_llm("2026-01-01.1", sha, env["payload"]["doc"], via="mq")
    assert again == "noop", "同指纹重复投递必须无声跳过"


def test_apply_rejects_sha_mismatch(iso):
    rt = _rt()
    env, _sha = _env_for(_doc("m-1"), "2026-01-01.1")
    with pytest.raises(llmc.LlmConfigError, match="sha 不符"):
        rt._apply_llm("2026-01-01.1", "0" * 64, env["payload"]["doc"], via="mq")
    assert llmc.get_applied("triage.classify") is None, "半截/被改过的文档到不了生效这一步"


def test_apply_rejects_invalid_doc(iso):
    rt = _rt()
    with pytest.raises(llmc.LlmConfigError):
        rt._apply_llm("v", "", {"defaults": {}}, via="mq")
    assert llmc.get_applied("triage.classify") is None


# ---------------------------------------------------------------- _handle_cfg
def test_handle_cfg_applies_and_acks(iso):
    rt = _rt()
    env, _sha = _env_for(_doc("m-1"), "2026-01-01.1")
    msg = FakeMsg(json.dumps(env).encode())
    asyncio.run(rt._handle_cfg(msg))
    assert msg.acked and msg.nacked is None
    assert llmc.get_applied("triage.classify")["version"] == "2026-01-01.1"


def test_handle_cfg_garbage_goes_to_dlq(iso):
    rt = _rt()
    msg = FakeMsg(b"{not json")
    asyncio.run(rt._handle_cfg(msg))
    assert msg.nacked is False, "坏信封要 nack(requeue=False) 进死信，别赖在只留一条的队列里"
    assert not msg.acked


def test_handle_cfg_wrong_payload_shape_goes_to_dlq(iso):
    rt = _rt()
    env, _sha = _env_for(_doc("m-1"), "2026-01-01.1")
    broken = {**env, "payload": {"kind": "llm_config"}}
    msg = FakeMsg(json.dumps(broken).encode())
    asyncio.run(rt._handle_cfg(msg))
    assert msg.nacked is False


def test_handle_cfg_unknown_kind_acked_ignored(iso):
    """别的 kind（未来可能有）不是坏消息：ack 忽略即可，死信井里只躺真坏的。"""
    rt = _rt()
    env, _sha = _env_for(_doc("m-1"), "2026-01-01.1")
    other = json.loads(json.dumps(env))
    other["payload"]["kind"] = "future_config"
    msg = FakeMsg(json.dumps(other).encode())
    asyncio.run(rt._handle_cfg(msg))
    assert msg.acked and msg.nacked is None
    assert llmc.get_applied("triage.classify") is None


def test_handle_cfg_invalid_doc_goes_to_dlq(iso):
    rt = _rt()
    env, _sha = _env_for(_doc("m-1"), "2026-01-01.1")
    bad = json.loads(json.dumps(env))
    del bad["payload"]["doc"]["defaults"]["base_url"]
    msg = FakeMsg(json.dumps(bad).encode())
    asyncio.run(rt._handle_cfg(msg))
    assert msg.nacked is False
    assert llmc.get_applied("triage.classify") is None, "坏文档绝不静默生效"
    # 死信之后，好的一代还能进来 —— 坏消息没有把队列堵死
    good, _sha2 = _env_for(_doc("m-2"), "2026-01-01.2")
    msg2 = FakeMsg(json.dumps(good).encode())
    asyncio.run(rt._handle_cfg(msg2))
    assert msg2.acked and llmc.get_applied("triage.classify")["version"] == "2026-01-01.2"


# ------------------------------------------------------------- 推送+拉取收敛
def test_pull_corrects_after_stale_push(iso, monkeypatch):
    """乱序演示：先应用 v2，又收到 v1（不同指纹），周期拉取把它拉回 PG published 的 v2。"""
    rt = _rt()
    env2, sha2 = _env_for(_doc("m-2"), "2026-01-02.2")
    env1, sha1 = _env_for(_doc("m-1"), "2026-01-02.1")
    rt._apply_llm("2026-01-02.2", sha2, env2["payload"]["doc"], via="mq")
    rt._apply_llm("2026-01-02.1", sha1, env1["payload"]["doc"], via="mq")  # 晚到的旧代
    assert llmc.get_applied("triage.classify")["version"] == "2026-01-02.1"

    def fake_pull(base_url, mode_key="", *, timeout_s=5.0):
        assert "agent=triage.classify" in f"?agent={mode_key}"
        return ("ok", {"published": True, "version": "2026-01-02.2", "sha": sha2,
                       "doc": env2["payload"]["doc"]})

    monkeypatch.setattr(llmc, "pull_latest_blocking", fake_pull)
    asyncio.run(rt._pull_llm())
    assert llmc.get_applied("triage.classify")["version"] == "2026-01-02.2", (
        "拉取是纠偏的那条腿：最终收敛到 PG published 的那一版"
    )


def test_pull_not_published_keeps_state(iso, monkeypatch):
    rt = _rt()
    env, sha = _env_for(_doc("m-1"), "2026-01-03.1")
    rt._apply_llm("2026-01-03.1", sha, env["payload"]["doc"], via="mq")
    monkeypatch.setattr(llmc, "pull_latest_blocking", lambda *a, **k: ("ok", {"published": False}))
    asyncio.run(rt._pull_llm())
    assert llmc.get_applied("triage.classify")["version"] == "2026-01-03.1", (
        "库里一代都没发布过：保持现状，不拿 published=false 去清空已生效的配置"
    )


def test_pull_failure_is_quiet_counter(iso, monkeypatch):
    rt = _rt()
    monkeypatch.setattr(
        llmc, "pull_latest_blocking", lambda *a, **k: ("unreachable", {"err": "conn refused"})
    )
    asyncio.run(rt._pull_llm())  # 不抛异常就是胜利：编排层重启期间这是常态
    assert llmc.get_applied("triage.classify") is None


# --------------------------------------------------------------- 通道开关
def test_start_channels_without_api_url_no_pull_task(iso, monkeypatch):
    rt = _rt()
    calls: list = []

    async def fake_consume(bus, mode_key, handler):
        calls.append(mode_key)
        return object()  # 假 consumer

    from iqe_agents import runtime as rt_mod

    monkeypatch.setattr(rt_mod.bus_mod, "consume_cfg", fake_consume)
    monkeypatch.setattr(rt_mod.cfg, "orch_api_url", "")
    rt.bus = object()  # _start_llm_channels 第一步就检查 bus is None
    asyncio.run(rt._start_llm_channels())
    assert calls == ["triage.classify"]
    assert rt._llm_task is None, "没配 ORCH_API_URL 就不起拉取循环（但推送消费照开）"
