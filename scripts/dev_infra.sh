#!/usr/bin/env bash
# 本机开发用的中间件容器：只跑 Postgres + RabbitMQ，代码一律跑本机 venv。
#
# 为什么复用 allinone 镜像：它内部已装好 PG 15 与 RabbitMQ 3.10（含 management 插件），
# 拿来当中间件载体可以零下载。我们用 --entrypoint 覆盖掉原来的「起 9 个应用进程」，
# 只保留中间件部分 —— 应用代码始终来自工作树，改完立刻生效，不需要重建镜像。
#
# 与集群完全无关：不 port-forward、不改 k8s 里的任何对象，测试数据也不会写进线上库。
#
#   bash scripts/dev_infra.sh start     # 起容器 + 建库建角色 + 声明 broker 拓扑
#   bash scripts/dev_infra.sh status    # 就绪自检
#   bash scripts/dev_infra.sh env       # 打印给 run_local.sh 用的环境变量
#   bash scripts/dev_infra.sh stop      # 停容器（数据留在卷里）
#   bash scripts/dev_infra.sh reset     # 删容器与卷，从零重建
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE"

VENV="${VENV:-$HERE/../.venv/bin/python}"
NAME="${DEV_INFRA_NAME:-ci-dev-infra}"
# 仅作中间件载体，代码新旧无关紧要（应用进程不在这里跑）
IMAGE="${DEV_INFRA_IMAGE:-172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator-allinone:latest}"
PG_PORT="${DEV_PG_PORT:-5432}"
AMQP_PORT="${DEV_AMQP_PORT:-5672}"
MGMT_PORT="${DEV_MGMT_PORT:-15673}"

SECRETS_ENV="${SECRETS_ENV:-$HERE/deploy/secrets.env}"
[ -f "$SECRETS_ENV" ] && { set -a; . "$SECRETS_ENV"; set +a; }
: "${PG_APP_PASS:?缺少 PG_APP_PASS：cp deploy/secrets.env.example deploy/secrets.env 后填值}"
: "${CI_APP_PASS:?缺少 CI_APP_PASS（RabbitMQ 13 个账号的统一口令）}"

PG_ROOT_PASS="${DEV_PG_ROOT_PASS:-ci-dev-pass}"
PG_APP_USER="${PG_APP_USER:-ci_triage_app}"

# 容器内初始化：PG 改监听 + 建库建角色；RMQ 起来后建一个能远程用的管理账号
# （guest 只能从 loopback 连，宿主机跑 setup_broker 会被拒）。
init_script() {
  cat <<'EOS'
set -euo pipefail
PGVER="$(ls /usr/lib/postgresql | sort -V | tail -1)"
CONF="/etc/postgresql/${PGVER}/main"
if ! pg_lsclusters -h 2>/dev/null | grep -qE "^${PGVER}[[:space:]]+main"; then
  pg_createcluster "$PGVER" main >/dev/null
fi
# 端口映射进来的连接来自 docker 网关，默认 listen_addresses=localhost 收不到
grep -q "^listen_addresses" "$CONF/postgresql.conf" \
  || echo "listen_addresses = '*'" >>"$CONF/postgresql.conf"
grep -q "^host all all 0.0.0.0/0" "$CONF/pg_hba.conf" \
  || echo "host all all 0.0.0.0/0 scram-sha-256" >>"$CONF/pg_hba.conf"
pg_ctlcluster "$PGVER" main start
for _ in $(seq 1 30); do pg_isready -q -h 127.0.0.1 && break; sleep 1; done
pg_isready -q -h 127.0.0.1 || { echo "[infra] postgres 未就绪" >&2; exit 1; }

runuser -u postgres -- psql -q -v ON_ERROR_STOP=1 \
  -c "alter user postgres password '${PG_ROOT_PASS}'"
runuser -u postgres -- psql -tAc "select 1 from pg_roles where rolname='${PG_APP_USER}'" | grep -q 1 \
  || runuser -u postgres -- psql -q -c "create role ${PG_APP_USER} login password '${PG_APP_PASS}'"
if ! runuser -u postgres -- psql -tAc "select 1 from pg_database where datname='ci_triage'" | grep -q 1; then
  runuser -u postgres -- createdb -O "$PG_APP_USER" ci_triage
  runuser -u postgres -- psql -q -d ci_triage -c "grant all privileges on database ci_triage to ${PG_APP_USER}"
fi
echo "[infra] postgres 就绪（库 ci_triage / 角色 ${PG_APP_USER}）"

# guest 默认只允许 loopback 登录 management，宿主机要跑 setup_broker，放开它
mkdir -p /etc/rabbitmq && chown rabbitmq:rabbitmq /etc/rabbitmq
grep -q '^loopback_users' /etc/rabbitmq/rabbitmq.conf 2>/dev/null \
  || echo 'loopback_users.guest = false' >>/etc/rabbitmq/rabbitmq.conf
runuser -u rabbitmq -- rabbitmq-plugins enable --offline rabbitmq_management >/dev/null 2>&1 || true
runuser -u rabbitmq -- /usr/sbin/rabbitmq-server -detached
for _ in $(seq 1 90); do
  runuser -u rabbitmq -- rabbitmq-diagnostics -q ping >/dev/null 2>&1 && break
  sleep 1
done
runuser -u rabbitmq -- rabbitmq-diagnostics -q ping >/dev/null 2>&1 \
  || { echo "[infra] rabbitmq 未就绪" >&2; exit 1; }
echo "[infra] rabbitmq 就绪（mgmt :15672）"
# 容器活着就行，应用进程由宿主机 venv 跑
exec sleep infinity
EOS
}

running() { [ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null || echo false)" = "true" ]; }

cmd="${1:-start}"
case "$cmd" in
  start)
    if running; then
      echo "[infra] $NAME 已在运行"
    elif docker ps -a --format '{{.Names}}' | grep -qx "$NAME"; then
      docker start "$NAME" >/dev/null
      echo "[infra] $NAME 已启动（沿用原卷）"
    else
      echo "[infra] 用 $IMAGE 创建中间件容器（不跑其中自带的应用进程）"
      docker run -d --name "$NAME" \
        -p "$PG_PORT":5432 -p "$AMQP_PORT":5672 -p "$MGMT_PORT":15672 \
        -e PG_ROOT_PASS="$PG_ROOT_PASS" -e PG_APP_USER="$PG_APP_USER" \
        -e PG_APP_PASS="$PG_APP_PASS" \
        --entrypoint bash "$IMAGE" -c "$(init_script)" >/dev/null
    fi
    # init 脚本用的是容器 env，这里等它就绪
    for _ in $(seq 1 90); do
      docker logs "$NAME" 2>&1 | grep -q 'rabbitmq 就绪' && break
      docker logs "$NAME" 2>&1 | grep -qE '未就绪|FATAL' && { docker logs --tail 30 "$NAME"; exit 1; }
      sleep 1
    done
    docker logs "$NAME" 2>&1 | grep -E '^\[infra\]' | tail -3
    # management 插件比 amqp 端口晚几秒起来，没等它就 setup_broker 会 connection reset
    for _ in $(seq 1 40); do
      curl -fsS -m 2 -u guest:guest "http://127.0.0.1:$MGMT_PORT/api/overview" >/dev/null 2>&1 && break
      sleep 1
    done
    # 拓扑（27 条队列 / 12 个 mode 账号）由 bus-queues.json 推导，脚本里没有第二份清单。
    echo "[infra] 声明 broker 拓扑（vhost /ci + ci_orch + 12 个 ci_agent_<stage>_<mode>）"
    # 置顶 PYTHONPATH：不然 site-packages 里那条 editable 路径指向别的 worktree，
    # 声明出来的会是旧拓扑（8 条 stage 级队列），新代码起来对不上。
    PYTHONPATH="$HERE/orchestrator/src:$HERE/agents/src${PYTHONPATH:+:$PYTHONPATH}" \
      "$VENV" -m iqe_orchestrator.tools.setup_broker \
      --mgmt "http://127.0.0.1:$MGMT_PORT" --admin-user guest --admin-pass guest \
      --vhost ci --app-pass "$CI_APP_PASS" | tail -5
    echo "[infra] 完成。起应用进程：LOCAL_INFRA=1 bash scripts/run_local.sh"
    ;;
  status)
    running || { echo "[infra] $NAME 未运行"; exit 1; }
    docker exec "$NAME" pg_isready -q -h 127.0.0.1 && echo "[infra] pg  OK"
    docker exec "$NAME" runuser -u rabbitmq -- rabbitmq-diagnostics -q ping \
      >/dev/null 2>&1 && echo "[infra] amqp OK"
    "$VENV" - <<PY
import asyncio, asyncpg, os
async def m():
    c = await asyncpg.connect("postgresql://${PG_APP_USER}:${PG_APP_PASS}@127.0.0.1:$PG_PORT/ci_triage")
    n = await c.fetchval("select count(*) from information_schema.tables where table_schema='public'")
    print(f"[infra] schema OK（public 下 {n} 张表；0 张是正常的，编排层首启会自动建）")
    await c.close()
asyncio.run(m())
PY
    ;;
  env)
    # 可直接 eval：开发期的服务与测试都要连本机库，否则测试读集群库、服务写本机库，
    # 每个等待都会耗到超时（踩过一次，40 分钟才反应过来）。
    cat <<EOF
export PG_DSN="postgresql://${PG_APP_USER}:${PG_APP_PASS}@127.0.0.1:${PG_PORT}/ci_triage"
export AMQP_HOST_LOCAL="127.0.0.1:${AMQP_PORT}"
export AMQP_PASS="${CI_APP_PASS}"
EOF
    ;;
  stop)
    docker stop "$NAME" >/dev/null && echo "[infra] 已停止（卷保留）"
    ;;
  reset)
    docker rm -f "$NAME" >/dev/null 2>&1 && echo "[infra] 已删除容器（含其数据）" || echo "[infra] 无容器可删"
    ;;
  *)
    echo "用法: $0 {start|status|env|stop|reset}" >&2
    exit 2
    ;;
esac
