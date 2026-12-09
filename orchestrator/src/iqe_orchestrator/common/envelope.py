"""消息信封：所有跨单元通信的唯一载体（契约见 schemas/envelope.schema.json）。

约定：
- msg_type: command（编排层→Agent） | result（Agent→编排层） | event（可观测事件）
- idempotency_key = `<task_id 或 run_id>:<step_id>:<attempt>`，全链路唯一
- correlation_id = task_id（task 类消息）或 run_id（扫描/日报类消息）
- 任务标识只有一把尺：task_id。monitor 下发带的是触发 id（task_<ts32>_<rand16>，不占 tasks 行）；
  task 类消息带三段式 task id（见 common/ids.py）。回执按命令原样回带 task_id，缺了进死信。
"""

from __future__ import annotations

import json
import random
import re
import time
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema
from ulid import ULID

from .config import cfg

_SCHEMA_RE = re.compile(r"^[A-Za-z0-9_.-]+\.json$")


def ulid() -> str:
    return str(ULID())


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


# --------------------------------------------------------------------------- schema
@lru_cache(maxsize=8)
def load_schema(filename: str) -> dict:
    if not _SCHEMA_RE.match(filename):
        raise ValueError(f"非法 schema 文件名: {filename}")
    path = Path(cfg.schemas_dir) / filename
    if not path.exists():
        raise FileNotFoundError(f"schema 不存在: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def validate(instance: dict, filename: str = "envelope.schema.json") -> None:
    """校验失败抛 ValueError（调用方决定是否 nack）。"""
    try:
        jsonschema.validate(instance=instance, schema=load_schema(filename))
    except jsonschema.ValidationError as exc:
        raise ValueError(f"{filename}: {exc.message} @ {'/'.join(map(str, exc.path))}") from exc


def has_task_ref(env: dict) -> bool:
    """消息是否携带任务标识 ``task_id``（唯一口径，不再二选一）。

    这是与 Agent 约定死的追踪下限：命令构造期缺了就拒绝投递；消费侧收到了就判非法，
    nack 进死信（编排层收 result、Agent 收 command 两侧同一口径）。
    """
    return bool(str(env.get("task_id") or "").strip())


def dump(env: dict) -> bytes:
    return json.dumps(env, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def load(body: bytes | str) -> dict:
    raw = json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body)
    validate(raw, "envelope.schema.json")
    return raw


# --------------------------------------------------------------------------- 构造
def _is_wire_input_part(input_part: object) -> bool:
    return isinstance(input_part, dict) and ("orchestrator" in input_part or "agent" in input_part)


def wrap_input(
    business: dict | None,
    *,
    task_id: str | None,
    run_id: str | None,
    step_id: str | None,
    attempt: int | None,
    scenario_hint: str | None = None,
) -> dict:
    """把扁平业务 input 包成 v3 wire 两段式（下发方向的唯一包装点，make_command 内调用）。

    边界归一化约定（.plans 方案 §6.2）：两段式只存在于 MQ 消息上；
    agent 消费侧拆包后，handler 与台账看到的仍是扁平业务字段。
    """
    return {
        "orchestrator": {
            "task_id": task_id,
            "run_id": run_id,
            "step_id": step_id,
            "attempt": attempt,
            "scenario_hint": scenario_hint,
        },
        "agent": dict(business or {}),
    }


def unwrap_input(input_part: object) -> tuple[dict, dict | None]:
    """拆下发 wire input，返回 ``(业务区, orchestrator 区或 None)``。

    兼容口径：不含 orchestrator/agent 任一区的 input 视为**旧形状**（切换窗口的在途消息），
    整包当业务区返回，orchestrator 为 None——消费侧据此走宽松路径并计数。
    """
    if not isinstance(input_part, dict):
        return {}, None
    if not _is_wire_input_part(input_part):
        return dict(input_part), None
    agent = input_part.get("agent")
    orch = input_part.get("orchestrator")
    business = agent if isinstance(agent, dict) else {}
    return business, (orch if isinstance(orch, dict) else None)


def wrap_output(business: dict | None, *, command: dict) -> dict:
    """把 handler 的扁平出参包成 v3 wire 两段式（回执方向的唯一包装点）。

    orchestrator 区是**回显**：agent runtime 从命令信封抄 task_id/step_id/attempt，
    编排层消费时比对一致性（不一致 = 串线，硬拒进 DLQ）。handler 对回显无感。
    """
    return {
        "orchestrator": {
            "task_id": command.get("task_id"),
            "step_id": command.get("step_id"),
            "attempt": command.get("attempt"),
            # 回显里的 produced_by 说「谁产出了这份结论」——取 stage，不取命令信封的
            # produced_by（那是投递方，永远写着 orchestrator）。
            "produced_by": command.get("stage"),
            "duration_ms": age_ms(command),
        },
        "agent": dict(business or {}),
    }


def unwrap_output(output_part: object) -> tuple[object, dict | None]:
    """拆回执 wire output，返回 ``(业务区, 回显区或 None)``。

    None / 旧形状（无 orchestrator 也无 agent 区）原样透传，回显 None——
    消费侧对旧形状不做一致性比对（切换窗口兼容），但会计数。
    """
    if not isinstance(output_part, dict):
        return output_part, None
    if not ("orchestrator" in output_part or "agent" in output_part):
        return output_part, None
    agent = output_part.get("agent")
    orch = output_part.get("orchestrator")
    return (agent if isinstance(agent, dict) else {}), (orch if isinstance(orch, dict) else None)
def _base(
    msg_type: str,
    *,
    produced_by: str,
    stage: str,
    correlation_id: str,
    payload: dict,
    run_id: str | None,
    task_id: str | None,
    scenario_hint: str | None,
) -> dict:
    return {
        "msg_id": ulid(),
        "msg_type": msg_type,
        "schema": "v2",
        "produced_at": now_iso(),
        "produced_by": produced_by,
        "correlation_id": correlation_id,
        "run_id": run_id,
        # 任务标识是一等字段：monitor 走触发 id，task 类走三段式 task id；回执按命令原样回带。
        "task_id": task_id,
        "stage": stage,
        "scenario_hint": scenario_hint,
        "payload": payload,
    }


def make_command(
    *,
    stage: str,
    action: str,
    payload: dict,
    run_id: str,
    step_id: str,
    attempt: int,
    task_id: str | None = None,
    mode: str | None = None,
    priority: int = 5,
    ttl_ms: int | None = None,
    scenario_hint: str | None = None,
) -> dict:
    # 追踪下限：命令必须带 task_id —— monitor 带触发 id，其余带三段式 task id。
    if not has_task_ref({"task_id": task_id}):
        raise ValueError("命令信封必须携带 task_id，否则任务流转无法追踪")
    # v3 wire 两段式的唯一包装点（对所有调用方生效：主链、send_probe、inject）。
    # 已显式给成两段式的 input 原样透传（inject 故意回显不一致演练硬拒收走这条）；
    # 非 dict 的坏 input 不包，留给 agent 侧硬拒收（L3 演练语义保留）。
    payload = dict(payload)
    input_part = payload.get("input")
    if input_part is None or (isinstance(input_part, dict) and not _is_wire_input_part(input_part)):
        payload["input"] = wrap_input(
            input_part if isinstance(input_part, dict) else None,
            task_id=task_id,
            run_id=run_id,
            step_id=step_id,
            attempt=attempt,
            scenario_hint=scenario_hint,
        )
    env = _base(
        "command",
        produced_by="orchestrator",
        stage=stage,
        correlation_id=task_id or run_id,
        run_id=run_id,
        task_id=task_id,
        scenario_hint=scenario_hint,
        payload=dict(payload),
    )
    env.update(
        {
            "step_id": step_id,
            "attempt": attempt,
            "idempotency_key": f"{task_id or run_id}:{step_id}:{attempt}",
            "ttl_ms": ttl_ms or cfg.ttl_ms,
            "priority": max(0, min(9, priority)),
        }
    )
    env["payload"].setdefault("mode", mode or action)
    validate(env, "envelope.schema.json")
    return env


def make_result(
    *,
    command: dict,
    status: str,
    output: dict | None = None,
    error: dict | None = None,
    evidence_refs: list | None = None,
    produced_by: str | None = None,
) -> dict:
    env = _base(
        "result",
        produced_by=produced_by or command["stage"],
        stage=command["stage"],
        correlation_id=command["correlation_id"],
        run_id=command.get("run_id"),
        task_id=command.get("task_id"),
        scenario_hint=command.get("scenario_hint"),
        payload={
            "stage": command["stage"],
            "attempt": command.get("attempt", 1),
            "status": status,
            "duration_ms": age_ms(command),
        },
    )
    if output is not None:
        env["payload"]["output"] = output
    if error is not None:
        env["payload"]["error"] = error
    if evidence_refs:
        env["payload"]["evidence_refs"] = evidence_refs
        env["evidence_refs"] = evidence_refs
    env.update(
        {
            "step_id": command.get("step_id"),
            "attempt": command.get("attempt", 1),
            "idempotency_key": command["idempotency_key"],
        }
    )
    validate(env, "envelope.schema.json")
    return env


def make_event(
    *,
    rk: str,
    data: dict,
    correlation_id: str,
    produced_by: str = "orchestrator",
    task_id: str | None = None,
    run_id: str | None = None,
) -> dict:
    payload = {"event": rk, "subject": rk}
    payload.update(data or {})
    env = _base(
        "event",
        produced_by=produced_by,
        stage="none",
        correlation_id=correlation_id,
        run_id=run_id,
        task_id=task_id,
        scenario_hint=None,
        payload=payload,
    )
    validate(env, "envelope.schema.json")
    return env


# --------------------------------------------------------------------------- 工具
def age_ms(env: dict) -> int:
    try:
        return max(
            0,
            int((datetime.now(UTC) - _parse_iso(env["produced_at"])).total_seconds() * 1000),
        )
    except Exception:
        return 0


def subject_of(env: dict) -> str:
    """路由键的可读形式，例如 ci.cmd.triage.classify / ci.result.review。"""
    kind = env["msg_type"]
    exchange = {"command": "ci.cmd", "result": "ci.result", "event": "ci.event"}.get(
        kind, "ci.event"
    )
    if kind == "command":
        return f"{exchange}.{env['stage']}.{env['payload'].get('mode', 'run')}"
    if kind == "result":
        return f"{exchange}.{env['stage']}.{env['payload'].get('status', 'ok')}"
    return f"{exchange}.{env['payload'].get('event', 'unknown')}"


def sleep_ms_range(spec: str) -> tuple[int, int]:
    """'150:500' → (150, 500)；单值 '300' → (300, 300)。"""
    parts = str(spec).split(":")
    try:
        lo = int(parts[0])
        hi = int(parts[1]) if len(parts) > 1 and parts[1] else lo
    except ValueError:
        lo, hi = 150, 500
    return (min(lo, hi), max(lo, hi))


def rand_delay_ms(spec: str | None = None) -> int:
    lo, hi = sleep_ms_range(spec or cfg.mock_delay_ms)
    return random.randint(lo, hi)


def monotonic_ms() -> int:
    return int(time.monotonic() * 1000)


# --------------------------------------------------------------------------- wire v4：传输元数据进 headers
"""传输格式 v4（2026-12-09 立项，feature/jsd_headers）。

目标：**交给 agent / 从 agent 接收的 body 只保留业务内容**；信封不消失，
它的传输元数据（task_id / step_id / attempt / idempotency_key / stage / mode /
produced_at / ttl_ms …）由 AMQP headers 承载（标记 ``x-ci-schema=v4``），
编排层收到后重建信封，下游（graph / 台账 / DLQ / 大屏）看到的形状与今天完全一致。

三档形态并存，切换只动 ``bus-queues.json`` 的 ``wire`` 块，不改代码：

- **双写（默认）**：headers 带全量元数据，body 仍是完整信封 —— 新旧消费端都无感，
  这是灰度窗口的出厂形态；
- **纯内容**：``wire.*_body_envelope=false`` 后 body 只剩业务内容（命令=input 业务区，
  回执={status,output,error,evidence_refs,duration_ms} 最小载荷），消费端从 headers
  重建信封；
- **legacy**：无 v4 标记的旧消息（在途 / 旧 agent），照旧走 ``load`` 的 body 信封。

硬门没有因为去 body 信封而放松：重建出的信封同样过 ``envelope.schema.json`` 硬校验；
必填 header 缺失是毒消息（missing_wire_headers 语义），进死信而不是静默兼容。
L3 演练的坏 input（非 dict）在纯内容档里原样透传，拒收语义保留。
"""

WIRE_V4 = "v4"
WIRE_SCHEMA_HEADER = "x-ci-schema"

#: 命令必须携带的元数据头：缺一个就无法配对/追踪/路由，按毒消息处理
WIRE_REQUIRED_COMMAND: tuple[str, ...] = (
    "task_id",
    "stage",
    "mode",
    "step_id",
    "attempt",
    "idempotency_key",
    "produced_at",
    "ttl_ms",
)
#: 回执必须携带的元数据头：缺了防串线（回显比对）就兜不住
WIRE_REQUIRED_RESULT: tuple[str, ...] = (
    "task_id",
    "stage",
    "step_id",
    "attempt",
    "idempotency_key",
    "produced_at",
)


def is_wire_v4(headers: dict | None) -> bool:
    """消息是否声明了 v4 headers 传输（消费端「headers 优先」的开关）。"""
    return str((headers or {}).get(WIRE_SCHEMA_HEADER) or "") == WIRE_V4


def _headers_from_env(env: dict, *, extra: dict | None = None) -> dict:
    """把信封的传输元数据提成 headers dict。None 字段省略：AMQP field-table 里不写空值。"""
    payload = env.get("payload") or {}
    out: dict = {
        WIRE_SCHEMA_HEADER: WIRE_V4,
        "msg_id": env.get("msg_id"),
        "correlation_id": env.get("correlation_id"),
        "task_id": env.get("task_id"),
        "run_id": env.get("run_id"),
        "stage": env.get("stage"),
        "mode": payload.get("mode"),
        "step_id": env.get("step_id"),
        "attempt": env.get("attempt"),
        "idempotency_key": env.get("idempotency_key"),
        "produced_at": env.get("produced_at"),
        "ttl_ms": env.get("ttl_ms"),
        "scenario_hint": env.get("scenario_hint"),
        "produced_by": env.get("produced_by"),
    }
    out.update(extra or {})
    return {k: v for k, v in out.items() if v is not None}


def pack_command_headers(env: dict) -> dict:
    """命令方向的全量元数据头（双写与纯内容档共用同一个函数，headers 恒发）。"""
    return _headers_from_env(env)


def pack_result_headers(result_env: dict, command: dict) -> dict:
    """回执方向的元数据头：回执信封全量 + 命令侧 mode（回执信封里没有 mode，重建要用）。

    幂等三件套（idempotency_key/task_id/attempt）由 ``make_result`` 从命令抄进回执信封，
    这里随信封一起进 headers —— 消费端拿它们与 pending 命令配对与防串线。
    """
    return _headers_from_env(
        result_env,
        extra={"mode": (command.get("payload") or {}).get("mode")},
    )


def wire_command_body(env: dict, *, body_envelope: bool) -> Any:
    """命令 body 的线上形状：双写档=完整信封；纯内容档=业务区。

    坏 input（非 dict，L3 演练故意造的）原样透传，拒收语义在纯内容档不丢。
    """
    if body_envelope:
        return env
    raw = (env.get("payload") or {}).get("input")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        return raw
    if _is_wire_input_part(raw):
        return dict(raw.get("agent") or {})
    return raw


def wire_result_body(result_env: dict, *, body_envelope: bool) -> Any:
    """回执 body 的线上形状：双写档=完整信封；纯内容档=最小业务载荷。"""
    if body_envelope:
        return result_env
    pl = result_env.get("payload") or {}
    body: dict = {"status": pl.get("status")}
    if pl.get("output") is not None:
        out, _echo = unwrap_output(pl["output"])
        body["output"] = out
    if pl.get("error") is not None:
        body["error"] = pl["error"]
    if pl.get("evidence_refs"):
        body["evidence_refs"] = pl["evidence_refs"]
    if pl.get("duration_ms") is not None:
        body["duration_ms"] = pl["duration_ms"]
    return body


def _looks_like_env(obj: object) -> bool:
    return isinstance(obj, dict) and "msg_type" in obj and isinstance(obj.get("payload"), dict)


def _require_wire_headers(headers: dict, required: tuple[str, ...], msg_type: str) -> None:
    missing = [k for k in required if headers.get(k) in (None, "")]
    if missing:
        raise ValueError(f"wire {WIRE_V4} {msg_type}: 缺少必填元数据头 {missing}")


def env_from_wire(headers: dict, body: object, *, msg_type: str) -> dict:
    """headers（+内容 body）重建标准信封 —— 下游零改动的关键一步。

    - body 若仍是完整信封（双写窗口），以 body 为准原样返回：headers 只做标记，
      两处的值同源同刻，没有一致性风险；
    - 纯内容档：命令的业务区重新包成内部两段式（orchestrator 区从 headers 合成，
      ``_validate_input`` 的 task_id 一致性硬比对因此天然成立）；
      回执的 output 重新包成回显两段式，编排层的 echo 比对照常兜住串线。
    """
    headers = dict(headers or {})
    _require_wire_headers(
        headers, WIRE_REQUIRED_COMMAND if msg_type == "command" else WIRE_REQUIRED_RESULT, msg_type
    )
    if _looks_like_env(body):
        assert isinstance(body, dict)  # _looks_like_env 是运行时判据，这里收窄给类型检查
        env = dict(body)
        validate(env, "envelope.schema.json")
        return env
    if msg_type == "command":
        if isinstance(body, dict):
            input_part: object = wrap_input(
                body,
                task_id=str(headers["task_id"]),
                run_id=headers.get("run_id"),
                step_id=str(headers.get("step_id") or "") or None,
                attempt=int(headers["attempt"]),
                scenario_hint=headers.get("scenario_hint"),
            )
        else:
            input_part = body  # 坏 input 原样重建，交给消费侧契约硬拒收（L3 语义保留）
        env = {
            "msg_id": str(headers.get("msg_id") or ulid()),
            "msg_type": "command",
            "schema": "v2",
            "produced_at": str(headers["produced_at"]),
            "produced_by": str(headers.get("produced_by") or "orchestrator"),
            "correlation_id": str(headers.get("correlation_id") or headers["task_id"]),
            "run_id": headers.get("run_id"),
            "task_id": str(headers["task_id"]),
            "stage": str(headers["stage"]),
            "scenario_hint": headers.get("scenario_hint"),
            "payload": {"mode": str(headers["mode"]), "input": input_part},
            "step_id": str(headers["step_id"]),
            "attempt": int(headers["attempt"]),
            "idempotency_key": str(headers["idempotency_key"]),
            "ttl_ms": int(headers.get("ttl_ms") or cfg.ttl_ms),
            "priority": int(headers.get("priority") or 5),
        }
    elif msg_type == "result":
        if not isinstance(body, dict):
            raise ValueError(f"wire {WIRE_V4} result: 内容 body 必须是对象（实际 {type(body).__name__}）")
        pseudo_cmd = {
            "task_id": str(headers["task_id"]),
            "step_id": headers.get("step_id"),
            "attempt": int(headers.get("attempt") or 1),
            "stage": str(headers["stage"]),
            "produced_at": str(headers.get("produced_at") or now_iso()),
        }
        payload: dict = {
            "stage": pseudo_cmd["stage"],
            "attempt": pseudo_cmd["attempt"],
            "status": str(body.get("status") or "ok"),
            "duration_ms": int(body.get("duration_ms") or 0),
        }
        if body.get("output") is not None:
            out = body["output"]
            payload["output"] = (
                wrap_output(out, command=pseudo_cmd) if isinstance(out, dict) else out
            )
        if body.get("error") is not None:
            payload["error"] = body["error"]
        env = {
            "msg_id": str(headers.get("msg_id") or ulid()),
            "msg_type": "result",
            "schema": "v2",
            "produced_at": str(headers.get("produced_at") or now_iso()),
            "produced_by": str(headers.get("produced_by") or pseudo_cmd["stage"]),
            "correlation_id": str(headers.get("correlation_id") or headers["task_id"]),
            "run_id": headers.get("run_id"),
            "task_id": pseudo_cmd["task_id"],
            "stage": pseudo_cmd["stage"],
            "scenario_hint": headers.get("scenario_hint"),
            "payload": payload,
            "step_id": pseudo_cmd["step_id"],
            "attempt": pseudo_cmd["attempt"],
            "idempotency_key": str(headers["idempotency_key"]),
        }
        if body.get("evidence_refs"):
            payload["evidence_refs"] = body["evidence_refs"]
            env["evidence_refs"] = body["evidence_refs"]
    else:
        raise ValueError(f"wire {WIRE_V4}: 未知 msg_type={msg_type!r}")
    validate(env, "envelope.schema.json")
    return env
