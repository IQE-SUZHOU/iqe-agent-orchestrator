#!/usr/bin/env bash
# 造出「随包交付的自足运行时」：<目标>/node_modules + <目标>/bin/dsh（自带 CLI 入口）。
# 目标机上只需要 Node ≥ 22 —— 不需要 npm registry，不需要 `npm i -g @deepseek-ai/dsh`，
# 也不需要 ~/.dsh 里有任何东西。
#
# 五步，每一步都对应一个真实踩过的坑：
#  1) make-lean-tree.sh 用**纯 CLI 档**（webfetch-min）建 base 闭包。
#     带 webserver 的档（webfetch-http/webapi）一次性跑**不会退出**（webserver 吊住事件循环，
#     实测 150 s 超时 124），所以不能拿它当建树探针。
#  2) 放自带 dsh CLI：只拷 `lib/` + `package.json`（108 KB）。
#     ⚠ 整包 `cp -a` 会把它嵌套的 node_modules（518 MB 全家桶）一起拖进来。
#  3) 补 webserver 层：@deepseek-ai/dsh-host-webserver（import 探针收敛）
#     + 按**声明**闭包 compression / negotiator / undici。
#     webserver 是在 lib 顶部**静态** import compression 的，探针抓得到「本体缺失」，
#     但抓不到「本体在、子依赖不在」：实测裁剪树里 compression 有、它的 10 个子包
#     （bytes/compressible/debug→ms/destroy/on-headers/vary/safe-buffer/mime-db/content-type）
#     全不在（完整农场里它们躺在 npm 提升层），配置一改 compression: gzip 起服务就炸。
#     ⚠ 声明闭包的起点绝不能是 @deepseek-ai/dsh —— 它把全部 bundle 都声明成 dependencies，
#     实测一次就把树撑回 523 包 / 303 MB（node-pty、sharp、@vscode/ripgrep 全回来）。
#  3.5) 扫**我们自己写的 profiles/*.mjs** 的 import。
#     坑：siteops-fetch.mjs 里 `await import('undici')` 不在任何包的 dependencies 里，
#     也不在「import 每个插件包」的预收敛图上（.mjs 不是包）。用全局 dsh 跑时它由宿主的
#     node_modules 兜住；交付后变成运行时报 `Cannot find package 'undici' imported from …`
#     —— 这条是端到端验收真跑出来后才定位到的。
#  4) 用**树内自带 CLI**再试跑到退出码 0：补 `node-addon-require-builtin` /
#     `node-addon-native-custom-loader` / `node-addon-require-builtin-linux-x64-gnu`
#     这类只在运行时 require 的 native addon —— 用全局 dsh 试跑时缺口被完全掩盖
#     （这是本脚本和 make-lean-tree.sh 的关键差别）。
#  5) 终检：第 3.5 步抓到的每个裸包，必须真的躺在 <目标>/node_modules 里。
#
# 用法: build-runtime.sh <建树用的profile> <目标目录>
# 例:   SERVICE_DIRS=/path/openHarness/profiles build-runtime.sh webfetch-min ./runtime
# 体检: python3 check-tree-deps.py <目标> --enabled <(dsh --profile X --dump-config)>
set -uo pipefail
PROFILE="${1:?用法: build-runtime.sh <profile> <目标目录>}"
TARGET="$(realpath -m "${2:?需要目标目录}")"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_ROOT="$(realpath "${DSH_SRC_ROOT:-$(dirname "$(readlink -f "$(command -v dsh)")")/..}")"   # dsh 包目录（已规范化）
SRC_NM="$SRC_ROOT/node_modules"
GLOBAL_NM="$(dirname "$(dirname "$SRC_ROOT")")"   # .../lib/node_modules（@deepseek-ai 的上一级）
CLOSURE_ROOTS="${CLOSURE_ROOTS:-compression negotiator undici}"
MAX_ROUNDS="${MAX_ROUNDS:-8}"
# 自建 service 代码目录（交付包里的 profiles/）；用于静态抓 import
SERVICE_DIRS="${SERVICE_DIRS:-$(dirname "$TARGET")/profiles}"
# 可选裸包：代码里有自己的 try/catch + 明确提示（如 pg 缺了会回「缺少 pg 驱动，dsh plugin add pg」），
# 本机源里也常常根本没装 → 不算失败
OPTIONAL_SPECS="${OPTIONAL_SPECS:-pg}"

copy_pkg() { local p="$1" s
  [ -e "$TARGET/node_modules/$p/package.json" ] && return 0
  for s in "$SRC_NM" "$GLOBAL_NM"; do
    if [ -d "$s/$p" ]; then mkdir -p "$TARGET/node_modules/$(dirname "$p")"
      cp -a "$s/$p" "$TARGET/node_modules/$p" && return 0; fi
  done
  s="$(find "$SRC_NM" -mindepth 3 -maxdepth 6 -path "*/node_modules/$p" -type d 2>/dev/null | head -1)"
  [ -n "$s" ] || return 1
  mkdir -p "$TARGET/node_modules/$(dirname "$p")"; cp -a "$s" "$TARGET/node_modules/$p"; }

# 抓一个目录树里所有 .mjs/.js 引用的裸包名（含 require() / 静态 import / 动态 import()）
scan_specs() { python3 - "$1" <<'PY'
import re, sys
from pathlib import Path
SPEC = re.compile(r"""(?:require\(\s*|from\s+|import\(\s*)['"]([^'"]+)['"]""")
out = set()
for f in sorted(Path(sys.argv[1]).rglob("*")):
    if f.suffix not in (".mjs", ".js") or not f.is_file():
        continue
    if "node_modules" in f.parts or any(x.startswith(".") for x in f.parts):
        continue
    for m in SPEC.finditer(f.read_text(errors="ignore")):
        s = m.group(1)
        if s.startswith((".", "/", "node:")):
            continue
        parts = s.split("/")
        out.add("/".join(parts[:2]) if s.startswith("@") else parts[0])
print("\n".join(sorted(out)))
PY
}

# ── 1) base 闭包 ────────────────────────────────────────────────────────
if [ "${SKIP_BASE:-0}" = 1 ] && [ -d "$TARGET/node_modules/@deepseek-ai" ]; then
  echo "第 1 步跳过（SKIP_BASE=1，复用已有 $TARGET）"
else
  bash "$HERE/make-lean-tree.sh" "$PROFILE" "$TARGET" '只回复两个字：OK' || { echo "第 1 步失败"; exit 1; }
fi

# ── 2) 自带 CLI（只 lib + package.json）+ 入口 shim ──────────────────────
CLI="$GLOBAL_NM/@deepseek-ai/dsh"
[ -f "$CLI/package.json" ] || { echo "找不到 dsh CLI 包：$CLI"; exit 1; }
rm -rf "$TARGET/node_modules/@deepseek-ai/dsh"
mkdir -p "$TARGET/node_modules/@deepseek-ai/dsh"
cp "$CLI/package.json" "$TARGET/node_modules/@deepseek-ai/dsh/"
cp -a "$CLI/lib" "$TARGET/node_modules/@deepseek-ai/dsh/lib"
mkdir -p "$TARGET/bin"
cat > "$TARGET/bin/dsh" <<'SH'
#!/bin/sh
# 自带 dsh CLI 入口：不依赖全局 `npm i -g @deepseek-ai/dsh`，只需要 Node ≥ 22。
d=$(cd "$(dirname "$0")/.." && pwd)
exec node "$d/node_modules/@deepseek-ai/dsh/lib/bin.js" "$@"
SH
chmod +x "$TARGET/bin/dsh"
echo "自带 CLI：$(du -sh "$TARGET/node_modules/@deepseek-ai/dsh" | cut -f1)（没有拖入嵌套农场）"

# ── 3) webserver 层 + 第三方声明闭包 ─────────────────────────────────────
bash "$HERE/extend-lean-tree.sh" "$TARGET" "$PROFILE" @deepseek-ai/dsh-host-webserver || { echo "第 3 步失败"; exit 1; }
python3 - "$TARGET" "$SRC_NM" "$GLOBAL_NM" $CLOSURE_ROOTS <<'PY'
import json, shutil, subprocess, sys
T, SRC_NM, GLOBAL_NM = sys.argv[1], sys.argv[2], sys.argv[3]
from pathlib import Path
root = Path(T, "node_modules").resolve()

def find_src(name):
    for r in (SRC_NM, GLOBAL_NM):
        if (Path(r) / name / "package.json").is_file():
            return Path(r) / name
    out = subprocess.run(["find", SRC_NM, "-mindepth", "3", "-maxdepth", "6",
                          "-path", f"*/node_modules/{name}", "-type", "d"],
                         capture_output=True, text=True).stdout.split()
    return Path(out[0]) if out else None

added, failed, seen = [], [], set()
def closure(name):
    if name in seen:
        return
    seen.add(name)
    tgt = root / name
    if not (tgt / "package.json").is_file():
        s = find_src(name)
        if s is None:
            failed.append(name); return
        tgt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(s, tgt, symlinks=False, dirs_exist_ok=True)
        added.append(name)
    for dep in (json.loads((tgt / "package.json").read_text()).get("dependencies") or {}):
        closure(dep)

for r in sys.argv[4:]:
    closure(r)
print(f"闭包补了 {len(added)} 个第三方包：{' '.join(sorted(added)[:12])}{' …' if len(added) > 12 else ''}")
if failed:
    print("⚠ 源里找不到：", failed)
PY

# ── 3.5) 自建 service 代码的 import ─────────────────────────────────────
SPECS=()
if [ -d "$SERVICE_DIRS" ]; then
  mapfile -t SPECS < <(scan_specs "$SERVICE_DIRS")
  echo "第 3.5 步（$SERVICE_DIRS）抓到裸包：${SPECS[*]:-（无）}"
  for p in "${SPECS[@]:-}"; do
    [ -n "$p" ] || continue
    if copy_pkg "$p"; then :
    elif case " $OPTIONAL_SPECS " in *" $p "*) true;; *) false;; esac; then
      echo "   · $p 可选（代码自带报错提示），源里没有 → 跳过"
    else echo "   ⚠ 源里找不到 $p"; fi
  done
else
  echo "· 没找到 $SERVICE_DIRS，跳过第 3.5 步（交付包请传 SERVICE_DIRS=<profiles 目录>）"
fi

# ── 4) 树内 CLI 试跑收敛（关键：不是全局 dsh）───────────────────────────
norm() { grep -oE "Cannot find (module|package) '[^']+'" | sed "s/.*'\(.*\)'/\1/" | sed 's|/package\.json$||' \
         | sed -E 's#.*node_modules/((@[^/]+/)?[^/]+)/.*#\1#' | grep -E '^(@[^/]+/)?[^/]+$' | sort -u; }
for round in $(seq 1 "$MAX_ROUNDS"); do
  out=$(DSH_HOME="$TARGET/.dsh" timeout "${PROBE_TIMEOUT:-200}" "$TARGET/bin/dsh" --profile "$PROFILE" '只回复两个字：OK' 2>&1)
  rc=$?
  if [ $rc -eq 0 ]; then
    echo "第 $round 轮：树内自带 CLI 跑通 ✅"
    # ── 5) 终检：自建代码引用的每个裸包都必须在树里（探针 prompt 走不到所有分支）──
    bad=(); opt=()
    for p in "${SPECS[@]:-}" @deepseek-ai/dsh @deepseek-ai/dsh-host-webserver; do
      [ -n "$p" ] || continue
      [ -f "$TARGET/node_modules/$p/package.json" ] && continue
      case " $OPTIONAL_SPECS " in *" $p "*) opt+=("$p");; *) bad+=("$p");; esac
    done
    [ ${#opt[@]} -eq 0 ] || echo "  · 可选裸包不在树里（正常，用到时才报驱动缺失）：${opt[*]}"
    if [ ${#bad[@]} -gt 0 ]; then
      echo "  ⚠ 终检缺：${bad[*]}"; echo "  （把缺的加进 CLOSURE_ROOTS，或确认 SERVICE_DIRS 指对了目录）"; exit 1
    fi
    # 终检补一步：第三方**声明**闭包。check-tree-deps.py 的 B 类靠正则抓裸包名，且只在
    # --enabled 圈定的插件包里扫，抓不到第三方包内部的动态 import——实测漏过 execa 的
    # @sindresorhus/merge-streams：树建完终检全绿，起服务模式时 plugin-manager 直接 failed to import，
    # 日志里只留一行「1 entry did not activate」。所以这里再按声明依赖扫一遍并就地补齐。
    echo "终检补一步：第三方声明闭包"
    python3 "$(dirname "$(readlink -f "$0")")/tree-closure-audit.py" "$TARGET" --fix --profile "$PROFILE" || {
      echo "  ⚠ 第三方闭包没补干净：见上面的清单"; exit 1; }
    # 再来一遍另一个视角：不查 package.json 的声明，查**代码里写死的 import**。
    # 实测漏过的那次就是这种：dsh-hmr → @babel/code-frame → @babel/helper-validator-identifier，
    # 声明闭包那一步当时也没兜住，装配日志里只剩一行「1 entry did not activate」。
    echo "终检补一步：静态 import 视角"
    node "$(dirname "$(readlink -f "$0")")/audit-runtime-deps.mjs" "$TARGET" || {
      echo "  ⚠ 有包被静态 import 却不在树里：按上面的清单从完整 DSH 安装补齐"; exit 1; }
    echo "  ✅ 终检：自建代码 import 的裸包 + CLI + webserver 全部在位"
    echo "运行时：$(find "$TARGET/node_modules" -mindepth 2 -maxdepth 3 -name package.json | wc -l) 个包，$(du -sh "$TARGET/node_modules" | cut -f1)"
    exit 0
  fi
  slog=$(ls -t "$TARGET/.dsh/logs/"startup-*.log 2>/dev/null | head -1)
  miss=$(printf '%s\n' "$out" | norm)
  [ -n "$miss" ] || miss=$( { printf '%s\n' "$out"; [ -n "$slog" ] && tr -d '\0' < "$slog"; } | norm)
  [ -n "$miss" ] || { echo "第 $round 轮失败但不是缺包，原始输出："; printf '%s\n' "$out" | head -25; exit 1; }
  echo "第 $round 轮（树内 CLI）补：$(printf '%s ' $miss)"
  for p in $miss; do copy_pkg "$p" || echo "   ⚠ 源里找不到 $p"; done
done
echo "$MAX_ROUNDS 轮未收敛"; exit 1
