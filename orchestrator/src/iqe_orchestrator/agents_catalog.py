"""12 个 agent 的默认字段目录与默认编排流程（前端 /agents、/workflows 的唯一数据源）。

三份真源在这里合流，本模块**不重复手写字段**：

1. **字段清单 + 类型/枚举/必填** —— ``common/data/schemas/stage-contracts.json`` 的
   mode 级契约，走 ``contract_versions.field_map``，与执行期 ``_check_output`` 同一口径；
2. **字段从哪来** —— ``common/data/schemas/nodes.json`` 的 ``input.fields``
   （``state`` / ``observation`` / ``latest_output`` / ``db_evidence_count`` / ``const``），
   也就是编排层 ``_build_input`` 真正下发的形态，不是照着样例猜的；
3. **职责与顺序** —— 本文件 ``AGENT_SPECS``：图上编号（1、2、3、4a…9）、英文职能名、
   三条职责、泳道、图标。这一层是编排语义，契约里没有，只能人工维护。

接口给前端两份东西：``input`` / ``output`` 是包内 ``mode_samples/`` 的真实样例（截断到可阅读长度），
``fields`` 是 1+2 合出来的字段表——样例看得懂、字段表对得上契约，两边都能用。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.contract_versions import field_map, load_ledger

#: 定制契约与 workflow 草稿在 config_revisions 里的 kind（复用配置世代表，不新建表）
AGENT_CONFIG_KIND = "agent_contracts"
DRAFT_CONFIG_KIND = "workflow_drafts"

#: 内置默认流程的保留 key：只读，PUT 会被拒
DEFAULT_DRAFT_KEY = "default"

# ------------------------------------------------------------------ 12 个 agent
#: 顺序与编号取自编排图（1 → 2 → 3 → 4a/4b → ... → 9），lane 决定前端分行：
#: entry 入口、shared 共用、internal 修复路径、external 建单路径、output 收口。
AGENT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "order": "1",
        "key": "monitor.scan",
        "agent": "monitor",
        "mode": "scan",
        "name": "Monitor Agent",
        "label": "扫描监视",
        "role": "Failure Detection & Alerting",
        "icon": "gauge",
        "lane": "entry",
        "source": "01-monitor",
        "summary": "流水线入口：把 Jenkins 上的失败变成可判定的观察项，噪声先在这里压掉。",
        "duties": [
            "实时监控 CI 失败（Jenkins 任务结果）",
            "收集日志、制品、测试结果与代码变更（PR / Commit）",
            "检测异常并按影响面排序优先级",
        ],
    },
    {
        "order": "2",
        "key": "triage.classify",
        "agent": "triage",
        "mode": "classify",
        "name": "Triage Agent",
        "label": "分诊归因",
        "role": "Root Cause Analysis & Classification",
        "icon": "filter",
        "lane": "shared",
        "source": "02-triage",
        "summary": "对观察项做根因归类，给出 internal / external 走向、置信度与关键帧。",
        "duties": [
            "分析失败并定位根因",
            "归类为 internal（自动化/内部）或 external（产品/组件）",
            "收集关键证据与上下文",
        ],
    },
    {
        "order": "3",
        "key": "reviewer.gate1",
        "agent": "reviewer",
        "mode": "gate1",
        "name": "Reviewer Agent (Triage Validation)",
        "label": "闸门一 · 分诊复核",
        "role": "Quality Gate 1 Approve Path",
        "icon": "check",
        "lane": "shared",
        "source": "03-gate1",
        "summary": "闸门 1：决定这条 task 走内部修复还是外部建单，防止误路由。",
        "duties": [
            "校验分诊分析与根因分类是否成立",
            "确认解决路径正确（internal / external）",
            "检查证据完整性，防止误路由",
        ],
    },
    {
        "order": "4a",
        "key": "remediation.fix",
        "agent": "remediation",
        "mode": "fix",
        "name": "Remediation Agent",
        "label": "内部修复",
        "role": "Auto-Fix & Track (Azure DevOps)",
        "icon": "bolt",
        "lane": "internal",
        "source": "04a-remediation",
        "summary": "内部路径的修复动作：最小改动、work item 跟踪、变更与证据留痕。",
        "duties": [
            "修复内部脚本与配置",
            "创建 Azure DevOps work item 跟踪",
            "记录变更与证据",
        ],
    },
    {
        "order": "5a",
        "key": "reproduction.verify",
        "agent": "reproduction",
        "mode": "verify",
        "name": "Reproduction & Verification Agent",
        "label": "修复验证",
        "role": "Verify Fix Effectiveness",
        "icon": "flask",
        "lane": "internal",
        "source": "05a-verify",
        "summary": "验证修复是否真的解决原始失败，产出用例级测试结果与证据。",
        "duties": [
            "复现原始失败并重跑相关测试",
            "验证修复是否真的解决该失败",
            "提供测试结果与证据",
        ],
    },
    {
        "order": "6a",
        "key": "reviewer.gate2",
        "agent": "reviewer",
        "mode": "gate2",
        "name": "Reviewer Agent (Fix Validation)",
        "label": "闸门二 · 修复复核",
        "role": "Quality Gate 2 Approve Fix",
        "icon": "check",
        "lane": "internal",
        "source": "06a-gate2",
        "summary": "闸门 2：批准修复、打回返工，或直接终止。",
        "duties": [
            "复核修复、测试结果与证据",
            "评估回归风险",
            "批准修复或打回返工",
        ],
    },
    {
        "order": "4b",
        "key": "reproduction.evidence",
        "agent": "reproduction",
        "mode": "evidence",
        "name": "Repro & Verification Agent",
        "label": "复现取证",
        "role": "Reproduce & Collect Evidence",
        "icon": "inbox",
        "lane": "external",
        "source": "04b-evidence",
        "summary": "外部路径的复现取证：在受控环境跑出可复现结论与最小证据集。",
        "duties": [
            "在受控环境复现问题",
            "收集最小证据集",
            "确认不是内部自动化导致的问题",
        ],
    },
    {
        "order": "5b",
        "key": "regression.check",
        "agent": "regression",
        "mode": "check",
        "name": "Regression Check Agent",
        "label": "回归判定",
        "role": "Regression? Y / N",
        "icon": "replay",
        "lane": "external",
        "source": "05b-regression-check",
        "summary": "回答「这是不是回归」：比对历史 run / baseline / 最近变更，决定是否进入补丁定位。",
        "duties": [
            "判断是否属于回归（regression）",
            "与历史 run、baseline、最近变更比对，必要时 bisect",
            "记录结论与判定依据",
        ],
    },
    {
        "order": "6c",
        "key": "regression.bisect",
        "agent": "regression",
        "mode": "bisect",
        "name": "Regression Agent",
        "label": "二分定位",
        "role": "Identify Guilty Patch",
        "icon": "search",
        "lane": "external",
        "source": "06c-bisect",
        "summary": "回归路径的补丁定位：收敛到具体可疑提交并关联证据。",
        "duties": [
            "识别 guilty patch（commit / PR）",
            "缩小变更范围，必要时 bisect",
            "关联 patch 与证据并记录结论",
        ],
    },
    {
        "order": "7b",
        "key": "ticketing.create",
        "agent": "ticketing",
        "mode": "create",
        "name": "Ticketing Agent",
        "label": "工单建单",
        "role": "File & Track Tickets",
        "icon": "file",
        "lane": "external",
        "source": "07b-ticketing",
        "summary": "把已确认的缺陷落成外部工单，关联证据与 guilty patch 并指派 owner。",
        "duties": [
            "创建 JIRA / ADO 工单",
            "关联证据与 guilty patch",
            "查重并指派 owner",
        ],
    },
    {
        "order": "8b",
        "key": "reviewer.gate3",
        "agent": "reviewer",
        "mode": "gate3",
        "name": "Reviewer Agent (Ticket Quality)",
        "label": "闸门三 · 建单复核",
        "role": "Quality Gate 3 Approve Ticket",
        "icon": "check",
        "lane": "external",
        "source": "08b-gate3",
        "summary": "闸门 3：工单质量复核，批准后对外建单。",
        "duties": [
            "复核根因、复现与证据",
            "校验 owner 与优先级",
            "批准或要求补充信息",
        ],
    },
    {
        "order": "9",
        "key": "reporting.subtask",
        "agent": "reporting",
        "mode": "subtask",
        "name": "Reporting Agent",
        "label": "报告收口",
        "role": "CI Quality Reporting & Insights",
        "icon": "report",
        "lane": "output",
        "source": "09-reporting",
        "summary": "收口：把一条 task 的结论、指标与未决风险写进日报与知识库。",
        "duties": [
            "汇总已验证的结果",
            "更新 CI / staging 报告并跟踪指标（失败、修复、工单、回归、解决时长）",
            "标出风险与未决项，回写知识库",
        ],
    },
)

SPEC_BY_KEY: dict[str, dict[str, Any]] = {s["key"]: s for s in AGENT_SPECS}

#: input 字段来源 → 展示文案。与 nodes.json 的 ``from`` 取值一一对应。
SOURCE_LABELS = {
    "state": "编排层状态",
    "observation": "监视项",
    "latest_output": "上游产物",
    "db_evidence_count": "编排层统计",
    "const": "常量",
    "builtin_today": "当天日期",
    "scheduler": "调度器注入",
    "unused": "本流程不下发",
    "agent": "本 agent 产出",
}


# ------------------------------------------------------------------ schema 读取
def _schemas_dir() -> Path:
    return Path(cfg.schemas_dir)


@lru_cache(maxsize=4)
def _read_json(path: str, mtime_ns: int, size: int) -> dict:
    """缓存 key 带 mtime/size：nodes.json 热更新后下一次请求即生效。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _nodes_doc() -> dict:
    path = _schemas_dir() / "nodes.json"
    try:
        st = path.stat()
    except OSError:
        return {}
    return _read_json(str(path), st.st_mtime_ns, st.st_size)


def _node(mode_key: str) -> dict:
    return ((_nodes_doc().get("nodes") or {}).get(mode_key)) or {}


# ------------------------------------------------------------------ 样例
_TRIM_STR, _TRIM_LIST, _TRIM_DEPTH = 400, 5, 4


def _trim(obj: Any, depth: int = 0) -> Any:
    """样例截断：字符串 400 字、数组前 5 项、嵌套 4 层——够看懂形态，又不至于把页面撑爆。"""
    if isinstance(obj, str):
        return obj if len(obj) <= _TRIM_STR else obj[:_TRIM_STR] + "…"
    if depth >= _TRIM_DEPTH:
        return "…" if isinstance(obj, (dict, list)) else obj
    if isinstance(obj, list):
        trimmed = [_trim(v, depth + 1) for v in obj[:_TRIM_LIST]]
        return [*trimmed, "…"] if len(obj) > _TRIM_LIST else trimmed
    if isinstance(obj, dict):
        return {k: _trim(v, depth + 1) for k, v in obj.items()}
    return obj


def _samples_dir() -> Path:
    """mode 样例随包发布在包内 ``mode_samples/<NN-mode>/``，**不读仓库根的 ``demos/``**。

    两个理由，都是踩过的坑：

    1. ``demos/`` 在 `470387a` 之后回到「单文件 demo」形态（``demos/<NN>-<agent>/demo.py``，
       零仓库内依赖），``input.json`` / ``output.json`` 已经不在那儿了；
    2. 更要紧的是镜像里从来只装 ``orchestrator`` / ``agents`` 两个包，**根本不含 ``demos/``**——
       读 demos 等于「本机全绿、线上契约页样例全空」，和"镜像漏装大屏"是同一类缺陷。

    样例是接口数据，就归包资源管（``MANIFEST.in`` 一起打进 wheel）；demo 是可拷走的脚本，
    两者各自演进，不再共用一份文件互相绑架。
    """
    return Path(__file__).resolve().parent / "mode_samples"


def sample(mode_key: str, direction: str) -> dict:
    """包内 ``mode_samples/<目录>/<direction>.json`` 的真实样例；缺文件返回空对象。"""
    spec = SPEC_BY_KEY.get(mode_key)
    if not spec:
        return {}
    path = _samples_dir() / spec["source"] / f"{direction}.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return _trim(raw) if isinstance(raw, dict) else {}


# ------------------------------------------------------------------ 字段表
def _type_of(spec: dict) -> str:
    typ = spec.get("type")
    if typ is None:
        # decision / path 这类契约只写了 enum；JSON 里它们只能是字符串
        return "string" if ("enum" in spec or "const" in spec) else "any"
    if isinstance(typ, list):
        return " | ".join(str(t) for t in typ)
    return str(typ)


def _source_of(mode_key: str, direction: str, name: str, declared: dict) -> tuple[str, str | None]:
    """字段从哪来。输出一律是 agent 自产；输入按 nodes.json 的声明逐字段判定。"""
    if direction == "output":
        return "agent", None
    if mode_key == "monitor.scan":
        # scan 由 ScanRunner 直接构造，不走 node_registry 的字段声明
        return "scheduler", None
    origin = declared.get(name)
    if not isinstance(origin, dict):
        return "unused", None
    src = str(origin.get("from") or "state")
    key = origin.get("key")
    return src, (str(key) if key else None)


def fields_of(mode_key: str, direction: str) -> list[dict]:
    """某 mode 某方向的默认字段表：契约口径（类型/必填/枚举）+ 编排层下发来源。"""
    spec = SPEC_BY_KEY[mode_key]
    fm = field_map(spec["agent"], spec["mode"], direction)
    props = fm.get("fields") or {}
    required = set(fm.get("required") or [])
    declared = (
        ((_node(mode_key).get("input") or {}).get("fields") or {}) if direction == "input" else {}
    )

    out: list[dict] = []
    for name, sch in props.items():
        src, src_key = _source_of(mode_key, direction, name, declared)
        item: dict[str, Any] = {
            "name": name,
            "type": _type_of(sch),
            "required": name in required,
            "nullable": bool(sch.get("nullable")),
            "source": src,
            "source_label": SOURCE_LABELS.get(src, src),
        }
        if src_key:
            item["source_key"] = src_key
        if "enum" in sch:
            item["enum"] = list(sch["enum"])
        if "const" in sch:
            item["const"] = sch["const"]
        if "items" in sch:
            item["items"] = sch["items"]
        out.append(item)
    # 契约没声明、但编排层确实会下发的字段（兜住 nodes.json 先行的情况）
    for name in declared:
        if name in props:
            continue
        src, src_key = _source_of(mode_key, direction, name, declared)
        extra: dict[str, Any] = {
            "name": name,
            "type": "any",
            "required": False,
            "nullable": True,
            "source": src,
            "source_label": SOURCE_LABELS.get(src, src),
        }
        if src_key:
            extra["source_key"] = src_key
        out.append(extra)
    return out


def _ledger_version() -> str | None:
    modes = load_ledger().get("modes") or {}
    versions = [str(e["version"]) for e in modes.values() if e.get("version")]
    return max(versions) if versions else None


def _contract_meta(mode_key: str) -> dict:
    entry = (load_ledger().get("modes") or {}).get(mode_key) or {}
    return {
        "version": entry.get("version"),
        "digest": entry.get("digest"),
        "level": entry.get("level"),
        "updated_at": entry.get("at"),
    }


# ------------------------------------------------------------------ 契约（GET /api/agents/contracts）
def build_contracts(overrides: dict | None = None) -> dict:
    """12 个 agent 的完整契约：样例 + 字段表 + 定制内容。overrides 来自 config_revisions。"""
    ov = overrides or {}
    items: list[dict] = []
    for spec in AGENT_SPECS:
        key = spec["key"]
        fields = {"input": fields_of(key, "input"), "output": fields_of(key, "output")}
        cells: dict[str, dict] = {}
        for direction in ("input", "output"):
            custom = (ov.get(key) or {}).get(direction) or None
            cells[direction] = {
                "sample": sample(key, direction),
                "custom": custom,
                "content": custom if custom is not None else sample(key, direction),
                "required": [f["name"] for f in fields[direction] if f["required"]],
            }
        items.append(
            {
                **{
                    k: spec[k]
                    for k in (
                        "order",
                        "key",
                        "agent",
                        "mode",
                        "name",
                        "label",
                        "role",
                        "icon",
                        "lane",
                        "summary",
                        "duties",
                        "source",
                    )
                },
                "mode_key": key,
                "input": cells["input"]["content"],
                "output": cells["output"]["content"],
                "sample_input": cells["input"]["sample"],
                "sample_output": cells["output"]["sample"],
                "custom_input": cells["input"]["custom"],
                "custom_output": cells["output"]["custom"],
                "required_input": cells["input"]["required"],
                "required_output": cells["output"]["required"],
                "fields": fields,
                "contract": _contract_meta(key),
                "source_kind": (
                    "custom"
                    if cells["input"]["custom"] is not None or cells["output"]["custom"] is not None
                    else "default"
                ),
                "updated_at": (ov.get(key) or {}).get("updated_at"),
            }
        )
    return {
        "version": _ledger_version(),
        "count": len(items),
        "items": items,
        "config_kind": AGENT_CONFIG_KIND,
    }


#: JSON Schema 基础类型 → 判定函数（integer 与 number 分开，与契约一致）
_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def _type_ok(type_str: str, value: Any) -> bool:
    if type_str == "any":
        return True
    for part in str(type_str).replace("|", " ").split():
        check = _TYPE_CHECKS.get(part)
        if check and check(value):
            return True
    return False


#: 两段式样例里 orchestrator 区允许的键 → 类型（wire_input_schema 的同款上下文）
_ORCH_FIELD_TYPES = {
    "task_id": "string",
    "run_id": "string",
    "step_id": "string",
    "attempt": "integer",
    "scenario_hint": "string",
    "produced_by": "string",
    "duration_ms": "integer",
}


def validate_content(mode_key: str, direction: str, content: Any) -> tuple[list[dict], list[dict]]:
    """校验设置页提交的契约内容，返回 ``(hard 错误, advisory 提示)`` 两清单。

    保存门（负责人决定放宽）只有两个硬杠，hard 非空即 422：
    1. **必须两段式**：``orchestrator`` 与 ``agent`` 两区都存在且都是对象——
       扁平内容按「缺两段式结构」硬拒（库里旧扁平 custom 仍可读、页面仍兼容显示，只是再保存要转成两段式）；
    2. **``orchestrator.task_id`` 非空字符串**——字段级校验只保留这一条。

    其余全部降为 advisory（保存成功，随 200 返回 ``advisory_warnings``）：
    agent 区的缺必填/类型/枚举/未知字段，以及 orchestrator 区上下文键（run_id/step_id/attempt/
    scenario_hint/produced_by/duration_ms）的未知键与类型偏差。

    放宽的理由是诚实的：这份定制内容**不进执行路径**——agent 出参硬校验、路由 verb 策略、
    画布分支字段白名单全部读 ``stage-contracts.json``；保存门硬拦业务字段没有运行时保护价值，
    反而挡住「先存草稿再打磨」。运行时的检测逻辑（含 mock-send 预检与 advisory_warnings）不变。
    """
    if mode_key not in SPEC_BY_KEY:
        return [{"path": "$", "message": f"未知 mode：{mode_key}"}], []
    if direction not in ("input", "output"):
        return [{"path": "$", "message": "direction 只能是 input 或 output"}], []
    if not isinstance(content, dict):
        return [{"path": "$", "message": "契约必须是 JSON 对象"}], []

    hard: list[dict] = []
    advisory: list[dict] = []
    orch = content.get("orchestrator")
    business = content.get("agent")
    if not isinstance(orch, dict):
        hard.append({"path": "$.orchestrator", "message": '缺两段式结构：orchestrator 区必须是 JSON 对象（可点「恢复默认」得到正确形状）'})
    if not isinstance(business, dict):
        hard.append({"path": "$.agent", "message": "缺两段式结构：agent 区必须是 JSON 对象"})
    if isinstance(orch, dict):
        if not isinstance(orch.get("task_id"), str) or not orch.get("task_id"):
            hard.append({"path": "$.orchestrator.task_id", "message": "orchestrator.task_id 必须是非空字符串（保存门唯一的字段级硬校验）"})
        for name, value in orch.items():
            if name == "task_id":
                continue
            type_str = _ORCH_FIELD_TYPES.get(name)
            if type_str is None:
                advisory.append({"path": f"$.orchestrator.{name}", "message": "契约里没有这个字段（上下文键会透传给 agent，无运行时影响）"})
            elif not _type_ok(type_str, value):
                advisory.append({"path": f"$.orchestrator.{name}", "message": f"类型应为 {type_str}"})
    if isinstance(business, dict):
        table = {f["name"]: f for f in fields_of(mode_key, direction)}
        for name, value in business.items():
            field = table.get(name)
            if field is None:
                advisory.append({"path": f"$.agent.{name}", "message": "契约里没有这个字段"})
                continue
            if not _type_ok(field["type"], value):
                advisory.append({"path": f"$.agent.{name}", "message": f"类型应为 {field['type']}"})
                continue
            enum = field.get("enum")
            if enum and value not in enum:
                advisory.append({"path": f"$.agent.{name}", "message": f"取值必须在 {enum} 内"})
        for name, field in table.items():
            if field["required"] and name not in business:
                advisory.append({"path": f"$.agent.{name}", "message": "必填字段缺失"})
    return hard, advisory


def merge_override(
    overrides: dict | None, mode_key: str, direction: str, content: dict, at: str
) -> dict:
    """把一次保存合并进 overrides（纯函数，落库由调用方做）。"""
    merged = json.loads(json.dumps(overrides or {}))
    cell = merged.setdefault(mode_key, {})
    cell[direction] = content
    cell["updated_at"] = at
    return merged


# ------------------------------------------------------------------ 默认编排流程（图片 v1）
def _branch(
    bid: str, field: str = "", op: str = "exists", value: str = "", *, fallback: bool = False
) -> dict:
    return {"id": bid, "field": field, "op": op, "value": value, "fallback": fallback}


def default_flow() -> dict:
    """图片里的默认编排：三闸门 + internal / external 双路 + 非回归时跳过 6c。

    两条路在闸门 1 分叉，闸门 2（6a）只在上行，闸门 3（8b）只在下行，最后都收到 9。
    ``decision=none``（分诊无法判定）与 ``verdict!=approve`` 不连线：那是人工介入口，
    画布上留空端口比硬接一条边更能说明「这里要人来」。
    """
    nodes = [
        {"id": "a1", "mode": "monitor.scan", "x": 40, "y": 270, "branches": [_branch("ba1")]},
        {"id": "a2", "mode": "triage.classify", "x": 300, "y": 270, "branches": [_branch("ba2")]},
        {
            "id": "a3",
            "mode": "reviewer.gate1",
            "x": 560,
            "y": 270,
            "branches": [
                _branch("ba3i", "decision", "==", "internal"),
                _branch("ba3e", "decision", "==", "external"),
                _branch("ba3f", fallback=True),
            ],
        },
        {"id": "a4a", "mode": "remediation.fix", "x": 820, "y": 60, "branches": [_branch("ba4a")]},
        {
            "id": "a5a",
            "mode": "reproduction.verify",
            "x": 1080,
            "y": 60,
            "branches": [_branch("ba5a")],
        },
        {
            "id": "a6a",
            "mode": "reviewer.gate2",
            "x": 1340,
            "y": 60,
            "branches": [
                _branch("ba6a", "verdict", "==", "approve"),
                _branch("ba6f", fallback=True),
            ],
        },
        {
            "id": "a4b",
            "mode": "reproduction.evidence",
            "x": 820,
            "y": 480,
            "branches": [_branch("ba4b")],
        },
        {
            "id": "a5b",
            "mode": "regression.check",
            "x": 1080,
            "y": 480,
            "branches": [
                _branch("ba5y", "is_regression", "==", "true"),
                _branch("ba5n", fallback=True),
            ],
        },
        {
            "id": "a6c",
            "mode": "regression.bisect",
            "x": 1340,
            "y": 480,
            "branches": [_branch("ba6c")],
        },
        {
            "id": "a7b",
            "mode": "ticketing.create",
            "x": 1600,
            "y": 480,
            "branches": [_branch("ba7b")],
        },
        {
            "id": "a8b",
            "mode": "reviewer.gate3",
            "x": 1860,
            "y": 480,
            "branches": [
                _branch("ba8b", "verdict", "==", "approve"),
                _branch("ba8f", fallback=True),
            ],
        },
        {"id": "a9", "mode": "reporting.subtask", "x": 2160, "y": 270, "branches": [_branch("ba9")]},
    ]
    edges = [
        ("a1", "ba1", "a2"),
        ("a2", "ba2", "a3"),
        ("a3", "ba3i", "a4a"),
        ("a3", "ba3e", "a4b"),
        ("a4a", "ba4a", "a5a"),
        ("a5a", "ba5a", "a6a"),
        ("a6a", "ba6a", "a9"),
        ("a4b", "ba4b", "a5b"),
        ("a5b", "ba5y", "a6c"),
        ("a5b", "ba5n", "a7b"),
        ("a6c", "ba6c", "a7b"),
        ("a7b", "ba7b", "a8b"),
        ("a8b", "ba8b", "a9"),
    ]
    return {
        "key": DEFAULT_DRAFT_KEY,
        "title": "默认编排：12 agent · 两分支三闸门",
        "version": 1,
        "source": "builtin",
        "nodes": nodes,
        "edges": [
            {"id": f"e{i + 1}", "from": f, "branch": b, "to": t}
            for i, (f, b, t) in enumerate(edges)
        ],
        "notes": [
            "闸门 1 按 decision=internal/external 分叉；decision=none 留空端口等人工判定",
            "6a（闸门 2）只在上行：批准后直接到 9；rework 回 4a 不在 DAG 里画环",
            "5b 判为非回归时跳过 6c，直接 7b 建单；8b 批准后到 9",
        ],
    }


#: 每个 mode 的「建议分支」：只在字段确实存在时才给（顶层 filter 掉，防止提示随契约漂移）
_BRANCH_HINTS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "triage.classify": (("path", "==", "internal"), ("path", "==", "external")),
    "reviewer.gate1": (("decision", "==", "internal"), ("decision", "==", "external")),
    "reviewer.gate2": (("verdict", "==", "approve"), ("verdict", "==", "rework")),
    "reviewer.gate3": (("verdict", "==", "approve"), ("verdict", "==", "needs_info")),
    "remediation.fix": (("fixed", "==", "true"),),
    "reproduction.verify": (("fix_verified", "==", "true"),),
    "reproduction.evidence": (("reproducible", "==", "yes"), ("reproducible", "==", "no")),
    "regression.check": (("is_regression", "==", "true"),),
    "regression.bisect": (("bisected", "==", "true"),),
    "ticketing.create": (("ticket_status", "==", "created"),),
}


def branch_hints(mode_key: str) -> list[dict]:
    """给画布分支下拉的建议项：字段不存在就丢弃，宁可少给也不给错的。"""
    outs = {f["name"] for f in fields_of(mode_key, "output")}
    return [
        {"field": f, "op": op, "value": v}
        for f, op, v in _BRANCH_HINTS.get(mode_key, ())
        if f in outs
    ]


# ------------------------------------------------------------------ 编排 palette（GET /api/workflows/modes）
def modes_payload() -> dict:
    items = []
    for spec in AGENT_SPECS:
        key = spec["key"]
        outs = fields_of(key, "output")
        items.append(
            {
                "mode_key": key,
                "agent": spec["agent"],
                "mode": spec["mode"],
                "name": spec["name"],
                "label": spec["label"],
                "role": spec["role"],
                "order": spec["order"],
                "icon": spec["icon"],
                "lane": spec["lane"],
                "summary": spec["summary"],
                "duties": spec["duties"],
                "output_fields": [
                    {
                        "name": f["name"],
                        "type": f["type"],
                        **({"enum": f["enum"]} if "enum" in f else {}),
                    }
                    for f in outs
                ],
                "branch_hints": branch_hints(key),
                "required_input": [f["name"] for f in fields_of(key, "input") if f["required"]],
            }
        )
    return {
        "version": _ledger_version(),
        "count": len(items),
        "items": items,
        "default_flow": default_flow(),
    }


# ------------------------------------------------------------------ 草稿校验
def _has_cycle(order: dict[str, list[str]]) -> list[str]:
    """DFS 三色标记，返回构成环的节点（前端用 Tarjan 判 SCC，语义一致：有环即 error）。"""
    state: dict[str, int] = {}
    stack: list[str] = []

    def walk(node: str) -> list[str]:
        state[node] = 1
        stack.append(node)
        for nxt in order.get(node, ()):
            if state.get(nxt) == 1:
                return stack[stack.index(nxt) :]
            if state.get(nxt, 0) == 0:
                found = walk(nxt)
                if found:
                    return found
        stack.pop()
        state[node] = 2
        return []

    for node in list(order):
        if state.get(node, 0) == 0:
            found = walk(node)
            if found:
                return found
    return []


def validate_draft(draft: Any) -> list[dict]:
    """服务端草稿校验：形状、引用完整性、分支唯一、有向环。与前端规则同语义，但不可绕过。"""
    if not isinstance(draft, dict):
        return [{"path": "$", "message": "草稿必须是 JSON 对象"}]
    nodes = draft.get("nodes")
    edges = draft.get("edges")
    if not isinstance(nodes, list) or not nodes:
        return [{"path": "$.nodes", "message": "至少要有 1 个节点"}]
    if not isinstance(edges, list):
        return [{"path": "$.edges", "message": "edges 必须是数组"}]

    errors: list[dict] = []
    by_id: dict[str, dict] = {}
    branch_owner: dict[tuple[str, str], str] = {}
    for idx, node in enumerate(nodes):
        if not isinstance(node, dict):
            errors.append({"path": f"$.nodes[{idx}]", "message": "节点必须是对象"})
            continue
        nid = node.get("id")
        mode = node.get("mode") or node.get("modeKey")
        if not isinstance(nid, str) or not nid:
            errors.append({"path": f"$.nodes[{idx}].id", "message": "节点缺少 id"})
            continue
        if nid in by_id:
            errors.append({"path": f"$.nodes[{idx}].id", "message": f"节点 id 重复：{nid}"})
            continue
        if mode not in SPEC_BY_KEY:
            errors.append({"path": f"$.nodes[{idx}].mode", "message": f"未知 mode：{mode}"})
            continue
        by_id[nid] = node
        branches = node.get("branches")
        if not isinstance(branches, list) or not branches:
            errors.append({"path": f"$.nodes[{idx}].branches", "message": "每个节点至少 1 个分支"})
            continue
        for bidx, branch in enumerate(branches):
            bid = branch.get("id") if isinstance(branch, dict) else None
            if not isinstance(bid, str) or not bid:
                errors.append(
                    {"path": f"$.nodes[{idx}].branches[{bidx}].id", "message": "分支缺少 id"}
                )
                continue
            if (nid, bid) in branch_owner:
                errors.append(
                    {"path": f"$.nodes[{idx}].branches[{bidx}]", "message": "分支 id 重复"}
                )
                continue
            branch_owner[(nid, bid)] = nid
            field = branch.get("field")
            if not branch.get("fallback") and field:
                outs = {f["name"] for f in fields_of(mode, "output")}
                if field not in outs:
                    errors.append(
                        {
                            "path": f"$.nodes[{idx}].branches[{bidx}].field",
                            "message": f"{mode} 没有输出字段 {field}，分支永远不会命中",
                        }
                    )

    used: dict[tuple[str, str], str] = {}
    order: dict[str, list[str]] = {}
    for idx, edge in enumerate(edges):
        if not isinstance(edge, dict):
            errors.append({"path": f"$.edges[{idx}]", "message": "连线必须是对象"})
            continue
        src, branch, dst = edge.get("from"), edge.get("branch"), edge.get("to")
        if src not in by_id or dst not in by_id:
            errors.append({"path": f"$.edges[{idx}]", "message": "连线两端必须在 nodes 里"})
            continue
        if (src, branch) not in branch_owner:
            errors.append({"path": f"$.edges[{idx}].branch", "message": f"{src} 没有分支 {branch}"})
            continue
        if (src, branch) in used:
            errors.append(
                {
                    "path": f"$.edges[{idx}]",
                    "message": f"{src}:{branch} 已有出线（一个分支只能接一条）",
                }
            )
            continue
        used[(src, branch)] = dst
        if edge.get("kind") == "jump":
            continue  # 回炉边不参与禁环：回炉本来就该指回更早的节点（编译层再查方向）
        order.setdefault(src, []).append(dst)

    cycle = _has_cycle(order)
    if cycle:
        errors.append(
            {"path": "$.edges", "message": f"存在有向环：{' → '.join([*cycle, cycle[0]])}"}
        )
    return errors


def normalize_draft(draft: dict, *, key: str, source: str) -> dict:
    """统一草稿形状：节点用 ``mode``，连线带 id，保留坐标与分支。"""
    nodes = draft.get("nodes") or []
    edges = draft.get("edges") or []
    normalized_nodes = []
    for node in nodes:
        normalized_nodes.append(
            {
                "id": node.get("id"),
                "mode": node.get("mode") or node.get("modeKey"),
                "x": node.get("x", 0),
                "y": node.get("y", 0),
                "branches": [
                    {
                        "id": b.get("id"),
                        "field": b.get("field", ""),
                        "op": b.get("op", "exists"),
                        "value": b.get("value", ""),
                        "fallback": bool(b.get("fallback")),
                        **({"set_status": b["set_status"]} if b.get("set_status") else {}),
                        **({"max_loops": b["max_loops"]} if b.get("max_loops") is not None else {}),
                    }
                    for b in (node.get("branches") or [])
                    if isinstance(b, dict)
                ],
            }
        )
    normalized_edges = [
        {
            "id": e.get("id") or f"e{i + 1}",
            "from": e.get("from"),
            "branch": e.get("branch"),
            "to": e.get("to"),
            **({"kind": e["kind"]} if e.get("kind") else {}),
        }
        for i, e in enumerate(edges)
        if isinstance(e, dict)
    ]
    return {
        "key": key,
        "title": draft.get("title") or f"{key} 草稿",
        "version": draft.get("version") or 1,
        "source": source,
        "nodes": normalized_nodes,
        "edges": normalized_edges,
    }
