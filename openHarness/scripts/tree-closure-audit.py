#!/usr/bin/env python3
"""审计「树里已有的第三方包，自己声明的依赖却不在树里」——check-tree-deps.py 的盲区补充。

为什么需要它：check-tree-deps.py 的 B 类靠「从 js 里正则取裸模块名」，扫描范围限制在
--enabled 圈定的插件包里；第三方包**内部**的动态 import 抓不到（execa 的
`await import('./io/output-async.js')` 里再 require `@sindresorhus/merge-streams`）。
实测后果：树建完、终检说「全部在位」，服务模式起服务时 plugin-manager 直接
`failed to import`，日志里 `dsh: warning: 1 entry did not activate`。

判定口径与构建脚本一致：**以真跑为准，静态信号用来提前圈范围**。

用法：
  tree-closure-audit.py <树目录>                    只报告（有缺口就退出码 1）
  tree-closure-audit.py <树目录> --fix              报告并调 extend-lean-tree.sh 补齐，补完复检
  tree-closure-audit.py <树目录> --fix --profile X  指定补包时的探测档（默认 webfetch-min）

跳过名单（声明了但这条配置路径根本不会加载，补了只涨体积）：
  · 跨平台原生二进制与可选增强：koffi(Windows 沙箱)、node-pty、sharp(附件)、@vscode/ripgrep
  · 用不到的 provider SDK：@anthropic-ai/*、@google/*、@aws-sdk/*、@smithy/*、@mistralai/*
  · 纯类型包：type-fest、typebox、@types/*（运行时没人 import 它们）
"""
import json
import subprocess
import sys
from pathlib import Path

SKIP_EXACT = {"koffi", "node-pty", "sharp", "@vscode/ripgrep", "type-fest", "typebox"}
# @types/* 是纯声明文件：运行时没人 import 它，Node 也不认它做依赖解析
SKIP_PREFIX = ("@anthropic-ai/", "@aws-sdk/", "@smithy/", "@google/", "@mistralai/", "@types/")
# 声明方自己就是禁用的插件包：它们要的第三方不用管
SKIP_OWNERS = {"@deepseek-ai/dsh-subprocess-local", "@deepseek-ai/dsh-attachment-local",
               "@deepseek-ai/dsh-tool-fs-search", "@deepseek-ai/dsh-sandbox-windows-acl",
               "@deepseek-ai/dsh-fs-local"}


def skipped(name: str) -> bool:
    return name in SKIP_EXACT or name.startswith(SKIP_PREFIX)


def scan(tree: Path) -> dict[str, set[str]]:
    """返回 {缺失包名: {是谁声明的}}。"""
    nm = tree / "node_modules"
    gaps: dict[str, set[str]] = {}
    for pkg in sorted(nm.rglob("package.json")):
        rel = pkg.relative_to(nm).parts
        if len(rel) != 2:                       # 只看顶层 <包>/package.json（本树是扁平农场）
            continue
        try:
            data = json.loads(pkg.read_text(encoding="utf-8"))
        except Exception:
            continue
        owner = data.get("name") or rel[0]
        if owner in SKIP_OWNERS:
            continue
        for dep in (data.get("dependencies") or {}):
            if skipped(dep) or (nm / dep).is_dir():
                continue
            gaps.setdefault(dep, set()).add(owner)
    return gaps


def report(gaps: dict[str, set[str]]) -> None:
    print(f"■ 第三方声明缺失 {len(gaps)} 个（树里有这个包，它声明的依赖却不在树里）：")
    for dep in sorted(gaps):
        print(f"    {dep:38s} ← {', '.join(sorted(gaps[dep]))[:76]}")


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0 if len(sys.argv) > 1 else 2
    tree = Path(sys.argv[1]).resolve()
    nm = tree / "node_modules"
    if not nm.is_dir():
        print(f"树里没有 node_modules：{nm}")
        return 2

    gaps = scan(tree)
    if not gaps:
        print("✅ 第三方声明闭包无缺口")
        return 0
    report(gaps)

    if "--fix" not in sys.argv:
        return 1

    profile = "webfetch-min"
    if "--profile" in sys.argv:
        profile = sys.argv[sys.argv.index("--profile") + 1]
    script = Path(__file__).resolve().parent / "extend-lean-tree.sh"

    # 补一轮会冒出新的声明缺口（补了 cacheable-request，它自己又声明 normalize-url），
    # 所以要迭代；没有进展就停，别绕圈。
    for round_no in range(1, 4):
        print(f"\n第 {round_no} 轮：调 {script.name} 补齐 {len(gaps)} 个（探测档 {profile}）…")
        if subprocess.run(["bash", str(script), str(tree), profile, *sorted(gaps)]).returncode != 0:
            print("补包失败")
            return 1
        left = scan(tree)
        if not left:
            print("✅ 补完复检：第三方声明闭包无缺口")
            return 0
        if {k for k in left} == {k for k in gaps}:      # 一个都没补上 = 源里没有，别再试
            print(f"■ 补不动 {len(left)} 个（源里也找不到，或需要联网装）：{', '.join(sorted(left))}")
            print("   判定口径是「以真跑为准」：隔离验收里服务模式真问 + 日志无缺包那两条会兜底。")
            return 0
        gaps = left

    report(gaps)
    print("   三轮没收敛，人工看一眼上面这份清单")
    return 1


if __name__ == "__main__":
    sys.exit(main())
