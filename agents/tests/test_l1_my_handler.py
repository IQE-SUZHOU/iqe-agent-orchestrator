"""L1：handler 单元测试（不连 MQ/PG，秒级）。

同事替换/新写自己 stage 的 handler 后，照此写一个 test_l1_<stage>_handler.py：
  1. 造一个 Ctx（db 用 MagicMock 占位，fixtures 用仓库内夹具，evidence patch 成 no-op）
  2. await handler(ctx) 拿 output
  3. 用 validate_stage_contract + jsonschema.validate 断言 output 满足该 stage 的输出契约

跑法（离线，无需容器）：
    cd iqe-agent-orchestrator
    .venv/bin/python -m pytest agents/tests/test_l1_my_handler.py -q

本文件以 triage.classify 为样例。你的 stage 换 import 的 handler 名 + stage/mode 即可。
"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import jsonschema
import pytest

from iqe_agents.common.config import cfg
from iqe_agents.common.contracts import validate_stage_contract
from iqe_agents.common.mock import Fixtures
from iqe_agents.runtime import Ctx
from iqe_agents.triage.playbook import handler as triage_handler

pytestmark = pytest.mark.unit


def _build_ctx() -> Ctx:
    """造一个 triage.classify 的 Ctx（不连 infra）：db 占位、evidence patch 掉。"""
    env = {
        "case_id": "L1-DEMO",
        "payload": {
            "mode": "classify",
            "input": {
                "case_id": "L1-DEMO",
                "job": "gfx-rocm-llamacpp",
                "build": 4321,
                "signal": "error",
                "signature": "gfx:crash",
                # log_excerpt 不给 → handler 回退仓库夹具 triage/*.log（离线可读）
            },
        },
    }
    db = MagicMock()
    db.save_evidence = MagicMock()
    ctx = Ctx(
        stage="triage",
        env=env,
        scenario="default",
        db=db,
        fixtures=Fixtures(cfg.fixtures_dir),
    )
    # patch evidence：不写 PG，只回一个假 uri
    async def _fake_evidence(kind, body, meta=None):
        return f"evidence://fake/{kind}"

    ctx.evidence = _fake_evidence  # type: ignore[method-assign]
    return ctx


def test_l1_triage_handler_output_passes_contract():
    """L1 核心：handler 的 output 必须满足 triage 的输出契约。"""
    ctx = _build_ctx()
    out = asyncio.run(triage_handler(ctx))

    # 1) output 是 dict
    assert isinstance(out, dict)

    # 2) 关键业务字段在
    for k in ("case_id", "component", "rca", "confidence", "path"):
        assert k in out, f"triage output 缺字段 {k}"
    assert out["case_id"] == "L1-DEMO"

    # 3) output 过 stage 契约（jsonschema 校验）
    schema = validate_stage_contract("triage", "output")
    jsonschema.validate(instance=out, schema=schema)


def test_l1_triage_handler_rejects_missing_case_id():
    """L1 边界：input 缺 case_id → handler 抛 Blocked（schema_invalid）。"""
    from iqe_agents.runtime import Blocked

    ctx = _build_ctx()
    ctx.env["payload"]["input"].pop("case_id", None)
    ctx.env["case_id"] = None
    with pytest.raises(Blocked):
        asyncio.run(triage_handler(ctx))
