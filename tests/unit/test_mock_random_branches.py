"""画布具名线的可达性测试（2026-12-08，jsd_debug）。

背景：画布接管后，gate1 只有 decision==internal/external 两条具名线，
triage 对成功构建输出 path="none" 时旧 mock 会把 decision 原样带成 "none"，
全部任务从 fallback 线直接结束——用户要求 mock 随机走两条线；
regression.check 同理（is_regression True→二分线，False→工单线）。
"""

from __future__ import annotations

import asyncio

from iqe_agents.common.mock import Fixtures
from iqe_agents.regression import playbook as reg
from iqe_agents.reviewer import playbook as rev
from iqe_agents.runtime import Ctx


def _ctx(stage: str, mode: str, src: dict) -> Ctx:
    return Ctx(
        stage=stage,
        env={"task_id": src.get("task_id") or "t-1", "payload": {"mode": mode, "input": src}},
        scenario="default",
        db=None,
        fixtures=Fixtures(),
    )


_GATE1_SRC = {
    "task_id": "t-1",
    "job": "job-x",
    "build": 1,
    "source": "mock",
    "signal": "none",
    "path": "none",
    "component": "none",
    "rca": "unknown",
    "confidence": 0.6,
    "evidence_count": 1,
    "key_frames": ["k1"],
    "signature": "sig-1",
}


def test_gate1_decision_when_path_invalid_is_random_but_legal():
    decisions = {asyncio.run(rev.handler(_ctx("reviewer", "gate1", _GATE1_SRC)))["decision"] for _ in range(24)}
    assert decisions <= {"internal", "external"}
    assert decisions == {"internal", "external"}, f"24 次只出现 {decisions}（随机失效？）"


def test_gate1_none_signal_randomizes_even_with_default_path():
    """线上第二轮实测：triage 对成功构建的 path 恒为缺省 external——只按「路径非法」
    随机不够，signal=none 本身就必须触发随机，否则 4a 具名线永远轮不到。"""
    decisions = {
        asyncio.run(rev.handler(_ctx("reviewer", "gate1", {**_GATE1_SRC, "path": "external"})))["decision"]
        for _ in range(24)
    }
    assert decisions == {"internal", "external"}, f"24 次只出现 {decisions}"


def test_gate1_decision_keeps_legal_triage_path():
    for legal in ("internal", "external"):
        src = {**_GATE1_SRC, "path": legal, "signal": "error", "rca": "driver: crash", "confidence": 0.8}
        out = asyncio.run(rev.handler(_ctx("reviewer", "gate1", src)))
        assert out["decision"] == legal, "分诊给出合法路径时必须照用，不许随机覆盖"


def test_regression_check_is_regression_random_when_no_baseline():
    src = {"task_id": "t-1", "job": "job-x", "build": 1, "rca": "x"}
    values = {asyncio.run(reg.handler(_ctx("regression", "check", src)))["is_regression"] for _ in range(24)}
    assert values == {True, False}, f"24 次只出现 {values}（两条出口演练不到）"


def test_regression_check_fixture_override_still_wins():
    src = {"task_id": "t-1", "job": "job-x", "build": 1, "rca": "x"}
    ctx = _ctx("regression", "check", src)
    out = asyncio.run(reg._check(ctx, src, {"check": {"is_regression": True}}))
    assert out["is_regression"] is True
