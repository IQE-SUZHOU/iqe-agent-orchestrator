#!/usr/bin/env python3
"""体检一棵 node_modules 是否自足：找出"被依赖/被引用但不在树里"的包。

用法：
  dsh --profile webfetch-webapi --dump-config > /tmp/dump.txt
  check-tree-deps.py <树目录> [--enabled /tmp/dump.txt] [--service <profiles 目录>]

例：check-tree-deps.py /path/openHarness/runtime \\
      --enabled /tmp/dump.txt --service /path/openHarness/profiles

三类信号（**判定以真跑为准**，静态信号用来提前圈范围）：
  A 声明缺失：包声明了 dependencies 但整棵树（含嵌套 node_modules）里都没有。
    **最小化裁剪下这是正常结果**——bundle 把全部兄弟插件都声明成 dependencies，
    禁用的那些根本不会加载，所以 A 类几十上百个不用管。
  B 代码引用缺失：js 里正则取出的裸模块名，树里找不到。**真正值钱的一类**——
    `require('node-addon-require-builtin')` / `await import('undici')` 这种运行时才走到的
    引用，import 试跑与 --dump-config 都抓不到。
    加 `--enabled` 把扫描限制在真会被加载的包上（噪音从上百降到个位数）；
    加 `--service` 把**我们自己写的 profiles/*.mjs** 也扫进来（undici 就是这么抓到的）。
  C 可选依赖缺失：跨平台二进制/可选增强，本机不用的可以不补。

退出码：0 = B 类无缺口（A/C 不影响）；1 = B 类有缺口，需人工确认是不是可选。
"""
import json
import re
import sys
from pathlib import Path

BUILTIN = set("""node:fs node:path node:url node:module node:worker_threads node:child_process node:crypto
node:os node:util node:http node:https node:net node:tls node:dns node:zlib node:stream node:events
node:buffer node:assert node:readline node:process node:v8 node:perf_hooks node:test node:sqlite
node:inspector node:repl node:tty node:string_decoder node:querystring node:punycode node:timers
fs path url module worker_threads child_process crypto os util http https net tls dns zlib stream
events buffer assert readline process v8 perf_hooks test sqlite inspector repl tty string_decoder
""".split())
SPEC = re.compile(r"""(?:require\(\s*|from\s+|import\(\s*)['"]([^'"]+)['"]""")
# 代码里自己 try/catch 并给出安装提示的裸包 → 缺了不算失败
OPTIONAL = {"pg"}      # 可用 --optional a,b 追加


def pkg_of(spec: str) -> str:
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") else parts[0]


def specs_in(text: str):
    for spec in SPEC.findall(text):
        if spec in BUILTIN or spec.startswith((".", "/", "file:", "data:", "#")):
            continue
        yield pkg_of(spec)


def main() -> int:
    tree = Path(sys.argv[1]).resolve() / "node_modules"
    if not tree.is_dir():
        print(f"找不到 {tree}")
        return 2
    only_scope = sys.argv[sys.argv.index("--scope") + 1] if "--scope" in sys.argv else None
    service_dir = Path(sys.argv[sys.argv.index("--service") + 1]).resolve() if "--service" in sys.argv else None
    if "--optional" in sys.argv:
        OPTIONAL.update(x for x in sys.argv[sys.argv.index("--optional") + 1].split(",") if x)

    # present = 整棵树里任何一层出现过的包名（Node 会去嵌套 node_modules 里找，不能只看顶层）
    present, top = set(), set()
    for pj in tree.rglob("package.json"):
        rel = pj.parent.relative_to(tree).parts
        if not rel or len(rel) > 6:
            continue
        if rel[0].startswith("@"):
            if len(rel) < 2:
                continue
            name, rest = "/".join(rel[:2]), rel[2:]
        else:
            name, rest = rel[0], rel[1:]
        # 名字后面只能再有 node_modules/<pkg>（嵌套依赖），否则是包内部目录
        if rest and rest[0] != "node_modules":
            continue
        present.add(name)
        if not rest:
            top.add(name)

    declared, referenced, optional = {}, {}, {}
    for name in sorted(top):
        if only_scope and not name.startswith(only_scope):
            continue
        pkg_dir = tree / name
        try:
            meta = json.loads((pkg_dir / "package.json").read_text())
        except Exception:
            continue
        for dep in (meta.get("dependencies") or {}):        # 硬依赖
            if dep not in present:
                declared.setdefault(dep, []).append(f"{name} [dependencies]")
        for dep in (meta.get("optionalDependencies") or {}):  # 可选：缺了正常
            if dep not in present:
                optional.setdefault(dep, []).append(name)
        for f in pkg_dir.rglob("*.js"):
            if "node_modules" in f.parts or not (f.parent.name == "lib" or f.parent == pkg_dir):
                continue
            try:
                text = f.read_text(errors="ignore")
            except Exception:
                continue
            for dep in specs_in(text):
                if dep not in present and dep != name:
                    referenced.setdefault(dep, set()).add(name)

    # 自建 service 代码（profiles/*.mjs）：不在任何依赖图里，必须单独扫
    if service_dir:
        for f in sorted(service_dir.rglob("*")):
            if f.suffix not in (".mjs", ".js") or "node_modules" in f.parts:
                continue
            for dep in specs_in(f.read_text(errors="ignore")):
                if dep not in present:
                    referenced.setdefault(dep, set()).add(f"自建代码 {f.relative_to(service_dir)}")
        print(f"--service：已扫自建代码 {service_dir}")

    enabled = None
    if "--enabled" in sys.argv:
        txt = Path(sys.argv[sys.argv.index("--enabled") + 1]).read_text()
        enabled = set(re.findall(r"^  name: '(@[a-z0-9-]+/[a-z0-9._-]+)'", txt, re.M))
        enabled |= {"@deepseek-ai/dsh", "@deepseek-ai/dsh-app-boot", "@deepseek-ai/dsh-base"}
        print(f"--enabled：B 类只报这 {len(enabled)} 个真会加载的包（+ 宿主 dsh/dsh-app-boot/dsh-base）")
        referenced = {d: w for d, w in referenced.items()
                      if any(src in enabled or src.startswith("自建代码") for src in w)}

    hard = {d: w for d, w in referenced.items() if d not in OPTIONAL}
    soft = {d: w for d, w in referenced.items() if d in OPTIONAL}

    print(f"树：{tree.parent}  包数（顶层 {len(top)} / 含嵌套 {len(present)}）  扫描范围 {only_scope or '全部'}")
    if declared:
        print(f"\n□ A 声明缺失（最小化裁剪的正常结果，共 {len(declared)} 个；只有运行时报错才补）")
        for dep, who in sorted(declared.items())[:15]:
            print(f"  {dep:45s} ← {', '.join(sorted(who)[:2])}")
        if len(declared) > 15:
            print(f"  … 其余 {len(declared) - 15} 个略")
    else:
        print("\n■ A 声明缺失：无")
    if optional:
        print(f"\n□ C 可选依赖缺失（{len(optional)} 个：跨平台二进制/可选增强，本机不用就不补）")
        for dep, who in sorted(optional.items())[:10]:
            print(f"  {dep:45s} ← {', '.join(sorted(who)[:2])}")
    if soft:
        print(f"\n□ B-可选 代码引用但不在树里（代码自带 try/catch 提示，缺了不影响启动：{', '.join(sorted(soft))}）")
        for dep, who in sorted(soft.items()):
            print(f"  {dep:45s} ← {', '.join(sorted(who)[:3])}")
    if hard:
        print(f"\n❌ B 代码引用但树里没有（{len(hard)} 个，跑起来会报 Cannot find module/package）")
        for dep, who in sorted(hard.items()):
            print(f"  {dep:45s} ← {', '.join(sorted(who)[:3])}")
    else:
        print("\n■ B 代码引用缺失：无")
    print("\n结论：" + ("❌ B 类有缺口 → 用 build-runtime.sh 的 copy_pkg 补进树" if hard
                     else "✅ A 类不算病，B 类无缺口"))
    print("（最终判定仍以运行 `runtime/bin/dsh --profile <p> '只回复 OK'` 与起服务真问一次为准）")
    return 1 if hard else 0


if __name__ == "__main__":
    sys.exit(main())
