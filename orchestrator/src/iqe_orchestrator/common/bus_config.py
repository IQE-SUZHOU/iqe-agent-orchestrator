"""Event Bus 配置（每个 agent 对接消息队列的参数）的唯一读写口。

**为什么从代码常量挪到这里**：改前的口径是 ``bus.AGENT_QUEUES`` 一个 dict 常量，
「在页面上改了队列参数 → agent 行为一点没变」，因为没人读那张表。挪成数据文件之后：

- 编排层（``declare_topology`` / 拓扑接口）与 Agent（``consume_agent`` 的 prefetch）
  读的都是这同一份文件，改完重启该 agent 就真的生效；
- Web UI 的 Event Bus 页（``PUT /api/bus/agents/{stage}``）写的也是这同一份文件。

读写位置（:func:`config_path`，按优先级）：

1. ``BUS_QUEUES_PATH`` —— 显式指定（容器里应指向可写且持久的目录，如 ``/var/lib/ci-triage/bus-queues.json``）
2. ``STATE_DIR`` / ``PLANS_DIR`` 同目录下的 ``bus-queues.json`` —— 已经在用持久卷的部署自动跟着持久
3. 包内 ``common/data/bus-queues.json`` —— 仓库默认值，本机源码运行时就写这里

文件缺失或某个 stage 缺失时**回落到仓库默认值**（缺文件不等于没配置，Agent 不能因此起不来）；
文件存在但内容不合法时**直接报错**，不静默用默认值 —— 那样页面显示的是 A、跑的是 B，
比报错难查得多。

热更新口径与 :mod:`common.contracts` 一致：缓存 key 含 ``mtime_ns`` 与 ``size``，
换文件即换结果。但注意：队列的 TTL / 死信参数是 broker 侧的**队列声明参数**，
文件改了不等于 broker 上的队列变了（RabbitMQ 队列参数不可变），那一半要走
``PUT /api/bus/agents/{stage}?recreate=true``；prefetch 是 agent 进程的 ``set_qos``，
要重启该 agent 进程。生效条件在接口响应与页面上都写清楚了。
"""

from __future__ import annotations

import json
import os
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import paths
from .contract_versions import now_version

#: 仓库默认值（改这里等于改全体部署的出厂配置）
DEFAULTS_FILE = paths.COMMON_DIR / "data" / "bus-queues.json"

#: 允许通过接口编辑的字段；其余（http_port 之类）属于部署清单，改了不生效
EDITABLE_FIELDS: tuple[str, ...] = (
    "queue",
    "exchange",
    "binding_key",
    "prefetch",
    "message_ttl_ms",
    "dlq_exchange",
    "dlq_binding_key",
    "account",
)

#: 这些是队列声明参数：RabbitMQ 不允许原地改，必须删队列重建
QUEUE_ARG_FIELDS: frozenset[str] = frozenset({"queue", "message_ttl_ms", "dlq_exchange", "dlq_binding_key"})


class BusConfigError(RuntimeError):
    """配置文件存在但不合法（JSON 坏了 / 缺 stage / 类型不对）。"""


def _env_path(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser().resolve() if raw else None


def config_path() -> Path:
    """写这份配置时落到哪个文件（可能还不存在：写的时候创建）。"""
    explicit = _env_path("BUS_QUEUES_PATH")
    if explicit is not None:
        return explicit
    state = paths._env_dir("STATE_DIR") or paths._env_dir("PLANS_DIR")
    if state is not None:
        return state / "bus-queues.json"
    return DEFAULTS_FILE


@lru_cache(maxsize=8)
def _read(path: str, mtime_ns: int, size: int) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _read_optional(path: Path) -> tuple[dict | None, str]:
    if not path.is_file():
        return None, ""
    try:
        st = path.stat()
        return _read(str(path), st.st_mtime_ns, st.st_size), str(path)
    except json.JSONDecodeError as exc:
        raise BusConfigError(f"{path} 不是合法 JSON：{exc}") from exc
    except OSError as exc:  # 权限 / 悬空软链
        raise BusConfigError(f"读不到 {path}：{exc}") from exc


def load_doc() -> dict:
    """现值：覆盖文件优先，缺的部分回落仓库默认值（逐 stage 合并，不整份替换）。"""
    defaults, _ = _read_optional(DEFAULTS_FILE)
    if defaults is None:
        raise BusConfigError(f"缺少出厂配置 {DEFAULTS_FILE}")
    override, _src = _read_optional(config_path())
    if not override:
        return deepcopy(defaults)
    doc = deepcopy(defaults)
    doc.update({k: v for k, v in override.items() if k in {"version", "vhost", "envelope_ttl_ms"}})
    agents = dict(defaults.get("agents") or {})
    for stage, cfg in (override.get("agents") or {}).items():
        base = dict(agents.get(stage) or {})
        base.update(cfg or {})
        agents[stage] = base
    doc["agents"] = agents
    for key in ("exchanges", "shared_queues"):
        if override.get(key):
            doc[key] = deepcopy(override[key])
    missing = [s for s in (defaults.get("agents") or {}) if s not in (doc.get("agents") or {})]
    if missing:
        raise BusConfigError(f"配置里缺少 stage：{missing}（8 个 agent 一个都不能少）")
    return doc


def source_label() -> str:
    """这批值的出处，页面与接口按它标注「读的是哪份配置」。

    写成「仓库默认值」而不是「配置文件」是有意的：前者告诉运维「这份跟着镜像走，
    下次部署会被覆盖」，后者会让人误以为改动已经持久化到了可写目录。
    """
    path = config_path()
    if path == DEFAULTS_FILE:
        return f"仓库默认值 {path}"
    if path.is_file():
        return f"配置文件 {path}"
    return f"仓库默认值 {DEFAULTS_FILE}（覆盖文件 {path} 还没写过）"


def vhost() -> str:
    return str(load_doc().get("vhost") or "ci")


def exchanges() -> list[dict]:
    return list(load_doc().get("exchanges") or [])


def shared_queues() -> list[dict]:
    return list(load_doc().get("shared_queues") or [])


def agents() -> dict[str, dict]:
    return dict(load_doc().get("agents") or {})


def agent(stage: str) -> dict:
    """某个 agent 的配置；stage 不认识返回 ``{}``（调用方自己决定报不报错）。"""
    return dict((load_doc().get("agents") or {}).get(stage) or {})


def agent_queue(stage: str) -> tuple[str, str, int]:
    """``(队列名, 绑定键, prefetch)`` —— 与旧常量 ``AGENT_QUEUES[stage]`` 同形状。"""
    cfg = agent(stage)
    return (
        str(cfg.get("queue") or f"q.agent.{stage}"),
        str(cfg.get("binding_key") or f"ci.cmd.{stage}.#"),
        int(cfg.get("prefetch") or 1),
    )


def agent_queues() -> dict[str, tuple[str, str, int]]:
    return {stage: agent_queue(stage) for stage in (load_doc().get("agents") or {})}


def queue_arguments_for(cfg: dict) -> dict:
    """由**某个 agent 的配置字典**算出队列 arguments（不读文件）。

    单独拆出来是因为 ``PUT …?recreate=true`` 要按「即将生效的那份配置」重建队列：
    这时候文件还没写，:func:`queue_arguments` 读到的仍是旧 TTL。
    """
    args: dict[str, Any] = {"x-message-ttl": int(cfg.get("message_ttl_ms") or 3_600_000)}
    if cfg.get("dlq_exchange"):
        args["x-dead-letter-exchange"] = str(cfg["dlq_exchange"])
    if cfg.get("dlq_binding_key"):
        args["x-dead-letter-routing-key"] = str(cfg["dlq_binding_key"])
    return args


def queue_arguments(queue: str) -> dict:
    """声明队列时传给 broker 的 arguments（与改动前的 ``bus._queue_args`` 等价，值来自配置）。

    所有队列都带 ``x-message-ttl``：agent 队列用各自的配置值，审计队列留 7/30 天，
    ``q.dlq`` 也是 1 小时 —— 死信在队列里熬太久没人看，台账读的是 dlq 表的副本。
    """
    doc = load_doc()
    default_ttl = 3_600_000
    if queue.startswith("q.agent."):
        stage = queue.split(".")[-1]
        return queue_arguments_for(agent(stage))
    for row in doc.get("shared_queues") or []:
        if row.get("name") == queue:
            args = {"x-message-ttl": int(row.get("message_ttl_ms") or default_ttl)}
            if row.get("max_length"):
                args["x-max-length"] = int(row["max_length"])
            return args
    return {"x-message-ttl": default_ttl}


def envelope_ttl_ms() -> int:
    """信封层 TTL（与队列 TTL 是两回事，页面上分开显示）。"""
    return int(load_doc().get("envelope_ttl_ms") or 900_000)


def apply_agent_patch(stage: str, patch: dict[str, Any]) -> dict:
    """把某个 agent 的改动合进整份文档并返回新文档（不落盘，落盘交给 :func:`save_doc`）。

    「为什么改」不进这份文件：改动原因是审计流水 ``bus_config_changes.note`` 的职责，
    配置文件里塞一个会被下一次改动覆盖的全局 note，等于谁都不知道上次是谁写的。
    """
    doc = load_doc()
    if stage not in (doc.get("agents") or {}):
        raise BusConfigError(f"没有这个 stage：{stage}")
    merged = {**doc["agents"][stage], **{k: v for k, v in patch.items() if k in EDITABLE_FIELDS}}
    doc["agents"][stage] = merged
    doc["version"] = now_version(str(doc.get("version") or ""))
    return doc


def save_doc(doc: dict) -> Path:
    """原子写：先写同目录的 tmp 再 replace，避免 agent 启动时读到半份文件。"""
    target = config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)  # 同目录 rename，原子
    _read.cache_clear()
    return target


__all__ = [
    "DEFAULTS_FILE",
    "EDITABLE_FIELDS",
    "QUEUE_ARG_FIELDS",
    "BusConfigError",
    "agent",
    "agent_queue",
    "agent_queues",
    "agents",
    "apply_agent_patch",
    "config_path",
    "envelope_ttl_ms",
    "exchanges",
    "load_doc",
    "queue_arguments",
    "queue_arguments_for",
    "save_doc",
    "shared_queues",
    "source_label",
    "vhost",
]
