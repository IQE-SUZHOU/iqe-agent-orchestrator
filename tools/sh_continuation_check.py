#!/usr/bin/env python3
"""shell 续行里插注释的门：把「命令被就地截断」这一类当场抓出来。

为什么会出这一类：反斜杠续行的中间插一行注释，注释吃掉那一行剩下的部分，
而注释行通常不带反斜杠——于是这条**逻辑命令到此结束**。前半截往往是
`env A=1 B=2 \\` 这种只有赋值、没有程序的样子，shell 就把它当成 `env` 本身，
把整份环境打印出去；后半截（`VAR=3 prog --flag`）变成另一条命令，前面那些
`HOME=`、`DSH_HOME=`、`DSH_TOKEN=` 一个都不带上。

2026-12-11 线上实测就是这样：allinone 的 entrypoint 里给助手加并发开关时把三行
说明写在 `runuser … env … \\` 的续行中间，助手起来报
`profile "webfetch-webapi" does not exist`（DSH_HOME 丢了），聊天页显示
「助手服务没连上（http://127.0.0.1:3401 不可达）」，容器 stdout 里反而多出整份环境。

判定：任意物理行的前一行若以反斜杠结尾（即处在续行中），而这一行去掉缩进后是
注释——报出来。续行里的注释几乎不可能是有意的：它只会把命令切断。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# 只有这两类前一行才算「处在续行中」：行尾反斜杠（可跟空白）
_CONTINUATION = re.compile(r"\\\s*$")
_COMMENT = re.compile(r"^\s*#")
# 反斜杠在字符串/引号内的情况由 shell 自己处理；这里只关心行尾形状，够用。
_SKIP_DIRS = (".git", "node_modules", "runtime", ".venv", "__pycache__", "dist", ".dsh", ".run-wt")


def scan_file(path: Path) -> list[tuple[int, str, str]]:
    """返回 [(行号, 命中的注释行, 它前面的续行)]。行号 1 起。"""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (UnicodeDecodeError, OSError):
        return []
    hits: list[tuple[int, str, str]] = []
    for idx, line in enumerate(lines):
        if idx == 0:
            continue  # shebang 永远安全
        prev = lines[idx - 1]
        if not _CONTINUATION.search(prev):
            continue
        if not _COMMENT.match(line):
            continue
        hits.append((idx + 1, line.strip(), prev.strip()))
    return hits


def iter_scripts(root: Path) -> list[Path]:
    if root.is_file():
        return [root] if root.suffix == ".sh" else []
    out: list[Path] = []
    for path in sorted(root.rglob("*.sh")):
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        out.append(path)
    return out


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv[1:]] or [Path("deploy"), Path("scripts")]
    missing = [r for r in roots if not r.exists()]
    if missing:
        print(f"跳过不存在的目录：{', '.join(str(m) for m in missing)}")
    total_files = 0
    total_hits: list[tuple[Path, tuple[int, str, str]]] = []
    for root in roots:
        for script in iter_scripts(root):
            total_files += 1
            for line_no, comment, prev in scan_file(script):
                total_hits.append((script, (line_no, comment, prev)))

    print(f"扫描 {total_files} 个 shell 脚本")
    if not total_hits:
        print("✓ 没有一条注释插在反斜杠续行中间")
        return 0

    print(f"\n✗ {len(total_hits)} 处注释插在续行中间（会把那条命令就地切断）：")
    for script, (line_no, comment, prev) in total_hits:
        print(f"\n  {script}:{line_no}")
        print(f"      上一行（续行）：{prev[:120]}")
        print(f"      这一行（注释）：{comment[:120]}")
        print("      后果：命令到此结束；后面的参数与命令变成另一条，前面赋值全部丢失。")
    print("\n修法：把注释挪到整条命令之前，续行里只留参数与最后的程序。")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
