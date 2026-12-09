#!/usr/bin/env python3
"""档位里的每个模型 provider 都必须能回答「请求时凭据从哪来」——缺一行就是助手回空话。

真实踩过的坑（2026-12-08）：给档位加了一路 IQE 网关 provider，只写了 ``X-IQE-Client`` 头。
DSH 侧一切正常——``/health`` 说 provider=iqe-llm、``/v1/models`` 也挂在它上面——但每次回答都是
**空内容 + 0 token**。会话记录里躺着真正的原因：``No API key for provider: iqe-llm``。
DSH 允许「故意不带凭据」的 route，可 openai-completions 这一层自己坚持要一个 key 或
``Authorization`` 头，缺了就整条问答线哑掉，而且哑得非常安静。

所以这条检查只看一件事：每个 provider 块里必须有 ``apiKeyEnv:`` 或一个 ``Authorization:`` 头。
纯文本按缩进扫，不依赖 YAML（这些档位里有 ``!!js`` 这种自定义 tag，标准解析器本来就读不动）。

用法：``python3 check-provider-auth.py [档位目录根]``（默认脚本所在目录的 ../profiles）
"""

from __future__ import annotations

import sys
from pathlib import Path

KEYS = ("apiKeyEnv:", "Authorization:")


def scan(text: str) -> list[tuple[str, str, bool, list[str]]]:
    """返回 [(档位, provider 名, 有没有凭据来源, 缺什么)]。"""
    out: list[tuple[str, str, bool, list[str]]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip() == "providers:":
            indent = len(ln) - len(ln.lstrip())
            j = i + 1
            while j < len(lines):
                cur = lines[j]
                stripped = cur.strip()
                if not stripped or stripped.startswith("#"):
                    j += 1
                    continue
                cur_indent = len(cur) - len(cur.lstrip())
                if cur_indent <= indent or stripped.startswith("- id:"):
                    break
                if cur_indent == indent + 2 and stripped.endswith(":"):
                    name = stripped[:-1].strip()
                    k = j + 1
                    found: list[str] = []
                    while k < len(lines):
                        nxt = lines[k]
                        if nxt.strip() and not nxt.strip().startswith("#"):
                            ni = len(nxt) - len(nxt.lstrip())
                            if ni <= cur_indent:
                                break
                        for key in KEYS:
                            if key in nxt:
                                found.append(key.rstrip(":"))
                        k += 1
                    out.append((name, "", bool(found), found))
                    j = k
                    continue
                j += 1
            i = j
            continue
        i += 1
    return out


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "profiles"
    bad: list[str] = []
    total = 0
    for patch in sorted(root.glob("*/cordis.patch.yml")):
        profile = patch.parent.name
        for name, _, ok, found in scan(patch.read_text(encoding="utf-8")):
            total += 1
            mark = "✓" if ok else "✗"
            print(f"  {mark} {profile} / {name}: 凭据来源 {found or '没有'}")
            if not ok:
                bad.append(f"{profile} / {name}")
    print(f"共 {total} 路 provider，缺凭据来源 {len(bad)} 路")
    if bad:
        print("缺的那几路会让助手回空话（No API key for provider）。每路补一行：")
        print("    apiKeyEnv: <环境变量名>        # 有真凭据时")
        print("    Authorization: Bearer <值>     # 内网互信、不需要真凭据时")
        for item in bad:
            print(f"  - {item}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
