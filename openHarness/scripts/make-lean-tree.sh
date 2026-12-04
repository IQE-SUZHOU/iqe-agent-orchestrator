#!/usr/bin/env bash
# 从一个已装 dsh 的机器上，为某个 profile 生成"只含实际用到的插件"的 node_modules。
# 做法三段：
#   1) 按 --dump-config 里启用的插件行 + bundle 本体铺第一批；
#   2) 预收敛：import 树里每个 @deepseek-ai 包，把 Cannot find package 报出来的包补上（不花模型时间）；
#   3) 探针 prompt 真跑几轮，补运行时才 import 的那批（openai / 平台二进制这类）。
# 只按 package.json 的 dependencies 算闭包是错的：会漏 npm 提升层（zod）和 optionalDependencies
# 里的平台二进制（@deepseek-ai/node-addon-system-linux-x64），必须"跑起来缺啥补啥"。
#
# 用法:  make-lean-tree.sh <profile> <目标目录> [探针 prompt]
# 例:    make-lean-tree.sh webfetch-tiny ./lean-release '只回复两个字：OK'
# 之后： 把 <目标目录>/.dsh/profiles/<profile> 与 <目标目录>/node_modules 一起交付，
#        新机只装 node + dsh 本体（dsh 只用来提供 CLI），DSH_HOME 指向 <目标目录>/.dsh。
set -uo pipefail

PROFILE="${1:?用法: make-lean-tree.sh <profile> <目标目录> [探针 prompt]}"
TARGET="$(realpath -m "${2:?需要目标目录}")"
PROBE="${3:-只回复两个字：OK}"
SRC_ROOT="${DSH_SRC_ROOT:-$(dirname "$(readlink -f "$(command -v dsh)")")/..}"   # dsh 包目录
SRC_NM="$SRC_ROOT/node_modules"
GLOBAL_NM="$(dirname "$SRC_ROOT")"
SRC_HOME="${DSH_HOME_SRC:-$HOME/.dsh}"
SRC_PROFILE="$SRC_HOME/profiles/$PROFILE"
MAX_ROUNDS="${MAX_ROUNDS:-8}"

[ -d "$SRC_NM/@deepseek-ai" ] || { echo "找不到 $SRC_NM/@deepseek-ai（可用 DSH_SRC_ROOT 指定 dsh 包目录）"; exit 1; }
[ -d "$SRC_PROFILE" ] || { echo "找不到 profile: $SRC_PROFILE"; exit 1; }

echo "源 dsh: $SRC_ROOT"
echo "源 profile: $SRC_PROFILE"
rm -rf "$TARGET"; mkdir -p "$TARGET/node_modules" "$TARGET/.dsh/logs" "$TARGET/.dsh/sessions" "$TARGET/.dsh/profiles"
cp -a "$SRC_PROFILE" "$TARGET/.dsh/profiles/$PROFILE"
ln -sfn "$TARGET/node_modules" "$TARGET/.dsh/profiles/$PROFILE/node_modules"
[ -f "$SRC_HOME/settings.yaml" ] && cp -a "$SRC_HOME/settings.yaml" "$TARGET/.dsh/settings.yaml"

# 硬链接只在同一文件系统可行：跨设备时 `cp -al` 会先建好目录再逐个文件失败，
# 留下半个空壳，后续 `[ -e ]` 误判"已存在" → 一个包都装不进去。先探一次。
if ln "$(readlink -f "$(command -v dsh)")" "$TARGET/.linktest" 2>/dev/null; then
  rm -f "$TARGET/.linktest"; CP="cp -al"
else
  CP="cp -a"; echo "提示：目标与 dsh 安装目录不同设备，改用实拷贝（慢一些，体积一致）"
fi

copy_pkg() {  # $1 = 包名（可带 scope）
  local p="$1" s
  [ -e "$TARGET/node_modules/$p/package.json" ] && return 0   # 已就位（半截的不算）
  for s in "$SRC_NM" "$GLOBAL_NM"; do
    if [ -d "$s/$p" ]; then
      rm -rf "$TARGET/node_modules/$p"
      mkdir -p "$TARGET/node_modules/$(dirname "$p")"
      $CP "$s/$p" "$TARGET/node_modules/$p" && return 0
    fi
  done
  # 兜底：在被裁剪树里翻嵌套位置（npm 有时把依赖装在包内 node_modules 下）
  s="$(find "$SRC_NM" -mindepth 3 -maxdepth 5 -path "*/node_modules/$p" -type d 2>/dev/null | head -1)"
  [ -n "$s" ] || return 1
  rm -rf "$TARGET/node_modules/$p"
  mkdir -p "$TARGET/node_modules/$(dirname "$p")"
  $CP "$s" "$TARGET/node_modules/$p"
}

norm_pkg() {  # 把报错里的路径归一化成包名：/x/node_modules/@scope/p/lib/i.js → @scope/p
  sed -E 's#.*node_modules/((@[^/]+/)?[^/]+)/.*#\1#'
}

# 第一批：dump 里启用的插件包 + bundle 本体
DUMP="$TARGET/.dump.yml"
DSH_HOME="$SRC_HOME" dsh --profile "$PROFILE" --dump-config > "$DUMP" 2>/dev/null
grep -oE "^  name: '(@[a-z0-9-]+/[a-z0-9._-]+)'" "$DUMP" | sed "s/.*'\(.*\)'/\1/" | sed 's|/startup$||' \
  | sort -u > "$TARGET/.seed.txt"
printf '%s\n' "@deepseek-ai/dsh-base" >> "$TARGET/.seed.txt"
sed -n 's/.*"bundles": \[\(.*\)\]/\1/p' "$SRC_PROFILE/package.json" | tr ',' '\n' | tr -d ' "[]' >> "$TARGET/.seed.txt"
sort -u "$TARGET/.seed.txt" -o "$TARGET/.seed.txt"
seeded=0
while IFS= read -r p; do [ -n "$p" ] && copy_pkg "$p" && seeded=$((seeded+1)); done < "$TARGET/.seed.txt"
echo "第一批铺了 $seeded 个包（含 bundle 本体）"

probe_pkg() {  # 在 profile 目录下 import 某个插件包，把真实缺失的依赖名打出来
  ( cd "$TARGET/.dsh/profiles/$PROFILE" && timeout 25 node -e "import('$1').catch(e=>console.log(e.message||e))" 2>&1 ) \
    | grep -oE "Cannot find (module|package) '[^']+'" | sed "s/.*'\(.*\)'/\1/" | sed 's|/package\.json$||' | norm_pkg
}

# 只接受合法包名，挡掉绝对路径（否则会把报错路径当包名去找）
only_pkgs() { grep -E '^(@[^/]+/)?[^/]+$' | sort -u; }

# 预收敛：把树里每个 @deepseek-ai 包都 import 一遍，缺啥补啥（不花 LLM 时间，纯解析）
for pass in $(seq 1 "${PRE_PASSES:-8}"); do
  : > "$TARGET/.pre.txt"
  for d in "$TARGET"/node_modules/@deepseek-ai/*; do
    [ -d "$d" ] || continue
    p="@deepseek-ai/$(basename "$d")"
    probe_pkg "$p" >> "$TARGET/.pre.txt"
  done
  sort -u "$TARGET/.pre.txt" -o "$TARGET/.pre.txt"
  n=$(grep -c . "$TARGET/.pre.txt" || true)
  [ "${n:-0}" -eq 0 ] && { echo "预收敛第 $pass 遍：依赖已齐"; break; }
  echo "预收敛第 $pass 遍补 $n 个：$(tr '\n' ' ' < "$TARGET/.pre.txt")"
  while IFS= read -r p; do [ -n "$p" ] && { copy_pkg "$p" || echo "   ⚠ 源里找不到 $p"; }; done < "$TARGET/.pre.txt"
done

# 试跑补包
for round in $(seq 1 "$MAX_ROUNDS"); do
  rm -f "$TARGET/.dsh/logs/"startup-*.log
  out=$(DSH_HOME="$TARGET/.dsh" timeout "${PROBE_TIMEOUT:-200}" dsh --profile "$PROFILE" "$PROBE" 2>&1)
  rc=$?
  if [ $rc -eq 0 ]; then
    echo "第 $round 轮试跑成功 ✅"
    echo "交付内容：$(find "$TARGET/node_modules" -mindepth 2 -maxdepth 3 -name package.json | wc -l) 个包，$(du -sh "$TARGET/node_modules" | cut -f1)"
    echo "探针输出：$(printf '%s' "$out" | grep -v '^dsh: reasoning' | tail -1)"
    exit 0
  fi
  # 真因往往不在 stdout，而在 DSH_HOME/logs/startup-*.log（stdout 只说 failed to import）
  slog=$(ls -t "$TARGET/.dsh/logs/"startup-*.log 2>/dev/null | head -1)
  all=$( { printf '%s\n' "$out"; [ -n "$slog" ] && cat "$slog"; } | tr -d '\0')
  missing=$(printf '%s' "$all" | grep -oE "Cannot find (module|package) '[^']+'" | sed "s/.*'\(.*\)'/\1/" \
            | sed 's|/package\.json$||' | norm_pkg | only_pkgs)
  if [ -z "$missing" ]; then
    # 软失败：插件行报 failed to import 但不给原因 → 逐个 import 那些包，自己报缺谁
    for p in $(printf '%s' "$all" | grep -oE '@deepseek-ai/[a-z0-9._-]+' | sort -u); do
      probe_pkg "$p"
    done | sed '/^$/d' | only_pkgs > "$TARGET/.probe.txt"
    missing=$(cat "$TARGET/.probe.txt")
  fi
  [ -n "$missing" ] || { echo "第 $round 轮失败，但不是缺包，原始输出："; printf '%s\n' "$out" | head -20; exit 1; }
  echo "第 $round 轮补：$(printf '%s ' $missing)"
  while IFS= read -r p; do [ -n "$p" ] && { copy_pkg "$p" || echo "   ⚠ 源里找不到 $p"; }; done <<< "$missing"
done
echo "$MAX_ROUNDS 轮仍未跑通，请手工检查"; exit 1
