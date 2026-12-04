"""Event Bus 配置（每个 **mode** 对接消息队列的参数）的唯一读写口。

**为什么从代码常量挪到这里**：改前的口径是 ``bus.AGENT_QUEUES`` 一个 dict 常量，
「在页面上改了队列参数 → agent 行为一点没变」，因为没人读那张表。挪成数据文件之后：

- 编排层（``declare_topology`` / 拓扑接口）与 Agent（``consume_mode`` 的 prefetch）
  读的都是这同一份文件，改完重启该 agent 进程就真的生效；
- Web UI 的 Event Bus 页（``PUT /api/bus/agents/{stage|stage.mode}``）写的也是这同一份文件。

**为什么配置的主键从 stage 变成 mode**（见 docs/architecture/12）：跨团队交付时
「一个 stage 一条队列 + payload.mode 字段分派」是软约束 —— 投错 mode 只有消费端解析
才知道，队列层面看不见。现在 ``modes`` 表是权威：一个 mode 一条命令队列
``q.agent.<stage>.<mode>`` + 一条回程队列 ``q.reply.<stage>.<mode>`` + 一个 broker 账号，
绑定键一律精确到 mode，**不再有 ``#`` 通配**。``agents`` 表降级成 stage 级默认值
（prefetch / TTL / 账号前缀），供 Event Bus 页按 stage 批量套用。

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

#: 允许通过接口编辑的字段；其余（http_port 之类）属于部署清单，改了不生效。
#:
#: **队列名与绑定键不再可编辑**（改前有）：拆分后「一个 mode 一条收队列 + 一条回程队列、
#: 绑定键精确到 mode」就是合同本身，让页面能改队列名等于把 L1 强制层（broker 绑定）
#: 又变回软约束。要换名走代码评审 + 迁移脚本，不在页面上点。
EDITABLE_FIELDS: tuple[str, ...] = (
    "prefetch",
    "message_ttl_ms",
    "dlq_exchange",
    "dlq_binding_key",
)

#: 这些是队列声明参数：RabbitMQ 不允许原地改，必须删队列重建
QUEUE_ARG_FIELDS: frozenset[str] = frozenset({"message_ttl_ms", "dlq_exchange", "dlq_binding_key"})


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
    """现值：覆盖文件优先，缺的部分回落仓库默认值（逐 stage / 逐 mode 合并，不整份替换）。"""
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
    modes = dict(defaults.get("modes") or {})
    for key, cfg in (override.get("modes") or {}).items():
        base = dict(modes.get(key) or {})
        base.update(cfg or {})
        modes[key] = base
    doc["modes"] = modes
    for key in ("exchanges", "shared_queues"):
        if override.get(key):
            doc[key] = deepcopy(override[key])
    missing = [s for s in (defaults.get("agents") or {}) if s not in (doc.get("agents") or {})]
    if missing:
        raise BusConfigError(f"配置里缺少 stage：{missing}（8 个 stage 一个都不能少）")
    missing_modes = [k for k in (defaults.get("modes") or {}) if k not in (doc.get("modes") or {})]
    if missing_modes:
        raise BusConfigError(
            f"配置里缺少 mode：{missing_modes}（一个 mode 一套队列，少一条就是合同缺口）"
        )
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
    """某个 stage 的**默认值**（prefetch / TTL / mode 列表）；队列名要看 :func:`mode`。"""
    return dict((load_doc().get("agents") or {}).get(stage) or {})


# --------------------------------------------------------------------------- mode 维度（权威）
#
# 一个 mode = 一条命令队列 + 一条回程队列 + 一个 broker 账号。下面这几个函数是
# 唯一能拿到队列名的地方 —— 谁也别再自己拼 f"q.agent.{stage}"，那是拆分前的形状。


def modes() -> dict[str, dict]:
    """全部 12 个 mode 的配置，key 形如 ``reviewer.gate2``。"""
    return dict(load_doc().get("modes") or {})


def mode(mode_key: str) -> dict:
    """一个 mode 的配置；不认识返回 ``{}``（调用方决定报不报错）。"""
    return dict((load_doc().get("modes") or {}).get(mode_key) or {})


def mode_keys() -> list[str]:
    """按端口顺序返回 12 个 mode key（启动脚本按这个顺序排端口）。"""
    return sorted(modes(), key=lambda k: int(modes()[k].get("http_port") or 0))


def stage_modes(stage: str) -> list[str]:
    """某个 stage 名下的 mode 名（reviewer 3 个、reproduction 2 个…）。"""
    return [str(k.split(".", 1)[1]) for k in modes() if k.startswith(f"{stage}.")]


def mode_queue(mode_key: str) -> tuple[str, str, int]:
    """``(命令队列名, 绑定键, prefetch)`` —— 消费侧用。"""
    cfg = mode(mode_key)
    return (
        str(cfg.get("cmd_queue") or f"q.agent.{mode_key}"),
        str(cfg.get("cmd_binding_key") or f"ci.cmd.{mode_key}"),
        int(cfg.get("prefetch") or 1),
    )


def mode_reply(mode_key: str) -> tuple[str, str]:
    """``(回程队列名, 绑定键)`` —— 编排层消费侧与 L3 核对用。"""
    cfg = mode(mode_key)
    return (
        str(cfg.get("reply_queue") or f"q.reply.{mode_key}"),
        str(cfg.get("reply_binding_key") or f"ci.result.{mode_key}"),
    )


def mode_account(mode_key: str) -> str:
    return str(mode(mode_key).get("account") or f"ci_agent_{mode_key.replace('.', '_')}")


# --------------------------------------------------------------------------- 配置队列
#
# 每个 mode 除「命令 + 回程」外还有**第三条**独立队列 ``q.cfg.<mode_key>``，收编排层
# 推下来的配置世代（目前只有 LLM 配置，见 common/llm_config.py 与 docs/architecture/02）。
# 独立队列是「每个 agent 独立消费」的结构保证：这条队列只有它自己的账号读得到、
# 只有它自己 ack，积压与消费进度互不牵连。``x-max-length=1`` + drop-head：
# 连发几代都只保留最新那条 —— 「新值顶旧值」由 broker 保证，不靠消费端记顺序。


def mode_cfg(mode_key: str) -> tuple[str, str]:
    """``(配置队列名, 绑定键)``。绑定键精确到 mode：拓扑表里没有通配，这条也不能有。"""
    cfg = mode(mode_key)
    return (
        str(cfg.get("cfg_queue") or f"q.cfg.{mode_key}"),
        str(cfg.get("cfg_binding_key") or f"ci.cfg.llm.{mode_key}"),
    )


def mode_cfg_arguments(mode_key: str) -> dict[str, Any]:
    """配置队列的声明参数：只留最新一条 + 长 TTL（晚到的 agent 重启后还能补收）。

    TTL 默认 7 天而不是命令队列的 1 小时：命令过期了重发没意义；配置过期了
    这条推送就永远收不到（只剩 HTTP 拉取一条腿）。内存上限由 max-length=1 钉死，
    留长不炸。死信键带 ``cfg.`` 段：q.dlq 里一眼分得清「坏的是配置推送」。
    """
    cfg = mode(mode_key)
    args: dict[str, Any] = {
        "x-message-ttl": int(cfg.get("cfg_message_ttl_ms") or 604_800_000),
        "x-max-length": 1,
        "x-overflow": "drop-head",
    }
    dlx = str(cfg.get("dlq_exchange") or "ci.dlx")
    if dlx:
        args["x-dead-letter-exchange"] = dlx
        args["x-dead-letter-routing-key"] = f"ci.dlq.cfg.{mode_key}"
    return args


def _by_queue(field: str) -> dict[str, str]:
    return {str(cfg.get(field)): k for k, cfg in modes().items() if cfg.get(field)}


def mode_of_cmd_queue(queue: str) -> str | None:
    """队列名反查 mode（L3 核对：消息从哪条队列来，就该是哪个 mode）。"""
    return _by_queue("cmd_queue").get(queue)


def mode_of_reply_queue(queue: str) -> str | None:
    """回程队列名反查 mode。"""
    return _by_queue("reply_queue").get(queue)


def mode_of_cfg_queue(queue: str) -> str | None:
    """配置队列名反查 mode。"""
    return _by_queue("cfg_queue").get(queue)


#: 队列名前缀：拆分后业务队列只有这几个来源，其余一律是遗留或别人的东西。
_OWN_PREFIXES = ("q.agent.", "q.reply.", "q.orch.", "q.audit.", "q.cfg.", "q.dlq")


def classify_queue(name: str) -> dict[str, Any]:
    """给 broker 上的一条队列**定性**：它是谁、在不在拓扑表里、不在的话该怎么解释。

    返回 ``{"category": str, "expected": bool, "note": str | None}``。

    为什么要有这个函数：不同机器连的是不同 broker（本机 dev 容器 / 集群 allinone 内嵌 /
    第三方旁路），而 ``/api/bus/queues`` 原先只把 vhost 里的队列**全量**吐回去，
    页面上就只剩一个「本机 39 条、那台 27 条」的总数差，谁也说不出多出来的是些什么。
    定性之后每个数都有出处：表里该有的、旧 stage 级遗留、mode 改名残留、别人的队列。

    类别口径（与 ``tools/migrate_bus_to_modes.py`` 的清理清单一致）：

    - ``agent_cmd`` / ``agent_reply``：拓扑表里的 mode 级收/发队列，**expected**
    - ``agent_cfg``：拓扑表里的 mode 级**配置推送**队列（q.cfg.*），**expected**
    - ``audit`` / ``dlq``：``shared_queues`` 声明的审计镜像与死信队列，**expected**
    - ``legacy_stage``：``q.agent.<stage>``（三段都没有），拆分前的老队列，还有绑定就还能收消息
    - ``stale_mode``：``q.agent.<stage>.<mode>`` 形状但 mode 已改名/下线（如 reporting.case）
    - ``legacy_orch``：``q.orch.*``，编排层自用队列，回程改按 mode 分队列后不再声明
    - ``foreign``：不属于以上任何前缀，是复用集群里别人的队列，**任何工具都不许碰**
    """
    cmd = _by_queue("cmd_queue")
    reply = _by_queue("reply_queue")
    if name in cmd:
        return {"category": "agent_cmd", "expected": True, "note": None}
    if name in reply:
        return {"category": "agent_reply", "expected": True, "note": None}
    if name in _by_queue("cfg_queue"):
        return {"category": "agent_cfg", "expected": True, "note": None}
    for row in shared_queues():
        if str(row.get("name")) == name:
            cat = "dlq" if name == "q.dlq" else "audit"
            return {"category": cat, "expected": True, "note": None}
    if name.startswith("q.orch."):
        return {
            "category": "legacy_orch",
            "expected": False,
            "note": "编排层自用的旧队列：回程已按 mode 拆到 q.reply.<stage>.<mode>，本进程不再消费它",
        }
    for prefix, kind in (("q.agent.", "cmd"), ("q.reply.", "reply"), ("q.cfg.", "cfg")):
        if not name.startswith(prefix):
            continue
        rest = name[len(prefix) :]
        if "." not in rest:
            return {
                "category": "legacy_stage",
                "expected": False,
                "note": f"旧 stage 级{kind}队列（docs/architecture/12 之前按 stage 建），现在按 mode 建",
            }
        return {
            "category": "stale_mode",
            "expected": False,
            "note": f"mode 级{kind}队列但 {rest} 已不在拓扑表里（改名或下线后的残留）",
        }
    if name.startswith(_OWN_PREFIXES):
        return {"category": "untracked", "expected": False, "note": "我们的前缀，但拓扑表里没有这一条"}
    return {
        "category": "foreign",
        "expected": False,
        "note": "不是本流水线的队列（复用集群里的其他应用），清理工具一律不动它",
    }


def all_queue_names() -> list[str]:
    """对外 37 条 + 审计镜像：broker 上应该存在的全部队列名，契约检查按它断言。"""
    names: list[str] = []
    for mode_key, cfg in modes().items():
        names += [str(cfg["cmd_queue"]), str(cfg["reply_queue"])]
        names.append(mode_cfg(mode_key)[0])
    names += [str(row.get("name")) for row in shared_queues() if row.get("name")]
    return names


def agent_queue(stage: str) -> tuple[str, str, int]:
    """**已废弃**：拆分后一个 stage 可能有多条队列，按 stage 取队列本身就不成立。

    留着只为让误用立刻可见（抛错比静默返回第一条队列好查得多）。
    迁移：改成按 mode 调 :func:`mode_queue`。
    """
    raise BusConfigError(
        f"agent_queue({stage!r}) 已废弃：队列现在按 mode 建（{stage} 名下有 "
        f"{stage_modes(stage) or '未知'}），请用 mode_queue('<stage>.<mode>')"
    )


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
    """声明队列时传给 broker 的 arguments（值来自配置，按 mode 查）。

    所有队列都带 ``x-message-ttl``：mode 的收/发队列用各自的配置值，审计队列留 7/30 天，
    ``q.dlq`` 也是 1 小时 —— 死信在队列里熬太久没人看，台账读的是 dlq 表的副本。
    """
    doc = load_doc()
    default_ttl = 3_600_000
    key = mode_of_cmd_queue(queue) or mode_of_reply_queue(queue)
    if key:
        return queue_arguments_for(mode(key))
    cfg_key = mode_of_cfg_queue(queue)
    if cfg_key:
        return mode_cfg_arguments(cfg_key)
    if queue.startswith(("q.agent.", "q.reply.", "q.cfg.")):
        # 拆分后队列名只能来自 modes 表。走到这里说明有人在代码里拼了一条不存在的队列，
        # 静默给它一套默认 TTL，等于让 broker 上一边有条"看起来对"的队列、一边没人绑。
        raise BusConfigError(
            f"配置里没有这条队列：{queue}（收队列 q.agent.<stage>.<mode>，"
            f"发队列 q.reply.<stage>.<mode>，配置队列 q.cfg.<stage>.<mode>）"
        )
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


def apply_bus_patch(key: str, patch: dict[str, Any]) -> dict:
    """把一条改动合进整份文档并返回新文档（不落盘，落盘交给 :func:`save_doc`）。

    ``key`` 两种写法都收：

    - ``"triage.classify"`` —— 只改这一个 mode（跨团队最常要的：我只动我这格）；
    - ``"triage"`` —— 改 stage 默认值，并同步套到该 stage 名下所有 mode
      （运行时读的是 modes 表，只改 agents 默认值不会生效，这是拆分后新增的坑）。

    「为什么改」不进这份文件：改动原因是审计流水 ``bus_config_changes.note`` 的职责，
    配置文件里塞一个会被下一次改动覆盖的全局 note，等于谁都不知道上次是谁写的。
    """
    doc = load_doc()
    accepted = {k: v for k, v in patch.items() if k in EDITABLE_FIELDS}
    rejected = [k for k in patch if k not in EDITABLE_FIELDS]
    if rejected:
        raise BusConfigError(
            f"这些字段不允许在页面上改：{rejected}（可改的只有 {list(EDITABLE_FIELDS)}）"
        )
    if not accepted:
        raise BusConfigError("没有任何可改字段")
    modes = dict(doc.get("modes") or {})
    if key in modes:
        modes[key] = {**modes[key], **accepted}
        doc["modes"] = modes
    else:
        agents = dict(doc.get("agents") or {})
        if key not in agents:
            raise BusConfigError(f"没有这个 stage 或 mode：{key}")
        agents[key] = {**agents[key], **accepted}
        doc["agents"] = agents
        for mk in [k for k in modes if k.startswith(f"{key}.")]:
            modes[mk] = {**modes[mk], **accepted}
        doc["modes"] = modes
    doc["version"] = now_version(str(doc.get("version") or ""))
    return doc


def apply_agent_patch(stage: str, patch: dict[str, Any]) -> dict:
    """按 stage 批量改（Event Bus 页的老口径入口），实现见 :func:`apply_bus_patch`。"""
    return apply_bus_patch(stage, patch)


def apply_mode_patch(mode_key: str, patch: dict[str, Any]) -> dict:
    """只改一个 mode。"""
    return apply_bus_patch(mode_key, patch)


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
    # agent_queue 已废弃，故意不进 __all__（只保留显式调用能撞见它）
    "agents",
    "all_queue_names",
    "apply_agent_patch",
    "apply_bus_patch",
    "apply_mode_patch",
    "classify_queue",
    "config_path",
    "envelope_ttl_ms",
    "exchanges",
    "load_doc",
    "mode",
    "mode_account",
    "mode_cfg",
    "mode_cfg_arguments",
    "mode_keys",
    "mode_of_cfg_queue",
    "mode_of_cmd_queue",
    "mode_of_reply_queue",
    "mode_queue",
    "mode_reply",
    "modes",
    "queue_arguments",
    "queue_arguments_for",
    "save_doc",
    "shared_queues",
    "source_label",
    "stage_modes",
    "vhost",
]
