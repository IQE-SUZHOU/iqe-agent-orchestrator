"""节点注册表：``data/schemas/nodes.json`` 的装载、校验与解释（doc 09 §3 / §5）。

编排层「什么节点、给什么输入、怎么裁决、往哪落库」从 Python 里搬进 JSON。
本模块只做三件事：

1. **装载**：读文件 → JSON Schema 校验 → 语义校验（``validate()``，P5 的 ``/validate`` 复用）；
2. **世代**：``current()`` 返回进程内当前快照，``swap()`` 原子替换（P4 的热更新就是换这一个指针，
   绝不重编译图、绝不重启进程）；
3. **解释**：``resolve_input`` / ``resolve_verb`` / ``artifact_enabled``，
   策略名与 provider 都是**枚举**，JSON 只能引用名字和参数（doc 09 §3.3）。

依赖保持干净：本文件属于共享层（agents 也有副本），只依赖标准库 + jsonschema + 相对 import，
数据库访问通过回调注入，不要在 common 里 import 编排层的 DB。
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Awaitable, Callable

from .config import cfg
from .contracts import contracts_doc, is_valid_mode

GEN_HEADER_HINT = "由 tools/gen_nodes_v1.py 生成"

#: provider / 策略 / writer 的合法取值，nodes.json 顶层白名单必须与之完全一致。
PROVIDERS = frozenset(
    {
        "const",
        "state",
        "observation",
        "latest_output",
        "db_evidence_count",
        "builtin_today",
    }
)
VERB_POLICIES = frozenset({"const", "field", "gate1_decision", "bool_map"})
# daily_report 已随 reporting.daily 下线（日报改由编排层 reporting.trigger_daily 自汇总落库）；
# graph._store_artifacts 里的分派分支暂留作死代码，节点侧不再允许声明这个 writer。
ARTIFACT_WRITERS = frozenset(
    {
        "review",
        "remediation",
        "verification",
        "regression",
        "ticket",
        "kb_write",
        "case_report",
    }
)

#: 回炉时要清空的 state 键（nodes.json 的 advance.invalidate_on_jump 只能是它的子集）。
INVALIDATABLE = frozenset({"outputs", "step_status", "completed", "attempts", "loops"})


class NodeRegistryError(ValueError):
    """nodes.json 不合法：装载失败时抛出，调用方必须保持旧快照继续服务。"""


@dataclass(frozen=True)
class Snapshot:
    """一个不可变的 nodes.json 世代（P4 的 case 级 pin 就是记住这个对象）。"""

    version: str
    sha: str
    doc: dict[str, Any]
    nodes: dict[str, dict[str, Any]]
    loaded_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    #: 这一代从哪儿来的：image / pg:<version> / file:<path>，给 /readyz 和排障看
    origin: str = "image"

    def node(self, stage: str, mode: str) -> dict[str, Any] | None:
        return self.nodes.get(f"{stage}.{mode}")

    def must_node(self, stage: str, mode: str) -> dict[str, Any]:
        node = self.node(stage, mode)
        if node is None:
            raise NodeRegistryError(f"nodes.json 里没有节点 {stage}.{mode}")
        return node

    @property
    def verbs(self) -> frozenset[str]:
        return frozenset(self.doc["verbs"])

    @property
    def jump_verbs(self) -> frozenset[str]:
        return frozenset(self.doc["jump_verbs"])

    @property
    def statuses(self) -> frozenset[str]:
        return frozenset(self.doc["statuses"])

    @property
    def terminal_statuses(self) -> frozenset[str]:
        return frozenset(self.doc["terminal_statuses"])

    @property
    def invalidate_on_jump(self) -> list[str]:
        # v1：全部节点的 advance 一致，取任一节点即可（生成器保证同值）
        for node in self.nodes.values():
            return list(node["advance"]["invalidate_on_jump"])
        return []


# ------------------------------------------------------------------ 路径与装载
def nodes_path() -> Path:
    return Path(cfg.schemas_dir) / "nodes.json"


def schema_path() -> Path:
    return Path(cfg.schemas_dir) / "nodes.schema.json"


def export_dir() -> Path:
    """热更新物化出来的运行时节点目录：``<PLANS_DIR>/nodes/``。

    为什么不写包内的 ``common/data/schemas/``：镜像里那是只读的，而且集群里各 Pod
    的 emptyDir 互不相通。真源是 PG 的 ``config_revisions``，这里只是**本进程**的
    读取路径（doc 09 §6.1：保持 contracts.py「读文件」的模型不变，改动面最小）。
    """
    return Path(cfg.plans_dir) / "nodes"


def validate(doc: dict[str, Any]) -> list[str]:
    """语义校验，返回问题列表（空 = 通过）。

    JSON Schema 管结构，这里管「引用是否指向真实存在的东西」：
    stage/mode 与契约一致、verb 值在词表内、provider 在实现白名单内、
    以及 topic/queue/URL 黑名单（黑名单正则来自编排层 plan.BANNED，由调用方注入则更好，
    这里内置同一份字面量以免 common 反向依赖编排层）。
    """
    problems: list[str] = []
    _schema_check(doc, problems)

    meta = doc.get("meta") or {}
    if not meta.get("version"):
        problems.append("meta.version 缺失")

    for name, allowed in (
        ("providers", PROVIDERS),
        ("verb_policies", VERB_POLICIES),
        ("artifact_writers", ARTIFACT_WRITERS),
    ):
        got = set(doc.get(name) or [])
        if got != allowed:
            problems.append(
                f"{name} 与实现不一致：文件 {sorted(got)}，实现 {sorted(allowed)}"
            )

    verbs = set(doc.get("verbs") or [])
    if not verbs:
        problems.append("verbs 为空")
    if not set(doc.get("jump_verbs") or []) <= verbs:
        problems.append("jump_verbs 含 verbs 之外的值")
    statuses = set(doc.get("statuses") or [])
    if not set(doc.get("terminal_statuses") or []) <= statuses:
        problems.append("terminal_statuses 含 statuses 之外的值")

    state_keys = set((doc.get("state") or {}).keys())
    authority: dict[str, list[str]] = {}
    for stage, decl in (contracts_doc().get("stages") or {}).items():
        authority[stage] = list(decl.get("modes") or [])

    nodes = doc.get("nodes") or {}
    if not nodes:
        problems.append("nodes 为空")
    for key, node in nodes.items():
        problems.extend(_check_node(key, node, verbs, statuses, state_keys, authority))
    return problems


def _schema_check(doc: dict[str, Any], problems: list[str]) -> None:
    import jsonschema

    path = schema_path()
    if not path.exists():
        problems.append(f"缺少 JSON Schema：{path}")
        return
    schema = json.loads(path.read_text(encoding="utf-8"))
    validator = jsonschema.Draft7Validator(schema)
    for err in sorted(validator.iter_errors(doc), key=lambda e: list(e.path)):
        where = "/".join(str(p) for p in err.path) or "<root>"
        problems.append(f"schema: {where}: {err.message}")


def _check_node(
    key: str,
    node: dict[str, Any],
    verbs: set[str],
    statuses: set[str],
    state_keys: set[str],
    authority: dict[str, list[str]],
) -> list[str]:
    out: list[str] = []
    stage, _, mode = key.partition(".")
    if node.get("stage") != stage or node.get("mode") != mode:
        out.append(f"{key}: stage/mode 与键名不一致")
    if stage not in authority:
        out.append(f"{key}: stage {stage!r} 不在契约里")
    elif mode not in authority[stage]:
        out.append(f"{key}: mode {mode!r} 不在契约 {stage}.modes 里")
    if not is_valid_mode(stage, mode):
        out.append(f"{key}: mode {mode!r} 不是 {stage} 的合法 mode")

    status = node.get("status_on_success")
    if status is not None and status not in statuses:
        out.append(f"{key}: status_on_success {status!r} 不在 statuses 里")

    contract = node.get("contract") or {}
    for which in ("input", "output"):
        ref = str(contract.get(which, ""))
        if not ref.startswith("stage-contracts#/"):
            out.append(f"{key}: contract.{which} 必须形如 stage-contracts#/<path>，实为 {ref!r}")
            continue
        if not _ref_exists(ref.split("#/", 1)[1]):
            out.append(f"{key}: contract.{which} 指向不存在的位置 {ref}")

    out.extend(f"{key}: {p}" for p in _check_input(node.get("input") or {}, state_keys))
    out.extend(
        f"{key}: {p}" for p in _check_verb(node.get("verb") or {}, verbs, is_override=False)
    )
    for art in node.get("artifacts") or []:
        writer = art.get("writer")
        if writer not in ARTIFACT_WRITERS:
            out.append(f"{key}: 未知 artifact writer {writer!r}")
        when = art.get("when")
        if when is not None and not when.get("field"):
            out.append(f"{key}: artifact {writer} 的 when 缺 field")
    adv = node.get("advance") or {}
    if not set(adv.get("invalidate_on_jump") or []) <= INVALIDATABLE:
        out.append(f"{key}: invalidate_on_jump 含不支持的键")
    for banned in _banned_hits({k: v for k, v in node.items() if k != "contract"}):
        out.append(f"{key}: 元数据含被禁字符串 {banned}")
    return out


def _ref_exists(ref_path: str) -> bool:
    cur: Any = contracts_doc()
    for part in ref_path.split("/"):
        if not isinstance(cur, dict) or part not in cur:
            return False
        cur = cur[part]
    return True


def _check_input(decl: dict[str, Any], state_keys: set[str]) -> list[str]:
    out: list[str] = []
    if decl.get("allow_extra"):
        out.append("input.allow_extra 目前必须为 false（编排层不猜字段）")
    for fname, ref in (decl.get("fields") or {}).items():
        out.extend(f"input.fields.{fname}: {p}" for p in _check_ref(ref, state_keys))
    return out


def _check_ref(ref: Any, state_keys: set[str]) -> list[str]:
    if not isinstance(ref, dict):
        return [f"绑定必须是对象，实为 {type(ref).__name__}"]
    src = ref.get("from")
    if src not in PROVIDERS:
        return [f"未知 provider {src!r}"]
    out: list[str] = []
    if src in ("state", "observation") and not ref.get("key"):
        out.append(f"{src} 需要 key")
    if src == "state" and ref.get("key") and ref["key"] not in state_keys:
        out.append(f"state 键 {ref['key']!r} 不在 state 段里")
    if src == "latest_output" and not ref.get("stage"):
        out.append("latest_output 需要 stage")
    if "fallback" in ref:
        out.extend(f"fallback: {p}" for p in _check_ref(ref["fallback"], state_keys))
    if "op" in ref and ref["op"] not in ("add", "add_clamp"):
        out.append(f"未知 op {ref['op']!r}")
    if ref.get("op") == "add_clamp" and "add" not in ref:
        out.append("add_clamp 需要 add")
    return out


def _check_verb(spec: dict[str, Any], verbs: set[str], *, is_override: bool) -> list[str]:
    out: list[str] = []
    policy = spec.get("policy")
    if policy not in VERB_POLICIES:
        return [f"未知 verb 策略 {policy!r}"]
    if policy == "const":
        value = spec.get("value", spec.get("default"))
        if value is None:
            out.append("const 策略需要 value")
        elif value not in verbs:
            out.append(f"const 值 {value!r} 不在 verbs 里")
    else:
        source = spec.get("source") or ""
        if not source.startswith("output."):
            out.append(f"{policy} 策略的 source 必须形如 output.<field>，实为 {source!r}")
        if policy == "bool_map":
            m = spec.get("map") or {}
            if not m.get("true") or not m.get("false"):
                out.append("bool_map 需要 map.true / map.false")
            for v in m.values():
                if v not in verbs:
                    out.append(f"bool_map 值 {v!r} 不在 verbs 里")
        elif spec.get("default") and spec["default"] not in verbs:
            out.append(f"默认值 {spec['default']!r} 不在 verbs 里")
    if is_override and not spec.get("when"):
        out.append("override 需要 when")
    for ov in spec.get("overrides") or []:
        out.extend(_check_verb(ov, verbs, is_override=True))
    return out


_BANNED = (
    "ci.cmd.",
    "ci.result.",
    "ci.event.",
    "q.agent.",
    # 拆分后新增：回程队列也是队列，节点定义里出现任何队列名都是越界
    # （队列归 bus-queues.json 管，节点只说「找哪个 mode 做什么事」）。
    "q.reply.",
    "q.orch.",
    "amqp://",
    "http://",
    "https://",
    "localhost",
    "127.0.0.1",
    "exchange",
)


def _banned_hits(node: Any) -> list[str]:
    hits: list[str] = []

    def walk(cur: Any) -> None:
        if isinstance(cur, dict):
            for v in cur.values():
                walk(v)
        elif isinstance(cur, list):
            for v in cur:
                walk(v)
        elif isinstance(cur, str):
            for token in _BANNED:
                if token in cur:
                    hits.append(f"{token!r} 出现在字符串 {cur!r}")

    walk(node)
    return hits


def doc_sha(doc: dict[str, Any]) -> str:
    """内容指纹：``meta`` 之外全部参与计算。

    版本号自己不能影响自己的指纹，否则「重新生成」永远算出 diff。
    ``tools/gen_nodes_v1.py`` 用的是同一个函数，别另写一份。
    """
    body = {k: v for k, v in doc.items() if k != "meta"}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def next_version(old_version: str | None, old_sha: str | None, new_sha: str) -> str:
    """版本号规则（生成与发布共用）：内容没变沿用旧号，变了就「当天递增序号」。

    故意不带 generated_at 之类的时刻：那会让内容没变的重新生成也产生 diff。
    """
    today = date.today().isoformat()
    if old_sha and old_sha == new_sha and old_version:
        return old_version
    m = re.match(r"^(\d{4}-\d{2}-\d{2})\.(\d+)$", old_version or "")
    if m and m.group(1) == today:
        return f"{today}.{int(m.group(2)) + 1}"
    return f"{today}.1"


def snapshot_from_doc(doc: dict[str, Any], *, origin: str = "image") -> Snapshot:
    """校验一份内存文档并做成快照；不合法抛 NodeRegistryError（旧世代继续服务）。"""
    problems = validate(doc)
    if problems:
        raise NodeRegistryError(
            f"节点配置校验未通过（{len(problems)} 条）：\n  - " + "\n  - ".join(problems[:20])
        )
    meta = doc.get("meta") or {}
    return Snapshot(
        version=str(meta.get("version") or ""),
        sha=str(meta.get("sha") or "") or doc_sha(doc),
        doc=doc,
        nodes=copy.deepcopy(doc["nodes"]),
        origin=origin,
    )


def load(path: Path | None = None) -> Snapshot:
    """读一份 nodes.json 并校验；不合法抛 NodeRegistryError（旧快照继续服务）。"""
    p = Path(path) if path else nodes_path()
    if not p.exists():
        raise NodeRegistryError(f"找不到节点注册表：{p}")
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:  # 半截文件也要给出可诊断的信息
        raise NodeRegistryError(f"{p} 不是合法 JSON：{exc}") from exc
    return snapshot_from_doc(doc, origin=f"file:{p}")


# ------------------------------------------------------------------ 世代指针
_current: Snapshot | None = None
# RLock：current() 会在持锁状态下调 swap()（首次装载），普通 Lock 会自锁死。
_lock = threading.RLock()
#: 最近换上的世代（含当前）。在飞 case 钉在旧版本上，没有这份历史它们下一步
#: 就找不到自己那一份节点表（doc 09 §5.2 的 case 级 pin）。
_history: deque[Snapshot] = deque(maxlen=10)


def current() -> Snapshot:
    """进程当前使用的快照；首次调用时从磁盘装载。"""
    global _current
    snap = _current
    if snap is None:
        with _lock:
            # 首次装载也要进历史，否则旧 pin 无处可查
            snap = _current if _current is not None else swap(load())
    return snap


def swap(snap: Snapshot) -> Snapshot:
    """原子换世代：单个名字赋值，Python 层面无锁窗口。

    换下来的旧世代进 `_history`，这是「改文件不影响在飞 case」能成立的前提。
    """
    global _current
    _current = snap
    with _lock:
        if not any(s.version == snap.version and s.sha == snap.sha for s in _history):
            _history.append(snap)
    return snap


def history() -> list[Snapshot]:
    """最近换上的世代，新 → 旧。"""
    with _lock:
        return list(reversed(_history))


def by_version(version: str | None) -> Snapshot | None:
    """按版本号找回世代：当前 → 内存历史 → 导出目录里的 ``<version>.json``。

    第三条路覆盖「进程重启后在飞 case 带着旧 pin 回来」这种少见情况；
    都找不到就返回 None，由调用方决定回落策略（graph 回落到 current 并计数）。
    """
    if not version:
        return None
    snap = _current
    if snap is not None and snap.version == version:
        return snap
    with _lock:
        for s in reversed(_history):
            if s.version == version:
                return s
    path = export_dir() / f"{version}.json"
    if path.exists():
        try:
            return load(path)
        except NodeRegistryError:
            return None
    return None


def reload(path: Path | None = None) -> Snapshot:
    """重新装载并换世代；失败保持旧快照（抛错给调用方）。"""
    snap = load(path)
    return swap(snap)


def set_current_for_test(snap: Snapshot | None) -> None:
    """测试专用：直接塞快照，或传 None 复位成未装载（连历史一起清）。"""
    global _current
    _current = snap
    with _lock:
        _history.clear()
        if snap is not None:
            _history.append(snap)


# ------------------------------------------------------------------ 解释器
@dataclass
class ResolveContext:
    """provider 求值需要的东西，全部由调用方注入（graph 传自己的 _latest / db）。"""

    state: dict[str, Any]
    latest: Callable[[str, str | None], dict[str, Any]]
    evidence_count: Callable[[], Awaitable[int]] | None = None
    today: Callable[[], str] = lambda: datetime.now(UTC).strftime("%Y-%m-%d")

    @property
    def observation(self) -> dict[str, Any]:
        return self.state.get("payload") or {}


def _truthy(value: Any) -> bool:
    """``or`` 语义的统一入口（doc 09 §3.2：or_default / fallback 都按 falsy 判定）。"""
    return bool(value)


def _pick(container: dict[str, Any], ref: dict[str, Any], ctx: ResolveContext) -> Any:
    """从容器里取一个字段，把三种兜底语义分清楚（这是等价性的关键）。

    - 键**缺失**：先 ``or_default``，再 ``fallback``，再 ``default``，都没有就是 None。
      （对应 ``obs.get("context") or {}``：容器里压根没这个键时也要 ``{}``。）
    - 键存在但值 **falsy**：走 ``or_default`` / ``fallback``（对应 ``x or y``）。
    - 键存在但值 falsy 而声明里只有 ``default``：**不兜底**，原样给出
      （对应 ``obs.get("source", "mock")``：观测里显式写了 null，就该是 null）。
    """
    key = ref["key"]
    if key not in container:
        if "or_default" in ref:
            return copy.deepcopy(ref["or_default"])
        if "fallback" in ref:
            return resolve_value(ref["fallback"], ctx)
        return copy.deepcopy(ref.get("default"))
    value = container[key]
    if not _truthy(value):
        if "or_default" in ref:
            return copy.deepcopy(ref["or_default"])
        if "fallback" in ref:
            return resolve_value(ref["fallback"], ctx)
    return value


def resolve_value(ref: dict[str, Any], ctx: ResolveContext) -> Any:
    """求一个 provider 引用的值（同步部分；db_evidence_count 见 resolve_input）。"""
    src = ref["from"]
    if src == "const":
        return ref.get("value")
    if src == "builtin_today":
        return ctx.today()
    if src == "state":
        key = ref["key"]
        value = (
            ctx.state[key]
            if ref.get("required")
            else ctx.state.get(key, ref.get("default"))
        )
        op = ref.get("op")
        if op in ("add", "add_clamp"):
            value = int(value or 0) + int(ref.get("add", 0))
            if op == "add_clamp" and "max" in ref:
                value = min(int(value), int(ref["max"]))
        return value
    if src == "observation":
        return _pick(ctx.observation, ref, ctx)
    if src == "latest_output":
        blob = ctx.latest(ref["stage"], ref.get("mode")) or {}
        if "key" not in ref:
            return blob
        return _pick(blob, ref, ctx)
    if src == "db_evidence_count":
        raise NodeRegistryError("db_evidence_count 需要异步求值，请用 resolve_input")
    raise NodeRegistryError(f"未知 provider {src!r}")


async def resolve_input(node: dict[str, Any], ctx: ResolveContext) -> dict[str, Any]:
    """按节点声明拼出 Agent 的 input（等价于今天的 graph._build_input）。"""
    out: dict[str, Any] = {}
    for name, ref in (node.get("input") or {}).get("fields", {}).items():
        if ref["from"] == "db_evidence_count":
            if ctx.evidence_count is None:
                raise NodeRegistryError("节点需要 db_evidence_count，但上下文没注入 evidence_count")
            out[name] = await ctx.evidence_count()
        else:
            out[name] = resolve_value(ref, ctx)
    return out


def resolve_verb(node: dict[str, Any], output: dict[str, Any]) -> str:
    """把 step 出参折成一个路由动词（等价于今天的 graph._verb_for）。"""
    spec = node.get("verb") or {"policy": "const", "value": "done"}
    for override in spec.get("overrides") or []:
        if _when_matches(override.get("when") or {}, output, spec):
            spec = override
            break
    return _verb_value(spec, output)


def _when_matches(when: dict[str, Any], output: dict[str, Any], spec: dict[str, Any]) -> bool:
    """when 比较的是「按当前策略 default 兜底后的字符串值」。

    与今天的代码一致：``verdict = str(output.get("verdict") or "approve")`` 之后再比
    ``verdict == "approve"`` —— 出参没带 verdict 时也算 approve。
    """
    fallback = spec.get("default")
    for key, expected in when.items():
        raw = output.get(key)
        value = str(fallback if not _truthy(raw) and fallback is not None else raw)
        if value != str(expected):
            return False
    return True


def _verb_value(spec: dict[str, Any], output: dict[str, Any]) -> str:
    policy = spec.get("policy")
    if policy == "const":
        return str(spec.get("value", spec.get("default")))
    field_name = str(spec.get("source", "")).split(".", 1)[-1]
    if policy in ("field", "gate1_decision"):
        return str(output.get(field_name) or spec.get("default"))
    if policy == "bool_map":
        mapping = spec.get("map") or {}
        return str(mapping.get("true" if _truthy(output.get(field_name)) else "false"))
    raise NodeRegistryError(f"未知 verb 策略 {policy!r}")


def artifact_enabled(artifact: dict[str, Any], output: dict[str, Any]) -> bool:
    """极简条件：``{"field": "ticket_status", "present": true}``，不是表达式引擎。"""
    when = artifact.get("when")
    if not when:
        return True
    value = output.get(when["field"])
    if "present" in when:
        return _truthy(value) is bool(when["present"])
    if "equals" in when:
        return value == when["equals"]
    return _truthy(value)


def enabled_artifacts(node: dict[str, Any], output: dict[str, Any]) -> list[dict[str, Any]]:
    return [a for a in node.get("artifacts") or [] if artifact_enabled(a, output)]


def resolve_artifact_arg(arg: Any, node: dict[str, Any], ctx: ResolveContext) -> Any:
    """artifact 参数：``"node.mode"`` 取节点字段，``{"from": ...}`` 走 provider。"""
    if isinstance(arg, str) and arg.startswith("node."):
        return node.get(arg[len("node.") :])
    if isinstance(arg, dict) and "from" in arg:
        return resolve_value(arg, ctx)
    return arg
