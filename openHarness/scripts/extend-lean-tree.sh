#!/usr/bin/env bash
# 给已经建好的精简树（make-lean-tree.sh 的产物）追加插件包，并把它的 import 图收敛干净。
# 为什么需要它：make-lean-tree.sh 靠"一次性 CLI 试跑的退出码"判定成功，所以只能用
# 纯 CLI 档（如 webfetch-min）来建；webfetch-http / webfetch-webapi 这种带 webserver 的档
# 一次性跑不会退出（webserver 吊住事件循环），只能先建最小树、再把 webserver 那层补进来。
#
# 用法: extend-lean-tree.sh <树目录> <用来探测的profile名> <包名> [包名...]
# 例:   extend-lean-tree.sh ./lean-all webfetch-min @deepseek-ai/dsh-host-webserver @deepseek-ai/dsh
set -uo pipefail
TARGET="$(realpath -m "${1:?用法: extend-lean-tree.sh <树目录> <profile> <包名>...}")"
PROFILE="${2:?需要用于探测的 profile 名（树里 .dsh/profiles 下必须存在）}"
shift 2
[ $# -ge 1 ] || { echo "至少要给一个包名"; exit 1; }

SRC_ROOT="${DSH_SRC_ROOT:-$(dirname "$(readlink -f "$(command -v dsh)")")/..}"
SRC_NM="$SRC_ROOT/node_modules"
GLOBAL_NM="$(dirname "$SRC_ROOT")"
PROFILE_DIR="$TARGET/.dsh/profiles/$PROFILE"
[ -d "$PROFILE_DIR" ] || { echo "树里没有这个 profile：$PROFILE_DIR"; exit 1; }
[ -d "$TARGET/node_modules" ] || { echo "树里没有 node_modules：$TARGET/node_modules"; exit 1; }

if ln "$(readlink -f "$(command -v dsh)")" "$TARGET/.linktest" 2>/dev/null; then
  rm -f "$TARGET/.linktest"; CP="cp -al"
else
  CP="cp -a"
fi

copy_pkg() {  # 与 make-lean-tree.sh 同款：三层来源（dsh 依赖树 / 全局树 / 任意嵌套位置）
  local p="$1" s
  [ -e "$TARGET/node_modules/$p/package.json" ] && return 0
  for s in "$SRC_NM" "$GLOBAL_NM"; do
    if [ -d "$s/$p" ]; then
      rm -rf "$TARGET/node_modules/$p"; mkdir -p "$TARGET/node_modules/$(dirname "$p")"
      $CP "$s/$p" "$TARGET/node_modules/$p" && return 0
    fi
  done
  s="$(find "$SRC_NM" -mindepth 3 -maxdepth 6 -path "*/node_modules/$p" -type d 2>/dev/null | head -1)"
  [ -n "$s" ] || return 1
  rm -rf "$TARGET/node_modules/$p"; mkdir -p "$TARGET/node_modules/$(dirname "$p")"
  $CP "$s" "$TARGET/node_modules/$p"
}

norm_pkg() { grep -E '^(@[^/]+/)?[^/]+$' | sort -u; }
probe() {   # 在 profile 目录下真 import 一次，把缺的包名打出来
  ( cd "$PROFILE_DIR" && timeout 25 node -e "import('$1').then(()=>0).catch(e=>console.log(e.message||e))" 2>&1 ) \
    | grep -oE "Cannot find (module|package) '[^']+'" | sed "s/.*'\(.*\)'/\1/" \
    | sed 's|/package\.json$||' | sed -E 's#.*node_modules/((@[^/]+/)?[^/]+)/.*#\1#' | norm_pkg
}

added=0
for p in "$@"; do
  if copy_pkg "$p"; then echo "+ $p"; added=$((added+1)); else echo "⚠ 源里找不到 $p"; fi
done
[ "$added" -gt 0 ] || { echo "什么都没补上"; exit 1; }

# 收敛：新包及其依赖的 import 图，缺啥补啥
todo=("$@")
for pass in $(seq 1 "${MAX_PASSES:-8}"); do
  : > "$TARGET/.extend.txt"
  for p in "${todo[@]}"; do probe "$p" >> "$TARGET/.extend.txt"; done
  # 新补进来的包也要再探一遍（它们的依赖是下一层）
  for p in $(sort -u "$TARGET/.extend.txt"); do
    copy_pkg "$p" || { echo "   ⚠ 源里找不到 $p"; continue; }
    echo "  补依赖 $p"
    probe "$p" >> "$TARGET/.extend.txt"
  done
  sort -u "$TARGET/.extend.txt" -o "$TARGET/.extend.txt"
  n=$(grep -c . "$TARGET/.extend.txt" || true)
  [ "${n:-0}" -eq 0 ] && { echo "第 $pass 遍：import 图已收敛"; break; }
  mapfile -t todo < "$TARGET/.extend.txt"
done

# 自检：树里每个 @deepseek-ai 包都要"能用"——要么 ES 能解析，要么至少有 package.json。
# native addon / 内部包没有 ES 入口，在全量树里 import.meta.resolve 同样报 NO，不能算缺失。
missing=0
for d in "$TARGET"/node_modules/@deepseek-ai/*; do
  p="@deepseek-ai/$(basename "$d")"
  if [ ! -f "$d/package.json" ]; then echo "⚠ 缺 package.json：$p"; missing=1; continue; fi
  ( cd "$PROFILE_DIR" && node -e "import.meta.resolve('$p')" >/dev/null 2>&1 ) && continue
  echo "· $p 无 ES 入口（按 package.json 判定为在位）"
done
echo "交付内容：$(find "$TARGET/node_modules" -mindepth 2 -maxdepth 3 -name package.json | wc -l) 个包，$(du -sh "$TARGET/node_modules" | cut -f1)"
exit $missing
