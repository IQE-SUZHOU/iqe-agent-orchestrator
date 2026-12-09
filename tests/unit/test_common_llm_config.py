"""LLM 配置世代共享层单测：指纹、校验、按 agent 解析、打码、消息往返、已应用收敛。

对应 docs/architecture/02 的「两条通道、一个收敛点」：这里全离线，钉的是
``common/llm_config.py`` 的语义 —— 发布流水在 orchestrator/tests/test_llm_publish.py，
消费侧在 agents/tests/test_runtime_llm.py。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from iqe_orchestrator.common import llm_config as llmc

pytestmark = pytest.mark.unit

DOC: dict = {
    "defaults": {
        "provider": "openai-compatible",
        "base_url": "http://llm.internal:8000/v1",
        "model": "qwen-max",
        "api_key": "sk-live-secret",
    },
    "agents": {
        "triage.classify": {"model": "qwen-turbo"},
        "monitor.scan": {"enabled": False},
    },
}


@pytest.fixture()
def plans(tmp_path, monkeypatch):
    """隔离 PLANS_DIR 并清空进程内存：已应用状态不许跨用例串门。

    注意 :func:`common.paths.plans_dir` 读的是 **环境变量**（PLANS_DIR/STATE_DIR），
    不是 ``cfg.plans_dir`` —— 打错补丁会把测试文件写进真的 .plans/。
    """
    monkeypatch.setenv("PLANS_DIR", str(tmp_path / "plans"))
    llmc._applied.clear()
    yield tmp_path / "plans"
    llmc._applied.clear()


# ----------------------------------------------------------------------- 指纹
def test_doc_sha_ignores_meta_and_key_order():
    with_meta = {**DOC, "meta": {"version": "1999-01-01.1", "sha": "x"}}
    assert llmc.doc_sha(with_meta) == llmc.doc_sha(DOC), "版本号不许影响自己的指纹"
    shuffled = {"agents": DOC["agents"], "defaults": DOC["defaults"]}
    assert llmc.doc_sha(shuffled) == llmc.doc_sha(DOC), "键序不许影响指纹"


def test_doc_sha_is_content_sensitive():
    changed = copy.deepcopy(DOC)
    changed["defaults"]["api_key"] = "sk-other"
    assert llmc.doc_sha(changed) != llmc.doc_sha(DOC)
    changed2 = copy.deepcopy(DOC)
    changed2["agents"]["monitor.scan"] = {"model": "qwen-turbo"}
    assert llmc.doc_sha(changed2) != llmc.doc_sha(DOC), "per-agent 覆盖也是内容"


# ----------------------------------------------------------------------- 校验
def test_validate_strips_client_meta():
    body = llmc.validate_doc({**copy.deepcopy(DOC), "meta": {"version": "9", "sha": "9"}})
    assert "meta" not in body, "客户端塞的 meta 一律剥掉，meta 只属于发布方盖章"
    assert body["defaults"]["model"] == "qwen-max"


def test_validate_rejects_non_object():
    with pytest.raises(llmc.LlmConfigError, match="JSON 对象"):
        llmc.validate_doc([1, 2])


def test_validate_requires_defaults():
    with pytest.raises(llmc.LlmConfigError):
        llmc.validate_doc({"agents": {}})


def test_validate_semantic_enabled_needs_url_and_model():
    bad = {"defaults": {"provider": "openai-compatible", "base_url": "http://x/v1"}}
    with pytest.raises(llmc.LlmConfigError, match="model"):
        llmc.validate_doc(bad)
    # enabled=false 就是显式停用，不必给端点
    assert llmc.validate_doc({"defaults": {"enabled": False}})


def test_validate_semantic_applies_to_overrides():
    bad = copy.deepcopy(DOC)
    bad["agents"]["regression.check"] = {"model": ""}
    with pytest.raises(llmc.LlmConfigError, match=r"regression\.check"):
        llmc.validate_doc(bad), "覆盖项把 model 清空 = 该 mode 的生效形状调不了端点"


def test_validate_schema_bounds():
    with pytest.raises(llmc.LlmConfigError, match="provider"):
        llmc.validate_doc({"defaults": {**DOC["defaults"], "provider": "gpt4"}})
    with pytest.raises(llmc.LlmConfigError, match="base_url"):
        llmc.validate_doc({"defaults": {**DOC["defaults"], "base_url": "ftp://x"}})
    with pytest.raises(llmc.LlmConfigError):
        llmc.validate_doc({**copy.deepcopy(DOC), "Triage.classify": {}})  # agents 之外的键
    badkey = copy.deepcopy(DOC)
    badkey["agents"]["Triage.classify"] = {"model": "x"}
    with pytest.raises(llmc.LlmConfigError):
        llmc.validate_doc(badkey)


# ----------------------------------------------------------------------- 解析
def test_resolve_layers_overrides_then_defaults_then_factory():
    body = llmc.validate_doc(copy.deepcopy(DOC))
    body["meta"] = {"version": "2026-01-01.1", "sha": llmc.doc_sha(body)}
    ov = llmc.resolve(body, "triage.classify")
    assert ov["model"] == "qwen-turbo", "agents 覆盖赢"
    assert ov["base_url"] == "http://llm.internal:8000/v1", "没覆盖的字段落到 defaults"
    assert ov["temperature"] == 0.2 and ov["timeout_s"] == 30.0, "defaults 也没有的落到出厂默认"
    assert ov["source"] == "push" and ov["version"] == "2026-01-01.1"
    assert ov["sha"] == llmc.doc_sha(body)
    plain = llmc.resolve(body, "monitor.scan")
    assert plain["model"] == "qwen-max"


def test_resolve_none_means_env_fallback():
    assert llmc.resolve(None, "monitor.scan") == {"enabled": False, "source": "none"}, (
        "一代都没发布过时 agent 沿用自己的环境变量 —— 这是 API 合同不是巧合"
    )


# ----------------------------------------------------------------------- 打码
def test_mask_doc_stars_api_key_without_mutating_original():
    masked = llmc.mask_doc(DOC)
    assert masked["defaults"]["api_key"] == "***"
    assert DOC["defaults"]["api_key"] == "sk-live-secret", "打码不许改原文档"
    assert "api_key" not in masked["agents"]["triage.classify"], "本来没给的键不许无中生有"
    assert masked["agents"]["triage.classify"]["model"] == "qwen-turbo"
    assert llmc.mask_doc(None) is None


# ----------------------------------------------------------------------- 消息
def test_config_message_roundtrip():
    body = llmc.validate_doc(copy.deepcopy(DOC))
    sha = llmc.doc_sha(body)
    env = llmc.make_config_message(kind=llmc.KIND_LLM, version="2026-01-01.2", sha=sha, doc=body)
    assert env["msg_type"] == "control"
    assert env["correlation_id"] == "cfg:llm_config:2026-01-01.2"
    assert env["stage"] == "none", "配置推送不属于任何任务"
    assert env["payload"]["doc"] == body, "消息带整份文档：消费侧 resolve，两条通道等价"
    kind, version, got_sha, doc = llmc.parse_config_message(env)
    assert (kind, version, got_sha) == (llmc.KIND_LLM, "2026-01-01.2", sha)
    assert doc == body


def test_parse_rejects_wrong_shapes():
    body = llmc.validate_doc(copy.deepcopy(DOC))
    env = llmc.make_config_message(kind=llmc.KIND_LLM, version="v", sha="s", doc=body)
    with pytest.raises(llmc.LlmConfigError, match="控制消息"):
        llmc.parse_config_message({**env, "msg_type": "command"})
    with pytest.raises(llmc.LlmConfigError, match="kind/version/doc"):
        llmc.parse_config_message({**env, "payload": {"kind": "llm_config"}})


# ------------------------------------------------------------- 已应用状态（消费侧）
def test_applied_roundtrip_survives_restart(plans):
    assert llmc.get_applied("monitor.scan") is None
    llmc.set_applied("monitor.scan", version="v1", sha="a" * 64, doc={"defaults": {}})
    llmc._applied.clear()  # 模拟进程重启：内存没了，盘上那份要能接上
    got = llmc.get_applied("monitor.scan")
    assert got is not None and got["version"] == "v1"


def test_applied_files_are_per_mode(plans):
    """allinone 里 12 个 agent 共享 PLANS_DIR：文件名必须带 mode_key，否则互相踩。"""
    llmc.set_applied("monitor.scan", version="v1", sha="a" * 64, doc={})
    llmc.set_applied("triage.classify", version="v2", sha="b" * 64, doc={})
    assert (plans / "llm-applied.monitor.scan.json").is_file()
    assert (plans / "llm-applied.triage.classify.json").is_file()
    assert llmc.get_applied("monitor.scan")["version"] == "v1"


def test_applied_broken_file_is_none_not_crash(plans):
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "llm-applied.reviewer.gate1.json").write_text("{broken", encoding="utf-8")
    assert llmc.get_applied("reviewer.gate1") is None


def test_applied_disk_without_sha_is_none(plans):
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "llm-applied.reviewer.gate2.json").write_text(json.dumps({"version": "v"}), "utf-8")
    assert llmc.get_applied("reviewer.gate2") is None, "没有 sha 的文件没法参与指纹收敛，视同没有"


def test_persist_failure_keeps_memory_effective(plans, monkeypatch):
    def boom(self, *a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", boom)
    llmc.set_applied("monitor.scan", version="v9", sha="c" * 64, doc={"defaults": {}})
    assert llmc.get_applied("monitor.scan")["version"] == "v9", (
        "落盘失败不许让 agent 拒绝正在生效的配置（内存已生效，重启后由拉取纠正）"
    )


def test_effective_for_reads_through_applied_state(plans):
    assert llmc.effective_for("triage.classify") == {"enabled": False, "source": "none"}
    body = llmc.validate_doc(copy.deepcopy(DOC))
    body["meta"] = {"version": "2026-01-01.9", "sha": llmc.doc_sha(body)}
    llmc.set_applied("triage.classify", version="2026-01-01.9", sha=llmc.doc_sha(body), doc=body)
    eff = llmc.effective_for("triage.classify")
    assert eff["model"] == "qwen-turbo" and eff["source"] == "push"


# ----------------------------------------------------------------------- 拉取
def test_pull_unreachable_returns_status_not_raise():
    # 端口 1 没人听：拉取失败是常态分支，必须「返回状态」而不是抛
    status, info = llmc.pull_latest_blocking("http://127.0.0.1:1", "monitor.scan", timeout_s=1.0)
    assert status == "unreachable" and "err" in info


# ------------------------------------------------------- 多份模型（models + active）
POOL: dict = {
    "defaults": {},
    "models": {
        "本地 Qwen": {
            "provider": "openai-compatible",
            "base_url": "http://qwen.internal:8000/v1",
            "model": "qwen-max",
            "api_key": "sk-qwen",
        },
        "deepseek": {"base_url": "http://ds.internal/v1", "model": "ds-v3", "temperature": 0.7},
    },
    "active": "deepseek",
}


def test_models_pool_derives_defaults_from_active():
    body = llmc.validate_doc(copy.deepcopy(POOL))
    assert body["defaults"]["model"] == "ds-v3", "defaults 必须是 active 那一份的快照"
    assert body["defaults"]["base_url"] == "http://ds.internal/v1"
    assert body["defaults"]["temperature"] == 0.7
    assert body["defaults"]["provider"] == "openai-compatible", "没写的字段落到出厂默认"
    assert llmc.model_names(body) == ["本地 Qwen", "deepseek"], "名字保留原样（允许中文与空格）"
    assert llmc.active_model(body) == "deepseek"


def test_models_client_defaults_cannot_override_active():
    smuggled = copy.deepcopy(POOL)
    smuggled["defaults"] = {"base_url": "http://evil/v1", "model": "evil-model"}
    body = llmc.validate_doc(smuggled)
    assert body["defaults"]["model"] == "ds-v3", "defaults 由发布路径按 active 重写， 客户端说了不算"


def test_resolve_model_by_name_and_unknown():
    body = llmc.validate_doc(copy.deepcopy(POOL))
    qwen = llmc.resolve_model(body, "本地 Qwen")
    assert qwen is not None and qwen["model"] == "qwen-max" and qwen["api_key"] == "sk-qwen"
    assert llmc.resolve_model(body, "nope") is None
    assert llmc.active_model({"defaults": {}}) is None, "没有模型池就没有 active"


def test_models_require_active_and_membership():
    only_pool = {"defaults": {}, "models": {"a": {"base_url": "http://x/v1", "model": "m"}}}
    with pytest.raises(llmc.LlmConfigError, match="active"):
        llmc.validate_doc(only_pool)
    with pytest.raises(llmc.LlmConfigError, match="不在 models"):
        llmc.validate_doc({**copy.deepcopy(only_pool), "active": "b"})
    with pytest.raises(llmc.LlmConfigError, match="active"):
        llmc.validate_doc({"defaults": {}, "active": "a"}), "光有 active 没有池子也是坏文档"


def test_models_each_member_must_be_callable():
    bad = {
        "defaults": {},
        "models": {"ok": {"base_url": "http://x/v1", "model": "m"}, "broken": {"base_url": "http://x/v1"}},
        "active": "ok",
    }
    with pytest.raises(llmc.LlmConfigError, match=r"models\.broken"):
        llmc.validate_doc(bad), "非 active 的那份也要能调端点，否则切过去就是坏配置"


def test_models_pool_is_masked_and_pushed_whole():
    body = llmc.validate_doc(copy.deepcopy(POOL))
    masked = llmc.mask_doc(body)
    assert masked["models"]["本地 Qwen"]["api_key"] == "***"
    assert body["models"]["本地 Qwen"]["api_key"] == "sk-qwen", "打码不许改原文档"
    env = llmc.make_config_message(kind=llmc.KIND_LLM, version="v", sha=llmc.doc_sha(body), doc=body)
    assert env["payload"]["doc"]["models"]["deepseek"]["model"] == "ds-v3", "整份文档（含全部模型）全量下发"

# ----------------------------------------------------------------------- api_key 继承（哨兵口径）

PREV = {
    "defaults": {"base_url": "http://d.internal/v1", "model": "d", "api_key": "sk-default"},
    "models": {"本地 Qwen": {"base_url": "http://q.internal/v1", "model": "qwen-max", "api_key": "sk-qwen"},
               "deepseek": {"base_url": "http://ds.internal/v1", "model": "ds-v3", "api_key": "sk-ds"}},
    "agents": {"triage.classify": {"model": "small", "api_key": "sk-agent"}},
}


def _fresh():
    return copy.deepcopy(PREV)


def test_masked_placeholder_inherits_the_real_key():
    """设置页读到的 doc 里 api_key 是 ``***``，它原样传回来时必须换回真密钥。"""
    body = {"defaults": {"base_url": "http://d.internal/v1", "model": "d", "api_key": llmc.KEEP_KEY},
            "models": {"deepseek": {"base_url": "http://ds.internal/v1", "model": "ds-v3",
                                    "api_key": llmc.KEEP_KEY, "temperature": 0.1}}}
    out = llmc.inherit_keys(body, _fresh())
    assert out["defaults"]["api_key"] == "sk-default"
    assert out["models"]["deepseek"]["api_key"] == "sk-ds"


def test_omitted_key_inherits_but_absent_prev_leaves_shape_alone():
    """省略也继承；上一代没有密钥时**不许凭空补一个空串**——那会改指纹，把同一份内容判成新一代。"""
    body = {"models": {"deepseek": {"base_url": "http://ds.internal/v1", "model": "ds-v3"},
                       "新来的那份": {"base_url": "http://new.internal/v1", "model": "new"}}}
    out = llmc.inherit_keys(body, _fresh())
    assert out["models"]["deepseek"]["api_key"] == "sk-ds"
    assert "api_key" not in out["models"]["新来的那份"], "换过名字 = 新的一份配置，密钥该重填"


def test_dash_clears_the_key_on_purpose():
    body = {"defaults": {"api_key": llmc.CLEAR_KEY}}
    assert llmc.inherit_keys(body, _fresh())["defaults"]["api_key"] == ""


def test_agents_overrides_inherit_by_mode_key():
    body = {"agents": {"triage.classify": {"model": "small", "api_key": llmc.KEEP_KEY}}}
    assert llmc.inherit_keys(body, _fresh())["agents"]["triage.classify"]["api_key"] == "sk-agent"


def test_inherit_does_not_touch_previous_doc():
    prev = _fresh()
    llmc.inherit_keys({"defaults": {"api_key": llmc.KEEP_KEY}}, prev)
    assert prev["defaults"]["api_key"] == "sk-default" and prev["models"]["deepseek"]["api_key"] == "sk-ds"

