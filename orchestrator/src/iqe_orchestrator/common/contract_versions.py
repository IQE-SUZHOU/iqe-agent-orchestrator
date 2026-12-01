"""契约版本账本：时间戳版本号、字段快照、变更分级与 workflow pin（doc 10 §2）。

为什么要有这一层：``stage-contracts.json`` 是 input/output 的唯一权威，但它是**活文件**——
agent 侧删掉一个路由字段，编排层的条件就永远不命中，而两侧的校验都只是软告警，
现场表现是 ``route_unmatched`` 或静默走错分支，看不出是「契约漂移」。

本模块给每个 ``(stage, mode)`` 记一条版本：
- 版本号由系统生成，默认 UTC 时间戳 ``YYYY.MM.DD.HHMMSS``（字典序 = 时间序，人眼可读）；
- 指纹只看**有效字段契约**（类型 / 枚举 / nullable / required），改 description 不算新版本；
- 变更分级只有两档：``breaking``（删字段、改类型、收窄枚举、新增必填）与 ``compatible``；
- 账本落在 ``data/schemas/contract-versions.json``，随镜像走，不进 DB：
  一次提交里既有契约 diff 也有账本 diff，code review 看得见改了什么、谁改的、为什么改。

运行期口径（本轮实现，见 doc 10 §4.3）：
- pin 与当前内容一致 → 放行；
- 版本落后但只有 compatible 变更（MINOR 落后）→ **只告警**，继续跑；
- 出现 breaking 变更 / pin 的版本已查不到 → ``output_contract_drift`` 阻断当步，不回落 default。

本模块属于共享层：改完必须 ``make sync-common``。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import cfg
from .contracts import validate_stage_contract

#: 账本文件名（与 ``stage-contracts.json`` 同目录，一起进镜像与 sync-common）。
LEDGER_NAME = "contract-versions.json"
LEDGER_SCHEMA = "contract-versions/v1"

#: 版本号：UTC 时间戳到秒。固定 6 段，字典序即时间序。
VERSION_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}\.\d{6}$")
#: 指纹：sha256 前 12 位十六进制，够短能写进 YAML，也够长不撞。
DIGEST_RE = re.compile(r"^[0-9a-f]{12}$")
VERSION_FMT = "%Y.%m.%d.%H%M%S"

LEVEL_INITIAL = "initial"
LEVEL_COMPATIBLE = "compatible"
LEVEL_BREAKING = "breaking"

#: 变更说明的最短长度：一句话起步，禁止 "fix"/"update" 这类占位。
MIN_NOTE_CHARS = 4

#: pin 校验结论。
PIN_OK = "ok"
PIN_UNPINNED = "unpinned"
PIN_UNVERSIONED = "unversioned"
PIN_MINOR_BEHIND = "minor_behind"
PIN_DRIFT = "drift"


# ------------------------------------------------------------------ 版本号与指纹
def now_version(floor: str | None = None) -> str:
    """生成版本号；``floor`` 是账本里已有的最大版本，保证严格递增（同秒也不会撞）。"""
    cur = datetime.now(UTC).strftime(VERSION_FMT)
    # 按「秒级字符串」比较，不能拿带小数秒的 datetime 比 —— 同秒内 now > floor 但格式化后相等
    if floor and VERSION_RE.match(floor) and cur <= floor:
        cur = (datetime.strptime(floor, VERSION_FMT) + timedelta(seconds=1)).strftime(VERSION_FMT)
    return cur


def now_stamp() -> str:
    """账本里的 ``at``（ISO8601，毫秒），与 envelope.now_iso 同格式。"""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def digest(obj: Any) -> str:
    """规范化指纹：键排序、紧凑分隔、非 ASCII 保留（中文枚举值也稳定）。"""
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _deref(node: dict, defs: dict, depth: int = 0) -> dict:
    """把 ``$ref`` 展开成实体定义（``path`` / ``reproducible`` 是 $ref）。"""
    while isinstance(node, dict) and "$ref" in node and depth < 8:
        node = defs.get(str(node["$ref"]).rsplit("/", 1)[-1]) or {}
        depth += 1
    return node if isinstance(node, dict) else {}


def _spec(node: dict, defs: dict) -> dict:
    """单个字段的「会影响路由判定」的那部分定义。"""
    node = _deref(node, defs)
    out: dict[str, Any] = {}
    typ = node.get("type")
    if typ is not None:
        out["type"] = typ
        if isinstance(typ, list) and "null" in typ:
            out["nullable"] = True
    if node.get("nullable") is True:
        out["nullable"] = True
    if "enum" in node:
        out["enum"] = list(node["enum"])
    if "const" in node:
        out["const"] = node["const"]
    if isinstance(node.get("items"), dict):
        out["items"] = _spec(node["items"], defs)
    return out


def field_map(
    stage: str, mode: str | None = None, which: str = "output", doc: dict | None = None
) -> dict:
    """某 mode 某个方向的**有效字段契约**：``{fields: {名: 定义}, required: [...]}``。

    口径与执行期校验一致（``validate_stage_contract``）：input 的业务字段在
    ``properties.input`` 里，output 在顶层。
    """
    schema = validate_stage_contract(stage, which, mode, doc=doc)
    defs = schema.get("$defs") or {}
    body = (schema.get("properties") or {}).get("input") if which == "input" else schema
    body = body or {}
    props = body.get("properties") or {}
    fields = {
        name: _spec(sch, defs) for name, sch in sorted(props.items()) if isinstance(sch, dict)
    }
    required = [r for r in (body.get("required") or []) if r in fields]
    return {"fields": fields, "required": required}


def mode_spec(stage: str, mode: str, doc: dict | None = None) -> dict:
    """一个 mode 的整体快照：input 与 output 两个方向。"""
    return {
        "input": field_map(stage, mode, "input", doc=doc),
        "output": field_map(stage, mode, "output", doc=doc),
    }


def spec_digest(spec: dict) -> str:
    return digest(spec)


# ------------------------------------------------------------------ 变更分级
def _classify_fields(prev: dict, cur: dict, which: str) -> list[dict]:
    changes: list[dict] = []
    pf, cf = prev.get("fields") or {}, cur.get("fields") or {}
    preq, creq = set(prev.get("required") or []), set(cur.get("required") or [])

    for name in sorted(pf):
        if name not in cf:
            changes.append(
                {
                    "field": f"{which}.{name}",
                    "kind": "field_removed",
                    "level": LEVEL_BREAKING,
                    "detail": "字段被删除：引用它的路由条件会永远不命中",
                }
            )
            continue
        a, b = pf[name], cf[name]
        if a.get("type") != b.get("type"):
            changes.append(
                {
                    "field": f"{which}.{name}",
                    "kind": "type_changed",
                    "level": LEVEL_BREAKING,
                    "detail": f"类型 {a.get('type')} -> {b.get('type')}",
                }
            )
        if a.get("nullable") and not b.get("nullable"):
            changes.append(
                {
                    "field": f"{which}.{name}",
                    "kind": "nullable_tightened",
                    "level": LEVEL_BREAKING,
                    "detail": "可空 -> 不可空",
                }
            )
        old_enum, new_enum = a.get("enum"), b.get("enum")
        if old_enum is not None:
            lost = [v for v in old_enum if new_enum is None or v not in new_enum]
            gained = [v for v in (new_enum or []) if v not in old_enum]
            if lost:
                changes.append(
                    {
                        "field": f"{which}.{name}",
                        "kind": "enum_narrowed",
                        "level": LEVEL_BREAKING,
                        "detail": f"枚举收窄，丢失 {lost}",
                    }
                )
            elif gained:
                changes.append(
                    {
                        "field": f"{which}.{name}",
                        "kind": "enum_widened",
                        "level": LEVEL_COMPATIBLE,
                        "detail": f"枚举新增 {gained}",
                    }
                )

    for name in sorted(set(cf) - set(pf)):
        level = LEVEL_BREAKING if name in creq else LEVEL_COMPATIBLE
        changes.append(
            {
                "field": f"{which}.{name}",
                "kind": "field_added",
                "level": level,
                "detail": (
                    "新增必填字段（老调用方会缺）" if level == LEVEL_BREAKING else "新增可选字段"
                ),
            }
        )
    for name in sorted(preq - creq):
        changes.append(
            {
                "field": f"{which}.{name}",
                "kind": "required_relaxed",
                "level": LEVEL_COMPATIBLE,
                "detail": "必填放宽为可选",
            }
        )
    return changes


def classify(prev: dict, cur: dict) -> tuple[str, list[dict]]:
    """对比两份 mode 快照，返回 (``breaking``|``compatible``, 变更清单)。"""
    changes: list[dict] = []
    for which in ("input", "output"):
        changes += _classify_fields(prev.get(which) or {}, cur.get(which) or {}, which)
    level = (
        LEVEL_BREAKING if any(c["level"] == LEVEL_BREAKING for c in changes) else LEVEL_COMPATIBLE
    )
    return level, changes


# ------------------------------------------------------------------ 账本读写
def ledger_path(schemas_dir: str | Path | None = None) -> Path:
    return Path(schemas_dir or cfg.schemas_dir) / LEDGER_NAME


@lru_cache(maxsize=8)
def _load(path: str, mtime_ns: int, size: int) -> dict:
    """缓存 key 带 mtime/size：账本被覆盖后下一次读取即生效（与 contracts 同一套热更新地基）。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_ledger(schemas_dir: str | Path | None = None) -> dict:
    """读账本；不存在时返回空账本（首次 stamp 之前的正常状态）。"""
    path = ledger_path(schemas_dir)
    if not path.exists():
        return {"schema": LEDGER_SCHEMA, "modes": {}}
    st = path.stat()
    return _load(str(path), st.st_mtime_ns, st.st_size)


def mode_entry(stage: str, mode: str, schemas_dir: str | Path | None = None) -> dict | None:
    return ((load_ledger(schemas_dir).get("modes") or {}).get(f"{stage}.{mode}")) or None


def _snapshot(entry: dict, version: str) -> dict | None:
    """按版本号在「当前 + 历史」里找快照；找不到返回 None（pin 指向了已裁掉的版本）。"""
    if entry.get("version") == version:
        return entry
    for item in entry.get("history") or []:
        if item.get("version") == version:
            return item
    return None


# ------------------------------------------------------------------ 发布（stamp）
def plan_stamp(
    doc: dict,
    previous: dict | None,
    *,
    note: str,
    actor: str = "cli",
    at: str | None = None,
) -> tuple[dict, list[dict]]:
    """按「当前契约文档」算出新账本；返回 ``(账本, 变更清单)``。

    只有**有效字段契约真的变了**的 mode 才发新版本（改 description 不算）。
    一次发布里所有变更的 mode 共用一个版本号 —— 读起来就是「这次发布了哪一版」。
    """
    note = (note or "").strip()
    if len(note) < MIN_NOTE_CHARS:
        raise ValueError(f"契约版本必须填写变更说明（至少 {MIN_NOTE_CHARS} 个字，本次: {note!r}）")

    prev_modes: dict = dict((previous or {}).get("modes") or {})
    stamp_at = at or now_stamp()
    floor = max((str(m.get("version") or "") for m in prev_modes.values()), default="")
    version = now_version(floor or None)

    modes: dict[str, dict] = {}
    report: list[dict] = []
    for stage, by_mode in sorted((doc.get("modes_detail") or {}).items()):
        for mode in sorted(by_mode):
            key = f"{stage}.{mode}"
            spec = mode_spec(stage, mode, doc=doc)
            new_digest = spec_digest(spec)
            old = prev_modes.get(key)
            if old and old.get("digest") == new_digest:
                modes[key] = old  # 内容没变，版本原地不动
                continue
            if old is None:
                level, changes = LEVEL_INITIAL, []
            else:
                level, changes = classify(old.get("spec") or {}, spec)
            entry = {
                "version": version,
                "digest": new_digest,
                "level": level,
                "note": note,
                "actor": actor,
                "at": stamp_at,
                "spec": spec,
                "history": list((old or {}).get("history") or []),
            }
            if old:
                entry["history"] = [_strip_history(old), *entry["history"]]
            modes[key] = entry
            report.append(
                {"mode": key, "version": entry["version"], "level": level, "changes": changes}
            )

    ledger = {
        "schema": LEDGER_SCHEMA,
        "generated_by": "tools/stamp_contracts.py",
        "policy": {
            "version": "utc-timestamp",
            "note_required": True,
            "pin": "full-version",
            "behind": "warn-if-compatible",
        },
        "updated_at": stamp_at,
        "modes": modes,
    }
    return ledger, report


def _strip_history(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if k != "history"}


def write_ledger(ledger: dict, schemas_dir: str | Path | None = None) -> Path:
    path = ledger_path(schemas_dir)
    path.write_text(json.dumps(ledger, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    _load.cache_clear()
    return path


# ------------------------------------------------------------------ pin
def pin_for(stage: str, mode: str, schemas_dir: str | Path | None = None) -> dict | None:
    """编译期取 pin（推荐钉完整版本 = ``version`` + 内容指纹 ``digest``）。"""
    entry = mode_entry(stage, mode, schemas_dir)
    if not entry:
        return None
    return {"version": entry["version"], "digest": entry["digest"]}


def pin_plan(plan_dict: dict, schemas_dir: str | Path | None = None) -> tuple[dict, list[str]]:
    """给计划里每一步钉上当前契约版本；返回 ``(新计划, 未记账的 mode 列表)``。"""
    out = json.loads(json.dumps(plan_dict))
    missing: list[str] = []
    for step in out.get("steps") or []:
        pin = pin_for(step["stage"], step["mode"], schemas_dir)
        if pin is None:
            missing.append(f"{step['stage']}.{step['mode']}")
            continue
        step["contract_pin"] = pin
    return out, missing


#: JSON Schema type -> 运行时类型判定。``number`` 不吃 bool（Python 里 bool 是 int 子类）。
_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def _type_ok(spec: dict, value: Any) -> bool:
    types = spec.get("type")
    if isinstance(types, str):
        types = [types]
    if not types:
        return True
    return any(_TYPE_CHECKS.get(str(t), lambda _v: True)(value) for t in types)


def check_output(
    pin: dict | None,
    stage: str,
    mode: str,
    output: dict,
    schemas_dir: str | Path | None = None,
) -> list[dict]:
    """按 pin 时的字段定义校验**这次出参**；返回违约清单（空 = 通过）。

    这是「agent 删字段 / 改类型 / 返回越界枚举」的正面拦截：契约文件没变，
    但 agent 侧实现漂了，路由照样会失效 —— 只有对着 pin 的快照查才能发现。
    只查 pin 时已声明的字段：agent 新增字段一律不拦。
    """
    if not pin:
        return []
    current = mode_entry(stage, mode, schemas_dir)
    snap = _snapshot(current, str(pin.get("version") or "")) if current else None
    if snap is None:
        return []  # 版本查不到由 check_pin 报 drift，这里不重复
    spec = (snap.get("spec") or {}).get("output") or {}
    fields = spec.get("fields") or {}
    required = set(spec.get("required") or [])

    bad: list[dict] = []
    for name, fspec in fields.items():
        if name not in output:
            if name in required:
                bad.append(
                    {"field": name, "kind": "missing", "detail": "pin 时是必填字段，本次出参没有"}
                )
            continue
        value = output[name]
        if value is None:
            if not fspec.get("nullable"):
                bad.append({"field": name, "kind": "null", "detail": "pin 时不可空，本次为 null"})
            continue
        if not _type_ok(fspec, value):
            bad.append(
                {
                    "field": name,
                    "kind": "type",
                    "detail": f"pin 时类型 {fspec.get('type')}，实际 {type(value).__name__}",
                }
            )
            continue
        enum = fspec.get("enum")
        if enum is not None and value not in enum:
            bad.append(
                {"field": name, "kind": "enum", "detail": f"{value!r} 不在 pin 时的枚举 {enum}"}
            )
    return bad


def check_pin(
    pin: dict | None,
    stage: str,
    mode: str,
    schemas_dir: str | Path | None = None,
) -> dict:
    """运行期判定：``ok`` / ``minor_behind``（只告警） / ``drift``（阻断） / ``unpinned``。

    判定顺序是「先比内容、再比版本」：版本号变了但有效字段没变，仍然放行。
    """
    current = mode_entry(stage, mode, schemas_dir)
    key = f"{stage}.{mode}"
    if not pin:
        return {"status": PIN_UNPINNED, "mode": key, "version": (current or {}).get("version")}
    if not current:
        return {"status": PIN_UNVERSIONED, "mode": key, "pinned": pin.get("version")}

    pinned_version = str(pin.get("version") or "")
    pinned_digest = str(pin.get("digest") or "")
    if pinned_version == current.get("version") or (
        pinned_digest and pinned_digest == current.get("digest")
    ):
        return {"status": PIN_OK, "mode": key, "version": current.get("version")}

    snap = _snapshot(current, pinned_version)
    if snap is None:
        return {
            "status": PIN_DRIFT,
            "mode": key,
            "pinned": pinned_version,
            "version": current.get("version"),
            "reason": "pinned_version_unknown",
            "changes": [],
            "detail": f"pin 的版本 {pinned_version or '(空)'} 不在账本里，无法判断兼容性（fail-closed）",
        }

    level, changes = classify(snap.get("spec") or {}, current.get("spec") or {})
    if level == LEVEL_BREAKING:
        broken = [c for c in changes if c["level"] == LEVEL_BREAKING]
        detail = "；".join(f"{c['field']} {c['kind']}: {c['detail']}" for c in broken[:4])
        return {
            "status": PIN_DRIFT,
            "mode": key,
            "pinned": pinned_version,
            "version": current.get("version"),
            "reason": "breaking_change",
            "changes": changes,
            "detail": detail[:400],
        }
    return {
        "status": PIN_MINOR_BEHIND,
        "mode": key,
        "pinned": pinned_version,
        "version": current.get("version"),
        "changes": changes,
        "detail": "；".join(f"{c['field']} {c['kind']}" for c in changes[:4])[:400],
    }
