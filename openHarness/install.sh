#!/usr/bin/env bash
# 把本目录装配成一个可用的 DSH_HOME（幂等，可重复执行；搬到别处再跑一次即可自动改路径）。
#
#   ./install.sh                 # 缺 runtime/node_modules 时先解 vendor/ 里的运行时离线包，
#                                # 再链接 profile 依赖 + 生成 .dsh/ + 自检（只 dump-config，不打模型）
#   ./install.sh --probe         # 额外用 webfetch-min 真问模型一次（验证 skill + web_fetch 通）
#
# 之后所有命令都带上 DSH_HOME（优先用自带 CLI，没有 runtime/ 时才回落全局 dsh）：
#   DSH_HOME=$(pwd)/.dsh ./runtime/bin/dsh --profile webfetch-min '你的问题'
set -uo pipefail
T="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROBE=0; [ "${1:-}" = "--probe" ] && PROBE=1

node -e 'const [a,b]=process.versions.node.split(".").map(Number); if (a<22) { console.error("需要 Node ≥ 22，当前 "+process.versions.node); process.exit(1) }' || exit 1

# ── 0. 没有 runtime/node_modules、但 vendor/ 带了运行时离线包 → 先解出来 ──
# clone 完不联网、不装全局 dsh 也能跑，靠的就是这一步（校验和对不上会拒绝解包）。
if [ ! -d "$T/runtime/node_modules" ] && ls "$T"/vendor/openHarness-runtime-*.tar.gz >/dev/null 2>&1; then
  bash "$T/scripts/restore-runtime.sh" || { echo "解 vendor/ 运行时离线包失败。"; exit 1; }
fi

# ── 1. 选 CLI 与依赖树：runtime/ 存在就完全用它（不碰全局 npm 安装）──────────
if [ -x "$T/runtime/bin/dsh" ] && [ -f "$T/runtime/node_modules/@deepseek-ai/dsh-base/package.json" ]; then
  DSH="$T/runtime/bin/dsh"; DSH_NM="$T/runtime/node_modules"
  echo "自带运行时：CLI=$DSH"
else
  command -v dsh >/dev/null || { echo "既没有 runtime/（自带运行时），也没找到全局 dsh。"; echo "补法见 QUICKSTART.md 第 4 节（make-lean-tree.sh + extend-lean-tree.sh）。"; exit 1; }
  DSH="dsh"; DSH_NM="$(dirname "$(readlink -f "$(command -v dsh)")")/../node_modules"
  echo "回落到全局 dsh：$DSH_NM（本目录未带 runtime/，仍能跑，但不自足）"
fi
[ -f "$DSH_NM/@deepseek-ai/dsh-base/package.json" ] || { echo "解析不到依赖树：$DSH_NM"; exit 1; }
echo "依赖树：$DSH_NM（$(find "$DSH_NM" -mindepth 2 -maxdepth 3 -name package.json | wc -l) 个包，$(du -sh "$DSH_NM" | cut -f1)）"

mkdir -p "$T/.dsh"
# ── 2. 写 .dsh/env.sh：profile 里的绝对路径靠环境变量注入（不再改写 profile 文件）──
# profile 现在读的是 ${DSH_IQE_SKILLS} / ${DSH_WORKSPACE} / ${IQE_ORCH_HOST}（cordis 的 !!js 取值），
# 缺省值是相对路径——换个工作目录跑就会指到别处。这里把本目录的绝对路径写死进 .dsh/env.sh，
# 用它的人只要 source 一次，装到哪儿都不用改 profile 本体。
cat > "$T/.dsh/env.sh" <<EOF
# 由 install.sh 生成（.dsh/ 在 .gitignore 里）。用法：set -a; . $T/.dsh/env.sh; set +a
export DSH_IQE_SKILLS="$T/skills"
export DSH_WORKSPACE="$T"
export IQE_ORCH_HOST="\${IQE_ORCH_HOST:-127.0.0.1:8080}"
export DSH_MODEL_BASE_URL="\${DSH_MODEL_BASE_URL:-http://172.31.1.15:8091/v1}"
EOF
echo "已生成 .dsh/env.sh（profile 里的 skills / workspace / 编排层地址都由它注入）"

# ── 3. profile/node_modules 链接 + .dsh/ 骨架 ────────────────────────────
mkdir -p "$T/.dsh/logs" "$T/.dsh/sessions" "$T/.dsh/profiles"
for d in "$T"/profiles/*/; do
  p="$(basename "$d")"
  ln -sfn "$DSH_NM" "$d/node_modules"
  ln -sfn "$d" "$T/.dsh/profiles/$p"
done
echo "已链接 profile：$(ls "$T/profiles" | tr '\n' ' ')"

# ── 4. 自检：配置能解析、警告为 0、模型可见工具确实是 skill + web_fetch ──────
fail=0
for d in "$T"/profiles/*/; do
  p="$(basename "$d")"
  out=$(set -a; . "$T/.dsh/env.sh"; export DSH_HOME="$T/.dsh"; "$DSH" --profile "$p" --dump-config 2>&1)
  rows=$(printf '%s' "$out" | grep -c '^- id: ')
  warns=$(printf '%s' "$out" | grep -ci 'warn' || true)
  status=ok; [ "${warns:-0}" -gt 0 ] && { status="有警告"; fail=1; }
  printf "  %-18s %4s 行  %s\n" "$p" "$rows" "$status"
  printf '%s' "$out" | grep -i 'warn' | head -3
done
if [ -f "$T/.dsh/profiles/webfetch-min/package.json" ] && [ "${SKIP_TOOLCHECK:-0}" = 0 ]; then
  echo "（模型可见工具数组要真跑一轮才看得到：./install.sh --probe）"
fi
if [ "$PROBE" = 1 ]; then
  echo "── 探针：webfetch-min 真问一次模型（本机模型约 10–40 s）──"
  ( set -a; . "$T/.dsh/env.sh"; export DSH_HOME="$T/.dsh"; "$DSH" --profile webfetch-min \
    '用 web_fetch 抓取 http://172.31.0.3:7777/api/v2.0/projects?page=1&page_size=3 ，只输出项目名称' )
  rc=$?; echo "探针退出码 $rc"; [ $rc -ne 0 ] && fail=1
  S=$(ls -1td "$T"/.dsh/sessions/*/*/ 2>/dev/null | head -1)
  if [ -n "$S" ]; then
    zstd -dc $(ls -1 "$S"/*.zstd 2>/dev/null | head -1) 2>/dev/null | python3 -c 'import sys,json
for l in sys.stdin:
    try: r=json.loads(l)
    except: continue
    if r.get("type")=="request/header":
        print("模型拿到的工具：", [t["name"] for t in r["data"]["header"]["tools"]])'
  fi
fi
if [ "$fail" = 0 ]; then
  echo "✅ 装配完成。下一步："
  echo "   先加载环境：set -a; . $T/.dsh/env.sh; set +a   # 没有这一步，profile 里的 skills/workspace 会指到相对路径"
  echo "   CLI      ：DSH_HOME=$T/.dsh $([ -x "$T/runtime/bin/dsh" ] && echo ./runtime/bin/dsh || echo dsh) --profile webfetch-min '你的问题'"
  echo "   起 API   ：DSH_HOME=$T/.dsh $([ -x "$T/runtime/bin/dsh" ] && echo ./runtime/bin/dsh || echo dsh) --profile webfetch-webapi"
  echo "   接到编排层：另设 DSH_BASE=http://127.0.0.1:<本服务端口> DSH_TOKEN=<同一个 token>，"
  echo "              再设 IQE_ORCH_HOST=<编排层 host:port>（助手只允许打这一个 host），"
  echo "              编排层侧的入口是 POST /api/chat（见 openHarness/README.md §14 与 docs/api/README.md §13）"
fi
exit $fail
