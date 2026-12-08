"""契约测试：Agent 会上报的 blocked/retryable 码必须在信封 schema 的枚举里。

为什么单独卡这一条：``envelope.schema.json`` 的 ``payload.error.code`` 是个**闭合枚举**，
``publish_result`` 发布前会用它校验结果信封。漏登记的码不会在剧本里报错，而是在
「发结果」这一步炸掉 —— 消费回调被打死、消息不回不 ack，编排层只能等到超时，
把一轮真实的巡检降级成 ``timeout``。这是 2026-12-01 巡检接 Jenkins 时踩到的真实故障
（``jenkins_no_pipeline_readable`` 没登记），所以把它写成测试而不是靠人记。
"""

from __future__ import annotations

import pytest

from iqe_orchestrator.common.envelope import load_schema, make_command, make_result, ulid, validate

pytestmark = pytest.mark.contract

# ── 各来源实际上报的码，逐条抄在这里；新增码必须同时改 schema ──────────────

#: 编排层 common 内置的通用码（mock / 校验 / 配额）
BASE_CODES = [
    "timeout",
    "mock_fault",
    "schema_invalid",
    "schema_mismatch",
    "no_evidence",
    "disabled",
    "source_unavailable",
    "quota_exceeded",
]

#: monitor/jenkins_feed.py 在真实 Jenkins 路径上会抛的 Blocked 码
JENKINS_CODES = [
    "jenkins_not_configured",
    "jenkins_auth",
    "jenkins_not_found",
    "jenkins_unreachable",
    "jenkins_bad_response",
    "jenkins_no_pipeline_readable",
]


def _enum() -> list[str]:
    """从 allOf 里挑出 result 分支的 error.code 枚举（schema 用 if/then 分支，不是 oneOf）。"""
    schema = load_schema("envelope.schema.json")
    for branch in schema["allOf"]:
        cond = branch.get("if", {}).get("properties", {}).get("msg_type", {})
        if cond.get("const") == "result":
            return branch["then"]["properties"]["payload"]["properties"]["error"]["properties"][
                "code"
            ]["enum"]
    raise AssertionError("envelope.schema.json 里找不到 result 分支的 error.code 枚举")


def test_schema_enum_covers_every_emitted_code() -> None:
    enum = _enum()
    missing = [c for c in BASE_CODES + JENKINS_CODES if c not in enum]
    assert not missing, f"envelope.schema.json 的 error.code 枚举缺少：{missing}"


def test_schema_enum_has_no_unused_legacy_entries() -> None:
    """枚举里的每一项都要能被真实上报，否则说明代码或 schema 已经过期。"""
    known = set(BASE_CODES) | set(JENKINS_CODES)
    enum = _enum()
    assert set(enum) == known, f"schema 枚举与代码上报的码不一致：{sorted(set(enum) ^ known)}"


@pytest.mark.parametrize("code", BASE_CODES + JENKINS_CODES)
def test_blocked_result_with_code_passes_envelope_validation(code: str) -> None:
    """真正走一遍发布前的校验路径：blocked + 这个码，必须是合格信封。"""
    command = make_command(
        stage="monitor",
        action="scan",
        payload={"mode": "scan", "input": {"jobs_filter": ["某个 pipeline"]}},
        run_id=ulid(),
        step_id="scan",
        attempt=1,
        task_id=ulid(),
    )
    result = make_result(
        command=command,
        status="blocked",
        error={"code": code, "detail": "契约测试构造的 blocked"},
        produced_by="monitor",
    )
    validate(result)  # 不合格会抛 ValidationError
