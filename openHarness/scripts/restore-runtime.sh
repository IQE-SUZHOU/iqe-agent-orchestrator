#!/usr/bin/env bash
# 把 vendor/ 里的「运行时离线包」解回 runtime/ —— clone 之后不联网、不装全局 dsh 也能跑。
#
#   bash scripts/restore-runtime.sh            # 缺 runtime/node_modules 才解，已在就直接跳过
#   bash scripts/restore-runtime.sh --force     # 重来一遍（先删掉现有 runtime/node_modules）
#   bash scripts/restore-runtime.sh --verify-only
#
# 为什么要有这个脚本：runtime/node_modules 本身不入库（87 MB 的散文件对 git 是最差的形态），
# 入库的是这一份 tar（11.6 MB，一个不可变 blob）。tar 里归档的只有 node_modules/ 与 bin/ 两项，
# 树内 29 条符号链接全是相对链接、没有一条出树，所以解包即用。
set -uo pipefail

T="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-}"

SRC="$(ls "$T"/vendor/openHarness-runtime-*.tar.gz 2>/dev/null | head -1)"
[ -n "$SRC" ] || { echo "没找到离线包：$T/vendor/openHarness-runtime-*.tar.gz"; exit 1; }
SRC="$(realpath "$SRC")"

# 校验和：跟同目录的 SHA256SUMS 对得上才解（对不上说明包被改动或传坏了）
if [ -f "$T/vendor/SHA256SUMS" ]; then
  want="$(awk -v f="$(basename "$SRC")" '$2==f {print $1}' "$T/vendor/SHA256SUMS")"
  got="$(sha256sum "$SRC" | cut -d' ' -f1)"
  if [ -n "$want" ] && [ "$want" != "$got" ]; then
    echo "校验和不匹配：期望 ${want:0:16}… 实得 ${got:0:16}…，不解包。"
    exit 1
  fi
  [ -n "$want" ] && echo "校验和 ✓ ${got:0:16}…"
fi

if [ "$MODE" = "--verify-only" ]; then
  echo "--verify-only：只校验，不解包。"; exit 0
fi

if [ "$MODE" = "--force" ]; then
  rm -rf "$T/runtime/node_modules"; echo "已删掉现有 runtime/node_modules，重解。"
elif [ -d "$T/runtime/node_modules" ]; then
  echo "runtime/node_modules 已存在，跳过解包。（要重来：--force）"; exit 0
fi

mkdir -p "$T/runtime"
tar -xzf "$SRC" -C "$T/runtime" || { echo "解包失败。"; exit 1; }
echo "解到 $T/runtime（$(du -sh "$T/runtime/node_modules" | cut -f1)）"

# 解完立刻做两件自检：自带 CLI 能动 + 静态 import 视角没有缺口
[ -f "$T/runtime/node_modules/@deepseek-ai/dsh/lib/bin.js" ] || { echo "缺 @deepseek-ai/dsh/lib/bin.js"; exit 1; }
if [ -f "$T/scripts/audit-runtime-deps.mjs" ]; then
  node "$T/scripts/audit-runtime-deps.mjs" "$T/runtime" | tail -2
fi
echo "下一步：cd $T && ./install.sh"
