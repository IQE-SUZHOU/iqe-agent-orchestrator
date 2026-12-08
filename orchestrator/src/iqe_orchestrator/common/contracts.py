"""Stage 契约读取：``data/schemas/stage-contracts.json`` 是 mode 与输入/输出的唯一权威。

编排层（校验出参落库）与 Agent（校验入参/出参）共用同一份实现，
因此本文件属于共享层：改完必须 ``make sync-common`` 同步到 agents。

热更新口径（见 ``docs/architecture/09-编排层节点元数据化与热更新方案.md`` §5.1）：
本模块**不在 import 期固化任何内容**，缓存 key 含文件的 ``mtime_ns`` 与 ``size``，
配置文件被覆盖后下一次读取就生效 —— 不需要重启进程，也不需要 re-import。
新增 mode 或改契约字段只改 JSON，代码里没有第二份 mode 清单。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import cfg

#: 8 个部署单元（一个镜像 + 一个 command），与 bus.AGENT_QUEUES 一一对应。
#: 注意这里只是「有哪些 Agent 进程」，某个 stage 支持哪些 mode 请看 mode_authority()。
STAGES: tuple[str, ...] = (
    "monitor",
    "triage",
    "reviewer",
    "remediation",
    "reproduction",
    "regression",
    "ticketing",
    "reporting",
)


def _contracts_path() -> Path:
    return Path(cfg.schemas_dir) / "stage-contracts.json"


@lru_cache(maxsize=8)
def _load(path: str, mtime_ns: int, size: int) -> dict:
    """缓存 key 带上 mtime_ns 与 size，因此换文件即换结果（热更新的地基）。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def contracts_doc() -> dict:
    """整份契约文档（含 ``x-path-matrix`` 与 ``modes_detail``，供 UI/文档对账）。"""
    path = _contracts_path()
    st = path.stat()
    return _load(str(path), st.st_mtime_ns, st.st_size)


def mode_authority() -> dict[str, tuple[str, ...]]:
    """每个 stage 允许的 mode —— 权威是文档里的 ``x-mode-authority``，代码里不留副本。"""
    doc = contracts_doc().get("x-mode-authority") or {}
    return {stage: tuple(modes) for stage, modes in doc.items()}


def stage_modes(stage: str) -> tuple[str, ...]:
    return mode_authority().get(stage, ())


def is_valid_mode(stage: str, mode: str | None) -> bool:
    return mode in stage_modes(stage)


def mode_detail(stage: str, mode: str | None, doc: dict | None = None) -> dict[str, Any] | None:
    """取 ``modes_detail[stage][mode]``（单 mode 的 input/output 契约），没有则 None。

    顶层 ``stages.<stage>.input/output`` 是该 stage 全部 mode 的**并集**，看不出
    「verify 必须带 remediation」这类单 mode 依赖；``modes_detail`` 由
    ``tools/gen_modes_detail.py`` 从 golden 运行样本派生，见该文件头部说明。

    ``doc`` 传一份「尚未落盘」的契约文档，用于发布前的版本比对（见 contract_versions）。
    """
    if not mode:
        return None
    return (((doc or contracts_doc()).get("modes_detail") or {}).get(stage) or {}).get(mode)


def _merge(base: dict, extra: dict) -> dict:
    """properties 并集（extra 优先）、required 并集（保序去重）。"""
    props = dict(base.get("properties") or {})
    props.update(extra.get("properties") or {})
    out = {**base, **extra, "properties": props}
    out["required"] = list(
        dict.fromkeys([*(base.get("required") or []), *(extra.get("required") or [])])
    )
    return out


def validate_stage_contract(
    stage: str, which: str, mode: str | None = None, doc: dict | None = None
) -> dict:
    """取出某 stage（可选精确到 mode）的 input/output JSON Schema。

    顶层 ``$defs`` 会被拼进来，保证 ``$ref: "#/$defs/..."`` 能解析；
    子 schema 里的 ``required`` 会被提升到顶层（JSON Schema 的 required 只对自己那一层生效）。

    ``mode`` 传 None 时行为与历史一致（stage 级并集）；传具体 mode 时叠加
    ``modes_detail`` 的单 mode 约束。input 的信封是 ``{mode, input}``，
    所以业务字段要合进 ``properties.input`` 这一层，而不是信封顶层。
    """
    source = doc or contracts_doc()
    stage_doc = source["stages"][stage]
    schema: dict = {"$defs": source["$defs"], "type": "object"}
    schema.update(stage_doc[which])
    schema["required"] = stage_doc[which].get("required", [])

    detail = mode_detail(stage, mode, doc=source)
    if not detail:
        return schema
    mode_schema = detail.get(which) or {}
    if which == "input":
        props = dict(schema.get("properties") or {})
        props["input"] = _merge(dict(props.get("input") or {}), mode_schema)
        props["mode"] = {"enum": [mode]}
        schema["properties"] = props
    else:
        schema = _merge(schema, mode_schema)
    return schema


def path_matrix() -> dict:
    return dict(contracts_doc().get("x-path-matrix") or {})


# --------------------------------------------------------------------------- wire 两段式（v3 格式）
#: 下发 payload.input 与回执 payload.output 的 wire 形状版本（见 .plans 方案 §0/§6）。
#: 两段式只存在于 MQ 消息上：投递方包、消费方拆，进程内部（graph/handler/台账）保持扁平。
PAYLOAD_FORMAT = "orchestrator_agent.v1"


def is_wire_input(input_part: Any) -> bool:
    """payload.input 是否已是两段式（含 orchestrator/agent 任一区即认定 wire 形状）。"""
    return isinstance(input_part, dict) and ("orchestrator" in input_part or "agent" in input_part)


def orchestrator_input_schema() -> dict:
    """下发 input 的 orchestrator 区契约——**唯一硬校验区**。

    ``task_id`` 必填且必须与信封 task_id 一致（消费侧比对，这里声明形状）；
    run_id/step_id/attempt/scenario_hint 是编排层注入的上下文透传，全部可选。
    """
    return {
        "type": "object",
        "required": ["task_id"],
        "properties": {
            "task_id": {"type": "string", "minLength": 1},
            "run_id": {"type": ["string", "null"]},
            "step_id": {"type": ["string", "null"]},
            "attempt": {"type": ["integer", "null"], "minimum": 1},
            "scenario_hint": {"type": ["string", "null"]},
        },
    }


def agent_input_schema(stage: str, mode: str | None = None, doc: dict | None = None) -> dict:
    """业务 input 契约（wire 的 ``agent`` 区）= 历史 stage/mode input 契约剥掉
    ``{mode, input}`` 信封那一层。

    v3 起它**不再硬拦**（advisory/hint）：页面字段表、样例生成、advisory 计数都吃这份；
    硬校验只剩信封类 + orchestrator 一致性（见 orchestrator_input_schema）。
    """
    payload_schema = validate_stage_contract(stage, "input", mode, doc=doc)
    inner = dict((payload_schema.get("properties") or {}).get("input") or {})
    inner.setdefault("type", "object")
    inner["$defs"] = payload_schema.get("$defs") or {}
    return inner


def wire_input_schema(stage: str, mode: str | None = None, doc: dict | None = None) -> dict:
    """下发 payload 的完整 wire 形状：``{mode, input:{orchestrator, agent}}``。

    用于测试与文档对账；运行期的硬校验不走整份 schema（agent 区是 advisory）。
    """
    source = doc or contracts_doc()
    stage_doc = source["stages"][stage]
    mode_part: dict = {"type": "string"}
    if mode:
        mode_part = {"enum": [mode]}
    elif stage_doc.get("modes"):
        mode_part = {"enum": list(stage_doc["modes"])}
    return {
        "$defs": source["$defs"],
        "type": "object",
        "required": ["mode", "input"],
        "properties": {
            "mode": mode_part,
            "input": {
                "type": "object",
                "required": ["orchestrator"],
                "properties": {
                    "orchestrator": orchestrator_input_schema(),
                    "agent": {k: v for k, v in agent_input_schema(stage, mode, doc=source).items() if k != "$defs"},
                },
            },
        },
    }
