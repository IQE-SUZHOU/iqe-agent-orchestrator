#!/usr/bin/env bash
# 自足性验收：证明 <T> 只靠自带的 runtime/ 就能跑，不碰 ~/.dsh、不碰全局 dsh。
# 用法: oh_selfcontained.sh [目标目录]
set -uo pipefail
T="$(realpath "${1:-/home/amd/sut-target-os/python_langraph_os_demo/openHarness-worktree/openHarness}")"
PORT="${OH_PORT:-3406}"
GZIP_PORT="${OH_GZIP_PORT:-3407}"
TOKEN="${OH_TOKEN:-svc-demo-token}"

NODE_DIR="$(dirname "$(readlink -f "$(command -v node)")")"
mkdir -p /tmp/cleanbin && ln -sfn "$NODE_DIR/node" /tmp/cleanbin/node
CLEAN_PATH="/tmp/cleanbin:/usr/bin:/bin"          # ⚠ 不能用 node 所在目录本身：本机它和全局 dsh 同目录
echo "干净 PATH = $CLEAN_PATH"
echo "PATH 里还能找到 dsh 吗：$(env -i PATH="$CLEAN_PATH" bash -lc 'command -v dsh' 2>/dev/null || echo '无（符合预期）')"

echo; echo "########## 0) ~/.dsh 与全局 dsh 都不参与（DSH_HOME 指向包内）##########"
echo "DSH_HOME=$T/.dsh   （$HOME/.dsh 存在但不会被读）"

echo; echo "########## 1) install.sh（应识别包内自带 runtime）##########"
( cd "$T" && ./install.sh ) 2>&1 | grep -E "自带|运行时|profile|警告|✅|⚠" | head -14

echo; echo "########## 2) 干净 PATH 下 dump-config（用包内 CLI）##########"
for p in webfetch-min webfetch-http webfetch-webapi; do
  env -i PATH="$CLEAN_PATH" HOME="$HOME" DSH_HOME="$T/.dsh" "$T/runtime/bin/dsh" --profile "$p" --dump-config >/tmp/oh_dump.txt 2>/tmp/oh_dump.err
  printf "  %-18s %4s 行插件  警告 %s  stderr %s 行\n" "$p" "$(grep -c '^- id: ' /tmp/oh_dump.txt)" \
    "$(cat /tmp/oh_dump.txt /tmp/oh_dump.err | grep -ci warn)" "$(wc -l < /tmp/oh_dump.err)"
done

echo; echo "########## 2.5) 每路 provider 都要能回答「凭据从哪来」##########"
# 漏了这一行不会报错，只会让助手回空话（实测：No API key for provider: iqe-llm）
python3 "$T/scripts/check-provider-auth.py" "$T/profiles" | tail -3
[ "${PIPESTATUS[0]}" = "0" ] || { echo "  ✗ 有 provider 缺凭据来源"; exit 1; }
python3 "$(dirname "$(readlink -f "$0")")/check-provider-auth.py" "$T/profiles" >/dev/null || exit 1

echo; echo "########## 3) 插件/第三方解析必须落在 runtime/ 里 ##########"
( cd "$T/profiles/webfetch-webapi" && env -i PATH="$CLEAN_PATH" node -e '
for (const p of ["@deepseek-ai/dsh-base","@deepseek-ai/dsh-host-webserver","@earendil-works/pi-ai","compression","negotiator","undici"]) {
  try { console.log("  ok  ", p, "→", import.meta.resolve(p).includes("/runtime/node_modules/") ? "runtime/ ✅" : "⚠ 跑到外面去了") }
  catch (e) { console.log("  FAIL", p, e.code) } }' )
( cd "$T/profiles/webfetch-webapi" && env -i PATH="$CLEAN_PATH" node -e 'require("compression");require("undici");console.log("  require(compression) / require(undici)：可加载 ✅")' 2>&1 | tail -1 )

echo; echo "########## 4) 干净 PATH 下一次性 CLI（真问模型）##########"
env -i PATH="$CLEAN_PATH" HOME="$HOME" DSH_HOME="$T/.dsh" timeout 180 "$T/runtime/bin/dsh" --profile webfetch-min '只回复两个字：OK' 2>&1 | tail -2
echo "  退出码 ${PIPESTATUS[0]}"

echo; echo "########## 5) 干净 PATH 下起 API 服务（$PORT）+ /health + 真问一次 ##########"
printf -- '- id: webserver\n  config:\n    host: 127.0.0.1\n    port: %s\n    compression: none\n' "$PORT" > /tmp/oh-self.yml
# DSH_WORKSPACE 必须导出：不导出时 harness 给会话的 cwd 是个相对名（本机是 "openHarness"），
# /ask 直接报 session header cwd must be an absolute path。env -i 把环境清空了，install.sh 生成的
# .dsh/env.sh 不会被 source，所以这里显式给一份。

( cd "$T" && env -i PATH="$CLEAN_PATH" HOME="$HOME" DSH_HOME="$T/.dsh" DSH_WORKSPACE="$T" nohup "$T/runtime/bin/dsh" --profile webfetch-webapi --patch /tmp/oh-self.yml > /tmp/oh_svc.log 2>&1 & echo $! > /tmp/oh_svc.pid )
for i in $(seq 1 60); do sleep 2; curl -s -m 3 -H "authorization: Bearer $TOKEN" "http://127.0.0.1:$PORT/health" >/tmp/oh_h.json && break; done
echo "  /health: $(head -c 200 /tmp/oh_h.json)"
echo "  endpoints: $(python3 -c 'import json;print(json.load(open("/tmp/oh_h.json")).get("endpoints"))' 2>/dev/null)"
t0=$(date +%s)
curl -s -m 240 -X POST -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  --data '{"q":"用 web_fetch 抓取 http://172.31.0.3:7777/api/v2.0/projects?page=1&page_size=2 ，只输出项目名称","user":"selfcontained-final"}' \
  "http://127.0.0.1:$PORT/ask" > /tmp/oh_ask.json; head -c 300 /tmp/oh_ask.json; echo "  （$(( $(date +%s) - t0 )) s）"
# 判定：必须是 ok:true。之前这里只打印不判定，服务起来了但每次问都报错也能混过去
# （报的是 session header cwd must be an absolute path, got "openHarness"——见上面 DSH_WORKSPACE 那行注释）
grep -q '"ok":true' /tmp/oh_ask.json || { echo "  ✗ 第 5 步判定失败：/ask 没有 ok:true"; exit 1; }
# 服务日志里不能出现「导不进来」或「没激活」：那是树缺第三方包的信号（execa 那次就藏在这两行里）
if grep -qiE 'failed to import|did not activate' /tmp/oh_svc.log; then
  echo "  ✗ 第 5 步判定失败：服务日志里有插件没激活/导入失败"; grep -iE 'failed to import|did not activate' /tmp/oh_svc.log | sed 's/^/    /' | head -4; exit 1
fi
echo "  ✓ 判定：/ask 返回 ok:true，服务日志里没有导入失败"

echo; echo "########## 6) 换 gzip 档起服务（$GZIP_PORT）→ 真加载 compression 依赖链 ##########"
printf -- '- id: webserver\n  config:\n    host: 127.0.0.1\n    port: %s\n    compression: gzip\n' "$GZIP_PORT" > /tmp/oh-gzip.yml
( cd "$T" && env -i PATH="$CLEAN_PATH" HOME="$HOME" DSH_HOME="$T/.dsh" DSH_WORKSPACE="$T" nohup "$T/runtime/bin/dsh" --profile webfetch-webapi --patch /tmp/oh-gzip.yml > /tmp/oh_gzip.log 2>&1 & echo $! > /tmp/oh_gzip.pid )
for i in $(seq 1 60); do sleep 2; curl -s -m 3 -H "authorization: Bearer $TOKEN" "http://127.0.0.1:$GZIP_PORT/health" >/dev/null && break; done
# /health 只有几百字节，低于 compression 默认 1 KB 阈值 → 用 OpenAI 非流式那个较大的响应看 gzip 头
curl -s -m 240 -D /tmp/oh_gzip.hdr -o /tmp/oh_gzip.body -X POST -H "authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' -H 'Accept-Encoding: gzip' \
  --data '{"model":"dsh-webops","messages":[{"role":"user","content":"用中文写 500 字左右，主题：HTTP 压缩对 SSE 流式响应的影响，要分三段"}]}' \
  "http://127.0.0.1:$GZIP_PORT/v1/chat/completions" >/dev/null
grep -iE '^HTTP/|content-encoding|content-length' /tmp/oh_gzip.hdr | sed 's/^/  /'
echo "  正文解压后前 80 字：$(gunzip -c /tmp/oh_gzip.body 2>/dev/null | head -c 80 || head -c 80 /tmp/oh_gzip.body)"
echo "  （注：响应不足 1 KB 时 compression 按阈值不压，所以要看上面这条长回答有没有 content-encoding: gzip）"
grep -icE 'cannot find module|Cannot find package' /tmp/oh_gzip.log | sed 's/^/  gzip 档日志里缺包计数: /'

for f in /tmp/oh_svc.pid /tmp/oh_gzip.pid; do [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null; done
# pidfile 记的是 env 的 pid，真正 LISTEN 的是它 fork 出来的 node → 按 patch 路径与端口兜底
for pat in 'oh-sel[f].yml' 'oh-gzi[p].yml'; do for x in $(pgrep -f "$pat" 2>/dev/null); do kill "$x" 2>/dev/null; done; done
for port in "$PORT" "$GZIP_PORT"; do
  x=$(ss -ltnp 2>/dev/null | grep ":$port " | grep -oE 'pid=[0-9]+' | cut -d= -f2 | head -1)
  [ -n "$x" ] && kill "$x" 2>/dev/null
done
n=9
for i in $(seq 1 15); do n=$(ss -ltn 2>/dev/null | grep -cE ":$PORT|:$GZIP_PORT" || true); [ "$n" = 0 ] && break; sleep 1; done
echo; echo "清理后监听数：$n（应为 0）"
