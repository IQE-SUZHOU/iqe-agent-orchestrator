"""12 个 agent 的契约 / 默认编排接口：字段口径、保存校验、草稿校验。

这里不连 PG / 总线：FastAPI 的 lifespan 不启动，``RT.db`` 为 None —— 正是
「面板能看默认值、不能写」的降级形态，也是 GET 端点的最小可用面。
"""

from __future__ import annotations

import pathlib

from fastapi.testclient import TestClient

from iqe_orchestrator import agents_catalog as cat
from iqe_orchestrator.app import app
from iqe_orchestrator.common.contract_versions import field_map

client = TestClient(app)

#: 图片上的 12 个 agent，按编号顺序
IMAGE_ORDER = [
    "monitor.scan",
    "triage.classify",
    "reviewer.gate1",
    "remediation.fix",
    "reproduction.verify",
    "reviewer.gate2",
    "reproduction.evidence",
    "regression.check",
    "regression.bisect",
    "ticketing.create",
    "reviewer.gate3",
    "reporting.subtask",
]


def test_catalog_follows_the_image_order():
    """12 个 agent 的 key 与图上编号一致；不含前端旧模拟数据里的错误 key。"""
    keys = [s["key"] for s in cat.AGENT_SPECS]
    assert keys == IMAGE_ORDER, "顺序应与图上的 1、2、3、4a…9 一致"
    # 前端 data/agent-contracts.ts 曾经自己造了这几个 key（route/propose/file），必须不存在
    assert not {"triage.route", "remediation.propose", "ticketing.file"} & set(keys)


def test_contracts_api_returns_12_with_fields_and_samples():
    res = client.get("/api/agents/contracts")
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == 12
    assert body["storage"] == "none"  # 没连库：只读降级
    by_key = {it["mode_key"]: it for it in body["items"]}

    gate1 = by_key["reviewer.gate1"]
    assert "decision" in {f["name"] for f in gate1["fields"]["output"]}
    assert gate1["sample_input"], "mode_samples 里的样例应当带出来"
    # 字段来源：path 来自上游产物、evidence_count 是编排层统计
    in_fields = {f["name"]: f for f in gate1["fields"]["input"]}
    assert in_fields["path"]["source"] == "latest_output"
    assert in_fields["evidence_count"]["source"] == "db_evidence_count"
    assert in_fields["evidence_count"]["type"] == "integer"


def test_mode_samples_ship_inside_the_package():
    """12 个 mode 的 input/output 样例必须是**包内资源**，不是仓库根的 ``demos/``。

    回归现场：样例原先读 ``demos/<目录>/{input,output}.json``。`470387a` 把 demo 改回
    「单文件、零仓库内依赖」形态时删掉了这些 JSON，接口于是安静地返回 ``{}``——
    本机少一条断言看不出来，线上契约页整列空白（镜像里本来就只有两个包，没有 demos/）。
    和「镜像漏装大屏」是同一类缺陷：**接口依赖的数据必须跟着包走**。
    """
    pkg = pathlib.Path(cat.__file__).resolve().parent
    samples = cat._samples_dir()
    assert samples.is_dir() and samples == pkg / "mode_samples", "样例必须随包发布，不能依赖仓库根目录"
    assert len(cat.SPEC_BY_KEY) == 12
    for mode_key in sorted(cat.SPEC_BY_KEY):
        for direction in ("input", "output"):
            assert cat.sample(mode_key, direction), f"{mode_key} 缺 {direction} 样例"


def test_fields_match_execution_contract():
    """页面上的字段表必须与执行期校验同一口径（名字集合逐 mode 对齐）。"""
    for spec in cat.AGENT_SPECS:
        for direction in ("input", "output"):
            api_names = {f["name"] for f in cat.fields_of(spec["key"], direction)}
            exec_names = set(field_map(spec["agent"], spec["mode"], direction)["fields"])
            assert api_names >= exec_names, f"{spec['key']}:{direction} 少了契约字段"
            assert api_names - exec_names == set(), f"{spec['key']}:{direction} 多了字段"


def test_required_fields_are_declared():
    body = client.get("/api/agents/contracts").json()
    for item in body["items"]:
        for direction in ("input", "output"):
            names = {f["name"] for f in item["fields"][direction]}
            assert set(item[f"required_{direction}"]) <= names


def test_samples_are_full_wire_messages():
    """v3 样例口径：12 对样例本体就是完整 MQ 报文（两段式），页面上所见即线上形状。"""
    body = client.get("/api/agents/contracts").json()
    for item in body["items"]:
        for direction in ("input", "output"):
            sample = item[f"sample_{direction}"]
            orch = sample.get("orchestrator")
            agent = sample.get("agent")
            assert isinstance(orch, dict) and isinstance(orch.get("task_id"), str) and orch["task_id"], f"{item['mode_key']} {direction} 缺 orchestrator.task_id"
            assert isinstance(agent, dict) and agent, f"{item['mode_key']} {direction} 缺 agent 区"
            if direction == "output":
                assert orch.get("produced_by") == item["agent"], f"{item['mode_key']} 回显区缺 produced_by"
                assert isinstance(orch.get("duration_ms"), int), f"{item['mode_key']} 回显区缺 duration_ms"


def test_validate_content_hard_only_structure_and_task_id():
    """保存门口径：硬杠只有两条——两段式结构 + orchestrator.task_id；其余全 advisory。"""
    # 两段式样例：两清单都干净
    for mode_key in ("monitor.scan", "reporting.subtask"):
        assert cat.validate_content(mode_key, "input", cat.sample(mode_key, "input")) == ([], [])
        assert cat.validate_content(mode_key, "output", cat.sample(mode_key, "output")) == ([], [])
    full_agent = cat.sample("monitor.scan", "input")["agent"]
    # 半壳（有 orchestrator 没 agent）→ 硬拒
    hard, adv = cat.validate_content("monitor.scan", "input", {"orchestrator": {"task_id": "t"}})
    assert hard and adv == [] and any(e["path"] == "$.agent" for e in hard)
    # orchestrator 区缺 task_id → 硬拒，路径点名
    hard, adv = cat.validate_content("monitor.scan", "input", {"orchestrator": {}, "agent": full_agent})
    assert any(e["path"] == "$.orchestrator.task_id" for e in hard)
    # 扁平形状 → 硬拒（保存必须两段式；库里旧扁平 custom 仍可读）
    hard, adv = cat.validate_content("monitor.scan", "input", dict(full_agent))
    assert any("缺两段式结构" in e["message"] for e in hard)
    # agent 区缺必填/未知/枚举/类型 → 只 advisory，不拦保存
    hard, adv = cat.validate_content("monitor.scan", "input", {"orchestrator": {"task_id": "t"}, "agent": {"lookback": "15m"}})
    assert hard == [] and any(e["path"] == "$.agent.scan_id" and "必填字段缺失" in e["message"] for e in adv)
    hard, adv = cat.validate_content("reviewer.gate1", "output", {"orchestrator": {"task_id": "t"}, "agent": {"decision": "no_such_path"}})
    assert hard == [] and any(e["path"] == "$.agent.decision" and "取值必须在" in e["message"] for e in adv)
    # orchestrator 区未知键 → advisory（上下文键透传，无运行时影响）
    hard, adv = cat.validate_content("monitor.scan", "input", {"orchestrator": {"task_id": "t", "debug_flag": 1}, "agent": full_agent})
    assert hard == [] and any(e["path"] == "$.orchestrator.debug_flag" for e in adv)


def test_validate_rejects_unknown_type_enum_and_missing():
    # 未知字段 / 枚举越界 / 类型不符：全部落在 advisory（agent 区语义，路径带前缀）
    hard, adv = cat.validate_content("reviewer.gate1", "output", {"orchestrator": {"task_id": "t"}, "agent": {"decision": "internal", "bogus": 1}})
    assert any("契约里没有这个字段" in e["message"] for e in adv)
    hard, adv = cat.validate_content("reviewer.gate1", "output", {"orchestrator": {"task_id": "t"}, "agent": {"decision": "no_such_path"}})
    assert hard == [] and any("取值必须在" in e["message"] for e in adv)
    hard, adv = cat.validate_content("regression.check", "output", {"orchestrator": {"task_id": "t"}, "agent": {"is_regression": "true"}})
    assert hard == [] and any("类型应为" in e["message"] for e in adv)


def test_validate_endpoint_and_put_guard():
    ok = client.post(
        "/api/agents/contracts/validate",
        json={"mode_key": "regression.check", "direction": "output",
              "content": {"orchestrator": {"task_id": "c1"},
                          "agent": {"task_id": "c1", "mode": "check", "is_regression": True,
                                    "baseline": None, "change_window": None, "bisected": False,
                                    "guilty_patch": None, "candidates": [], "evidence": [], "notes": []}}},
    )
    assert ok.status_code == 200 and ok.json()["ok"] is True
    assert ok.json()["advisory_warnings"] == []

    # 两段式但业务区偏离 → ok True + advisory 点名
    adv_res = client.post(
        "/api/agents/contracts/validate",
        json={"mode_key": "regression.check", "direction": "output",
              "content": {"orchestrator": {"task_id": "c1"}, "agent": {"task_id": "c1", "is_regression": "true"}}},
    )
    body = adv_res.json()
    assert body["ok"] is True and body["errors"] == []
    assert any(e["path"] == "$.agent.is_regression" for e in body["advisory_warnings"])
    assert any(e["path"].startswith("$.agent.") and "必填字段缺失" in e["message"] for e in body["advisory_warnings"])

    # 扁平 content → 硬拒（ok False）
    bad = client.post(
        "/api/agents/contracts/validate",
        json={"mode_key": "regression.check", "direction": "output", "content": {}},
    )
    assert bad.json()["ok"] is False and bad.json()["errors"]

    # 硬校验通过后才会走到「没库」这一步 → 503 而不是 422（业务偏离不拦保存）
    put = client.put(
        "/api/agents/contracts/regression.check/output",
        json={"content": {"orchestrator": {"task_id": "c1"}, "agent": {"task_id": "c1", "is_regression": "true"}}},
    )
    assert put.status_code == 503

    illegal = client.put("/api/agents/contracts/regression.check/output", json={"content": {}})
    assert illegal.status_code == 422


def test_modes_payload_carries_branch_hints():
    body = client.get("/api/workflows/modes").json()
    assert body["count"] == 12
    by_key = {it["mode_key"]: it for it in body["items"]}
    hints = by_key["reviewer.gate1"]["branch_hints"]
    assert {"field": "decision", "op": "==", "value": "internal"} in hints
    # hint 只在字段真实存在时给出
    for item in body["items"]:
        outs = {f["name"] for f in item["output_fields"]}
        for hint in item["branch_hints"]:
            assert hint["field"] in outs


def test_default_flow_is_the_image_dag():
    flow = client.get("/api/workflows/drafts/default").json()
    assert [n["mode"] for n in flow["nodes"]] == IMAGE_ORDER
    assert len(flow["edges"]) == 13
    assert cat.validate_draft(flow) == []

    pairs = {(e["from"], e["branch"], e["to"]) for e in flow["edges"]}
    assert ("a3", "ba3i", "a4a") in pairs  # 闸门 1 → 内部修复
    assert ("a3", "ba3e", "a4b") in pairs  # 闸门 1 → 外部取证
    assert ("a5b", "ba5y", "a6c") in pairs  # 回归 → 定位补丁
    assert ("a5b", "ba5n", "a7b") in pairs  # 非回归 → 跳过 6c 直接建单
    assert ("a6a", "ba6a", "a9") in pairs  # 闸门 2 批准 → 报告
    assert ("a8b", "ba8b", "a9") in pairs  # 闸门 3 批准 → 报告


def test_draft_validation_rejects_cycle_and_unknown_mode():
    flow = cat.default_flow()
    cyclic = {
        **flow,
        "edges": [*flow["edges"], {"id": "e99", "from": "a9", "branch": "ba9", "to": "a1"}],
    }
    assert any("有向环" in e["message"] for e in cat.validate_draft(cyclic))

    unknown = {
        **flow,
        "nodes": [
            *flow["nodes"],
            {"id": "ax", "mode": "nope.nope", "x": 0, "y": 0, "branches": []},
        ],
    }
    assert any("未知 mode" in e["message"] for e in cat.validate_draft(unknown))


def test_draft_put_is_read_only_for_builtin_and_validates_before_db():
    flow = cat.default_flow()
    res = client.put(
        "/api/workflows/drafts/default", json={"nodes": flow["nodes"], "edges": flow["edges"]}
    )
    assert res.status_code == 403

    # 非法草稿：即使没有库也应先报 422（校验不依赖存储）
    bad = client.put("/api/workflows/drafts/my-draft", json={"nodes": [], "edges": []})
    assert bad.status_code == 422

    ok = client.put(
        "/api/workflows/drafts/my-draft", json={"nodes": flow["nodes"], "edges": flow["edges"]}
    )
    assert ok.status_code == 503


def test_merge_override_keeps_other_modes():
    merged = cat.merge_override(
        {"monitor.scan": {"input": {"scan_id": "s1"}}},
        "triage.classify",
        "output",
        {"task_id": "c1"},
        "2026-11-30T00:00:00Z",
    )
    assert merged["monitor.scan"]["input"] == {"scan_id": "s1"}
    assert merged["triage.classify"]["output"] == {"task_id": "c1"}
    assert merged["triage.classify"]["updated_at"] == "2026-11-30T00:00:00Z"
