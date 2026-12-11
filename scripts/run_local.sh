#!/usr/bin/env bash
# 本机全链路起进程：1 个编排层 + **12 个 Agent 进程**（一个 mode 一个进程），
# 连集群里现有的 RabbitMQ / Postgres。
# 用途：在打镜像上 k8s 之前，先在本机跑通端到端（测试直接打 http://127.0.0.1:8080）。
#
# 进程清单不在这里抄第二份：mode / 端口 / 账号全部从 bus-queues.json 的 modes 表读
# （docs/architecture/12-队列按mode拆分与跨团队强制边界.md）。抄一份清单的下场是
# 「加了个 mode，编排层认识、脚本没起它」，那种故障的表现是命令在队列里熬到 TTL。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE"

VENV="${VENV:-$HERE/../.venv/bin/python}"

# 凭据来自 deploy/secrets.env（.gitignore 排除），不在脚本里留明文
SECRETS_ENV="${SECRETS_ENV:-$HERE/deploy/secrets.env}"
# 调用方显式传进来的连接目标优先于 secrets.env：secrets.env 带 PG_DSN / AMQP_HOST（集群），
# 而它是在这里才 source 的，同名变量会被它盖掉。实测踩过：想连本机中间件、结果对生产库跑了迁移。
_CALLER_PG_DSN="${PG_DSN:-}"
_CALLER_AMQP_HOST="${AMQP_HOST:-}"
_CALLER_AMQP_HOST_LOCAL="${AMQP_HOST_LOCAL:-}"
if [ -f "$SECRETS_ENV" ]; then
  set -a; . "$SECRETS_ENV"; set +a
fi
[ -n "$_CALLER_PG_DSN" ] && PG_DSN="$_CALLER_PG_DSN"
[ -n "$_CALLER_AMQP_HOST" ] && AMQP_HOST="$_CALLER_AMQP_HOST"
[ -n "$_CALLER_AMQP_HOST_LOCAL" ] && AMQP_HOST_LOCAL="$_CALLER_AMQP_HOST_LOCAL"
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

# 真实连接目标要可核对（口令打码）：本机中间件与集群中间件并存时，
# 「这一栈连的是哪套」不能靠猜——猜错的代价是拿生产库当演练场。
echo "[run_local] PG → $(printf '%s' "$PG_DSN" | sed -E 's|://[^@]*@|://***@|')"
echo "[run_local] AMQP → ${AMQP_HOST}（本机管理口 ${MQ_MGMT_URL:-未设}）"

# 跑「这份检出」的代码，不是 pip -e 指向的另一个 worktree。
# 多 worktree 并行开发时，site-packages 里那条 editable 路径只有一份，
# 不显式置顶 PYTHONPATH 就会出现「改了 A 分支的代码、起来的是 B 分支的进程」，
# 而且下面那段 mode 清单也会读到旧配置（旧配置里没有 modes 表，直接读空）。
export PYTHONPATH="$HERE/orchestrator/src:$HERE/agents/src${PYTHONPATH:+:$PYTHONPATH}"

# 评审暂停开关：dev/演示入口默认开（REVIEW_PAUSES_ENABLED 本身默认关，见 config.py）。
# 血的教训（2026-12-09）：重启栈时漏带这个 env，引擎对断点视而不见——bp 行滞留、
# 任务跑完 closed、无暂停记录，排查绕了一圈才发现是开关没进来。显式默认开，
# 真要关时传 REVIEW_PAUSES_ENABLED=false 覆盖（cfg 在 import 时定型，改 env 必须重启进程）。
export REVIEW_PAUSES_ENABLED="${REVIEW_PAUSES_ENABLED:-true}"

# ---- 进程清单：从配置读，每行 "mode_key:port:account"
MODES=()
while IFS= read -r line; do
  [ -n "$line" ] && MODES+=("$line")
done < <("$VENV" - <<'PY'
from iqe_agents.common import bus_config

for k in bus_config.mode_keys():
    m = bus_config.mode(k)
    print(f"{k}:{m.get('http_port')}:{m.get('account')}")
PY
)
if [ "${#MODES[@]}" -eq 0 ]; then
  echo "[run_local] 读不到 mode 清单：这份检出的 bus-queues.json 里没有 modes 表？" >&2
  echo "[run_local]   看 $HERE/{agents,orchestrator}/src/*/common/data/bus-queues.json" >&2
  exit 1
fi
PORTS=()
for entry in "${MODES[@]}"; do
  rest="${entry#*:}"; PORTS+=("${rest%%:*}")
done

# 端口预检：上一轮没退干净时，宁可在这里报清楚是谁占着，也不要让编排层 bind 失败
# 之后被看门狗连锁杀掉整栈（那种失败现象是「12 个 agent 进程莫名其妙全没了」）。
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
for p in "$ORCH_PORT" "${PORTS[@]}"; do
  port_free "$p" || busy="$busy $p"
done
if [ -n "$busy" ]; then
  echo "[run_local] 端口已被占用：$busy"
  for p in $busy; do
    ss -ltnp 2>/dev/null | awk -v pat=":$p\$" '$4 ~ pat { print "           " $0 }'
  done
  echo "[run_local] 先停掉上一轮：kill \$(awk '{print \$1}' $LOG_DIR/*.pid) 2>/dev/null"
  echo "[run_local]   看护进程也要停（它会带走整栈）：kill \$(cat $LOG_DIR/run_local.pid)"
  exit 1
fi

amqp() { echo "amqp://$1:$AMQP_PASS@$AMQP_HOST/ci"; }

# ---- 运行归属：每个 run_local.sh 只碰自己启动的那一栈 -------------------------
# 这里踩过一个很难复现的坑：`trap cleanup EXIT INT TERM` 里 cleanup 按 $LOG_DIR/*.pid
# 全局杀，而 trap 跑完之后 bash **不会**退出，又回到 while 看门狗循环 —— 于是上一轮
# 遗留的看护进程收到 TERM 后，把新一轮刚起来的 13 个进程连 pid 文件一起清掉了，
# 现象是「新栈起来十几秒后莫名其妙全没，日志里一个错都没有」。
# 现在每个 pid 文件带上 RUN_ID：别人写的文件不看、不杀，也不当作「我的子进程退出了」。
RUN_ID="$$"
SELF_PID_FILE="$LOG_DIR/run_local.pid"

pid_of() { awk '{print $1; exit}' "$1" 2>/dev/null || true; }
run_of() { awk '{print $2; exit}' "$1" 2>/dev/null || true; }
mine() { [ "$(run_of "$1")" = "$RUN_ID" ]; }
alive() { [ -n "${1:-}" ] && kill -0 "$1" 2>/dev/null; }

if [ -e "$SELF_PID_FILE" ] && alive "$(pid_of "$SELF_PID_FILE")"; then
  echo "[run_local] 已经有一个看护进程在跑（pid $(pid_of "$SELF_PID_FILE")），它随时会按 pid 文件收进程：" >&2
  echo "[run_local]   先停它：kill $(pid_of "$SELF_PID_FILE")" >&2
  exit 1
fi
echo "$RUN_ID" >"$SELF_PID_FILE"

cleanup() {
  echo "[run_local] 停止本栈进程（run $RUN_ID）"
  for f in "$LOG_DIR"/*.pid; do
    [ -e "$f" ] || continue
    if [ "$f" = "$SELF_PID_FILE" ]; then
      # 只在自己的 id 还写在上面时删，别把新一轮的看护身份文件抹掉
      if [ "$(pid_of "$f")" = "$RUN_ID" ]; then rm -f "$f"; fi
      continue
    fi
    mine "$f" || continue
    pid="$(pid_of "$f")"
    if alive "$pid"; then kill "$pid" 2>/dev/null || true; fi
    rm -f "$f"
  done
}
stop() { cleanup; exit 0; }
trap cleanup EXIT
trap stop INT TERM

export PG_DSN LOG_JSON=false MOCK_SCENARIO=default

# Event Bus 配置页（PUT /api/bus/agents/<stage | stage.mode>）写的是这份文件，编排层与 12 个
# agent 进程读的必须是同一份 —— 路径不一致就会出现「页面上改了、编排层写了、agent 仍按包内
# 默认值跑」，属于最难查的那类「改了没生效」。放 .plans/ 旁边（本来就是本地产物，已在 .gitignore 里）。
export BUS_QUEUES_PATH="${BUS_QUEUES_PATH:-$HERE/.plans/bus-queues.json}"
# 拆分前那份覆盖文件（stage 级队列、没有 modes 表）会把新拓扑整体盖掉：
# 表现为编排层起来声明的还是 q.agent.reviewer 这种已经作废的队列。宁可直接拒绝启动。
if [ -f "$BUS_QUEUES_PATH" ] && ! grep -q '"modes"' "$BUS_QUEUES_PATH"; then
  echo "[run_local] $BUS_QUEUES_PATH 是拆分前的旧配置（没有 modes 表），会盖掉 39 条队列的新拓扑：" >&2
  echo "[run_local]   rm $BUS_QUEUES_PATH   # 删掉即可，配置回到包内默认值" >&2
  exit 1
fi
# 本机中间件（ci-dev-infra）把管理端口映到宿主 15673；集群里是 15672，故留覆盖口。
export MQ_MGMT_URL="${MQ_MGMT_URL:-http://127.0.0.1:15673}"
# agent 侧 LLM 配置兜底拉取（GET /api/llm/config 永远返回最新发布代；推送之外的第二条腿）。
export ORCH_API_URL="${ORCH_API_URL:-http://127.0.0.1:$ORCH_PORT}"

echo "[run_local] 1) 编排层 :$ORCH_PORT"
AMQP_URL="$(amqp ci_orch)" HTTP_PORT="$ORCH_PORT" PLANS_DIR="$HERE/.plans" \
nohup "$VENV" -m iqe_orchestrator.main >"$LOG_DIR/orchestrator.log" 2>&1 &
echo "$! $RUN_ID" >"$LOG_DIR/orchestrator.pid"

for i in $(seq 1 60); do
  if curl -fsS -m 2 "http://127.0.0.1:$ORCH_PORT/readyz" >/dev/null 2>&1; then
    echo "[run_local] 编排层 ready（队列已声明）"; break
  fi
  sleep 1
done

for entry in "${MODES[@]}"; do
  mode_key="${entry%%:*}"; rest="${entry#*:}"; port="${rest%%:*}"; account="${rest##*:}"
  stage="${mode_key%%.*}"; mode="${mode_key#*.}"
  echo "[run_local] 2) agent $mode_key :$port（账号 $account）"
  # 一个 mode 一个进程、一个 broker 账号：账号权限里只有它自己那条命令队列，
  # 用错账号不会「凑合能跑」，而是启动时那句 passive 声明直接 403 —— 这正是想要的。
  AMQP_URL="$(amqp "$account")" SVC="agent-$mode_key" AGENT_MODE="$mode" HTTP_PORT="$port" \
    nohup "$VENV" -m "iqe_agents.$stage.main" >"$LOG_DIR/$mode_key.log" 2>&1 &
  echo "$! $RUN_ID" >"$LOG_DIR/$mode_key.pid"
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
  for entry in orchestrator "${MODES[@]%%:*}"; do
    pid_file="$LOG_DIR/$entry.pid"
    [ -e "$pid_file" ] || continue
    # pid 文件被新一轮接管了：那个进程的死活与本栈无关，别因为它退出而杀自己这一栈
    mine "$pid_file" || continue
    if ! alive "$(pid_of "$pid_file")"; then
      echo "[run_local] 进程 $entry 退出！最后 20 行日志："
      tail -20 "$LOG_DIR/$entry.log" || true
      exit 1
    fi
  done
  sleep 5
done
