#!/usr/bin/env bash
# 部署后的消费端验证：从本机仓库起 mock agent（只连 MQ），连线上 broker（NodePort AMQP），
# 验证「q.agent.* 真有人消费」并把一轮扫描任务跑到 closed，然后全部收掉。
#
# 口径（2026-12-08 裁决，feature/jsd_debug）：mock agent 不连 PG——
# AGENT_NO_DB 默认开，agent 进程不起 DB 连接池，evidence 随结果内联回传（不落 evidence 表）。
# 因此本脚本不需要任何 PG 隧道；kubectl 只用来取 AMQP 口令。
#
# 用法：
#   bash deploy/verify_agents_local.sh                 # 默认 dev 环境（172.31.0.3）
#   NS=ci-triage-red VERIFY_AMQP_PORT=30972 BASE=http://172.31.0.3:30980 bash deploy/verify_agents_local.sh
#   SKIP=monitor.scan bash deploy/verify_agents_local.sh    # 只跳个别 mode（联调减面）
#
# 安全口径：扫描不带 pipelines 参数 = mock feed，绝不触发 Jenkins 构建。
set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
PY="$REPO/../.venv/bin/python"   # 解释器用共享 venv；包 import 强制走本 worktree（见 PYPATH）
# ⚠ venv 的 editable iqe-agents/iqe-orchestrator 钉在 ../code 主检出（可能落后本 worktree）。
# 必须用 PYTHONPATH 把 import 拉回本 worktree，否则验证的是老代码——踩过。
PYPATH="$REPO/agents/src:$REPO/orchestrator/src"
export PYTHONPATH="$PYPATH"   # 脚本内所有 python（含 mode 清单读取）都吃这条
NODE="${NODE:-172.31.0.3}"
NS="${NS:-ci-triage}"
BASE="${BASE:-http://$NODE:30680}"
VERIFY_AMQP_HOST="${VERIFY_AMQP_HOST:-$NODE}"
VERIFY_AMQP_PORT="${VERIFY_AMQP_PORT:-30672}"
VHOST="${VHOST:-ci}"
CLOSE_TIMEOUT_S="${CLOSE_TIMEOUT_S:-240}"
SKIP="${SKIP:-}"
RUN_DIR="$REPO/.run/agents_verify"
mkdir -p "$RUN_DIR"

log() { printf '[agent-verify] %s\n' "$*"; }
PIDS=()
cleanup() {
  if [[ ${#PIDS[@]} -gt 0 ]]; then
    kill "${PIDS[@]}" 2>/dev/null || true
  fi
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM
die() { log "FATAL: $*"; exit 1; }

[[ -x "$PY" ]] || die "找不到 $PY（需要仓库 ../.venv；CI 工作区没有 venv 时在开发机上手动跑）"
[[ -d "$REPO/agents/src/iqe_agents" ]] || die "仓库里没有 agents 包，验证无从谈起"

log "目标环境：BASE=$BASE AMQP=$VERIFY_AMQP_HOST:$VERIFY_AMQP_PORT vhost=$VHOST ns=$NS（agent 只连 MQ，无 PG）"

# 1) 编排层活着才值得测消费
curl -fsS -m 10 --noproxy '*' "$BASE/readyz" >/dev/null 2>&1 || die "$BASE/readyz 不通"

# 2) AMQP 口令：从集群 Secret 现取（不回显、不落盘；URL 编码交给 python）
PASS="$(kubectl -n "$NS" get secret allinone-credentials -o jsonpath='{.data.CI_DEMO_PASS}' 2>/dev/null | base64 -d)"
[[ -n "$PASS" ]] || die "取不到 Secret allinone-credentials/CI_DEMO_PASS（ns=$NS）"
export PASS
EPASS="$("$PY" -c 'from urllib.parse import quote; import os; print(quote(os.environ["PASS"], safe=""))')"

# 3) mode 清单与 bus_config 同源（12 个 mode_key）
mapfile -t MODE_LINES < <("$PY" - <<'PY'
from iqe_orchestrator.common import bus_config
for k in bus_config.mode_keys():
    m = bus_config.mode(k)
    print(f"{k}|{m['stage']}|{m['mode']}")
PY
)
[[ ${#MODE_LINES[@]} -gt 0 ]] || die "bus_config 读不到 modes 表"

I=0
STARTED=()
for line in "${MODE_LINES[@]}"; do
  I=$((I + 1))
  mk="${line%%|*}"; rest="${line#*|}"; stage="${rest%%|*}"; mode="${rest#*|}"
  [[ -n "$SKIP" && ",$SKIP," == *",$mk,"* ]] && { log "跳过 $mk（SKIP 名单）"; continue; }
  port=$((18100 + I))   # 本机 18101..：避开 8101..，不和本地 dev_console 栈撞车
  nohup env PYTHONPATH="$PYPATH" AGENT_NO_DB=1 \
    AGENT_MODE="$mode" SVC="verify-$mk" MOCK_SCENARIO=default LOG_LEVEL=info \
    AMQP_URL="amqp://ci_agent_${stage}_${mode}:${EPASS}@${VERIFY_AMQP_HOST}:${VERIFY_AMQP_PORT}/${VHOST}" \
    HTTP_PORT="$port" "$PY" -m "iqe_agents.${stage}.main" >"$RUN_DIR/$mk.log" 2>&1 &
  PIDS+=("$!")
  STARTED+=("$mk")
done
log "已起 ${#STARTED[@]} 个本机 mock agent（只连 MQ；日志 $RUN_DIR/）"

# 4) 消费挂载确认：线上 queues 视图里 q.agent.* 的消费者数要齐
CSUM=0
for _ in $(seq 1 15); do
  CSUM=$(curl -fsS -m 10 --noproxy '*' "$BASE/api/bus/queues" | "$PY" -c '
import json,sys
rows = json.load(sys.stdin).get("items") or []
ag = [q for q in rows if str(q.get("name", "")).startswith("q.agent")]
key = "consumer_count" if any("consumer_count" in q for q in ag) else "consumers"
print(sum(q.get(key) or 0 for q in ag))' 2>/dev/null)
  [[ "${CSUM:-0}" =~ ^[0-9]+$ ]] && (( CSUM >= ${#STARTED[@]} )) && break
  sleep 2
done
if ! [[ "${CSUM:-0}" =~ ^[0-9]+$ ]] || (( CSUM < ${#STARTED[@]} )); then
  for mk in "${STARTED[@]}"; do tail -n 3 "$RUN_DIR/$mk.log" | sed "s/^/  [$mk] /"; done
  die "线上消费者只数到 ${CSUM:-?}，应 ≥ ${#STARTED[@]}（查账号/口令/vhost，日志在 $RUN_DIR/）"
fi
log "✓ 消费挂载：线上 q.agent.* 消费者合计 $CSUM"

# 5) 触发一轮 mock feed 扫描（不带 pipelines），等闭环
# 2026-12-08：wait 语义的 scan 在派发节流（inflight=4）下可超 60s，客户端超时实测被掐过一次，放宽到 240s
SCAN_JSON=$(curl -fsS -m 240 --noproxy '*' -XPOST -H 'content-type: application/json' -d '{}' "$BASE/api/scan")
CREATED=$(echo "$SCAN_JSON" | "$PY" -c 'import json,sys; d=json.load(sys.stdin); print((d.get("counts") or {}).get("tasks_created", 0))' 2>/dev/null)
(( ${CREATED:-0} >= 1 )) || die "扫描没建任务：$SCAN_JSON"
log "✓ 扫描入队：tasks_created=$CREATED"

DEADLINE=$((SECONDS + CLOSE_TIMEOUT_S))
STATUS="0 0 0"
while (( SECONDS < DEADLINE )); do
  STATUS=$(curl -fsS -m 10 --noproxy '*' "$BASE/api/tasks?limit=$CREATED" | "$PY" -c "
import json,sys
items = (json.load(sys.stdin).get('items') or [])[:$CREATED]
st = [t.get('status') for t in items]
closed = sum(1 for s in st if s == 'closed')
blocked = sum(1 for s in st if s == 'blocked')
print(closed, blocked, closed + blocked)" 2>/dev/null)
  read -r CLOSED BLOCKED DONE <<< "$STATUS"
  (( ${DONE:-0} >= CREATED )) && break
  sleep 5
done
log "闭环结果：closed=${CLOSED:-0} blocked=${BLOCKED:-0}（本轮 $CREATED 条）"
if [[ "${CLOSED:-0}" != "$CREATED" ]]; then
  curl -fsS -m 10 --noproxy '*' "$BASE/api/tasks?limit=$CREATED" | "$PY" -c "
import json,sys
for t in (json.load(sys.stdin).get('items') or [])[:$CREATED]:
    if t.get('status') != 'closed':
        print('  [未闭环]', (t.get('task_id') or '?')[-24:], t.get('status'), (t.get('blocked_reason') or '')[:80])" 2>/dev/null
  die "消费验证未通过：有任务没走到 closed（原因见上；本机 agent 正在收掉）"
fi

log "✓✓ 消费端验证通过：${#STARTED[@]} 个 agent（无 PG）→ 扫描 $CREATED 条任务全部 closed"
log "收尾：收掉本机 agent 进程（线上消费者回到 0，这是部署常态，不是故障）"
