#!/usr/bin/env bash
# 全自包含演示镜像的入口：Postgres → RabbitMQ（vhost/账号）→ 编排层。消费端不在本镜像（见第 4 节）。
#
# 设计取舍：
# - PG / RabbitMQ 用系统包自带的守护方式起（pg_ctlcluster / rabbitmq-server -detached），
#   不引入 supervisord；进程少、日志直接落文件，排障时 docker exec 一看就懂。
# - 拓扑（4 exchange + 27 队列 = 12 命令 + 12 回程 + 1 DLQ，另 2 条审计镜像队列）由编排层声明；
#   per-mode 账号（ci_agent_<stage>_<mode>）永远建齐——外部真实 Agent 要用，与本地起不起 mock 无关。
# - **本镜像不含 agent 代码、不起 agent 进程**（2026-12-08 收口：消费端不打入编排层服务）。
#   q.agent.* 没人消费时，扫描/巡检案件会停在「等待补料」；要跑消费闭环，外部起 agent 服务
#   （用仓库 agents/ 单独构建，连同一个 broker 即可——13 个账号星型权限照建）。
# - python 进程只有编排层 1 个，用 appuser(10001) 跑，
#   PG/MQ 用各自的系统用户。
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
# 账号/队列清单 = bus-queues.json 的 modes 表（12 个 mode，一 mode 一队列一账号；进程不在本容器里），每行 "mode_key:port"。
# 镜像里不能抄第二份清单：抄了就必然出现「编排层认识新 mode、账号没建对」，
# 现象是外部 Agent 连上来第一步 passive 声明 403 ACCESS_REFUSED。
MODES=()
while IFS=: read -r _mk _port; do
  [ -n "${_mk:-}" ] && MODES+=("$_mk:$_port")
done < <("$PYTHON" - <<'PY'
from iqe_orchestrator.common import bus_config

for _k in bus_config.mode_keys():
    print(f"{_k}:{bus_config.mode(_k).get('http_port')}")
PY
)
# port 列今天只剩排障可读性（容器内不再起 agent 进程）；账号名仍按 stage/mode 拆。
if [ ${#MODES[@]} -eq 0 ]; then
  printf '[entrypoint] FATAL: 读不到 mode 清单：镜像里的 bus-queues.json 没有 modes 表（打镜像时代码不对）\n'
  exit 1
fi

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
# LLM 配置兜底拉取地址（GET /api/llm/config 永远返回最新发布代；总线推送之外的第二条腿）。
# 容器内同主机：默认指向编排层自己的 HTTP 口；外部 agent 部署时自行覆盖。
export ORCH_API_URL="${ORCH_API_URL:-http://127.0.0.1:${HTTP_PORT}}"

# DSH 助手（同容器）两侧的地址在这里定：
# - 编排层这侧 DSH_BASE 为空 = 聊天页那一族直接关闭（契约见 docs/api/README.md 的 DSH_* 表），
#   所以给默认值；想关掉就把 DSH_ASSISTANT 设成 off（下面不起助手进程）并清掉 DSH_BASE。
# - 助手这侧 IQE_PG_DSN 复用上面那份 PG_DSN：同容器回环直连 5432，不用为问数多开任何端口。
#   代价写明白：助手拿到的是 postgres 账号而不是专用只读账号，读侧约束目前由 siteops-fetch
#   自己执行（readOnly: true、maxRows 50）；改成专用只读角色 + 只授 SELECT 是后续项。
export DSH_ASSISTANT="${DSH_ASSISTANT:-on}"
export DSH_ASSISTANT_PORT="${DSH_ASSISTANT_PORT:-3401}"
export DSH_BASE="${DSH_BASE:-http://127.0.0.1:${DSH_ASSISTANT_PORT}}"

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
# 除了 vhost 和 ci_orch，还要确认 per-mode 账号在：卷从拆分前复用过来时，
# ci_orch 与 39 条队列看着都在，但 ci_agent_<stage>_<mode> 一个都没有，
# agent 起来第一步 passive 声明就 403，现象是「容器起来了、日志里全是 ACCESS_REFUSED」。
# 还要确认 ci_orch 的 write 权限里有 ci.cfg：配置推送（LLM 配置世代）上线前的老卷
# 没有这一条，编排层重启后 declare_topology 建新队列/绑定会被 ACCESS_REFUSED ——
# 与其让它 CrashLoop，不如判定「没配好」，走下面的自愈分支重跑 setup_broker。
broker_provisioned() {
  runuser -u rabbitmq -- rabbitmqctl list_vhosts -q 2>/dev/null | grep -qx "$VHOST" \
    && runuser -u rabbitmq -- rabbitmqctl -p "$VHOST" list_permissions -q 2>/dev/null \
       | awk '{print $1}' | grep -qx ci_orch \
    && runuser -u rabbitmq -- rabbitmqctl -p "$VHOST" list_permissions -q 2>/dev/null \
       | awk '{print $1}' | grep -qx ci_agent_monitor_scan \
    && runuser -u rabbitmq -- rabbitmqctl -p "$VHOST" list_permissions -q 2>/dev/null \
       | awk '$1 == "ci_orch"' | grep -q cfg
}

if broker_provisioned; then
  log "vhost ${VHOST} 与账号已存在（卷复用），跳过 setup_broker"
else
  # 自愈分支：老卷上 guest 已被 harden_mq 随机掉口令（原地重启场景），而 setup_broker
  # 要登管理台。rabbitmqctl 走 erlang cookie 不受口令影响，先把 guest 恢复成
  # guest/guest + administrator，跑完 setup_broker 后 harden_mq（每次都跑）会再废掉它。
  if runuser -u rabbitmq -- rabbitmqctl -q list_users 2>/dev/null | awk '{print $1}' | grep -qx guest; then
    runuser -u rabbitmq -- rabbitmqctl change_password guest guest >/dev/null 2>&1 || true
    runuser -u rabbitmq -- rabbitmqctl set_user_tags guest administrator >/dev/null 2>&1 || true
  fi
  log "创建/补齐 vhost ${VHOST} 与 $((1 + ${#MODES[@]})) 个账号（星型权限：只有 ci_orch 能写 ci.cmd 与 ci.cfg）"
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
start_proc() { # name module amqp_url port svc [agent_mode]
  local name="$1" module="$2" amqp_url="$3" port="$4" svc="$5" mode="${6:-}" mode_env=""
  # HTTP_PORT 与 AGENT_MODE 都必须逐进程给，不能作为全局 ENV 交给所有进程：
  # 12 个 Agent 进程共用 8080 会 EADDRINUSE，uvicorn 启动失败后进程直接退出；
  # AGENT_MODE 是「这个进程只消费哪条队列」的唯一依据，漏传就等于 12 个进程抢同一条队列。
  [ -n "$mode" ] && mode_env="AGENT_MODE=$mode"
  runuser -u "$APP_USER" -- env AMQP_URL="$amqp_url" SVC="$svc" $mode_env HTTP_PORT="$port" \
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

# ------------------------------------------------------------------ 3.5) DSH 助手（同容器，只听 127.0.0.1）
# 崩溃语义**故意与编排层不同**：助手不进 PIDS。
#   编排层 / PG / RabbitMQ 任一退出 → 容器停（第 5 节的 wait -n）；
#   助手退出 → 这里的看门狗原地拉起，最多 6 次；连续快速失败才放弃并喊出来。
#   现象区别写清楚：助手真起不来时 /api/chat/health 会一直 Not ready（界面看得见），
#   但台账、巡检、大屏不受影响——聊天页是读侧便利，不该把整个环境（含 PG 数据）带进重启循环。
# DSH_HOME 指到 /data/dsh-home（可写、属 appuser）：harness 的 sessions / storages 落在这里，
# profile 目录用符号链接指回镜像里的 /app/openHarness/profiles —— 与本机 openHarness/.dsh/profiles
# 的做法一致（那边也是 symlink）。这份状态故意不上 PVC：会话本来就是短命的。
DSH_STATE=/data/dsh-home
if [ "${DSH_ASSISTANT}" = "on" ]; then
  mkdir -p "$DSH_STATE/profiles" 2>/dev/null || true
  chown -R "$APP_USER":"$APP_USER" "$DSH_STATE" 2>/dev/null || true
  ln -sfn /app/openHarness/profiles/webfetch-webapi "$DSH_STATE/profiles/webfetch-webapi" 2>/dev/null || true
  # 技能文档里的 <BASE> 换成本实例的编排层地址。为什么要替：这个运行时里助手只有 skill + web_fetch，
  # 「编排层在哪」除了写进它读到的文本没有别的通道能告诉它；留占位符它就只能照形状猜——实测猜出了
  # orchestrator:8080 并撞上白名单，而这里放行的恰恰是 127.0.0.1:8080（同一个 pod，最短路径）。
  # 渲染失败就退回镜像里那份技能树：宁可继续用旧文本，也不要让 DSH_IQE_SKILLS 指向一棵半成品。
  SKILLS_DIR=/app/openHarness/skills
  if bash /app/openHarness/scripts/render-skills.sh /app/openHarness/skills "$DSH_STATE/skills" \
       "http://127.0.0.1:${HTTP_PORT}" >>"$LOG_DIR/dsh-assistant.log" 2>&1; then
    SKILLS_DIR="$DSH_STATE/skills"
    # 渲染发生在上面那次 chown 之后，产物归 root：读没问题，但 harness 有过"往目录里写状态"的行为
    # （profile 目录里那份 cordis.yml 就是它写的），这里顺手把属主跟上前面的口径，不赌它只读。
    chown -R "$APP_USER":"$APP_USER" "$DSH_STATE/skills" 2>/dev/null || true
  else
    echo "[entrypoint] 技能渲染失败：退回镜像里的技能树（文本里会留着 <BASE>）" >&2
  fi
  (
    n=0
    while :; do
      n=$((n + 1))
      rc=0
      # 直接跑 bin/dsh，不要写成 `node bin/dsh`：那三行是 **sh 脚本**（它自己 exec node）。
      # 交给 node 解析会当场 SyntaxError（实测 rc=1，日志里打出来的是脚本第 2 行那句中文注释）。
      # DSH_WORKSPACE / DSH_IQE_SKILLS 必须是绝对路径：profile 里这两项的兜底是相对路径
      # （'openHarness' 与 'openHarness/skills'），不给就会得到
      # 「session header cwd must be an absolute path, got "openHarness"」（2026-12-10 实测踩过）。
      # 并发按助手插件自己的缺省（2）放行：会话之间各自一个 session，压成 1 会让
      # 「另一个会话正在跑」当场把这一问拒掉（实测 429 并发已满）。要串行就在这个
      # Deployment 的环境里写 DSH_MAX_CONCURRENT=1，不必改镜像。
      #
      # 这段注释必须留在命令外面：反斜杠续行中间插一行注释，注释会把这条逻辑命令
      # 就地截断——`env 变量=... ` 后面没有程序，于是它只把环境打印到容器 stdout；
      # 后半截 `DSH_MAX_CONCURRENT=2 PATH=... runtime/bin/dsh --profile ...` 变成另一条
      # 命令，HOME/DSH_HOME/IQE_*/DSH_TOKEN 全丢，助手当场报
      # 「profile "webfetch-webapi" does not exist」，聊天页显示「助手服务没连上」
      # （2026-12-11 线上实测，见 tools/sh_continuation_check.py 与 make entry-check）。
      runuser -u "$APP_USER" -- env HOME="$DSH_STATE" DSH_HOME="$DSH_STATE" \
        IQE_ORCH_HOST="127.0.0.1:${HTTP_PORT}" \
        IQE_GATEWAY_BASE="http://127.0.0.1:${HTTP_PORT}/api/llm/gateway/v1" \
        IQE_PG_DSN="${IQE_PG_DSN:-$PG_DSN}" \
        DSH_WORKSPACE=/app/openHarness DSH_IQE_SKILLS="$SKILLS_DIR" \
        DSH_LLM_PROVIDER=iqe-llm DSH_LLM_MODEL=iqe-active \
        DSH_TOKEN="${DSH_TOKEN:-}" DSH_BIND_HOST=127.0.0.1 DSH_WEB_PORT="${DSH_ASSISTANT_PORT}" \
        DSH_MAX_CONCURRENT="${DSH_MAX_CONCURRENT:-2}" \
        PATH=/usr/local/bin:/usr/bin:/bin \
        /app/openHarness/runtime/bin/dsh --profile webfetch-webapi \
        >>"$LOG_DIR/dsh-assistant.log" 2>&1 || rc=$?
      if [ "$n" -ge 6 ]; then
        log "DSH 助手第 ${n} 次退出（rc=${rc}）：看门狗停止拉起，聊天页会一直 Not ready"
        break
      fi
      log "DSH 助手退出（rc=${rc}），5 秒后第 $((n + 1)) 次拉起"
      sleep 5
    done
  ) &
  log "启动 DSH 助手（127.0.0.1:${DSH_ASSISTANT_PORT}，profile webfetch-webapi，模型走本容器 ${HTTP_PORT} 的模型网关，问数走 127.0.0.1:5432）"
else
  log "DSH_ASSISTANT=${DSH_ASSISTANT}：不起助手进程（DSH_BASE=${DSH_BASE}，聊天页那一族按它判定）"
fi

# ------------------------------------------------------------------ 4) 消费端说明（本镜像不含 agent，2026-12-08 收口）
# 历史上这里有个 RUN_MOCK_AGENTS 开关，开着时起 12 个 mock；用户口径：消费端不需要打入编排层服务。
# 现在 q.agent.* 的消费者只有外部 agent 服务（agents/ 单独构建，用 ci_agent_<stage>_<mode>
# 账号连本容器 :5672，星型权限已配好）。没人消费时扫描/巡检案件停在「等待补料」，这是状态不是故障。
log "全部就绪：UI http://127.0.0.1:${HTTP_PORT}/ · MQ 管理台 :15672（ci_integration / \$CI_DEMO_PASS；guest 已废）· PG :5432"
log "消费端：不在本镜像（13 个 ci_agent_* 账号已建好，等外部 agent 接入）。未接入前，扫描/巡检案件会停在 blocked（等待补料）。"
log "跑一次演示扫描（出案件与台账，任务等外部消费）：curl -s -XPOST localhost:${HTTP_PORT}/api/scan -H 'content-type: application/json' -d '{}'"

# ------------------------------------------------------------------ 5) 前台守候
tail -n +1 -F "$LOG_DIR"/*.log &
TAIL_PID=$!
trap 'kill "$TAIL_PID" "${PIDS[@]}" 2>/dev/null || true' TERM INT

set +e
wait -n "${PIDS[@]}"
rc=$?
log "有进程退出（rc=${rc}），容器停止（日志见 $LOG_DIR/）"
exit "$rc"