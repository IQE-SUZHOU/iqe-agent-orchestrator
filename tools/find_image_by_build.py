#!/usr/bin/env python3
"""给一个 Build Number，找出那次构建的镜像（Harbor 里按 tag 搜）。

约定（与 tools/build_stamp.py、deploy/build_image.sh 同一份）：

    镜像 tag = v<version>-<build number>

所以界面上看到的构建号（设置 → 关于 → 构建号，或 GET /api/config 的 build.build_number）
可以直接反查镜像：本脚本列 Harbor 的 tag，找出包含这个构建号的那些，顺带报 digest。

    python3 tools/find_image_by_build.py --build-number 20261204-1625-8191864-a675f11580e1
    python3 tools/find_image_by_build.py --build-number 20261204-1625 --limit 5   # 前缀也能搜
    python3 tools/find_image_by_build.py --build-number … --allinone              # 演示镜像仓库

凭据从环境或本机凭据文件取（与 deploy/*.sh 同一顺序）：HARBOR_USER / HARBOR_PASS，
或 deploy/secrets.env、~/.secrets/iqe-agent-orchestrator.env。只读 tags 列表与 manifest HEAD，
不写仓库。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY = "172.31.0.3:7777"
DEFAULT_REPO = "iqe-agent-orchestrator/iqe-agent-orchestrator"
ALLINONE_SUFFIX = "-allinone"


def _load_credentials() -> tuple[str | None, str | None]:
    user, pw = os.environ.get("HARBOR_USER"), os.environ.get("HARBOR_PASS")
    if user and pw:
        return user, pw
    for cand in (ROOT / "deploy/secrets.env", pathlib.Path.home() / ".secrets/iqe-agent-orchestrator.env"):
        if not cand.is_file():
            continue
        try:
            text = cand.read_text(encoding="utf-8")
        except OSError:
            continue
        for key, slot in (("HARBOR_USER", "user"), ("HARBOR_PASS", "pw")):
            for line in text.splitlines():
                line = line.strip()
                # 这些凭据文件两种写法都有：KEY=value 和 export KEY="value"
                if line.startswith("export "):
                    line = line[len("export ") :].lstrip()
                if not line.startswith(f"{key}="):
                    continue
                val_v = line.split("=", 1)[1].strip().strip('"').strip("'")
                if slot == "user":
                    user = user or val_v
                else:
                    pw = pw or val_v
        if user and pw:
            break
    return user, pw


def _registry() -> tuple[str, str]:
    """返回 (registry[:port], 首选协议)。凭据文件里写 http:// 的就先试 http。"""
    raw = (os.environ.get("HARBOR_REGISTRY") or DEFAULT_REGISTRY).strip()
    scheme = "https"
    if raw.startswith("http://"):
        scheme = "http"
    elif raw.startswith("https://"):
        scheme = "https"
    return raw.removeprefix("http://").removeprefix("https://").rstrip("/"), scheme


def _fetch(url: str, user: str | None, pw: str | None, method: str = "GET", accept: str | None = None):
    req = urllib.request.Request(url, method=method)
    if accept:
        req.add_header("Accept", accept)
    if user and pw:
        token = base64.b64encode(f"{user}:{pw}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
    return urllib.request.urlopen(req, timeout=20)


def _try_both(reg: str, path: str, user, pw, method="GET", accept=None, first="https"):
    """Harbor 可能挂 http 也可能挂 https：按凭据文件里的协议先试，再试另一个。"""
    last: Exception | None = None
    for scheme in (first, "http" if first == "https" else "https"):
        try:
            return _fetch(f"{scheme}://{reg}{path}", user, pw, method, accept), scheme
        except Exception as exc:  # noqa: BLE001 - 换协议再试一次，最后统一报错
            last = exc
    raise last or RuntimeError("registry 不可达")


def main() -> int:
    ap = argparse.ArgumentParser(description="按 Build Number 找镜像")
    ap.add_argument("--build-number", required=True, help="设置页里那个构建号（支持前缀）")
    ap.add_argument("--allinone", action="store_true", help="搜演示镜像仓库（*-allinone）")
    ap.add_argument("--repo", default=None, help="仓库路径，默认 iqe-agent-orchestrator/…")
    ap.add_argument("--limit", type=int, default=10, help="最多列几条")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    a = ap.parse_args()

    reg, scheme = _registry()
    repo = a.repo or (DEFAULT_REPO + (ALLINONE_SUFFIX if a.allinone else ""))
    user, pw = _load_credentials()
    try:
        resp, _ = _try_both(reg, f"/v2/{repo}/tags/list", user, pw, first=scheme)
        tags = json.loads(resp.read().decode()).get("tags") or []
    except urllib.error.HTTPError as exc:
        hint = "缺凭据或凭据不对" if exc.code in (401, 403) else "检查仓库路径"
        print(f"✗ 读 {repo} 的 tag 列表失败：HTTP {exc.code}（{hint}）")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 连不上镜像仓库 {reg}：{exc}")
        return 1

    needle = a.build_number.strip()
    hits = [t for t in tags if needle in t]
    hits.sort(reverse=True)  # tag 前缀是 v<version>-<时间>，倒序 = 新的在前
    out = []
    for tag in hits[: max(1, a.limit)]:
        digest = None
        # Harbor 存的是 OCI index：只报 docker manifest v2 的 Accept 会 404（实测踩过），
        # 所以按一组媒体类型试，取第一个给出 digest 的。
        for accept in (
            "application/vnd.oci.image.index.v1+json",
            "application/vnd.oci.image.manifest.v1+json",
            "application/vnd.docker.distribution.manifest.v2+json",
            "application/vnd.docker.distribution.manifest.list.v2+json",
        ):
            try:
                mresp, _ = _try_both(
                    reg,
                    f"/v2/{repo}/manifests/{tag}",
                    user,
                    pw,
                    method="HEAD",
                    accept=accept,
                    first=scheme,
                )
                digest = mresp.headers.get("Docker-Content-Digest")
                if digest:
                    break
            except Exception:  # noqa: BLE001 - 换下一个媒体类型再试
                continue
        out.append({"tag": tag, "image": f"{reg}/{repo}:{tag}", "digest": digest or "(取不到 digest)"})

    if a.json:
        print(json.dumps({"registry": reg, "repo": repo, "build_number": needle, "matches": out}, ensure_ascii=False))
        return 0 if out else 1
    if not out:
        print(f"✗ {reg}/{repo} 里没有任何 tag 含构建号 {needle}")
        print("  核对：设置页「关于」的构建号有没有被截断；镜像是否真推过 Harbor（PUSH=0 的构建只在本地）")
        return 1
    print(f"构建号 {needle} 在 {reg}/{repo} 里命中 {len(hits)} 个 tag：")
    for row in out:
        print(f"  tag    {row['tag']}")
        print(f"  镜像   {row['image']}")
        print(f"  digest {row['digest']}")
    print("  另外可直接看镜像标签元数据：docker inspect --format '{{index .Config.Labels \"io.iqe.build-number\"}}' <image>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
