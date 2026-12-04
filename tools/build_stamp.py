#!/usr/bin/env python3
"""Version 与 Build Number 的唯一出处（构建门禁 + 手动改版本的入口）。

为什么需要它：以前「版本」有好几份各说各话——VERSION 根本没有，
orchestrator/pyproject.toml 写 0.2.0、agents/pyproject.toml 写 0.2.0、
两个 __init__.py 写 0.1.0，界面上没有任何地方能看到「现在跑的是哪一版」。
构建号同理：tag 里有时间戳和 sha，但没有人把它当一个「构建号」用，
结果「线上这个 pod 是哪次构建出来的」只能靠猜。

这一份文件就是全部约定：

* **Version（手动）**：仓库根 ``VERSION`` 文件，一行 semver。只有人改
  （``make version-set V=0.9.0``）。改的时候本工具顺手把
  orchestrator/agents 的 ``pyproject.toml`` 与 ``__init__.__version__`` 一起改掉，
  并拒绝非 semver、拒绝版本回退（要回退得显式 ``--force``）。
* **Build Number（每次构建自动产生）**：不另立台账，它就是这次构建产物的镜像 tag
  去掉 ``v<version>-`` 前缀之后那一段——``<时间>-<git 短 sha>[-dirty]-<内容哈希>``。
  于是「构建号 ↔ 镜像」是恒等关系：

      镜像 tag = v<version>-<build number>
      在 Harbor 里按 tag 搜这个字符串就能找到那一次构建（digest 跟着 tag 走）

  内容哈希是必需的：同 tag 重推时节点上的旧镜像缓存不会失效（Harbor 同 tag 覆盖
  不会通知 kubelet），所以 tag 必须随内容变。曾经踩过两个坑，都在这里防住：
  1. 有人删了文件还没提交（git status 里的 D），哈希工具打不开文件 → 整条发布
     死在算 tag 这一步，报错看不出跟镜像有什么关系 → 现在跳过缺失文件并计数。
  2. 输入为空算出来的 sha256（e3b0c442…）长得像个正常哈希，会让不同构建拿到同一个
     tag → 现在文件数不够 100 个直接拒绝。

用法::

    python3 tools/build_stamp.py version                 # 0.8.0
    python3 tools/build_stamp.py check                   # 版本一致性门禁（构建前自动跑）
    python3 tools/build_stamp.py set-version 0.9.0       # 手动升版本（同步四处声明）
    python3 tools/build_stamp.py build-number            # 20261204-1612-8191864-1f2e3d4c9a0b
    python3 tools/build_stamp.py build-info --json       # 一次构建的完整指纹
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
#: 版本声明的落点：一处手动源 + 三处跟着走的副本
DECLARATIONS = (
    ("orchestrator/pyproject.toml", re.compile(r'^version = "[^"]+"$', re.M)),
    ("agents/pyproject.toml", re.compile(r'^version = "[^"]+"$', re.M)),
    ("orchestrator/src/iqe_orchestrator/__init__.py", re.compile(r'^__version__ = "[^"]+"$', re.M)),
    ("agents/src/iqe_agents/__init__.py", re.compile(r'^__version__ = "[^"]+"$', re.M)),
)
#: 构建内容哈希至少要数到这么多文件，否则认为输入异常（见模块文档第 2 条坑）
MIN_HASH_FILES = 100


def _git(*args: str) -> str:
    try:
        out = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, check=True, text=True
        )
        return out.stdout.strip()
    except Exception:  # noqa: BLE001 - 没有 git（发布包、只读快照）也要能报出指纹
        return ""


def read_version() -> str:
    if not VERSION_FILE.is_file():
        raise SystemExit(f"✗ 缺少版本源文件 {VERSION_FILE}（一行 semver，例 0.8.0）")
    raw = VERSION_FILE.read_text(encoding="utf-8").strip()
    lines = [x.strip() for x in raw.splitlines() if x.strip() and not x.strip().startswith("#")]
    if len(lines) != 1:
        raise SystemExit(f"✗ {VERSION_FILE} 应当只有一行版本号，实际 {len(lines)} 行")
    v = lines[0].removeprefix("v")
    if not SEMVER_RE.match(v):
        raise SystemExit(f"✗ 版本号 {v!r} 不是 semver（要 x.y.z，不要 pre-release 后缀）")
    return v


def git_sha() -> str:
    sha = _git("rev-parse", "--short", "HEAD") or "nogit"
    # 工作区脏不脏直接体现在构建号里：脏构建出来的镜像与任何提交都对不上，必须看得出来
    try:
        dirty = subprocess.run(["git", "diff", "--quiet"], cwd=ROOT, capture_output=True).returncode != 0
    except Exception:  # noqa: BLE001 - 没有 git 时按「不脏」处理，构建号里已经写了 nogit
        dirty = False
    return f"{sha}{'-dirty' if dirty else ''}"


def content_hash() -> str:
    """tracked 文件内容指纹（与历史 tag 规则逐字节一致，旧 tag 仍然可解释）。"""
    raw = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout
    paths = [p.decode() for p in raw.split(b"\0") if p]
    paths.sort()
    buf = []
    counted = 0
    for rel in paths:
        fp = ROOT / rel
        try:
            digest = hashlib.sha256(fp.read_bytes()).hexdigest()
        except OSError:
            continue  # 删了还没提交：跳过，但下面按实际读到的文件数把关
        counted += 1
        buf.append(f"{digest}  {rel}\n")  # 两个空格 = sha256sum 的输出格式
    if counted < MIN_HASH_FILES:
        raise SystemExit(
            f"✗ 构建内容哈希输入异常（只数到 {counted} 个文件，仓库 tracked 文件应远超此数）"
        )
    return hashlib.sha256("".join(buf).encode()).hexdigest()[:12]


def build_number(with_content_hash: bool = True) -> str:
    stamp = dt.datetime.now().astimezone().strftime("%Y%m%d-%H%M")
    parts = [stamp, git_sha()]
    if with_content_hash:
        parts.append(content_hash())
    return "-".join(parts)


def check() -> int:
    v = read_version()
    bad = []
    for rel, pat in DECLARATIONS:
        fp = ROOT / rel
        if not fp.is_file():
            bad.append(f"{rel}: 文件不存在")
            continue
        m = pat.search(fp.read_text(encoding="utf-8"))
        if not m:
            bad.append(f"{rel}: 找不到版本声明行")
            continue
        declared = re.search(r'"([^"]+)"', m.group(0)).group(1)
        if declared != v:
            bad.append(f"{rel}: 写的是 {declared}，VERSION 是 {v}")
    if bad:
        print("✗ 版本声明不一致：")
        for b in bad:
            print(f"   - {b}")
        print("   修法：make version-set V=<新版本>（它会把这四处一起改掉）")
        return 1
    print(f"✓ 版本一致：VERSION 与包声明都是 {v}（构建号不记账，它就是镜像 tag 的主体）")
    return 0


def set_version(new: str, force: bool = False) -> int:
    old = read_version()
    new = new.removeprefix("v")
    if not SEMVER_RE.match(new):
        raise SystemExit(f"✗ 目标版本 {new!r} 不是 semver（例 0.9.0）")
    if tuple(int(x) for x in new.split(".")) < tuple(int(x) for x in old.split(".")) and not force:
        raise SystemExit(f"✗ 拒绝版本回退 {old} → {new}（确实要回退就加 --force）")
    for rel, pat in DECLARATIONS:
        fp = ROOT / rel
        text = fp.read_text(encoding="utf-8")
        m = pat.search(text)
        if not m:
            raise SystemExit(f"✗ {rel} 里找不到版本声明行，不敢猜")
        if len(pat.findall(text)) != 1:
            raise SystemExit(f"✗ {rel} 里有 {len(pat.findall(text))} 处版本声明，先人工确认")
        # 只换引号里的值，保留声明形式：pyproject 里是 version = "x"，__init__.py 里是
        # __version__ = "x"。曾经把后者改成了前者，__version__ 直接消失（本工具自己的坑）。
        new_line = re.sub(r'"[^"]*"', f'"{new}"', m.group(0), count=1)
        fp.write_text(text[: m.start()] + new_line + text[m.end() :], encoding="utf-8")
        print(f"   改 {rel}")
    VERSION_FILE.write_text(f"{new}\n", encoding="utf-8")
    print(f"✓ 版本 {old} → {new}（VERSION + 两个 pyproject + 两个 __init__ 已同步）")
    print("  提醒：接口有变化就按 docs/api/README.md 的四步舞记一行 docs/api/CHANGELOG.md")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Version 与 Build Number 的唯一出处")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("version", help="打印当前 Version")
    sub.add_parser("check", help="版本一致性门禁（构建脚本会自动跑）")
    p_set = sub.add_parser("set-version", help="手动改版本")
    p_set.add_argument("version")
    p_set.add_argument("--force", action="store_true", help="允许版本回退")
    p_bn = sub.add_parser("build-number", help="打印这次构建的构建号（= 镜像 tag 去掉版本前缀）")
    p_bn.add_argument(
        "--no-content-hash", action="store_true", help="只用 时间 + git sha（更短的 tag）"
    )
    p_info = sub.add_parser("build-info", help="打印一次构建的完整指纹")
    p_info.add_argument("--json", action="store_true", help="输出 JSON（给脚本取用）")
    a = ap.parse_args()

    if a.cmd == "version":
        print(read_version())
        return 0
    if a.cmd == "check":
        return check()
    if a.cmd == "set-version":
        return set_version(a.version, a.force)
    if a.cmd == "build-number":
        print(build_number(with_content_hash=not a.no_content_hash))
        return 0
    v = read_version()
    bn = build_number()
    info = {
        "version": v,
        "build_number": bn,
        "tag_convention": f"v{v}-{bn}",
        "git_sha": git_sha(),
        "built_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if a.json:
        print(json.dumps(info, ensure_ascii=False))
    else:
        for k, val in info.items():
            print(f"{k}={val}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
