"""节点注册表 parity 测试（doc 09 P2 的验收门）。

P2 的口径是「只生成、只装载、只对照」，P3 把执行路径切到了注册表上，
于是这里的对手从 ``graph.py`` 换成了 ``tools/legacy_step_semantics.py``
（切换那一刻的语义快照，逐字来自当时的 graph.py）。对手必须留着，
否则就成了用新代码量新代码。四道对照：

1. **生成物不漂移**：``tools/gen_nodes_v1.py --check`` 必须退出 0（手改 nodes.json 会被拦下）。
2. **词表与代码同源**：verbs / statuses / jump_verbs / terminal_statuses
   对齐 ``plan.py`` 与 ``graph.TERMINAL_STATUSES``；``status_on_success`` 对齐
   ``legacy.STATUS_AFTER``，并再用 golden 里 36 次真实 step 的 ``status_after`` 交叉验证。
3. **输入绑定等价**（核心）：拿构造出来的 SubtaskState 变体，
   把 ``legacy.build_input`` 和注册表解释器 ``resolve_input`` 双跑，
   逐节点断言结果**逐字段相等**；再用 golden 里 36 次真实 step 的 ``input_fields``
   交叉验证字段集合（值不影响键，所以这一步和上一条互补）。
4. **裁决与落库等价**：verb 用出参矩阵双跑 ``legacy.verb_for`` vs ``resolve_verb``；
   落库用记录型假 DB 双跑 ``legacy.store_artifacts`` vs 注册表的 artifacts 声明。

最后还有一条 P3 自己的门：``graph.py`` 里不该再出现 stage/mode 字面量
（见 test_graph_no_longer_hardcodes_node_semantics）。

falsy 陷阱是重点：``obs.get("source","mock")``（缺键才兜底）和
``triage.get("rca") or "unknown"``（空串也兜底）不是一回事，
变体里专门放了 ``source=None`` / ``rca=""`` 来把两种语义钉死。
"""

from __future__ import annotations

import asyncio
import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[2]
NODES_FILE = ROOT / "orchestrator/src/iqe_orchestrator/common/data/schemas/nodes.json"
GEN = ROOT / "tools/gen_nodes_v1.py"
GOLDEN = ROOT / "tests/fixtures/golden"

from iqe_orchestrator import graph as graph_mod  # noqa: E402
from iqe_orchestrator.common import node_registry as nr  # noqa: E402
from iqe_orchestrator.common.config import cfg  # noqa: E402
from iqe_orchestrator.common.contracts import mode_authority  # noqa: E402
from iqe_orchestrator.graph import TERMINAL_STATUSES, SubtaskEngine  # noqa: E402
from iqe_orchestrator.plan import JUMP_VERBS, ROUTE_VERBS, STATUS_ENUM  # noqa: E402

#: P3 之前的解释层语义快照：切完执行路径之后，它是唯一还能站出来说「原来是这样」的对手。
sys.path.insert(0, str(ROOT / "tools"))
import legacy_step_semantics as legacy  # noqa: E402

#: monitor.scan 不在 subtask 计划内（由 scan.py 驱动），今天的 _build_input 根本不认识它。
OUT_OF_PLAN = "monitor.scan"


@pytest.fixture(scope="module")
def snap() -> nr.Snapshot:
    return nr.load()


# ------------------------------------------------------------------ 1. 生成物
def test_nodes_json_exists_and_is_valid():
    assert NODES_FILE.exists(), "nodes.json 缺失，先跑 tools/gen_nodes_v1.py"
    snap = nr.load()
    assert (
        len(snap.nodes) == 12
    ), f"应有 12 个节点（reporting.daily 已下线），实为 {len(snap.nodes)}"
    assert snap.sha, "meta.sha 缺失（自哈希是回滚与审计的锚点）"


def test_generated_file_matches_code():
    """nodes.json 是生成物：手改它 = 制造下一次 P3 的行为漂移。"""
    proc = subprocess.run(
        [sys.executable, str(GEN), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert proc.returncode == 0, f"nodes.json 与代码不一致：\n{proc.stdout}{proc.stderr}"


def test_node_keys_match_contract_modes(snap: nr.Snapshot):
    authority = mode_authority()
    from_contract = {f"{s}.{m}" for s, modes in authority.items() for m in modes}
    assert set(snap.nodes) == from_contract, (
        f"节点表与契约 mode 名单不一致：只在 JSON {sorted(set(snap.nodes) - from_contract)}，"
        f"只在契约 {sorted(from_contract - set(snap.nodes))}"
    )


def test_enabled_only_for_in_plan_nodes(snap: nr.Snapshot):
    assert snap.nodes[OUT_OF_PLAN]["enabled"] is False, "monitor.scan 不在 subtask 计划内"
    disabled = {k for k, n in snap.nodes.items() if not n["enabled"]}
    assert disabled == {OUT_OF_PLAN}


# ------------------------------------------------------------------ 2. 词表同源
def test_word_lists_match_plan_module(snap: nr.Snapshot):
    assert set(snap.verbs) == set(ROUTE_VERBS), "verbs 与 plan.ROUTE_VERBS 漂移"
    assert set(snap.jump_verbs) == set(JUMP_VERBS), "jump_verbs 与 plan.JUMP_VERBS 漂移"
    assert set(snap.statuses) == set(STATUS_ENUM), "statuses 与 plan.STATUS_ENUM 漂移"
    assert set(snap.terminal_statuses) == set(TERMINAL_STATUSES), "终态词表漂移"


def test_status_on_success_matches_status_after(snap: nr.Snapshot):
    diffs: list[str] = []
    for key, node in snap.nodes.items():
        stage, mode = key.split(".", 1)
        want = legacy.STATUS_AFTER.get((stage, mode))
        got = node["status_on_success"]
        if want != got:
            diffs.append(f"{key}: JSON {got!r} != STATUS_AFTER {want!r}")
    assert not diffs, "\n".join(diffs)
    # 旧表里不能有 nodes.json 覆盖不到的 stage/mode（多一条就是漏了节点）
    leftovers = [f"{st}.{md}" for (st, md) in legacy.STATUS_AFTER if f"{st}.{md}" not in snap.nodes]
    assert not leftovers, f"legacy.STATUS_AFTER 里有节点表外的条目：{leftovers}"


def test_golden_status_after_matches_declared(snap: nr.Snapshot):
    """真实跑出来的 status_after 必须等于节点声明（被路由 set_status 覆盖的那些另算）。

    legacy.STATUS_AFTER 是手抄的事实，这一条用 golden 独立复核它抄对了。
    """
    steps = _golden_steps()
    assert len(steps) >= 30, f"golden step 太少（{len(steps)}），交叉验证没意义"
    bad: list[str] = []
    by_route = 0
    for fname, st in steps:
        key = f"{st['stage']}.{st['mode']}"
        if st.get("status_from_route_only"):
            by_route += 1
            route_set = (st.get("route") or {}).get("set_status")
            if route_set != st["status_after"]:
                bad.append(
                    f"{fname} {key}: 路由 set_status {route_set!r} != status_after {st['status_after']!r}"
                )
        elif snap.nodes[key]["status_on_success"] != st["status_after"]:
            bad.append(
                f"{fname} {key}: 声明 {snap.nodes[key]['status_on_success']!r} "
                f"!= golden {st['status_after']!r}"
            )
    assert not bad, "status_on_success 与真实执行不等价：\n" + "\n".join(bad)
    assert 0 < by_route < len(steps), "golden 里既要有走声明的步，也要有走路由 set_status 的步"


def test_state_section_matches_case_state(snap: nr.Snapshot):
    from typing import get_type_hints

    hints = set(get_type_hints(graph_mod.SubtaskState))
    declared = set(snap.doc["state"])
    assert hints <= declared, f"state 段缺键：{sorted(hints - declared)}"
    # P4 之前 state 段多一个「计划中的键」nodes_version；现在 SubtaskState 已有它，
    # 两边必须严格一一对应——provider 想读没声明的键会在装载期就被拦住。
    assert declared == hints, (
        f"state 段与 SubtaskState 不一致：多 {sorted(declared - hints)} 缺 {sorted(hints - declared)}"
    )
    for key in snap.invalidate_on_jump:
        assert snap.doc["state"][key].get("invalidate_on_jump") is True


def test_whitelists_match_implementation(snap: nr.Snapshot):
    assert set(snap.doc["providers"]) == set(nr.PROVIDERS), "providers 白名单与实现不一致"
    assert set(snap.doc["verb_policies"]) == set(nr.VERB_POLICIES), "verb 策略白名单漂移"
    assert set(snap.doc["artifact_writers"]) == set(nr.ARTIFACT_WRITERS), "writer 白名单漂移"


def test_no_topic_queue_or_url_in_metadata(snap: nr.Snapshot):
    """节点元数据里不许出现传输细节（doc 09 §2 的 N5 黑名单）。"""
    hits = nr._banned_hits(snap.nodes)
    assert not hits, "\n".join(hits)


def test_contract_refs_point_at_real_json(snap: nr.Snapshot):
    bad: list[str] = []
    for key, node in snap.nodes.items():
        for which in ("input", "output"):
            ref = node["contract"][which]
            target: Any = nr.contracts_doc()
            for part in ref.split("#/", 1)[1].split("/"):
                if not isinstance(target, dict) or part not in target:
                    bad.append(f"{key}.{which} -> {ref}")
                    break
                target = target[part]
    assert not bad, "契约引用指向不存在的位置：\n  " + "\n  ".join(bad)


# ------------------------------------------------------------------ 3. 输入绑定
PLAN_STEPS = [
    {"id": "t1", "stage": "triage", "mode": "classify"},
    {"id": "r1", "stage": "reviewer", "mode": "gate1"},
    {"id": "m1", "stage": "remediation", "mode": "fix"},
    {"id": "v1", "stage": "reproduction", "mode": "evidence"},
    {"id": "v2", "stage": "reproduction", "mode": "verify"},
    {"id": "g1", "stage": "regression", "mode": "check"},
    {"id": "g2", "stage": "regression", "mode": "bisect"},
    {"id": "k1", "stage": "ticketing", "mode": "create"},
    {"id": "r2", "stage": "reviewer", "mode": "gate2"},
    {"id": "r3", "stage": "reviewer", "mode": "gate3"},
    {"id": "p1", "stage": "reporting", "mode": "subtask"},
    {"id": "p2", "stage": "reporting", "mode": "daily"},
]

FULL_OUTPUTS: dict[str, dict] = {
    "t1": {
        "rca": "code",
        "component": "gfx",
        "signature": "gfx:crash:aaaa",
        "key_frames": ["frame-1"],
        "path": "internal",
        "confidence": 0.81,
        "kb_refs": ["kb-1"],
        "duplicate_of": None,
    },
    "r1": {"verdict": "approve", "decision": "internal"},
    "m1": {"fixed": True, "fix_summary": "patch"},
    "v1": {"reproduced": True, "rate": 0.8},
    "v2": {"verified": True, "note": "on sut"},
    "g1": {"is_regression": True, "baseline": "b-1", "change_window": ["c1", "c2"]},
    "g2": {"cause": "c2"},
    "k1": {"ticket_status": "created", "ticket_id": "IQE-1"},
    "r2": {"verdict": "approve"},
    "r3": {"verdict": "approve"},
    "p1": {"report_md": "# subtask"},
    "p2": {"report_md": "# daily", "metrics": {"subtasks": []}},
}

#: 出参全 falsy：把 ``or`` 语义（空串也兜底）钉死。
FALSY_OUTPUTS: dict[str, dict] = {
    k: {
        "rca": "",
        "component": "",
        "signature": "",
        "key_frames": [],
        "path": "",
        "confidence": 0,
        "kb_refs": [],
        "baseline": "",
        "change_window": [],
        "duplicate_of": "",
    }
    for k in FULL_OUTPUTS
}


def _state(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "subtask_id": "01PARITYCASE000000000000AA",
        "run_id": "run-1",
        "job": "os-staging-test",
        "build": 1282,
        "signal": "error",
        "signature": "state:sig:bbbb",
        "payload": {
            "job": "os-staging-test",
            "build": 1282,
            "source": "mock-jenkins",
            "context": {"mock_scenario": "internal_ok"},
            "evidence_refs": [{"kind": "log", "uri": "s3://x"}],
            "log_excerpt": "AssertionError",
        },
        "requested_focus": None,
        "review_loop_seq": 0,
        "evidence_count": 3,
        "plan": {"steps": copy.deepcopy(PLAN_STEPS)},
        "completed": [st["id"] for st in PLAN_STEPS],
        "outputs": copy.deepcopy(FULL_OUTPUTS),
    }
    base.update(over)
    return base


#: 变体名 → state。每一个都对应今天代码里的某条分支。
def _variants() -> dict[str, dict[str, Any]]:
    return {
        "full": _state(),
        # completed 为空：_latest 全返回 {}
        "no-upstream": _state(completed=[], outputs={}),
        # 上游出参 falsy：or_default / fallback 都要生效
        "falsy-upstream": _state(outputs=copy.deepcopy(FALSY_OUTPUTS)),
        # 出参存在但缺字段：latest_output 的 key 缺失路径
        "sparse-upstream": _state(
            completed=["t1"],
            outputs={"t1": {"rca": "infra"}},
        ),
        # 观测缺键 vs 观测 null：default（缺键）与 or_default（falsy）必须区分
        "obs-missing-source": _state(payload={"job": "os-staging-test"}),
        "obs-null-source": _state(payload={"source": None, "context": None}),
        # 回炉后：同一 stage 两个 mode，latest 取最后完成的那个
        "repro-both-modes": _state(
            completed=["t1", "v1", "v2"],
            outputs={"t1": FULL_OUTPUTS["t1"], "v1": {"tag": "evidence"}, "v2": {"tag": "verify"}},
        ),
        # loop_seq 钳制
        "loop-clamp": _state(review_loop_seq=9),
        "loop-zero": _state(review_loop_seq=0),
        # 上下文注入
        "with-focus": _state(requested_focus="重点看显存"),
        "no-signature-in-state": _state(signature=None),
        "build-null": _state(build=None),
        "evidence-zero": _state(evidence_count=0),
    }


class _FakeDB:
    """记录型假 DB：只给 evidence 计数，其余落库方法记下调用。"""

    def __init__(self, count: int) -> None:
        self.count = count
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def evidence(self, subtask_id: str) -> list[dict]:
        self.calls.append(("evidence", {"subtask_id": subtask_id}))
        return [{"id": i} for i in range(self.count)]

    async def save_review(self, **kw: Any) -> None:
        self.calls.append(("save_review", kw))

    async def save_remediation(self, **kw: Any) -> None:
        self.calls.append(("save_remediation", kw))

    async def save_verification(self, **kw: Any) -> None:
        self.calls.append(("save_verification", kw))

    async def save_regression(self, **kw: Any) -> None:
        self.calls.append(("save_regression", kw))

    async def save_ticket(self, **kw: Any) -> None:
        self.calls.append(("save_ticket", kw))

    async def save_daily_report(self, **kw: Any) -> None:
        self.calls.append(("save_daily_report", kw))

    async def kb_write(self, payload: Any) -> None:
        self.calls.append(("kb_write", {"payload": payload}))

    async def set_subtask_status(self, subtask_id: str, status: str, **kw: Any) -> None:
        self.calls.append(("set_subtask_status", {"subtask_id": subtask_id, "status": status, **kw}))


def _ctx(state: dict[str, Any], db: _FakeDB) -> nr.ResolveContext:
    async def count() -> int:
        return len(await db.evidence(state["subtask_id"]))

    return nr.ResolveContext(
        state=state,
        latest=lambda stage, mode: SubtaskEngine._latest(state, stage, mode),
        evidence_count=count,
        today=graph_mod._today,
    )


async def _legacy_input(state: dict[str, Any], db: _FakeDB, raw: dict[str, str]) -> dict[str, Any]:
    """调 P3 之前的 _build_input：latest / 证据计数 / 今天都由外部注入。"""

    async def count() -> int:
        return len(await db.evidence(state["subtask_id"]))

    return await legacy.build_input(
        state,
        raw,
        latest=lambda st, md=None: SubtaskEngine._latest(state, st, md),
        evidence_count=count,
        today=graph_mod._today,
    )


def test_registry_input_equals_build_input():
    """核心等价性：注册表解释器 vs P3 之前的 _build_input，逐字段相等。"""

    async def run() -> list[str]:
        diffs: list[str] = []
        for vname, state in _variants().items():
            db = _FakeDB(int(state.get("evidence_count", 0)))
            for key, node in NODES_DECL.items():
                if key == OUT_OF_PLAN:
                    continue
                stage, mode = key.split(".", 1)
                raw = {"stage": stage, "mode": mode}
                want = await _legacy_input(state, db, raw)
                got = await nr.resolve_input(node, _ctx(state, db))
                if want != got:
                    only_code = {k: v for k, v in want.items() if k not in got}
                    only_json = {k: v for k, v in got.items() if k not in want}
                    changed = {
                        k: (want[k], got[k]) for k in want.keys() & got.keys() if want[k] != got[k]
                    }
                    diffs.append(
                        f"{vname} / {key}: 只代码有 {only_code} 只 JSON 有 {only_json} 值不同 {changed}"
                    )
        return diffs

    diffs = asyncio.run(run())
    assert not diffs, "输入绑定不等价：\n" + "\n".join(diffs)


#: 模块级读一次（async 闭包里要用，不能依赖 fixture 参数）。
NODES_DECL = nr.load().nodes


def test_monitor_scan_has_no_bindings(snap: nr.Snapshot):
    """monitor.scan 不在计划内：旧代码走到它就抛错，新代码按声明拼出空入参。

    两者不会同时发生在真实链路上：``plan.validate_plan`` 拒绝 monitor 进计划
    （「V2 monitor 只能由 Scheduler 触发」），所以 P3 之后少掉的那个 ValueError
    不会被触发——这条把「少掉的东西」和「拦住它的门」一起钉住。
    """
    node = snap.nodes[OUT_OF_PLAN]
    assert node["input"]["fields"] == {}
    assert node["artifacts"] == []

    async def no_count() -> int:
        raise AssertionError("monitor.scan 不该查证据")

    with pytest.raises(ValueError):
        asyncio.run(
            legacy.build_input(
                _state(),
                {"stage": "monitor", "mode": "scan"},
                latest=lambda st, md=None: {},
                evidence_count=no_count,
                today=graph_mod._today,
            )
        )
    assert asyncio.run(nr.resolve_input(node, _ctx(_state(), _FakeDB(0)))) == {}


def _golden_steps() -> list[tuple[str, dict]]:
    return [
        (p.name, st)
        for p in sorted(GOLDEN.glob("*.json"))
        for st in (json.loads(p.read_text(encoding="utf-8")).get("steps") or [])
    ]


def test_golden_input_field_sets_match_registry():
    """真实跑出来的 36 次 step：字段集合必须与节点声明逐条相等。

    值不影响键，所以这条与上一条互补：它把等价性钉在真实数据上，
    防止「变体构造得刚好、真实场景里却多/少一个字段」。
    """
    steps = _golden_steps()
    assert len(steps) >= 30, f"golden step 太少（{len(steps)}），交叉验证没意义"
    bad: list[str] = []
    nodes = NODES_DECL
    for fname, st in steps:
        key = f"{st['stage']}.{st['mode']}"
        node = nodes.get(key)
        if node is None:
            bad.append(f"{fname}: 节点表里没有 {key}")
            continue
        want = set(st["input_fields"])
        got = set(node["input"]["fields"])
        if want != got:
            bad.append(f"{fname} {key}: golden {sorted(want ^ got)}")
    assert not bad, "golden 字段集合与节点声明不一致：\n  " + "\n".join(bad)


# ------------------------------------------------------------------ 4. 裁决与落库
OUTPUT_MATRIX: list[dict[str, Any]] = [
    {},
    {"verdict": "approve"},
    {"verdict": None},
    {"verdict": ""},
    {"verdict": "rework"},
    {"verdict": "reject"},
    {"verdict": "approve", "decision": "internal"},
    {"verdict": "approve", "decision": None},
    {"verdict": "approve", "decision": "external"},
    {"decision": "internal"},
    {"is_regression": True},
    {"is_regression": False},
    {"is_regression": 1},
    {"is_regression": 0},
    {"is_regression": None},
    {"is_regression": "yes"},
]


def test_registry_verb_equals_verb_for(snap: nr.Snapshot):
    diffs: list[str] = []
    for key, node in snap.nodes.items():
        if key == OUT_OF_PLAN:
            continue
        stage, mode = key.split(".", 1)
        for out in OUTPUT_MATRIX:
            want = legacy.verb_for(stage, mode, out)
            got = nr.resolve_verb(node, out)
            if want != got:
                diffs.append(f"{key} <- {out}: 代码 {want!r} JSON {got!r}")
    assert not diffs, "裁决策略不等价：\n" + "\n".join(diffs)


#: 落库：writer → 假 DB 上的方法名，与 legacy.store_artifacts 的分支一一对应。
WRITER_TO_METHOD = {
    "review": "save_review",
    "remediation": "save_remediation",
    "verification": "save_verification",
    "regression": "save_regression",
    "ticket": "save_ticket",
    "kb_write": "kb_write",
    "subtask_report": "set_subtask_status",
}

ARTIFACT_OUTPUTS: list[dict[str, Any]] = [
    {},
    {"verdict": "approve", "decision": "internal"},
    {"ticket_status": "created", "backend": "gitlab"},
    {"ticket_status": None},
    {"kb_writes": [{"kind": "fix", "text": "x"}, {"kind": "fix", "text": "y", "subtask_id": "other"}]},
    {"report_md": "# md", "day": "2026-01-01", "metrics": {"subtasks": ["a"], "ok": 1}},
]


def test_registry_artifacts_equal_store_artifacts(snap: nr.Snapshot):
    """落库调用序列等价：writer 名单 + 条件 + 关键参数，都对上 P3 之前的分支。"""

    async def run() -> list[str]:
        diffs: list[str] = []
        for key, node in snap.nodes.items():
            if key == OUT_OF_PLAN:
                continue
            stage, mode = key.split(".", 1)
            for out in ARTIFACT_OUTPUTS:
                state = _state(review_loop_seq=2, evidence_count=0)
                db = _FakeDB(0)
                await legacy.store_artifacts(
                    db,
                    state,
                    "r1",
                    stage,
                    mode,
                    out,
                    "triaged",
                    ticket_backend=cfg.ticket_backend,
                    today=graph_mod._today,
                )
                want = [m for m, _ in db.calls]

                got: list[str] = []
                for art in nr.enabled_artifacts(node, out):
                    writer = art["writer"]
                    if writer == "kb_write":
                        got.extend(["kb_write"] * len(out.get("kb_writes") or []))
                    else:
                        got.append(WRITER_TO_METHOD[writer])
                if want != got:
                    diffs.append(f"{key} <- {out}: 代码 {want} JSON {got}")
                    continue

                # 关键参数：review 的 gate / loop_seq，ticket 的 backend
                ctx = _ctx(state, db)
                declared = nr.enabled_artifacts(node, out)
                for method, kw in db.calls:
                    if method == "save_review":
                        art = next(a for a in declared if a["writer"] == "review")
                        gate = nr.resolve_artifact_arg(art["args"]["gate"], node, ctx)
                        loop = nr.resolve_artifact_arg(art["args"]["loop_seq"], node, ctx)
                        assert (kw["gate"], kw["loop_seq"]) == (gate, loop) == (mode, 3)
                    elif method == "save_ticket":
                        want_backend = str(out.get("backend") or cfg.ticket_backend)
                        assert kw["backend"] == want_backend
        return diffs

    assert not asyncio.run(run())


def test_advance_semantics_pinned(snap: nr.Snapshot):
    """回炉清理的三个键：P3 之前它硬编码在 graph.py，这里先把 JSON 钉在同一组值上。"""
    assert snap.invalidate_on_jump == ["outputs", "step_status", "completed"]
    for key, node in snap.nodes.items():
        adv = node["advance"]
        assert adv["on_missing_route"] == "block", f"{key} 的缺路由语义被改了"
        assert adv["invalidate_on_jump"] == ["outputs", "step_status", "completed"]


def test_dispatch_defaults_declared_null(snap: nr.Snapshot):
    """timeout / attempts 在节点里留 null：真正的优先级是 计划 step > 节点 > cfg。"""
    for key, node in snap.nodes.items():
        d = node["dispatch"]
        assert d["action"] == key.split(".", 1)[1] or d["action"] == "mode"
        assert d["timeout_s"] is None
        assert d["max_attempts"] is None
        assert node["contract"]["input_check"] == "hard"
        assert node["contract"]["output_check"] == "warn"


def test_validate_rejects_broken_documents(tmp_path: Path):
    """装载器要能挡住坏文件：P4/P5 写配置时这是唯一的门。"""
    good = json.loads(NODES_FILE.read_text(encoding="utf-8"))

    def expect_problems(mutate, needle: str) -> None:
        doc = copy.deepcopy(good)
        mutate(doc)
        problems = nr.validate(doc)
        assert problems, f"这类错误本该被拦下：{needle}"
        assert any(needle in p for p in problems), f"没报出 {needle}：{problems[:5]}"

    def drop_mode(doc: dict) -> None:
        # 连键名一起改，让它绕过「键名一致性」，考的是「mode 是否真在契约里」
        node = doc["nodes"].pop("reviewer.gate1")
        node["mode"] = "gate9"
        doc["nodes"]["reviewer.gate9"] = node

    def bad_verb(doc: dict) -> None:
        doc["nodes"]["regression.check"]["verb"]["map"]["true"] = "nope"

    def unknown_provider(doc: dict) -> None:
        doc["nodes"]["reviewer.gate1"]["input"]["fields"]["path"] = {"from": "oracle"}

    def smuggle_topic(doc: dict) -> None:
        doc["nodes"]["triage.classify"]["observability"]["trace_prefix"] = "ci.cmd.triage"

    def bad_writer(doc: dict) -> None:
        doc["nodes"]["triage.classify"]["artifacts"] = [{"writer": "audit_log"}]

    def wrong_status(doc: dict) -> None:
        doc["nodes"]["triage.classify"]["status_on_success"] = "triaged_x"

    def drop_schema_key(doc: dict) -> None:
        del doc["kernel"]

    expect_problems(drop_mode, "gate9")
    expect_problems(bad_verb, "nope")
    expect_problems(unknown_provider, "oracle")
    expect_problems(smuggle_topic, "ci.cmd.")
    expect_problems(bad_writer, "audit_log")
    expect_problems(wrong_status, "triaged_x")
    expect_problems(drop_schema_key, "kernel")

    assert nr.validate(good) == [], "仓库里的 nodes.json 自身必须过校验"


def test_snapshot_swap_is_atomic_and_visible(tmp_path: Path):
    """世代指针语义：换完 current() 立刻是新版本；坏文件既进不了快照也不动旧的。"""
    fresh = nr.load()
    nr.swap(fresh)
    assert nr.current() is fresh

    broken = copy.deepcopy(json.loads(NODES_FILE.read_text(encoding="utf-8")))
    broken["nodes"]["triage.classify"]["status_on_success"] = "nope"
    assert nr.validate(broken), "坏文档必须被 validate 拦下"
    bad_file = tmp_path / "nodes.json"
    bad_file.write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(nr.NodeRegistryError):
        nr.load(bad_file)
    assert nr.current() is fresh, "装载失败绝不能换掉世代"

    half = tmp_path / "half.json"
    half.write_text(NODES_FILE.read_text(encoding="utf-8")[:500], encoding="utf-8")
    with pytest.raises(nr.NodeRegistryError):
        nr.load(half)

    nr.set_current_for_test(None)
    again = nr.current()
    assert again.sha == fresh.sha and again is not fresh, "复位后应按需重新装载一份等价快照"


#: P3 的收口门：graph.py 不再认识 stage/mode，那 6 张表也不能复活。
def test_graph_no_longer_hardcodes_node_semantics():
    src = (ROOT / "orchestrator/src/iqe_orchestrator/graph.py").read_text(encoding="utf-8")
    words = [
        "monitor",
        "triage",
        "reviewer",
        "reproduction",
        "ticketing",
        "reporting",
        "scan",
        "classify",
        "gate1",
        "gate2",
        "gate3",
        "verify",
        "evidence",
        "bisect",
        "create",
        "subtask",
        "daily",
    ]
    hits = [w for w in words if f'"{w}"' in src]
    assert not hits, f"graph.py 里还残留 stage/mode 字面量：{hits}"
    # writer 名单里的 remediation / regression 与 stage 同名，它们是内核落库词汇，
    # 只允许出现在 _store_artifacts 的分派里。
    writer_hits = [w for w in ("remediation", "regression") if f'"{w}"' in src]
    assert writer_hits == ["remediation", "regression"]
    for gone in ("STATUS_AFTER", "_verb_for"):
        assert gone not in src, f"graph.py 里还留着 {gone}，那张表已经进了 nodes.json"
