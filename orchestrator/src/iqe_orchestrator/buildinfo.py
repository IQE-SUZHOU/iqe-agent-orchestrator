"""运行时「我是哪一版、哪一次构建」的自述。

取值顺序（先命中的说话，绝不猜）：

1. **环境变量**：``IQE_VERSION`` / ``IQE_BUILD_NUMBER`` / ``IQE_GIT_SHA`` / ``IQE_BUILT_AT``
   / ``IQE_IMAGE``。部署里想临时指认某个构建（例如把旧镜像回滚回去）就用它。
2. **镜像内的 ``build_info.json``**：Dockerfile 构建时按 build-arg 写进包目录，
   跟代码一起装进 site-packages。这是「线上这个镜像是哪次构建」的默认出处。
3. **仓库里的 ``VERSION`` 文件 + git**：本机跑 ``scripts/run_local.sh`` 的源码态。
   此时**没有构建号**——源码运行没打过镜像，构建号照实给 null，界面写「源码运行」。

约定（与 tools/build_stamp.py 同一份）：

    镜像 tag = v<version>-<build number>

所以拿着构建号去 Harbor 按 tag 搜就能找到那次构建，digest 跟着 tag 走。
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
from typing import Any

_PKG_DIR = pathlib.Path(__file__).resolve().parent


def _info_candidates() -> tuple[pathlib.Path, ...]:
    """指纹文件的候选位置（按顺序找第一个存在的）。

    每次调用现读环境变量：``IQE_BUILD_INFO`` 在进程起来之后再改也能生效（测试与
    「同一个进程临时指认另一份指纹」都靠它）。

    * ``IQE_BUILD_INFO`` —— 显式指定（测试 / 特殊部署）
    * ``/etc/iqe/…``     —— 镜像里的标准落点（Dockerfile 写在 pip install 之后，不打断依赖层缓存）
    * 包目录              —— 自建镜像或测试里的落点
    """
    out: list[pathlib.Path] = []
    explicit = _env("IQE_BUILD_INFO")
    if explicit:
        out.append(pathlib.Path(explicit))
    out.append(pathlib.Path("/etc/iqe/build_info.json"))
    out.append(_PKG_DIR / "build_info.json")
    return tuple(out)


def _env(name: str) -> str | None:
    val = (os.environ.get(name) or "").strip()
    return val or None


def _repo_version() -> tuple[str | None, pathlib.Path | None]:
    """源码态从仓库根的 VERSION 文件读版本（镜像里没这文件，读不到就返回 None）。"""
    for parent in _PKG_DIR.parents:
        vf = parent / "VERSION"
        if vf.is_file() and (parent / "orchestrator").is_dir():
            try:
                raw = vf.read_text(encoding="utf-8").strip().splitlines()
            except OSError:
                return (None, None)
            for line in raw:
                line = line.strip()
                if line and not line.startswith("#"):
                    return (line.removeprefix("v"), parent)
            return (None, None)
    return (None, None)


def _package_version() -> str | None:
    try:
        from . import __version__

        val = str(__version__).strip()
        return val or None
    except Exception:
        return None


def _shipped_info() -> tuple[dict[str, Any], bool]:
    """返回 (指纹, 是否读到了一个指纹文件)。"""
    for cand in _info_candidates():
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except Exception:
            return ({"_broken": True}, True)
        if not isinstance(data, dict):
            return ({"_broken": True}, True)
        return (data, True)
    return ({}, False)


def _git_sha(repo: pathlib.Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        )
        return out.stdout.strip() or None
    except Exception:
        return None


def snapshot() -> dict[str, Any]:
    """构建指纹。字段恒定，取不到的一律 null——界面照实显示，不编数字。"""
    info, has_fingerprint = _shipped_info()
    ok = not info.get("_broken")

    def pick(name: str, key: str) -> str | None:
        from_env = _env(name)
        if from_env:
            return from_env
        if not ok:
            return None
        val = info.get(key)
        if val is None:
            return None
        # str(None) == "None" 是看起来正常的假值：界面会显示「None」，比空更难解释
        text = str(val).strip()
        return text or None

    version = pick("IQE_VERSION", "version")
    build_number = pick("IQE_BUILD_NUMBER", "build_number")
    git_sha = pick("IQE_GIT_SHA", "git_sha")
    built_at = pick("IQE_BUILT_AT", "built_at")
    image = pick("IQE_IMAGE", "image")

    # origin 说的是「这个指纹是从哪儿来的」，跟 version 从哪读的一致：
    # 显式环境变量 > 镜像指纹 > 源码仓
    if _env("IQE_VERSION") or _env("IQE_BUILD_NUMBER"):
        origin = "env"
    elif has_fingerprint:
        origin = "image"
    else:
        origin = "source"

    if not version:
        repo_version, repo_root = _repo_version()
        version = repo_version or _package_version() or "unknown"
        if repo_root is not None and git_sha is None:
            git_sha = _git_sha(repo_root)

    tag = None
    if build_number:
        tag = build_number if build_number.startswith("v") else f"v{version}-{build_number}"

    return {
        "version": version,
        "build_number": build_number,
        "tag": tag,
        "git_sha": git_sha,
        "built_at": built_at,
        "image": image,
        "origin": origin,
        "fingerprint_broken": bool(info.get("_broken")),
    }


def version() -> str:
    return str(snapshot()["version"])
