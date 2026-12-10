#!/usr/bin/env bash
# 端到端证明：IQE 发布新一代 LLM 配置 → DSH 不重启就用上。
#
# 链条是真的：真 llm_gateway 路由 + 真 llm_publish 发布路径（校验/指纹/世代号）+ 真 DSH 实例 + 真本机模型。
# 只有存储是假的（内存 FakeDb）。跑法（要 PYTHONPATH 指向本 worktree，别用裸 python）：
#   bash openHarness/scripts/test-llm-hotreload.sh
# 单路串行：一共打 4 次模型，中途任何一步不对就 exit 1 并把两边日志摊出来。
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"     # openHarness-worktree
T="$ROOT/openHarness"
PY="${PY:-/home/amd/sut-target-os/python_langraph_os_demo/.oh-py}"
GW_PORT="${GW_PORT:-8180}"
DSH_PORT="${DSH_PORT:-3413}"
TOK="${TOK:-hotreload-probe-token}"
S="/tmp/oh-hotreload"
MODEL_BASE="${MODEL_BASE:-http://172.31.1.15:8091/v1}"
MODEL_ID="${MODEL_ID:-qwen3.8-flash-next-iq3_xxs}"
GWLOG=/tmp/oh_gw.log
DSHLOG=/tmp/oh_hot_dsh.log
fails=0

fail() { echo "  ✗ $*"; fails=$((fails + 1)); }
ok()   { echo "  ✓ $*"; }
GW()   { curl -s -m 30 "http://127.0.0.1:$GW_PORT$1"; }
DSH()  { curl -s -m 300 -H "authorization: Bearer $TOK" "http://127.0.0.1:$DSH_PORT$1"; }
DSHPID() { ss -ltnp 2>/dev/null | grep ":$DSH_PORT " | grep -oE 'pid=[0-9]+' | cut -d= -f2 | head -1; }

cleanup() {
  for port in "$DSH_PORT" "$GW_PORT"; do
    x=$(ss -ltnp 2>/dev/null | grep ":$port " | grep -oE 'pid=[0-9]+' | cut -d= -f2 | head -1)
    [ -n "$x" ] && kill "$x" 2>/dev/null
  done
  for f in /tmp/oh_gw.pid /tmp/oh_hot_dsh.pid; do [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null; done
  for pat in 'llm-gateway-e[p2].py' 'ohhot[r]eload'; do
    for x in $(pgrep -f "$pat" 2>/dev/null); do kill "$x" 2>/dev/null; done
  done
}
trap cleanup EXIT

echo "########## 1) 起网关实例（真路由 + 真发布，假库）##########"
( cd "$ROOT" && "$PY" "$T/scripts/llm-gateway-e2e.py" --port "$GW_PORT" > "$GWLOG" 2>&1 & echo $! > /tmp/oh_gw.pid )
for i in $(seq 1 30); do sleep 1; GW /healthz | grep -q '"ok":true' && break; done
GW /healthz | grep -q '"ok":true' && ok "网关在 $GW_PORT 上就绪" || { fail "网关起不来"; tail -20 "$GWLOG"; exit 1; }

echo "########## 2) 发布第一代：池里两份模型，默认「本机 Qwen」##########"
docA() { printf '%s' "{\"defaults\":{\"base_url\":\"$MODEL_BASE\",\"model\":\"$MODEL_ID\"},\"models\":{\"本机 Qwen\":{\"base_url\":\"$MODEL_BASE\",\"model\":\"$MODEL_ID\",\"temperature\":0.3},\"第二份\":{\"base_url\":\"$MODEL_BASE\",\"model\":\"$MODEL_ID\",\"temperature\":0.5}},\"active\":\"本机 Qwen\"}"; }
pub=$(curl -s -m 30 -X POST -H 'content-type: application/json' --data "$(docA | jq -c '{doc:.}')" \
        "http://127.0.0.1:$GW_PORT/e2e/publish")
printf '  发布回执：%s\n' "$(printf '%s' "$pub" | head -c 200)"
verA=$(printf '%s' "$pub" | jq -r '.version // empty' 2>/dev/null)
[ -n "$verA" ] && ok "第一代 $verA" || { fail "发布失败"; exit 1; }

echo "########## 3) 网关直连：iqe-active 现在指到哪一份 ##########"
g1=$(curl -s -m 300 -X POST -H 'content-type: application/json' \
      --data "{\"model\":\"iqe-active\",\"messages\":[{\"role\":\"user\",\"content\":\"只回答两个字：OK\"}],\"max_tokens\":16}" \
      "http://127.0.0.1:$GW_PORT/api/llm/gateway/v1/chat/completions")
n1=$(printf '%s' "$g1" | jq -r '.iqe.model_name // empty' 2>/dev/null)
[ "$n1" = "本机 Qwen" ] && ok "网关把 iqe-active 路由到「本机 Qwen」" || fail "期望「本机 Qwen」，实际 $n1（响应：$(printf '%s' "$g1" | head -c 200)）"

echo "########## 4) 起 DSH 实例：默认模型走 iqe-llm/iqe-active（真打模型）##########"
rm -rf "$S"; mkdir -p "$S/.dsh/profiles"
cp -a "$T/profiles/webfetch-webapi" "$S/.dsh/profiles/"
( cd "$S" && env -i PATH="/home/amd/.local/bin:/home/amd/.local-node/bin:/usr/bin:/bin" \
    HOME="$S" DSH_HOME="$S/.dsh" DSH_WORKSPACE="$S" \
    DSH_WEB_PORT="$DSH_PORT" DSH_BIND_HOST=127.0.0.1 DSH_TOKEN="$TOK" \
    DSH_MODEL_BASE_URL="$MODEL_BASE" DSH_MAX_CONCURRENT=1 \
    DSH_IQE_SKILLS="$T/skills" IQE_ORCH_HOST="127.0.0.1:$GW_PORT" \
    DSH_LLM_PROVIDER=iqe-llm DSH_LLM_MODEL=iqe-active \
    nohup /home/amd/.local-node/bin/dsh --profile webfetch-webapi > "$DSHLOG" 2>&1 & echo $! > /tmp/oh_hot_dsh.pid )
for i in $(seq 1 60); do sleep 2; curl -s -m 3 -H "authorization: Bearer $TOK" "http://127.0.0.1:$DSH_PORT/health" >/dev/null && break; done
PID0=$(DSHPID)
[ -n "$PID0" ] && ok "DSH 实例 pid=$PID0" || { fail "DSH 起不来"; tail -25 "$DSHLOG"; exit 1; }
models=$(DSH /v1/models)
printf '%s' "$models" | grep -q 'iqe-llm' && ok "DSH 的模型挂在 iqe-llm 这一路：$(printf '%s' "$models" | head -c 160)" \
  || fail "DSH 的 /v1/models 里没有 iqe-llm：$models"

echo "########## 5) 第一轮：通过 DSH 真问一次（走网关）##########"
c1=$(curl -s -m 300 -X POST -H "authorization: Bearer $TOK" -H 'content-type: application/json' \
      --data '{"model":"dsh-orch-assistant","messages":[{"role":"user","content":"只回答两个字：OK"}]}' \
      "http://127.0.0.1:$DSH_PORT/v1/chat/completions")
printf '%s' "$c1" | grep -q '"content":"OK' && ok "第一轮问答正常：$(printf '%s' "$c1" | head -c 140)" \
  || fail "第一轮问答不对：$(printf '%s' "$c1" | head -c 300)"
cons=$(GW /api/llm/gateway/status | jq -r 'if (.consumers|length)>0 then "\(.consumers[0].client)|\(.consumers[0].version)" else "无" end' 2>/dev/null)
printf '%s' "$cons" | grep -q '^dsh|' && ok "网关记账到消费方：$cons" || fail "网关没记到 dsh 这个消费方：$cons"

echo "########## 6) 发布第二代：只把 active 换成「第二份」##########"
docB=$(docA | jq -c '.active="第二份"')
pub2=$(curl -s -m 30 -X POST -H 'content-type: application/json' --data "{\"doc\":$docB,\"note\":\"切 active 到第二份\"}" \
        "http://127.0.0.1:$GW_PORT/e2e/publish")
verB=$(printf '%s' "$pub2" | jq -r '.version // empty' 2>/dev/null)
noopB=$(printf '%s' "$pub2" | jq -r '.noop' 2>/dev/null)
printf '  发布回执：%s\n' "$(printf '%s' "$pub2" | head -c 160)"
if [ "$noopB" = "false" ] && [ -n "$verB" ] && [ "$verB" != "$verA" ]; then ok "切 active 产生新一代：$verA → $verB"
else fail "切 active 没产生新一代（noop=$noopB version=$verB）"; fi

echo "########## 7) 第二轮：同一个 DSH 进程，不重启，再问一次 ##########"
PID1=$(DSHPID)
[ "$PID0" = "$PID1" ] && ok "pid 仍是 $PID1（没重启）" || fail "pid 变了（$PID0 → $PID1）"
c2=$(curl -s -m 300 -X POST -H "authorization: Bearer $TOK" -H 'content-type: application/json' \
      --data '{"model":"dsh-orch-assistant","messages":[{"role":"user","content":"只回答两个字：OK"}]}' \
      "http://127.0.0.1:$DSH_PORT/v1/chat/completions")
printf '%s' "$c2" | grep -q '"content":"OK' && ok "第二轮问答正常（免重启）" || fail "第二轮问答不对：$(printf '%s' "$c2" | head -c 300)"
g2=$(curl -s -m 300 -X POST -H 'content-type: application/json' \
      --data "{\"model\":\"iqe-active\",\"messages\":[{\"role\":\"user\",\"content\":\"只回答两个字：OK\"}],\"max_tokens\":16}" \
      "http://127.0.0.1:$GW_PORT/api/llm/gateway/v1/chat/completions")
n2=$(printf '%s' "$g2" | jq -r '.iqe.model_name // empty' 2>/dev/null)
[ "$n2" = "第二份" ] && ok "网关这一路已经换到「第二份」（$n1 → $n2）" || fail "active 换了但网关还在「$n2」"
cons2=$(GW /api/llm/gateway/status | jq -r 'if (.consumers|length)>0 then "\(.consumers[0].client)|\(.consumers[0].version)" else "无" end' 2>/dev/null)
printf '  消费方现状：%s（第一代=%s 第二代=%s）\n' "$cons2" "$verA" "$verB"
printf '%s' "$cons2" | grep -q "$verB" && ok "DSH 现在挂在第二代上：$cons2" || fail "DSH 还挂在旧代：$cons2"

echo "########## 8) 收尾 ##########"
echo "  网关日志里的网关相关行（最后 6 条）："
grep -inE "gateway|上游|model=" "$GWLOG" | tail -6 | sed 's/^/    /'
cleanup; sleep 2
printf '  残留监听：DSH %s 网关 %s\n' "$(ss -ltnp 2>/dev/null | grep -c ":$DSH_PORT ")" "$(ss -ltnp 2>/dev/null | grep -c ":$GW_PORT ")"
printf '  本机常驻实例没被影响：3399/3401 计数 %s\n' "$(ss -ltnp 2>/dev/null | grep -cE ':(3399|3401)\b')"
if [ "$fails" -gt 0 ]; then echo "结论：$fails 处失败"; exit 1; fi
echo "结论：IQE 发布 → DSH 免重启换模型，这条链在真 DSH 进程 + 真模型上跑通"
