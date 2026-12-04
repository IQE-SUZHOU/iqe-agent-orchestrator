"""运行时的构建指纹：/api/config 的 build 段是怎么定出来的。

界面「设置 → 关于」显示 Version 与构建号，靠的就是这段。规则只有一条：
**取不到的字段一律 null，界面照实写「没有构建号」，绝不编一个看起来正常的值。**

优先级：显式环境变量 > 镜像指纹文件 > 包声明 ``__version__``（源码态）。
构建号只来自指纹（镜像里的 /etc/iqe/build_info.json 或环境变量）——本机源码跑没有
构建号，因为那次运行根本没打过镜像。
"""

from __future__ import annotations

import json
import re

import pytest

from iqe_orchestrator import buildinfo

pytestmark = pytest.mark.unit

SNAPSHOT_KEYS = {"version", "build_number", "tag", "git_sha", "built_at", "image", "origin", "fingerprint_broken"}


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("IQE_VERSION", "IQE_BUILD_NUMBER", "IQE_GIT_SHA", "IQE_BUILT_AT", "IQE_IMAGE", "IQE_BUILD_INFO"):
        monkeypatch.delenv(name, raising=False)


def test_snapshot_shape_is_stable() -> None:
    snap = buildinfo.snapshot()
    assert set(snap) >= SNAPSHOT_KEYS, f"build 段字段少了：{sorted(SNAPSHOT_KEYS - set(snap))}"
    assert snap["version"], "version 不能为空：界面「关于」至少要能报出版本"


def test_source_run_has_no_build_number(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """本机源码运行没有构建号：照实给 null，别拿 git sha 冒充构建号。"""
    _clear_env(monkeypatch)
    monkeypatch.setattr(buildinfo, "_info_candidates", lambda: (tmp_path / "不存在.json",))
    snap = buildinfo.snapshot()
    assert snap["origin"] == "source"
    assert snap["build_number"] is None
    assert snap["tag"] is None
    assert snap["version"], "源码态也要能报出版本（仓库 VERSION 或包声明 __version__）"


def test_env_overrides_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("IQE_VERSION", "0.8.0")
    monkeypatch.setenv("IQE_BUILD_NUMBER", "20261204-1625-8191864-a675f11580e1")
    monkeypatch.setenv("IQE_GIT_SHA", "8191864")
    monkeypatch.setenv("IQE_BUILT_AT", "2026-12-04T08:25:00Z")
    monkeypatch.setenv("IQE_IMAGE", "172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator:v0.8.0-x")
    snap = buildinfo.snapshot()
    assert snap["origin"] == "env"
    assert snap["build_number"] == "20261204-1625-8191864-a675f11580e1"
    # tag = v<版本>-<构建号>：与 deploy/build_image.sh 打 tag 的规则是同一句话
    assert snap["tag"] == "v0.8.0-20261204-1625-8191864-a675f11580e1"
    assert snap["built_at"] == "2026-12-04T08:25:00Z"


def test_image_fingerprint_is_used(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    _clear_env(monkeypatch)
    fp = tmp_path / "build_info.json"
    fp.write_text(
        json.dumps(
            {
                "version": "0.8.0",
                "build_number": "20261204-1625-8191864-a675f11580e1",
                "git_sha": "8191864",
                "built_at": "2026-12-04T08:25:00Z",
                "image": "172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator:v0.8.0-y",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("IQE_BUILD_INFO", str(fp))
    snap = buildinfo.snapshot()
    assert snap["origin"] == "image"
    assert snap["build_number"] == "20261204-1625-8191864-a675f11580e1"
    assert snap["image"] is not None and snap["image"].endswith(":v0.8.0-y")
    # 有了构建号就必须能拼出 tag：这是「构建号 → 镜像」那条恒等式
    assert snap["tag"] == "v0.8.0-20261204-1625-8191864-a675f11580e1"


def test_broken_fingerprint_is_reported_not_hidden(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """指纹文件坏了（不是没读到）必须能看出来：否则界面显示空值，人只会以为「没构建过」。"""
    _clear_env(monkeypatch)
    fp = tmp_path / "build_info.json"
    fp.write_text("{不是 json", encoding="utf-8")
    monkeypatch.setenv("IQE_BUILD_INFO", str(fp))
    snap = buildinfo.snapshot()
    assert snap["fingerprint_broken"] is True
    assert snap["origin"] == "image"


def test_empty_build_args_do_not_forge_a_version(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Dockerfile 的 ARG 默认是空串：留空时必须退回真实包版本，而不是写出 unknown。"""
    _clear_env(monkeypatch)
    fp = tmp_path / "build_info.json"
    fp.write_text(
        json.dumps({"version": "", "build_number": "", "git_sha": "", "built_at": "", "image": ""}),
        encoding="utf-8",
    )
    monkeypatch.setenv("IQE_BUILD_INFO", str(fp))
    snap = buildinfo.snapshot()
    assert re.fullmatch(r"\d+\.\d+\.\d+", snap["version"]), f"空 build-arg 反而编出了版本：{snap['version']}"
    assert snap["version"] != "unknown"
    assert snap["build_number"] is None
    assert snap["fingerprint_broken"] is False
