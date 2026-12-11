"""总线配置里 **配置推送通道**（ci.cfg → q.cfg.<mode_key>）的口径钉桩。

q.cfg 队列的存在意义：每个 agent 独立收配置、broker 侧只留最新一条。
这几条钉的是「最新」与「独立」在配置层的根据：

1. 一 mode 一条队列 + 精确绑定键（没有通配：广播等于把「谁没收到」糊掉）；
2. ``x-max-length=1`` + ``x-overflow=drop-head``：队列里永远只有最新一代；
3. 长 TTL（7 天）：晚到的 agent 重启后还能补收 —— 命令队列 1 小时那套不适用；
4. 死信带 ``cfg.`` 段：q.dlq 里一眼分得清「坏的是配置推送」。
"""

from __future__ import annotations

import pytest

from iqe_orchestrator.common import bus_config as bc

pytestmark = pytest.mark.unit


def test_mode_cfg_names_are_exact_per_mode():
    for mode_key in bc.mode_keys():
        q, bind = bc.mode_cfg(mode_key)
        assert q == f"q.cfg.{mode_key}"
        assert bind == f"ci.cfg.llm.{mode_key}", "绑定键精确到 mode，不许出现通配"
        assert "#" not in bind and not bind.endswith("*")


def test_mode_cfg_arguments_keep_only_newest():
    args = bc.mode_cfg_arguments("monitor.scan")
    assert args["x-max-length"] == 1, "队列里永远只有最新一代 —— 「拿到最新」由 broker 兜底"
    assert args["x-overflow"] == "drop-head", "来新的顶掉旧的，而不是拒收新的"
    assert args["x-message-ttl"] == 604_800_000, "7 天：晚到的 agent 重启后还能补收"
    assert args["x-dead-letter-exchange"] == "ci.dlx"
    assert args["x-dead-letter-routing-key"] == "ci.dlq.cfg.monitor.scan"


def test_mode_of_cfg_queue_roundtrip():
    for mode_key in bc.mode_keys():
        q, _ = bc.mode_cfg(mode_key)
        assert bc.mode_of_cfg_queue(q) == mode_key
    assert bc.mode_of_cfg_queue("q.agent.monitor.scan") is None
    assert bc.mode_of_cfg_queue("q.cfg.nobody.here") is None


def test_classify_queue_marks_cfg_expected():
    verdict = bc.classify_queue("q.cfg.triage.classify")
    assert verdict == {"category": "agent_cfg", "expected": True, "note": None}
    # 形状对但表里没有：是残留，不是「配置队列都该有」
    stale = bc.classify_queue("q.cfg.reporting.old")
    assert stale["category"] == "stale_mode" and stale["expected"] is False
    assert stale["note"] and "cfg" in stale["note"]


def test_all_queue_names_covers_cfg_family():
    names = bc.all_queue_names()
    assert len(names) == 39 == len(set(names))
    for mode_key in bc.mode_keys():
        assert f"q.cfg.{mode_key}" in names


def test_queue_arguments_dispatches_cfg_queue():
    assert bc.queue_arguments("q.cfg.monitor.scan") == bc.mode_cfg_arguments("monitor.scan")
    with pytest.raises(bc.BusConfigError, match=r"q\.cfg\.nope\.mode"):
        bc.queue_arguments("q.cfg.nope.mode"), (
            "拼一条表里没有的配置队列必须炸：静默给默认参数等于 broker 上一条没人绑的幽灵队列"
        )


def test_cfg_exchange_present_in_exchanges():
    ex_names = {str(e.get("name")) for e in bc.exchanges()}
    assert "ci.cfg" in ex_names, "declare_topology / setup_broker 都按这张表建交换机"


# --------------------------------------------------- broker 权限（最小权限边界）
def _m(pattern: str, name: str) -> bool:
    import re

    return re.fullmatch(pattern, name) is not None


def test_setup_broker_orch_is_the_only_cfg_writer():
    from iqe_orchestrator.tools import setup_broker as sb

    perm = sb.orch_permissions(bc.all_queue_names())
    assert _m(perm["write"], "ci.cfg") and _m(perm["write"], "ci.cmd")
    assert not _m(perm["write"], "ci.result"), "编排层只读结果：agent 是唯一结果生产者"
    assert _m(perm["configure"], "ci.cfg") and _m(perm["configure"], "q.cfg.monitor.scan")
    assert _m(perm["read"], "ci.cfg"), "声明绑定要 exchange read（RabbitMQ 记账规则）"


def test_setup_broker_mode_account_reads_own_cfg_read_only():
    from iqe_orchestrator.tools import setup_broker as sb

    perm = sb.mode_permissions("monitor.scan")
    assert _m(perm["read"], "q.agent.monitor.scan") and _m(perm["read"], "q.cfg.monitor.scan")
    assert not _m(perm["read"], "q.cfg.triage.classify"), "别人的配置队列读不到，也就抄不了"
    # consume 走 get_queue（只要 read）：agent 刻意不声明 cfg 队列 —— 少一个能碰拓扑的口子
    assert not _m(perm["configure"], "q.cfg.monitor.scan")
    assert _m(perm["configure"], "q.agent.monitor.scan"), "启动时 passive 声明命令队列需要它"
    assert not _m(perm["write"], "ci.cfg"), "agent 写不了配置交换机：配置只能由编排层推"
