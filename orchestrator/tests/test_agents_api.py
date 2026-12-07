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


def test_validate_content_accepts_wire_rejects_half_shell_and_keeps_flat_compat():
    # 两段式：包内样例原样过门
    for mode_key in ("monitor.scan", "reporting.subtask"):
        assert cat.validate_content(mode_key, "input", cat.sample(mode_key, "input")) == []
        assert cat.validate_content(mode_key, "output", cat.sample(mode_key, "output")) == []
    # 半壳（有 orchestrator 没 agent）→ 拒
    errs = cat.validate_content("monitor.scan", "input", {"orchestrator": {"task_id": "t"}})
    assert any("两段式不完整" in e["message"] for e in errs)
    # orchestrator 区缺 task_id → 拒，路径点名
    full_agent = cat.sample("monitor.scan", "input")["agent"]
    errs = cat.validate_content("monitor.scan", "input", {"orchestrator": {}, "agent": full_agent})
    assert any(e["path"] == "$.orchestrator.task_id" for e in errs)
    # orchestrator 区未知键 → 拒
    errs = cat.validate_content("monitor.scan", "input", {"orchestrator": {"task_id": "t", "debug_flag": 1}, "agent": full_agent})
    assert any(e["path"] == "$.orchestrator.debug_flag" for e in errs)
    # agent 区错误带 $.agent. 前缀
    errs = cat.validate_content("reviewer.gate1", "output", {"orchestrator": {"task_id": "t"}, "agent": {"decision": "no_such_path"}})
    assert any(e["path"] == "$.agent.decision" and "取值必须在" in e["message"] for e in errs)
    # 扁平旧口径保持兼容（12-02 前保存的存量定制不会突然报错）
    assert cat.validate_content("monitor.scan", "input", dict(full_agent)) == []


def test_validate_rejects_unknown_type_enum_and_missing():
    # 未知字段
    errs = cat.validate_content("reviewer.gate1", "output", {"decision": "internal", "bogus": 1})
    assert any("契约里没有这个字段" in e["message"] for e in errs)
    # 枚举越界
    errs = cat.validate_content("reviewer.gate1", "output", {"decision": "no_such_path"})
    assert any("取值必须在" in e["message"] for e in errs)
    # 语法/类型：is_regression 是 boolean | null
    errs = cat.validate_content("regression.check", "output", {"is_regression": "true"})
    assert any("类型应为" in e["message"] for e in errs)


def test_validate_endpoint_and_put_guard():
    ok = client.post(
        "/api/agents/contracts/validate",
        json={"mode_key": "regression.check", "direction": "output",
              "content": {"task_id": "c1", "mode": "check", "is_regression": True,
                          "baseline": None, "change_window": None, "bisected": False,
                          "guilty_patch": None, "candidates": [], "evidence": [], "notes": []}},
    )
    assert ok.status_code == 200 and ok.json()["ok"] is True

    bad = client.post(
        "/api/agents/contracts/validate",
        json={"mode_key": "regression.check", "direction": "output", "content": {}},
    )
    assert bad.json()["ok"] is False and bad.json()["errors"]

    # 校验通过后才会走到「没库」这一步 → 503 而不是 422
    put = client.put(
        "/api/agents/contracts/regression.check/output",
        json={"content": {"task_id": "c1", "mode": "check", "is_regression": True,
                          "baseline": None, "change_window": None, "bisected": False,
                          "guilty_patch": None, "candidates": [], "evidence": [], "notes": []}},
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
