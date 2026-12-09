"""LLM 配置世代：文档定义、按 agent 解析、消费侧收敛（文件持久 + HTTP 拉取）。

一句话：**「一代 LLM 配置长什么样、怎么校验、agent 怎么把它读成自己的生效配置」**
都归本文件；「发布流水」（落库、物化、总线通知）是编排层独有的
:mod:`iqe_orchestrator.llm_publish`，不在共享层 —— 共享层是「一份源码、两处副本」，
agent 用不到发布，就不给它发布的能力。

两条送达通道、一个收敛点（与 docs/architecture/02 的口径一致）：

- **HTTP**：``GET /api/llm/config`` 永远返回最新发布代（真源是 PG 的
  ``config_revisions(kind='llm')``，内存指针只是它的缓存）。
- **总线**：exchange ``ci.cfg``，每个 mode 一条独立队列 ``q.cfg.<mode_key>``
  （``x-max-length=1`` + drop-head，broker 侧只保留最新一条），消息是信封
  ``msg_type="control"``、``payload.kind="llm_config"``。

「拿到的一定是最新」不靠顺序、靠**内容指纹**：agent 比较 ``doc_sha``，
等于自己已应用的那版就跳过，不等就应用 —— 消息先后无所谓，两条通道谁先到都一样，
最终收敛到 PG 里 published 的那一版。周期 HTTP 拉取是兜底：MQ 断连、
老 broker 上账号权限没跟上、消息熬过 TTL，都只是「晚一点」，不是「丢」。

**多份 LLM**：文档里的 ``models`` 是「名字 -> profile」的可配置池（设置页增删改），
``active`` 指明默认用哪一份。发布路径把 ``models[active]`` 展开成完整的 ``defaults``
（见 :func:`validate_doc`），所以只认 ``defaults`` 的老消费方拿到的一定是可用的一份；
整份文档（含全部 ``models``）全量下发给编排层与所有 agent，**选哪一份由各消费方自己决定**
（:func:`model_names` / :func:`resolve_model`）。

生效优先级（:func:`resolve`）：``agents[mode_key]`` 覆盖 → ``defaults`` → 出厂默认；
一版都没发布过时 ``source="none"``，agent 沿用自己的环境变量 —— 推送是增益，
不是启动依赖。

依赖只有标准库 + jsonschema（common 层铁律，见 common/jenkins.py 的同款声明）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import paths
from .envelope import load_schema, now_iso, ulid

log = logging.getLogger("common.llm_config")

#: schemas/ 里的文件名；发布方与消费方校验的是同一份
SCHEMA_FILE = "llm-config.schema.json"

#: 控制消息的 payload.kind；总线里以后可能还有别的 kind，不认识的一律 ack 忽略
KIND_LLM = "llm_config"

#: profile 的出厂默认：agent 与发布方共用同一份，别在两处各写各的
PROFILE_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "provider": "openai-compatible",
    "base_url": "",
    "model": "",
    "api_key": "",
    "temperature": 0.2,
    "max_tokens": 1024,
    "timeout_s": 30.0,
}


class LlmConfigError(ValueError):
    """文档不合法（schema 违反或语义校验不过）。发布方翻成 422，消费方送死信。"""


# ----------------------------------------------------------------------- 指纹与校验
def doc_sha(doc: dict[str, Any]) -> str:
    """内容指纹：``meta`` 之外全部参与计算（与 node_registry.doc_sha 同构）。

    版本号自己不能影响自己的指纹，否则「重发同一内容」永远算出 diff，
    幂等判断（sha 相同 → 跳过）就全废了。
    """
    body = {k: v for k, v in doc.items() if k != "meta"}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def validate_doc(doc: Any) -> dict[str, Any]:
    """校验整份文档，返回剥掉客户端 meta 后的正文；不合法抛 LlmConfigError。

    两层：**schema**（形状/枚举/边界）+ **语义**（合并后 enabled=true 的 profile
    必须有 base_url 与 model —— schema 表达不了「合并之后」的约束，只能在这里补）。
    """
    import jsonschema

    if not isinstance(doc, dict):
        raise LlmConfigError("LLM 配置必须是 JSON 对象")
    body = {k: v for k, v in doc.items() if k != "meta"}
    try:
        jsonschema.validate(instance=body, schema=load_schema(SCHEMA_FILE))
    except jsonschema.ValidationError as exc:
        where = "/".join(map(str, exc.path)) or "<根>"
        raise LlmConfigError(f"{where}: {exc.message}") from exc
    # 多份模型：active 必须指得着，每份都要能真拿去调端点
    models = body.get("models") or {}
    active = body.get("active")
    if models:
        if not active:
            raise LlmConfigError("给了 models 就必须给 active（指明默认用哪一份）")
        if active not in models:
            names = "、".join(map(str, models)) or "无"
            raise LlmConfigError(f"active={active!r} 不在 models 里（现有：{names}）")
        for name, prof in models.items():
            eff = dict(PROFILE_DEFAULTS)
            eff.update(prof or {})
            if eff["enabled"] and (not str(eff["base_url"]).strip() or not str(eff["model"]).strip()):
                raise LlmConfigError(
                    f"models.{name}: enabled=true 时 base_url 与 model 必填（现在缺一：要么给全，要么 enabled=false）"
                )
        # defaults 是「当前默认那一份」的完整快照：老消费方只认 defaults，也必须拿到可用值
        snapshot = dict(PROFILE_DEFAULTS)
        snapshot.update(models[active] or {})
        body["defaults"] = snapshot
    elif active:
        raise LlmConfigError("只给 active 却没有 models：active 必须指向 models 里的一份")

    # 语义校验：defaults 与每个覆盖项合并后的生效形状都要能真拿去调端点
    for key in ["defaults", *(body.get("agents") or {}).keys()]:
        eff = _merge_profile(body, key)
        if eff["enabled"] and (not str(eff["base_url"]).strip() or not str(eff["model"]).strip()):
            raise LlmConfigError(
                f"{key}: enabled=true 时 base_url 与 model 必填（现在缺一：要么给全，要么 enabled=false）"
            )
    return body


def _merge_profile(doc: dict[str, Any], agents_key: str) -> dict[str, Any]:
    """defaults ⊕ agents[key] ⊕ 出厂默认。**这就是「生效」的唯一口径**，别处不许再拼。"""
    eff = dict(PROFILE_DEFAULTS)
    eff.update((doc.get("defaults") or {}) if isinstance(doc.get("defaults"), dict) else {})
    if agents_key != "defaults":
        ov = (doc.get("agents") or {}).get(agents_key)
        if isinstance(ov, dict):
            eff.update(ov)
    return eff


#: 模型池的名字上限，与 schema 的 propertyNames / active.maxLength 对齐
MODEL_NAME_MAX = 40


def model_names(doc: dict[str, Any] | None) -> list[str]:
    """可配置模型池里的全部名字（保持文档里的插入顺序）。没发布过就是空表。"""
    return list((doc or {}).get("models") or {})


def active_model(doc: dict[str, Any] | None) -> str | None:
    """默认那一份的名字；没有模型池时为 ``None``（等价于「只有 defaults」）。"""
    doc = doc or {}
    return str(doc["active"]) if doc.get("active") and (doc.get("models") or {}) else None


def resolve_model(doc: dict[str, Any] | None, name: str) -> dict[str, Any] | None:
    """按名字取一份生效形状（出厂默认 ⊕ 那份），名字不存在返回 ``None``。

    这是「全量下发、各自决定」的取用入口：消费方想用非 active 的那份时走这里，
    用默认那份就走 :func:`resolve`（它读的是发布时派生好的 ``defaults``）。
    """
    models = (doc or {}).get("models") or {}
    if name not in models:
        return None
    eff = dict(PROFILE_DEFAULTS)
    eff.update(models[name] or {})
    return eff


def resolve(doc: dict[str, Any] | None, mode_key: str) -> dict[str, Any]:
    """把整份文档读成「某个 agent 现在该用什么」。``doc=None`` 表示还没发布过任何一代。"""
    if not doc:
        return {"enabled": False, "source": "none"}
    eff = _merge_profile(doc, mode_key)
    eff["source"] = "push"
    meta = doc.get("meta") or {}
    eff["version"] = str(meta.get("version") or "")
    eff["sha"] = doc_sha(doc)
    return eff


# --------------------------------------------------------------------------- 打码
def _mask_profile(p: dict[str, Any]) -> dict[str, Any]:
    out = dict(p)
    if out.get("api_key"):
        out["api_key"] = "***"
    return out


#: ``api_key`` 的两个哨兵。打码后的读法（``***``）与「留空保持」在前端是同一件事，
#: 后端必须认出来，否则「只改个温度」发布会把密钥擦成空串——这是真实踩过的坑的形状。
KEEP_KEY = "***"
CLEAR_KEY = "-"


def inherit_keys(doc: dict[str, Any], prev: dict[str, Any] | None) -> dict[str, Any]:
    """把上一代里的 ``api_key`` 继承进这一代。就地改 ``doc`` 并返回它。

    口径（和设置页的文案一一对应）：

    * 省略 ``api_key``，或给了打码哨兵 ``***`` → 沿用上一代**同一个位置**的密钥；
    * 给 ``-`` → 显式清空（页面要「清除密钥」时走这条）；
    * 其他值 → 就是新密钥。

    位置对齐：``defaults`` 对 ``defaults``，``models.<名字>`` 对 ``models.<同名>``（名字原样匹配，
    池里允许中文与空格），``agents.<mode_key>`` 对 ``agents.<mode_key>``。**换过名字的模型不继承**——
    那在语义上是新的一份配置，密钥该重填。
    """
    prev = prev or {}

    def take(target: dict[str, Any], source: dict[str, Any] | None) -> None:
        raw = target.get("api_key")
        prev = str((source or {}).get("api_key") or "")
        if raw is None:
            # 上一代也没有密钥时才保持「这个字段不存在」：凭空补一个 api_key: "" 会改内容指纹，
            # 让「同一份内容重发」被判成新一代（真库上的 adopt 测试就是这么被抓出来的）
            if prev:
                target["api_key"] = prev
        elif raw == KEEP_KEY:
            target["api_key"] = prev
        elif raw == CLEAR_KEY:
            target["api_key"] = ""

    take(doc.setdefault("defaults") or {}, prev.get("defaults"))
    for name, prof in (doc.get("models") or {}).items():
        if isinstance(prof, dict):
            take(prof, (prev.get("models") or {}).get(name))
    for key, prof in (doc.get("agents") or {}).items():
        if isinstance(prof, dict):
            take(prof, (prev.get("agents") or {}).get(key))
    return doc


def mask_doc(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    """整份文档打码版：/api/config 摘要、history、日志用。带原值的地方只有两处：
    GET /api/llm/config 与总线消息（内网信任域；agent 不拿到原值就没法调端点）。"""
    if doc is None:
        return None
    out = dict(doc)
    out["defaults"] = _mask_profile(dict(doc.get("defaults") or {}))
    out["agents"] = {k: _mask_profile(dict(v or {})) for k, v in (doc.get("agents") or {}).items()}
    if "models" in doc:
        out["models"] = {k: _mask_profile(dict(v or {})) for k, v in (doc.get("models") or {}).items()}
    return out


# --------------------------------------------------------------------------- 消息
def make_config_message(
    *, kind: str, version: str, sha: str, doc: dict[str, Any], produced_by: str = "orchestrator"
) -> dict[str, Any]:
    """构造总线控制消息（信封 msg_type=control）。载荷带**整份文档**：

    每个 mode 的消息内容一样，差异发生在消费侧的 :func:`resolve` —— 与 HTTP 返回
    的是同一份文档，两条通道对 agent 完全等价，坏一条另一条还能收敛。
    """
    from .envelope import validate

    env = {
        "msg_id": ulid(),
        "msg_type": "control",
        "schema": "v2",
        "produced_at": now_iso(),
        "produced_by": produced_by,
        # 控制消息不属于任何任务：correlation_id 用它自己的世代身份，
        # 死信与审计里一眼能看出「这是配置推送，不是业务命令」。
        "correlation_id": f"cfg:{kind}:{version}",
        "stage": "none",
        "payload": {"kind": kind, "version": version, "sha": sha, "doc": doc},
    }
    validate(env, "envelope.schema.json")
    return env


def parse_config_message(env: dict[str, Any]) -> tuple[str, str, str, dict[str, Any]]:
    """从信封里取出 (kind, version, sha, doc)；形状不对抛 LlmConfigError（消费侧进死信）。"""
    if env.get("msg_type") != "control":
        raise LlmConfigError(f"不是控制消息：msg_type={env.get('msg_type')!r}")
    p = env.get("payload") or {}
    kind, version, sha, doc = (
        str(p.get("kind") or ""),
        str(p.get("version") or ""),
        str(p.get("sha") or ""),
        p.get("doc"),
    )
    if not kind or not version or not isinstance(doc, dict):
        raise LlmConfigError("control 载荷缺 kind/version/doc")
    return kind, version, sha, doc


# ------------------------------------------------------------------- 已应用状态（消费侧）
#: 进程内存：mode_key -> {version, sha, doc, applied_at}。一进程一 mode，
#: 但模块被测试与工具多 mode 复用，所以按 mode_key 存。
_applied: dict[str, dict[str, Any]] = {}


def applied_path(mode_key: str) -> Path:
    """已应用世代的落盘位置。**文件名必须带 mode_key**：allinone 里 12 个 agent
    共享同一个 PLANS_DIR，都写 ``llm-applied.json`` 会互相踩。"""
    return paths.plans_dir() / f"llm-applied.{mode_key}.json"


def set_applied(mode_key: str, *, version: str, sha: str, doc: dict[str, Any]) -> None:
    """应用一代配置：先换内存，再原子落盘（重启后不用等推送/拉取就知道自己在哪版）。"""
    state = {"version": version, "sha": sha, "doc": doc, "applied_at": now_iso()}
    _applied[mode_key] = state
    target = applied_path(mode_key)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(target)
    except OSError as exc:
        # 落盘失败不能让 agent 拒绝正在生效的配置（内存里已经生效了）；
        # 但必须喊出来：重启后它会被拉取路径纠正，中间这段时间是真实存在的。
        log.warning("llm_config_persist_failed mode=%s err=%s", mode_key, str(exc)[:200])


def get_applied(mode_key: str) -> dict[str, Any] | None:
    """当前已应用的世代：内存优先，缺了读盘（读到就缓存，坏文件视同没有）。"""
    hit = _applied.get(mode_key)
    if hit is not None:
        return hit
    path = applied_path(mode_key)
    if not path.is_file():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.warning("llm_config_applied_file_broken path=%s", path)
        return None
    if isinstance(state, dict) and state.get("sha"):
        _applied[mode_key] = state
        return state
    return None


def effective_for(mode_key: str) -> dict[str, Any]:
    """剧本/计划层取「我现在该用哪个 LLM」的唯一入口。"""
    applied = get_applied(mode_key)
    return resolve(applied.get("doc") if applied else None, mode_key)


# --------------------------------------------------------------------------- 拉取
def pull_latest_blocking(
    base_url: str, mode_key: str = "", *, timeout_s: float = 5.0
) -> tuple[str, dict[str, Any]]:
    """同步阻塞地拉最新发布代（调用方用 asyncio.to_thread 包）。

    返回 ``(status, data)``：``ok`` 带完整响应体；``unreachable`` / ``http_error``
    带一小段原因 —— 拉取失败是常态分支不是异常分支（编排层可能还在重启），
    所以它返回状态而不是抛异常。
    """
    url = base_url.rstrip("/") + "/api/llm/config"
    if mode_key:
        url += f"?agent={mode_key}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return ("ok", body) if isinstance(body, dict) else ("bad_response", {})
    except urllib.error.HTTPError as exc:
        return ("http_error", {"status": exc.code})
    except Exception as exc:  # DNS/连接/超时/半截 JSON：一律可重试，不抛
        return ("unreachable", {"err": str(exc)[:200]})
