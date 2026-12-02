#!/usr/bin/env bash
# 本机全链路起进程：1 个编排层 + 8 个 Agent，连集群里现有的 RabbitMQ / Postgres。
# 用途：在打镜像上 k8s 之前，先在本机跑通端到端（测试直接打 http://127.0.0.1:8080）。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE"

VENV="${VENV:-$HERE/../.venv/bin/python}"

# 凭据来自 deploy/secrets.env（.gitignore 排除），不在脚本里留明文
SECRETS_ENV="${SECRETS_ENV:-$HERE/deploy/secrets.env}"
if [ -f "$SECRETS_ENV" ]; then
  set -a; . "$SECRETS_ENV"; set +a
fi
: "${CI_APP_PASS:?缺少 CI_APP_PASS：cp deploy/secrets.env.example deploy/secrets.env 后填真实值}"
: "${PG_APP_PASS:?缺少 PG_APP_PASS（本系统专属库角色口令，同上）}"

# LOCAL_INFRA=1：连本机 docker 中间件（scripts/dev_infra.sh 起的 PG/RabbitMQ），
# 开发期用它，全程不碰集群；默认值仍是集群里的实例。
if [ "${LOCAL_INFRA:-0}" = "1" ]; then
  AMQP_HOST_LOCAL="127.0.0.1:${DEV_AMQP_PORT:-5672}"
  PG_DSN="postgresql://${PG_APP_USER:-ci_triage_app}:${PG_APP_PASS}@127.0.0.1:${DEV_PG_PORT:-5432}/ci_triage"
  echo "[run_local] 使用本机中间件（LOCAL_INFRA=1）：pg :${DEV_PG_PORT:-5432} amqp :${DEV_AMQP_PORT:-5672}"
fi
AMQP_HOST="${AMQP_HOST_LOCAL:-10.100.200.12:5672}"
AMQP_PASS="${AMQP_PASS:-$CI_APP_PASS}"
# 业务连库用专属角色，不用集群共享的 postgres 超户
PG_DSN="${PG_DSN:-postgresql://${PG_APP_USER:-ci_triage_app}:${PG_APP_PASS}@10.96.75.0:5432/ci_triage}"
LOG_DIR="${LOG_DIR:-$HERE/.run}"
ORCH_PORT="${ORCH_PORT:-8080}"
mkdir -p "$LOG_DIR"

ports=(monitor:8101 triage:8102 reviewer:8103 remediation:8104 reproduction:8105
       regression:8106 ticketing:8107 reporting:8108)

# 端口预检：上一轮没退干净时，宁可在这里报清楚是谁占着，也不要让编排层 bind 失败
# 之后被看门狗连锁杀掉整栈（那种失败现象是「8 个 agent 莫名其妙全没了」）。
port_free() {
  "$VENV" -c "
import socket, sys
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(('0.0.0.0', $1)); s.close()
except OSError:
    sys.exit(1)
" 2>/dev/null
}
busy=""
for p in "$ORCH_PORT" "${ports[@]##*:}"; do
  port_free "$p" || busy="$busy $p"
done
if [ -n "$busy" ]; then
  echo "[run_local] 端口已被占用：$busy"
  for p in $busy; do
    ss -ltnp 2>/dev/null | awk -v pat=":$p\$" '$4 ~ pat { print "           " $0 }'
  done
  echo "[run_local] 先停掉上一轮：kill \$(cat $LOG_DIR/*.pid) 2>/dev/null; 或 pkill -f 'iqe_orchestrator.main|iqe_agents'"
  exit 1
fi

amqp() { echo "amqp://$1:$AMQP_PASS@$AMQP_HOST/ci"; }

cleanup() {
  echo "[run_local] 停止所有进程"
  for f in "$LOG_DIR"/*.pid; do
    [ -e "$f" ] || continue
    pid=$(cat "$f")
    kill "$pid" 2>/dev/null || true
    rm -f "$f"
  done
}
trap cleanup EXIT INT TERM

export PG_DSN LOG_JSON=false MOCK_SCENARIO=default   # 两个子项目已 pip install -e，不需要 PYTHONPATH

# Event Bus 配置页（PUT /api/bus/agents/<stage>）写的是这份文件，编排层与 8 个 agent 读的必须是
# 同一份 —— 路径不一致就会出现「页面上改了、编排层写了、agent 仍按包内默认值跑」，
# 属于最难查的那类「改了没生效」。放 .plans/ 旁边（本来就是本地产物，已在 .gitignore 里）。
export BUS_QUEUES_PATH="${BUS_QUEUES_PATH:-$HERE/.plans/bus-queues.json}"
# 本机中间件（ci-dev-infra）把管理端口映到宿主 15673；集群里是 15672，故留覆盖口。
export MQ_MGMT_URL="${MQ_MGMT_URL:-http://127.0.0.1:15673}"

echo "[run_local] 1) 编排层 :$ORCH_PORT"
AMQP_URL="$(amqp ci_orch)" HTTP_PORT="$ORCH_PORT" PLANS_DIR="$HERE/.plans" \
  nohup "$VENV" -m iqe_orchestrator.main >"$LOG_DIR/orchestrator.log" 2>&1 &
echo $! >"$LOG_DIR/orchestrator.pid"

for i in $(seq 1 60); do
  if curl -fsS -m 2 "http://127.0.0.1:$ORCH_PORT/readyz" >/dev/null 2>&1; then
    echo "[run_local] 编排层 ready（队列已声明）"; break
  fi
  sleep 1
done

for entry in "${ports[@]}"; do
  stage="${entry%%:*}"; port="${entry##*:}"
  echo "[run_local] 2) agent $stage :$port"
  AMQP_URL="$(amqp "ci_agent_$stage")" SVC="agent-$stage" HTTP_PORT="$port" \
    nohup "$VENV" -m "iqe_agents.$stage.main" >"$LOG_DIR/$stage.log" 2>&1 &
  echo $! >"$LOG_DIR/$stage.pid"
done

sleep 4
echo "[run_local] 全部进程已启动，日志在 $LOG_DIR/"
echo "[run_local] UI: http://127.0.0.1:$ORCH_PORT/   API base: http://127.0.0.1:$ORCH_PORT"
if [ "${LOCAL_INFRA:-0}" = "1" ]; then
  # 测试必须连同一个库：本机中间件的 DSN 由 dev_infra.sh env 给出（secrets.env 里的指集群）
  echo "[run_local] 跑测试：eval \"\$(bash scripts/dev_infra.sh env)\"; ORCH_BASE_URL=http://127.0.0.1:$ORCH_PORT $VENV -m pytest tests -q"
else
  echo "[run_local] 跑测试：set -a; . deploy/secrets.env; set +a; ORCH_BASE_URL=http://127.0.0.1:$ORCH_PORT $VENV -m pytest tests -q"
fi

while true; do
  for entry in orchestrator monitor triage reviewer remediation reproduction regression ticketing reporting; do
    pid_file="$LOG_DIR/$entry.pid"
    [ -e "$pid_file" ] || continue
    if ! kill -0 "$(cat "$pid_file")" 2>/dev/null; then
      echo "[run_local] 进程 $entry 退出！最后 20 行日志："
      tail -20 "$LOG_DIR/$entry.log" || true
      exit 1
    fi
  done
  sleep 5
done
