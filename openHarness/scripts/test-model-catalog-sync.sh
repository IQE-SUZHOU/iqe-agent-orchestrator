#!/usr/bin/env bash
# 免重启点名新模型 —— 端到端证明（真 DSH + 真 IQE 模型池 + 真推理引擎）
#
# 证的是 model-catalog-sync 那一件事：在「设置 → 模型」里新增一份模型，助手**不重启**也能点名用它；
# 撤掉之后，同一个进程里这个名字又立刻点不动。两个方向都要过，只证一个方向等于没证。
#
# 用法：
#   openHarness/scripts/test-model-catalog-sync.sh
#   DSH_BASE=http://127.0.0.1:3403 ORCH_BASE=http://127.0.0.1:8081 openHarness/scripts/test-model-catalog-sync.sh
#   KEEP_PROBE=1 ...      # 结束时不撤掉探针那一份（默认撤，保持现场干净）
#   PY=/path/to/python3   # 需要 python3（只用来改模型池与列池；响应用 grep 判，不用它解析）
#
# 前提：助手已起（scripts/start-webapi-iqe.sh）、编排层在跑、model-catalog-sync 插件已挂上。
# 副作用要讲清楚：脚本会真的发布新的配置代（清场 + 加一份 + 撤一份）；每次发布前先跑探针，任一份失败就中止。
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
OH=$(dirname "$HERE")
DSH_BASE=${DSH_BASE:-http://127.0.0.1:3403}
ORCH_BASE=${ORCH_BASE:-http://127.0.0.1:8081}
LOG=${LOG:-$OH/.dsh/logs/webapi.log}
PROBE_MODEL=${PROBE_MODEL:-同步自检}
KEEP_PROBE=${KEEP_PROBE:-0}
PY=${PY:-python3}
TMP=${TMP:-/tmp/model-catalog-proof.json}

pass=0
fail=0
ok() { pass=$((pass + 1)); printf '  ✓ %s\n' "$1"; }
no() { fail=$((fail + 1)); printf '  ✗ %s\n' "$1"; }

# ask <session> <timeout-秒> <问题（带 JSON 引号）> —— 打印 HTTP 码，响应体留在 $TMP
ask() {
  curl -s -o "$TMP" -w '%{http_code}' -m "$2" -X POST "$DSH_BASE/ask" -H 'content-type: application/json' \
    -d "{\"q\":$3,\"model\":\"$PROBE_MODEL\",\"session_id\":\"$1\"}"
}

pool_line() {
  curl -fsS -m 10 "$ORCH_BASE/api/llm/gateway/v1/models" |
    "$PY" -c 'import json,sys;b=json.load(sys.stdin);print((b.get("iqe") or {}).get("version"),"|".join(m["id"] for m in b.get("data",[])))'
}

echo "== 0. 现场 =="
[ -f "$LOG" ] || { echo "找不到助手日志 $LOG（先跑 scripts/start-webapi-iqe.sh）"; exit 1; }
curl -fsS -m 5 "$DSH_BASE/health" >/dev/null && ok "助手在 $DSH_BASE" || { no "助手不在 $DSH_BASE"; exit 1; }
grep -q 'model-catalog-sync] 轮询' "$LOG" && ok "model-catalog-sync 在轮询" || no "日志里没有 model-catalog-sync 的轮询行（插件没挂上？）"
before=$(pool_line)
echo "  当前代与池：$before"
echo "  清场（上一轮可能留了探针）："
"$PY" "$HERE/llm-pool-edit.py" "$ORCH_BASE" "$PROBE_MODEL" ensure-absent || { no "清场失败"; exit 1; }

echo "== 1. 发布：往模型池里加一份「$PROBE_MODEL」 =="
"$PY" "$HERE/llm-pool-edit.py" "$ORCH_BASE" "$PROBE_MODEL" add || { no "发布失败"; exit 1; }

echo "== 2. 等插件同步（轮询间隔内；助手不重启） =="
synced=0
for _ in $(seq 1 40); do
  if tail -n 40 "$LOG" | grep -q "模型目录同步：.*新增 $PROBE_MODEL"; then synced=1; break; fi
  sleep 1
done
[ "$synced" = 1 ] && ok "日志出现「新增 $PROBE_MODEL」的同步行" || no "40 秒内没等到同步行（看 $LOG）"

echo "== 3. 点名这份新模型（助手同一个进程） =="
# 那一行重新激活的一瞬间可能短暂拒绝请求，所以重试几次再下结论
# 同上一段：那一行重新激活的一瞬间可能短暂拒绝，重试几次再下结论
verdict=RETRY
for try in 1 2 3 4 5 6; do
  code=$(ask proof-add 200 '"只回两个字：收到"')
  if grep -q '"ok":true' "$TMP"; then verdict=OK; break; fi
  verdict=$(head -c 160 "$TMP" | tr -d '\n')
  echo "  第 $try 次：HTTP $code（$verdict），3 秒后重试"
  sleep 3
done
[ "$verdict" = "OK" ] && ok "$DSH_BASE/ask model=$PROBE_MODEL 被接受并答出来了" || no "$DSH_BASE/ask model=$PROBE_MODEL 没成功：$verdict"

echo "== 4. 撤掉它，同一个进程里应当立刻点不动 =="
"$PY" "$HERE/llm-pool-edit.py" "$ORCH_BASE" "$PROBE_MODEL" remove || no "撤掉这份时发布失败"
if [ "$KEEP_PROBE" = "1" ]; then
  echo "  KEEP_PROBE=1：跳过失效验证"
else
  removed=0
  for _ in $(seq 1 40); do
    if tail -n 40 "$LOG" | grep -q "模型目录同步：.*移除 $PROBE_MODEL"; then removed=1; break; fi
    sleep 1
  done
  [ "$removed" = 1 ] && ok "日志出现「移除 $PROBE_MODEL」的同步行" || no "40 秒内没等到移除的同步行"
  # 目录这边会比网关慢一拍：那一行是整行重新激活（dispose → apply），实测十几秒才落定，
  # 期间请求会短暂 500 或仍按旧目录打到网关。所以这里给的窗口比新增那边宽。
  gone=RETRY
  for try in 1 2 3 4 5 6 7 8; do
    ask proof-gone 90 '"hi"'
    if grep -q 'no configured model' "$TMP"; then gone=GONE; break; fi
    gone=$(head -c 160 "$TMP" | tr -d '\n')
    echo "  第 $try 次：$gone（目录还没落定？5 秒后重试）"
    sleep 5
  done
  [ "$gone" = "GONE" ] && ok "这个名字已经点不动（本地就拒，不用打到网关）" || no "撤掉后它还在目录里：$gone"
fi

echo "  结束时代与池：$(pool_line)（开始是 $before）"
printf '\n== 结论：%d 项通过，%d 项失败 ==\n' "$pass" "$fail"
[ "$fail" = 0 ]
