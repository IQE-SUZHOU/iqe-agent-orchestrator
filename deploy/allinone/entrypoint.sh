#!/usr/bin/env bash
# 全自包含演示镜像的入口：Postgres → RabbitMQ（vhost/账号）→ 编排层 → 8 个 Agent。
#
# 设计取舍：
# - PG / RabbitMQ 用系统包自带的守护方式起（pg_ctlcluster / rabbitmq-server -detached），
#   不引入 supervisord；进程少、日志直接落文件，排障时 docker exec 一看就懂。
# - 编排层必须先于 Agent 就绪：拓扑（4 exchange + 13 队列）由编排层声明，Agent 只做 passive 校验。
# - 9 个 python 进程统一用 appuser(10001) 跑，PG/MQ 用各自的系统用户。
set -euo pipefail

CI_DEMO_PASS="${CI_DEMO_PASS:-ci-demo-pass}"
APP_USER=appuser
PYTHON=/usr/local/bin/python
LOG_DIR=/var/log/ci-triage
PLANS_DIR="${PLANS_DIR:-/var/lib/ci-triage/plans}"
HTTP_PORT="${HTTP_PORT:-8080}"
MGMT_PORT="${MGMT_PORT:-15672}"
# vhost 名就是 ci：AMQP URI amqp://user:pw@host/ci 里的路径首段是分隔符，
# 带斜杠的 "/ci" 是另一个 vhost 名字（不存在）。rabbitmqctl -p 要用不带斜杠的这个。
VHOST="${MQ_VHOST:-ci}"
# 方案 A：12 个独立 agent（stage.mode 粒度，严格对照原图「AI Agent Pipeline for IQE
# Validation」12 框）。每项 "module|agent_key"，agent_key 用于
# AMQP 账号（ci_agent_<stage>_<mode>，点号转下划线）与 81xx 端口。
# 注：reporting 只 1 个 agent（case+daily 同进程，daily 是 case 报告的一种触发）；
# 原图 9 Reporting 含 daily report 子项但非独立 agent。
STAGES=(
  "iqe_agents.monitor.main|monitor.scan"
  "iqe_agents.triage.main|triage.classify"
  "iqe_agents.reviewer.main|reviewer.gate1"
  "iqe_agents.reviewer_gate2.main|reviewer.gate2"
  "iqe_agents.reviewer_gate3.main|reviewer.gate3"
  "iqe_agents.remediation.main|remediation.fix"
  "iqe_agents.reproduction.main|reproduction.verify"
  "iqe_agents.reproduction_evidence.main|reproduction.evidence"
  "iqe_agents.regression.main|regression.check"
  "iqe_agents.regression_bisect.main|regression.bisect"
  "iqe_agents.ticketing.main|ticketing.create"
  "iqe_agents.reporting.main|reporting.case"
)

log() { printf '[entrypoint] %s\n' "$*"; }
die() {
  log "FATAL: $*"
  for f in "$LOG_DIR"/*.log; do
    [ -e "$f" ] || continue
    printf '\n===== %s =====\n' "$f"
    tail -n 40 "$f" || true
  done
  exit 1
}

mkdir -p "$LOG_DIR" "$PLANS_DIR"
chown -R "$APP_USER:$APP_USER" "$LOG_DIR" "$PLANS_DIR"

# ------------------------------------------------------------------ 1) Postgres
# 只信数据目录里的 PG_VERSION，不要信 pg_lsclusters。
# k8s 把 emptyDir 挂在 /var/lib/postgresql 上（docker -v 同理）时，镜像里烘好的
# 集群注册信息还在 /etc/postgresql，pg_lsclusters 会说"集群存在"，但数据目录是空的，
# pg_ctlcluster 直接报 "is not accessible or does not exist"。
# 顺带把挂载点属主交给 postgres：emptyDir 的属主是 root，fsGroup 只给了组权限。
PGVER="$(ls /usr/lib/postgresql | sort -V | tail -1)"
PGDATA="/var/lib/postgresql/${PGVER}/main"
if [ -d /var/lib/postgresql ]; then
  chown postgres:postgres /var/lib/postgresql
  chmod 0700 /var/lib/postgresql
fi
if [ ! -s "${PGDATA}/PG_VERSION" ]; then
  log "创建 postgres 集群 ${PGVER}/main（数据目录为空，重建）"
  pg_dropcluster --stop "$PGVER" main >/dev/null 2>&1 || true
  pg_createcluster "$PGVER" main >/dev/null
fi
log "启动 postgres ${PGVER}/main"
pg_ctlcluster "$PGVER" main start || true
for _ in $(seq 1 30); do pg_isready -q -h 127.0.0.1 -p 5432 && break; sleep 1; done
pg_isready -q -h 127.0.0.1 -p 5432 || die "postgres 未就绪"

# 演示口令：容器里 PG 只监听回环，口令由 CI_DEMO_PASS 统一派生
runuser -u postgres -- psql -q -v ON_ERROR_STOP=1 \
  -c "alter user postgres password '${CI_DEMO_PASS}'" >/dev/null
if ! runuser -u postgres -- psql -tAc "select 1 from pg_database where datname='ci_triage'" | grep -q 1; then
  log "创建数据库 ci_triage"
  runuser -u postgres -- createdb ci_triage
fi
export PG_DSN="${PG_DSN:-postgresql://postgres:${CI_DEMO_PASS}@127.0.0.1:5432/ci_triage}"

# ------------------------------------------------------------------ 2) RabbitMQ
# MQ 数据目录同样要处理属主（emptyDir / PVC 挂进来属主都是 root，rabbitmq 用户建不出
# mnesia 目录，报错只会是一句含糊的 permission denied）。
# 注意：/var/lib/rabbitmq 在 k8s 清单里刻意保持 emptyDir——mnesia 放 NFS 是官方明确
# 不建议的（文件锁语义不完整，坏起来是节点起不来 + 元数据不一致），而 vhost / 账号 /
# 拓扑每次启动都由 setup_broker 幂等重建，真正需要持久化的只有编排层的 PG。
if [ -d /var/lib/rabbitmq ]; then
  chown -R rabbitmq:rabbitmq /var/lib/rabbitmq
  chmod 0700 /var/lib/rabbitmq
fi
log "启动 rabbitmq"
runuser -u rabbitmq -- /usr/sbin/rabbitmq-server -detached
for _ in $(seq 1 90); do
  runuser -u rabbitmq -- rabbitmq-diagnostics -q ping >/dev/null 2>&1 && break
  sleep 1
done
runuser -u rabbitmq -- rabbitmq-diagnostics -q ping >/dev/null 2>&1 || die "rabbitmq 未就绪"

# management 插件的 HTTP 监听比 AMQP ping 晚几秒才起来。只等 ping 就冲
# /api/vhosts/ci 会拿到 Connection refused（实测踩过，日志里只有一堆 requests 栈），
# 所以显式等它真的在听：任意 HTTP 状态码（401 也算）都算起来。
#
# 两个坑：curl 连不上时自己就会输出 000，再 `|| echo 000` 会变成两行，
# [ "$CODE" != "000" ] 直接成立——第一轮就"等好了"（这个坑我踩过一次）；
# 另外 set -e 下 VAR=$(curl 失败) 会让脚本当场退出，所以必须挂 || true。
log "等待 RabbitMQ management API（15672）"
MGMT_CODE=000
for _ in $(seq 1 120); do
  MGMT_CODE=$(curl -s -o /dev/null -w '%{http_code}' -m 2 \
    "http://127.0.0.1:${MGMT_PORT}/api/overview" 2>/dev/null || true)
  case "${MGMT_CODE:-000}" in
    000 | "") sleep 1 ;;
    *) break ;;
  esac
done
case "${MGMT_CODE:-000}" in
  000 | "") die "RabbitMQ management API 没在 ${MGMT_PORT} 监听（enabled_plugins 没生效？看 /var/log/rabbitmq）" ;;
esac
log "management API 已就绪（HTTP ${MGMT_CODE}）"

# 幂等守卫：setup_broker 用 guest/guest 登管理台，而 guest 在下面的 harden_mq
# 里就被随机掉口令了。容器一旦原地重启（OOM/崩溃，emptyDir 是 pod 级、跨容器
# 重启保留），guest 已经不是 guest/guest，setup_broker 会 401 → die → 每次重启
# 都 401 → CrashLoopBackOff 死锁，只能删 pod。实测复现过。
# 所以先用 rabbitmqctl（走本地 erlang cookie，不受口令影响）判断拓扑是否已配好，
# 配好了就跳过；harden_mq 仍每次都跑（它本来就幂等，且镜像升级新增的
# ci_integration 账号要靠它在老卷上补出来）。
broker_provisioned() {
  runuser -u rabbitmq -- rabbitmqctl list_vhosts -q 2>/dev/null | grep -qx "$VHOST" \
    && runuser -u rabbitmq -- rabbitmqctl -p "$VHOST" list_permissions -q 2>/dev/null \
       | awk '{print $1}' | grep -qx ci_orch
}

if broker_provisioned; then
  log "vhost ${VHOST} 与账号已存在（卷复用），跳过 setup_broker"
else
  log "创建 vhost ${VHOST} 与 9 个账号（星型权限：只有 ci_orch 能写 ci.cmd）"
  runuser -u "$APP_USER" -- "$PYTHON" -m iqe_orchestrator.tools.setup_broker \
    --mgmt "http://127.0.0.1:${MGMT_PORT}" --admin-user guest --admin-pass guest \
    --vhost "$VHOST" --app-pass "$CI_DEMO_PASS" >"$LOG_DIR/setup_broker.log" 2>&1 \
    || die "setup_broker 失败（见 $LOG_DIR/setup_broker.log）"
fi

# ── 2b) MQ 加固：拓扑建完立刻处理 guest ─────────────────────────────────
# guest 带 administrator tag，默认口令 guest/guest。管理台 15672 一旦对外（NodePort /
# docker -p），整个 broker 就交给办公网了：能建删 vhost、看所有消息、清队列、改权限。
# 所以用完 guest 立刻废掉；再建一个只在业务 vhost、只有 management tag 的排障账号给业务看队列。
harden_mq() {
  local rnd
  rnd="$(head -c 24 /dev/urandom | base64 | tr -d '/+=')"
  if runuser -u rabbitmq -- rabbitmqctl -q list_users 2>/dev/null | awk '{print $1}' | grep -qx guest; then
    runuser -u rabbitmq -- rabbitmqctl change_password guest "$rnd" >/dev/null 2>&1 || true
    runuser -u rabbitmq -- rabbitmqctl set_user_tags guest >/dev/null 2>&1 || true
    runuser -u rabbitmq -- rabbitmqctl clear_permissions -p / guest >/dev/null 2>&1 || true
    runuser -u rabbitmq -- rabbitmqctl clear_permissions -p "$VHOST" guest >/dev/null 2>&1 || true
    log "guest 已废（随机口令 + 无 tag + 清空权限）"
  fi
  # 业务/排障账号：能登管理台、能看本 vhost，但不是 administrator
  # （看不到别的 vhost、不能建用户、不能改权限）
  if runuser -u rabbitmq -- rabbitmqctl add_user ci_integration "$CI_DEMO_PASS" >/dev/null 2>&1 \
     || runuser -u rabbitmq -- rabbitmqctl change_password ci_integration "$CI_DEMO_PASS" >/dev/null 2>&1; then
    runuser -u rabbitmq -- rabbitmqctl set_user_tags ci_integration management >/dev/null 2>&1 || true
    runuser -u rabbitmq -- rabbitmqctl set_permissions -p "$VHOST" ci_integration '.*' '.*' '.*' >/dev/null 2>&1 || true
    # 上面三条都挂着 || true，失败会被吞掉，所以这里真查一遍再报喜：
    # 之前 -p /ci（不存在的 vhost）就是这么静默失败，业务登管理台看到一片空白。
    # list_permissions -q 是制表符分隔的四列，必须先取第一列再比，
    # 直接对整行 grep -x 永远不匹配，会把"已授权"误报成"没权限"。
    if runuser -u rabbitmq -- rabbitmqctl -p "$VHOST" list_permissions -q 2>/dev/null \
       | awk '{print $1}' | grep -qx ci_integration; then
      log "ci_integration 就绪（management tag，vhost ${VHOST} 已授权）"
    else
      log "警告：ci_integration 在 vhost ${VHOST} 上没拿到权限，业务登管理台会看不到队列"
    fi
  else
    log "警告：ci_integration 创建失败，业务将无法登录管理台"
  fi
}
harden_mq

amqp() { printf 'amqp://%s:%s@127.0.0.1:5672/ci' "$1" "$CI_DEMO_PASS"; }

PIDS=()
start_proc() { # name module amqp_url port svc
  local name="$1" module="$2" amqp_url="$3" port="$4" svc="$5"
  # HTTP_PORT 必须逐进程给：Dockerfile 里的全局 8080 只属于编排层，
  # 8 个 Agent 共用 8080 会 EADDRINUSE，uvicorn 启动失败后进程直接退出。
  runuser -u "$APP_USER" -- env AMQP_URL="$amqp_url" SVC="$svc" HTTP_PORT="$port" \
    "$PYTHON" -m "$module" >>"$LOG_DIR/$name.log" 2>&1 &
  PIDS+=("$!")
  log "启动 $name（pid ${PIDS[-1]}，HTTP_PORT=$port）"
}

# ------------------------------------------------------------------ 3) 编排层
start_proc orchestrator iqe_orchestrator.main "$(amqp ci_orch)" "$HTTP_PORT" orchestrator
for _ in $(seq 1 120); do
  curl -fsS -m 2 "http://127.0.0.1:${HTTP_PORT}/readyz" >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS -m 2 "http://127.0.0.1:${HTTP_PORT}/readyz" >/dev/null 2>&1 \
  || die "编排层 /readyz 未就绪（拓扑没声明成功）"

# ------------------------------------------------------------------ 4) 12 个 Agent（方案 A，严格对照原图 12 框，端口 8101..8112）
# 端口 8101..8112 按 STAGES 下标（+8101）；STAGES 是 12 个 "module|agent_key" 项（严格对照原图 12 框）
agent_port() { # $1 = agent_key（如 "reviewer.gate1"）
  local i=0 entry
  for entry in "${STAGES[@]}"; do
    i=$((i + 1))
    [ "${entry#*|}" = "$1" ] && { printf '%s' "$((8100 + i))"; return; }
  done
  return 1
}
for entry in "${STAGES[@]}"; do
  module="${entry%|*}"
  s="${entry#*|}"
  acc="ci_agent_$(echo "$s" | tr '.' '_')"
  start_proc "agent-$(echo "$s" | tr '.' '-')" "$module" "$(amqp "$acc")" "$(agent_port "$s")" "agent-$(echo "$s" | tr '.' '-')"
done

for entry in "${STAGES[@]}"; do
  s="${entry#*|}"
  port="$(agent_port "$s")"
  for _ in $(seq 1 60); do
    curl -fsS -m 2 "http://127.0.0.1:${port}/healthz" >/dev/null 2>&1 && break
    sleep 1
  done
  # 端口没起来说明该 Agent 已经死了（常见原因：口令不对 / 队列不存在），必须 fail-fast
  curl -fsS -m 2 "http://127.0.0.1:${port}/healthz" >/dev/null 2>&1 \
    || die "agent-$s /healthz(:$port) 未就绪"
done

log "全部就绪：UI http://127.0.0.1:${HTTP_PORT}/ · MQ 管理台 :15672（ci_integration / \$CI_DEMO_PASS；guest 已废）· PG :5432"
log "跑一次演示扫描：curl -s -XPOST localhost:${HTTP_PORT}/api/scan -H 'content-type: application/json' -d '{\"scenario\":\"new_failure\",\"wait\":true}'"

# ------------------------------------------------------------------ 5) 前台守候
tail -n +1 -F "$LOG_DIR"/*.log &
TAIL_PID=$!
trap 'kill "$TAIL_PID" "${PIDS[@]}" 2>/dev/null || true' TERM INT

set +e
wait -n "${PIDS[@]}"
rc=$?
log "有进程退出（rc=${rc}），容器停止（日志见 $LOG_DIR/）"
exit "$rc"