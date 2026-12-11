"""迁移工具「该删什么」的计算（这一步删错了就是数据事故，所以只能纯函数 + 钉死）。

不打真 broker：``plan()`` 只吃「现状快照」，返回删除清单。真实执行路径靠
``--apply`` 才会走到，联调时在现网跑 dry-run 对清单（见 ``docs/architecture/12`` 验收）。
"""

from __future__ import annotations

from typing import Any

from iqe_orchestrator.common import bus_config
from iqe_orchestrator.tools.migrate_bus_to_modes import (
    expected_bindings,
    plan,
)

#: 拆分前 broker 的真实形状（本机 ci-dev-infra 2026-12-01 抓的）
OLD_QUEUES = [
    {"name": f"q.agent.{s}", "messages": 1 if s == "monitor" else 0, "consumers": 0}
    for s in (
        "monitor",
        "triage",
        "reviewer",
        "remediation",
        "reproduction",
        "regression",
        "ticketing",
        "reporting",
    )
] + [
    {"name": "q.orch.results", "messages": 0, "consumers": 0},
    {"name": "q.orch.events", "messages": 0, "consumers": 0},
    {"name": "q.dlq", "messages": 0, "consumers": 1},
    {"name": "q.audit.results", "messages": 6944, "consumers": 0},
    {"name": "q.audit.events", "messages": 7745, "consumers": 0},
]

OLD_USERS = [
    f"ci_agent_{s}"
    for s in (
        "monitor",
        "triage",
        "reviewer",
        "remediation",
        "reproduction",
        "regression",
        "ticketing",
        "reporting",
    )
] + ["ci_orch", "guest"]


def _old_bindings() -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for row in OLD_QUEUES:
        name = row["name"]
        rows: list[dict[str, Any]] = [
            {"source": "", "routing_key": name, "properties_key": "%5B%5D"}
        ]
        if name.startswith("q.agent."):
            stage = name.split(".")[2]
            rows.append(
                {"source": "ci.cmd", "routing_key": f"ci.cmd.{stage}.#", "properties_key": "x1"}
            )
        elif name == "q.audit.results":
            rows.append(
                {"source": "ci.result", "routing_key": "ci.result.*", "properties_key": "x2"}
            )
        elif name == "q.audit.events":
            rows.append({"source": "ci.event", "routing_key": "ci.event.#", "properties_key": "x3"})
        elif name == "q.orch.results":
            rows.append(
                {"source": "ci.result", "routing_key": "ci.result.*", "properties_key": "x4"}
            )
        elif name == "q.orch.events":
            rows.append({"source": "ci.event", "routing_key": "ci.event.#", "properties_key": "x5"})
        out[name] = rows
    return out


def test_plan_deletes_every_stage_queue_and_both_orch_queues() -> None:
    p = plan(OLD_QUEUES, _old_bindings(), OLD_USERS)
    got = {r["name"] for r in p["queues_to_delete"]}
    assert got == {
        f"q.agent.{s}"
        for s in (
            "monitor",
            "triage",
            "reviewer",
            "remediation",
            "reproduction",
            "regression",
            "ticketing",
            "reporting",
        )
    } | {"q.orch.results", "q.orch.events"}
    # 死信与审计镜像是新拓扑的一员，一条都不许删（里面是历史台账）
    kept = {r["name"] for r in OLD_QUEUES} - got
    assert kept == {"q.dlq", "q.audit.results", "q.audit.events"}
    assert p["foreign_queues"] == []


def test_plan_refuses_queue_with_consumers() -> None:
    """还有消费者 = 进程没停干净。这时删队列只会得到「agent 连着不存在的队列」。"""
    rows = [{**r, "consumers": 1} if r["name"] == "q.agent.triage" else r for r in OLD_QUEUES]
    p = plan(rows, _old_bindings(), OLD_USERS)
    assert [r["name"] for r in p["queues_blocked_by_consumers"]] == ["q.agent.triage"]
    assert "q.agent.triage" not in {r["name"] for r in p["queues_to_delete"]}


def test_plan_never_touches_foreign_queues() -> None:
    rows = [*OLD_QUEUES, {"name": "other_app.jobs", "messages": 42, "consumers": 3}]
    p = plan(rows, _old_bindings(), OLD_USERS)
    assert p["foreign_queues"] == ["other_app.jobs"]
    assert "other_app.jobs" not in {r["name"] for r in p["queues_to_delete"]}
    assert "other_app.jobs" not in p["bindings_to_delete"]  # type: ignore[operator]


def test_plan_drops_wildcard_bindings_but_keeps_configured_exact_keys() -> None:
    p = plan(OLD_QUEUES, _old_bindings(), OLD_USERS)
    got = {(b["source"], b["routing_key"], b["queue"]) for b in p["bindings_to_delete"]}
    # stage 级通配键全部要断掉，否则旧生产路径还能把消息投到一个「配置里不存在」的队列
    assert ("ci.cmd", "ci.cmd.triage.#", "q.agent.triage") in got
    # 审计镜像的绑定从 3 段 ci.result.* 换成 ci.result.#：旧键是残留，留着 = UI 上显示的不是真相
    assert ("ci.result", "ci.result.*", "q.audit.results") in got
    assert ("ci.result", "ci.result.#", "q.audit.results") not in got


def test_plan_keeps_default_binding_and_configured_shared_keys() -> None:
    bindings = {
        "q.audit.results": [
            {"source": "", "routing_key": "q.audit.results", "properties_key": "%5B%5D"},
            {"source": "ci.result", "routing_key": "ci.result.#", "properties_key": "n1"},
        ],
        "q.audit.events": [
            {"source": "ci.event", "routing_key": "ci.event.#", "properties_key": "n2"}
        ],
    }
    p = plan(
        [
            {"name": "q.audit.results", "messages": 0, "consumers": 0},
            {"name": "q.audit.events", "messages": 0, "consumers": 0},
        ],
        bindings,
        [],
    )
    assert p["bindings_to_delete"] == []


def test_plan_deletes_stage_accounts_only() -> None:
    users = [*OLD_USERS, "ci_agent_triage_classify", "ci_agent_reviewer_gate2"]
    p = plan(OLD_QUEUES, _old_bindings(), users)
    assert set(p["users_to_delete"]) == {
        f"ci_agent_{s}"
        for s in (
            "monitor",
            "triage",
            "reviewer",
            "remediation",
            "reproduction",
            "regression",
            "ticketing",
            "reporting",
        )
    }
    assert "ci_orch" not in p["users_to_delete"]
    assert "guest" not in p["users_to_delete"]
    assert "ci_agent_triage_classify" not in p["users_to_delete"]


def test_plan_counts_match_contract() -> None:
    p = plan([], {}, [])
    assert p["want_queue_count"] == 39
    assert p["want_account_count"] == 12


def test_expected_bindings_one_exact_key_per_mode_queue() -> None:
    eb = expected_bindings()
    for mode_key in bus_config.mode_keys():
        cmd_q = f"q.agent.{mode_key}"
        reply_q = f"q.reply.{mode_key}"
        cfg_q = f"q.cfg.{mode_key}"
        assert eb[("ci.cmd", cmd_q)] == f"ci.cmd.{mode_key}"
        assert eb[("ci.result", reply_q)] == f"ci.result.{mode_key}"
        assert eb[("ci.cfg", cfg_q)] == f"ci.cfg.llm.{mode_key}"
    mirror_names = {str(r.get("name")) for r in bus_config.shared_queues()}
    wildcard_queues = {q for (_src, q), k in eb.items() if "#" in k or k.endswith(".*")}
    # 通配只允许出现在死信与两条审计镜像上 —— 它们是汇聚点，精确键等于漏收
    assert wildcard_queues == mirror_names == {"q.dlq", "q.audit.results", "q.audit.events"}
    assert len(eb) == 3 * len(bus_config.mode_keys()) + len(mirror_names)
