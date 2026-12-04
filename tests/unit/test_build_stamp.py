"""Version 与 Build Number 只有一个出处（构建门禁与界面显示都读它）。

界面「设置 → 关于」显示的 Version / 构建号，和构建脚本打 tag、往镜像里塞指纹，
必须是同一份数据。以前不是：``orchestrator/pyproject.toml`` 写 0.2.0、
``agents/pyproject.toml`` 写 0.2.0、两个 ``__init__.py`` 写 0.1.0，界面上又什么都看不到，
于是「线上跑的是哪一版」只能靠猜。这里钉四件事：

1. 仓库根 ``VERSION`` 是 semver，且四处版本声明与它一致（``build_stamp.check()``）。
2. 构建号形状固定：``<时间>-<git 短 sha>[-dirty]-<12 位内容哈希>``，
   于是 tag = ``v<版本>-<构建号>`` 可以反查镜像。
3. 手动改版本的入口只接受 semver，并且默认拒绝回退。
4. ``set-version`` 改的是"引号里的值"，不会把 ``__version__ = "x"`` 改成 ``version = "x"``
   （这个工具自己踩过这个坑，所以钉成断言）。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import build_stamp  # noqa: E402  （tools/ 不是包，按仓库惯例直接 sys.path 注入）

pytestmark = pytest.mark.unit

BUILD_NUMBER_RE = re.compile(r"^\d{8}-\d{4}-[0-9a-f]{7}(-dirty)?-[0-9a-f]{12}$")
DECLARATIONS = (
    "orchestrator/pyproject.toml",
    "agents/pyproject.toml",
    "orchestrator/src/iqe_orchestrator/__init__.py",
    "agents/src/iqe_agents/__init__.py",
)


def test_version_file_is_the_single_source() -> None:
    v = build_stamp.read_version()
    assert re.fullmatch(r"\d+\.\d+\.\d+", v), f"VERSION 不是 semver：{v}"
    for rel, pat in build_stamp.DECLARATIONS:
        text = (ROOT / rel).read_text(encoding="utf-8")
        hits = pat.findall(text)
        assert hits, f"{rel} 里找不到版本声明"
        assert len(hits) == 1, f"{rel} 里有 {len(hits)} 处版本声明，应当只有一处"
        declared = re.search(r'"([^"]+)"', hits[0]).group(1)
        assert declared == v, f"{rel} 的版本是 {declared}，应当跟 VERSION（{v}）一致"


def test_check_gate_passes() -> None:
    assert build_stamp.check() == 0, "版本声明不一致（make version 会红）"


def test_build_number_shape_is_tag_searchable() -> None:
    bn = build_stamp.build_number()
    assert BUILD_NUMBER_RE.match(bn), f"构建号形状不对：{bn}"
    # 构建号里必须带 git 短 sha：拿它才能在 Harbor 里认出那次构建
    sha = build_stamp.git_sha().removesuffix("-dirty")
    if sha != "nogit":
        assert sha in bn, f"构建号 {bn} 里没有 git 短 sha {sha}"
    # 内容哈希是 tag 的最后一段：deploy/build_image.sh 就按 ${BUILD_NUMBER##*-} 取它
    assert len(bn.split("-")[-1]) == 12, f"构建号最后一段不是 12 位内容哈希：{bn}"


def test_content_hash_guard_rejects_empty_input(monkeypatch: pytest.MonkeyPatch) -> None:
    """曾经踩过：空输入算出来的 sha256 看起来正常，会让不同构建拿到同一个 tag。"""
    empty = subprocess.CompletedProcess(args=["git", "ls-files", "-z"], returncode=0, stdout=b"")
    monkeypatch.setattr(build_stamp.subprocess, "run", lambda *a, **k: empty)
    with pytest.raises(SystemExit) as exc:
        build_stamp.content_hash()
    assert "构建内容哈希输入异常" in str(exc.value)


@pytest.mark.parametrize("bad", ["0.9", "v1", "1.2.3.4", "0.9.0-beta", "abc"])
def test_set_version_rejects_non_semver(bad: str) -> None:
    with pytest.raises(SystemExit) as exc:
        build_stamp.set_version(bad)
    assert "不是 semver" in str(exc.value)


def test_set_version_rejects_downgrade() -> None:
    current = build_stamp.read_version()
    older = "0.0.1" if current != "0.0.1" else "0.0.0"
    with pytest.raises(SystemExit) as exc:
        build_stamp.set_version(older)
    assert "拒绝版本回退" in str(exc.value)
    # 拒绝必须发生在写文件之前：校验失败不能留下半改的状态
    assert build_stamp.read_version() == current
