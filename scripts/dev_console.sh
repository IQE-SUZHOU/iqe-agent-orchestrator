#!/usr/bin/env bash
# dev_console.sh —— 源码方式启动编排层 / 指定 Agent，每个进程一个独立窗口实时打印日志。
#
# 目标用 mode 级坐标写（一个 mode = 一个进程 = 一条命令队列，见
# docs/architecture/12-队列按mode拆分与跨团队强制边界.md）；只写 stage 名 = 起这个 stage 的全部 mode。
#
# 用法：
#   scripts/dev_console.sh                     # 编排层 + 12 个 Agent 进程（默认全部）
#   scripts/dev_console.sh triage reviewer.gate2   # 只起 triage.classify + reviewer.gate2
#   scripts/dev_console.sh --all --no-io       # 关掉完整载荷，只看事件骨架
#   scripts/dev_console.sh --db ci_triage_e2e  # 指定库
#   scripts/dev_console.sh --no-orch triage    # 复用已在跑的编排层，只起一个 Agent
#   scripts/dev_console.sh stop [triage ...]   # 停（不给名字=全停）
#   scripts/dev_console.sh status              # 探活
#   scripts/dev_console.sh attach              # tmux 模式下附着到会话
#
# 窗口模式（--window auto|tmux|gnome|plain）：
#   auto（默认）有 tmux → tmux 多窗口；有桌面 → gnome-terminal 独立窗口；否则同终端合并输出
#
# 日志：
#   每个窗口实时打印（服务名前缀 + IO 载荷缩进展开）
#   落盘 .run/logs/<name>.log（渲染后）+ .run/logs/raw-<name>.log（原始 JSON，一行一条）
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${VENV:-$HERE/../.venv/bin/python}"
RUN_DIR="${RUN_DIR:-$HERE/.run}"
LOG_DIR="$RUN_DIR/logs"
FMT="$RUN_DIR/logfmt.py"
SESSION="${TMUX_SESSION:-ci-triage}"

# 进程清单（mode_key → 端口 / broker 账号）来自 bus-queues.json，脚本里不抄第二份：
# 清单抄一份，就意味着加 mode 时必然出现「编排层认识它、开发控制台没这个进程」，
# 现象是命令在 q.agent.<stage>.<mode> 里熬到 TTL，而大屏上一点动静都没有。
export PYTHONPATH="$HERE/orchestrator/src:$HERE/agents/src${PYTHONPATH:+:$PYTHONPATH}"
declare -A MODE_PORT MODE_ACCOUNT
MODE_KEYS=()
STAGE_ORDER=()
while IFS=: read -r _mk _port _acct; do
  [ -n "${_mk:-}" ] || continue
  MODE_KEYS+=("$_mk"); MODE_PORT["$_mk"]="$_port"; MODE_ACCOUNT["$_mk"]="$_acct"
  _st="${_mk%%.*}"
  case " ${STAGE_ORDER[*]-} " in *" $_st "*) ;; *) STAGE_ORDER+=("$_st") ;; esac
done < <("$VENV" - <<'PY' 2>/dev/null
from iqe_agents.common import bus_config

for _k in bus_config.mode_keys():
    _m = bus_config.mode(_k)
    print(f"{_k}:{_m.get('http_port')}:{_m.get('account')}")
PY
)
AGENTS=()
WINDOW_MODE="${WINDOW_MODE:-auto}"
WINDOW=""
LOG_IO="${LOG_IO:-1}"
MQ_PASS="${MQ_PASS:-ci-demo-pass}"
# 本机口径：默认回环地址，刻意不读取外部 AMQP_HOST/PG_DSN——CI 机器上它们常指向集群，
# 会把“源码本机调试”悄悄连到集群库去。要连别处用 --amqp-host / --pg-dsn 或 CI_DEV_*。
PG_HOST="${CI_DEV_PG_HOST:-127.0.0.1:5432}"
AMQP_HOST="${CI_DEV_AMQP_HOST:-127.0.0.1:5672}"
# 管理 HTTP 口口径要和 AMQP 一致：config 里 MQ_MGMT_URL 默认是 15672，那是容器内端口，
# 而本机 15672 常被 kubectl port-forward 占着（指向集群 broker）。不显式传就会发生
# 「AMQP 连本机、Event Bus 页读集群」的分裂：页面 401 Not management user，排查半天。
# 本机 dev 容器（scripts/dev_infra.sh）把管理口发布成 15673，这里跟着它走。
MGMT_PORT="${CI_DEV_MGMT_PORT:-15673}"
export MQ_MGMT_URL="${MQ_MGMT_URL:-http://127.0.0.1:$MGMT_PORT}"
PG_DB="${PG_DB:-ci_triage}"
PG_DSN_ARG=""
SUBCMD="start"
KEEP_ORCH=0

usage() {
  # 打印文件头的注释块（到 set -uo pipefail 之前），不依赖固定行号
  sed -n '/^# dev_console.sh/,/^set -uo pipefail/p' "${BASH_SOURCE[0]}" \
    | sed -e '$d' -e 's/^# \{0,1\}//'
}
die() { echo "[dev] $*" >&2; exit 1; }

require_modes() {
  [ ${#MODE_KEYS[@]} -gt 0 ] && return 0
  die "读不到 mode 清单（$VENV 起不来，或这份检出的 bus-queues.json 没有 modes 表）"
}

modes_of_stage() { # stage -> 该 stage 的全部 mode_key
  local k out=()
  for k in "${MODE_KEYS[@]}"; do [ "${k%%.*}" = "$1" ] && out+=("$k"); done
  [ ${#out[@]} -gt 0 ] || return 1
  printf '%s\n' "${out[@]}"
}

port_of() { local k; for k in "${MODE_KEYS[@]}"; do [ "$k" = "$1" ] && { echo "${MODE_PORT[$k]}"; return; }; done; return 1; }

is_target() { # 接受 mode_key，也接受 stage 名（= 该 stage 全部 mode）
  local k
  for k in "${MODE_KEYS[@]}"; do [ "$k" = "$1" ] && return 0; done
  modes_of_stage "$1" >/dev/null 2>&1
}

parse_args() {
  while [ $# -gt 0 ]; do
    case "$1" in
      -h|--help) usage; exit 0 ;;
      -a|--agents) IFS=', ' read -r -a _list <<<"$2"; AGENTS+=("${_list[@]}"); shift 2 ;;
      --all) AGENTS=("${MODE_KEYS[@]}"); shift ;;
      --no-orch) KEEP_ORCH=1; shift ;;
      --no-io) LOG_IO=0; shift ;;
      -w|--window) WINDOW_MODE="$2"; shift 2 ;;
      --pass) MQ_PASS="$2"; shift 2 ;;
      --db) PG_DB="$2"; shift 2 ;;
      --pg-dsn) PG_DSN_ARG="$2"; shift 2 ;;
      --amqp-host) AMQP_HOST="$2"; shift 2 ;;
      stop|status|attach) SUBCMD="$1"; shift ;;
      -*) die "未知参数：$1（--help 查看用法）" ;;
      *) AGENTS+=("$1"); shift ;;
    esac
  done
}

# stage 名展开成 mode_key，并保持清单顺序、去重
expand_targets() {
  local t out=() k hit=0
  for t in "$@"; do
    if [ -n "${MODE_PORT[$t]-}" ]; then
      case " ${out[*]-} " in *" $t "*) ;; *) out+=("$t") ;; esac
      continue
    fi
    hit=0
    for k in $(modes_of_stage "$t" 2>/dev/null); do
      hit=1
      case " ${out[*]-} " in *" $k "*) ;; *) out+=("$k") ;; esac
    done
    [ "$hit" = 1 ] || die "未知目标：$t（mode 形如 reviewer.gate2，也可只写 stage：${STAGE_ORDER[*]}）"
  done
  printf '%s\n' "${out[@]}"
}

# ---------------------------------------------------------------- 日志渲染器
ensure_fmt() {
  mkdir -p "$LOG_DIR"
  [ -f "$FMT" ] && return
  cat >"$FMT" <<'PY'
#!/usr/bin/env python3
"""把 JSON 行日志渲染成带服务前缀/颜色的控制台视图，IO 载荷单独缩进展开。"""
import json
import sys
import textwrap

COLORS = {
    "orchestrator": "\033[38;5;39m", "monitor": "\033[38;5;141m", "triage": "\033[38;5;214m",
    "reviewer": "\033[38;5;45m", "remediation": "\033[38;5;118m", "reproduction": "\033[38;5;203m",
    "regression": "\033[38;5;178m", "ticketing": "\033[38;5;213m", "reporting": "\033[38;5;51m",
}
RESET, DIM, BOLD = "\033[0m", "\033[2m", "\033[1m"
LEVEL = {"INFO": "\033[32m", "WARN": "\033[33m", "ERROR": "\033[31m"}
IO_TAG = {
    "io_cmd_out": "→ CMD   ", "io_cmd_in": "← CMD   ",
    "io_result_out": "→ RESULT", "io_result_in": "← RESULT",
}
MAX_IO_LINES = 80


def render(name: str, rec: dict) -> str:
    ev = rec.get("event", "?")
    color = COLORS.get(name, "")
    ts = str(rec.get("ts", ""))[11:23]
    lvl = rec.get("level", "INFO")
    skip = ("ts", "level", "svc", "event", "data")
    kv = " ".join(f"{DIM}{k}={RESET}{v}" for k, v in rec.items() if k not in skip)
    head = f"{DIM}{ts}{RESET} {color}{BOLD}{name:<12}{RESET} {LEVEL.get(lvl, '')}{ev:<18}{RESET} {kv}"
    out = [head]
    tag = IO_TAG.get(ev)
    if tag and "data" in rec:
        try:
            data = json.loads(rec["data"])
            body = json.dumps(data, ensure_ascii=False, indent=2)
        except Exception:
            # 超长被截断时不是合法 JSON：按宽度折行，避免终端自动换行错位
            body = "\n".join(textwrap.wrap(str(rec["data"]), 148))
        lines = body.splitlines()
        if len(lines) > MAX_IO_LINES:
            lines = lines[:MAX_IO_LINES] + [f"…（省 {len(lines) - MAX_IO_LINES} 行）"]
        out.append(f"{color}  {tag}{RESET} " + lines[0])
        out += ["            " + ln for ln in lines[1:]]
    return "\n".join(out)


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "?"
    for line in sys.stdin:
        line = line.rstrip("\n")
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except Exception:
            print(line, flush=True)
            continue
        print(render(name, rec), flush=True)


if __name__ == "__main__":
    main()
PY
}

# ---------------------------------------------------------------- 凭据（显式 env > 容器 env > deploy/secrets.env）
# secrets.env 是人手写的：值可能带引号、行尾还留着对齐用的空格。
# 这里的手工解析不像 `source` 会替我剥掉这些，留着就会拼出
# "amqp://u:pass'   @host:5672" 这种串，而 yarl 只报 "port can't be converted to integer"，
# 排查半天想不到是口令尾部多了三个空格。引号内的值取到闭合引号为止（闭合引号之后
# 那段是行尾注释，source 会丢、我们手工解析也必须丢）；无引号的值只去尾随空白。
strip_secret_value() {
  local v="$1"
  v="${v#"${v%%[![:space:]]*}"}"
  case "$v" in
    \"*) v="${v#\"}"; v="${v%%\"*}" ;;
    \'*) v="${v#\'}"; v="${v%%\'*}" ;;
    *)   v="${v%"${v##*[![:space:]]}"}" ;;
  esac
  printf '%s' "$v"
}

load_creds() {
  if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx ci-dev-infra; then
    eval "$(docker exec ci-dev-infra env 2>/dev/null \
      | grep -E '^(PG_APP_USER|PG_APP_PASS)=' | sed 's/^/export /')"
  fi
  local f="$HERE/deploy/secrets.env" k v
  if [ -f "$f" ]; then
    while IFS= read -r line; do
      line="${line#export }"                     # secrets.env 用 export KEY=VALUE
      [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
      k="${BASH_REMATCH[1]}"
      [ -n "${!k:-}" ] || export "$k=$(strip_secret_value "${BASH_REMATCH[2]}")"
    done < "$f"
  fi
  if [ -n "$PG_DSN_ARG" ]; then
    PG_DSN="$PG_DSN_ARG"
  else
    PG_DSN="postgresql://${PG_APP_USER:-ci_triage_app}:${PG_APP_PASS:-}@$PG_HOST/$PG_DB"
  fi
  [ -n "${PG_APP_PASS:-}" ] || die "缺少 PG 口令：容器 env 没取到 PG_APP_PASS，也没在 deploy/secrets.env 里找到，可显式 --pg-dsn"
  export PG_DSN
}

preflight() {
  echo "[dev] 预检 PG / MQ ..."
  "$VENV" - "$PG_DSN" "amqp://ci_orch:$MQ_PASS@$AMQP_HOST/ci" <<'PY' || die "预检失败：先确认中间件在跑（scripts/dev_infra.sh），或显式传 --pass / --pg-dsn"
import asyncio
import sys

import aio_pika
import asyncpg


async def main() -> None:
    dsn, amqp = sys.argv[1:3]
    try:
        conn = await asyncpg.connect(dsn, timeout=5)
        await conn.close()
        print("  PG  OK", dsn.rsplit("@", 1)[-1])
    except Exception as exc:
        print("  PG  FAIL", type(exc).__name__, str(exc)[:120])
        sys.exit(1)
    try:
        mq = await aio_pika.connect_robust(amqp, timeout=5)
        await mq.close()
        print("  MQ  OK", amqp.rsplit("@", 1)[-1])
    except Exception as exc:
        print("  MQ  FAIL", type(exc).__name__, str(exc)[:120])
        sys.exit(1)


asyncio.run(main())
PY
}

# ---------------------------------------------------------------- 窗口模式
detect_window() {
  case "$WINDOW_MODE" in
    tmux|gnome|plain) WINDOW="$WINDOW_MODE" ;;
    auto)
      if command -v tmux >/dev/null 2>&1; then WINDOW=tmux
      elif command -v gnome-terminal >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then WINDOW=gnome
      else WINDOW=plain; fi ;;
    *) die "--window 只支持 auto|tmux|gnome|plain" ;;
  esac
}

port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

# ---------------------------------------------------------------- 启动
start_one() { # name module amqp_url port svc [mode]
  local name="$1" module="$2" amqp="$3" port="$4" svc="$5" mode="${6:-}"
  local cmd mode_env=""
  # AGENT_MODE 是硬要求：runtime 拿它和自己要消费的那条队列对账，取不到就直接拒绝启动，
  # 不会退化成"随便挑一个 mode 跑"——那样跨团队的边界就等于没有。
  [ -n "$mode" ] && mode_env="AGENT_MODE='$mode'"
  cmd="cd '$HERE'; env PG_DSN='$PG_DSN' AMQP_URL='$amqp' SVC='$svc' $mode_env HTTP_PORT='$port' MQ_MGMT_URL='$MQ_MGMT_URL' \
LOG_IO='$LOG_IO' LOG_JSON=true PYTHONUNBUFFERED=1 '$VENV' -m '$module' 2>&1 \
| stdbuf -oL tee -a '$LOG_DIR/raw-$name.log' \
| '$VENV' -u '$FMT' '$name' \
| stdbuf -oL tee -a '$LOG_DIR/$name.log'"
  case "$WINDOW" in
    tmux)
      if ! tmux has-session -t "$SESSION" 2>/dev/null; then
        tmux new-session -d -s "$SESSION" -n "$name" "$cmd"
        tmux set-option -t "$SESSION" remain-on-exit on >/dev/null
      else
        tmux new-window -t "$SESSION" -n "$name" "$cmd"
      fi
      ;;
    gnome)
      gnome-terminal --title="ci: $name" -- bash -c "$cmd; echo; echo '── 进程已退出（窗口保留，Ctrl-D 关闭）──'; exec bash" \
        >/dev/null 2>&1 &
      ;;
    plain)
      bash -c "$cmd" &
      ;;
  esac
  echo "  + $name  :$port  ($svc)"
}

start_all() {
  local targets=("$@") p busy=() name port
  if [ "$KEEP_ORCH" -eq 0 ]; then
    port_busy 8080 && busy+=(8080)
  fi
  for name in "${targets[@]}"; do
    port="$(port_of "$name")" || die "没有 $name 这个 mode（scripts/dev_console.sh status 看清单）"
    port_busy "$port" && busy+=("$port")
  done
  if [ ${#busy[@]} -gt 0 ]; then
    echo "[dev] 端口已被占用：${busy[*]}" >&2
    ss -ltnp 2>/dev/null | grep -E ":($(IFS='|'; echo "${busy[*]}")) " >&2
    die "先停上一轮：scripts/dev_console.sh stop"
  fi

  if [ "$KEEP_ORCH" -eq 0 ]; then
    echo "[dev] 启动编排层 :8080（先起它，拓扑由它声明）"
    start_one orchestrator iqe_orchestrator.main "amqp://ci_orch:$MQ_PASS@$AMQP_HOST/ci" 8080 orchestrator
    for _ in $(seq 1 90); do
      curl -fsS -m 2 http://127.0.0.1:8080/readyz >/dev/null 2>&1 && break
      sleep 1
    done
    curl -fsS -m 2 http://127.0.0.1:8080/readyz >/dev/null 2>&1 \
      || die "编排层 120s 内没 ready（看 .run/logs/orchestrator.log）"
    echo "[dev] 编排层 ready"
  fi

  echo "[dev] 启动 Agent：${targets[*]}"
  for name in "${targets[@]}"; do
    port="$(port_of "$name")"
    # 一个 mode 一个进程 + 一个 broker 账号（ci_agent_<stage>_<mode>）：
    # 账号权限里只有自己那条 q.agent.<mode>，拿错账号连启动那步 passive 声明都会 403。
    start_one "$name" "iqe_agents.${name%%.*}.main" \
      "amqp://${MODE_ACCOUNT[$name]:-ci_agent_${name//./_}}:$MQ_PASS@$AMQP_HOST/ci" \
      "$port" "agent-$name" "${name#*.}"
    sleep 0.3
  done

  sleep 4
  echo
  echo "[dev] 就绪情况："
  do_status
  echo
  case "$WINDOW" in
    tmux) echo "[dev] 看日志：tmux attach -t $SESSION   （Ctrl-b n/p 切窗口，Ctrl-b w 列表，Ctrl-b d 脱离）" ;;
    gnome) echo "[dev] 每个 Agent 一个独立终端窗口，标题形如 ci: triage" ;;
    plain) echo "[dev] 日志实时合并输出在本终端；另开终端看单服务：tail -f $LOG_DIR/<name>.log" ;;
  esac
  echo "[dev] 触发一次完整链路："
  echo "      curl -s -XPOST localhost:8080/api/scan -H 'content-type: application/json' -d '{\"scenario\":\"new_failure\",\"wait\":true}'"
  echo "[dev] 停止：scripts/dev_console.sh stop       状态：scripts/dev_console.sh status"
}

# ---------------------------------------------------------------- 停止 / 状态 / 附着
pids_of_target() { # name(mode_key) -> pid（同 stage 的多 mode 靠环境变量区分，命令行是一样的）
  local name="$1" stage="${1%%.*}" mode="${1#*.}" pid
  for pid in $(pgrep -f "iqe_agents\.$stage\.main" 2>/dev/null); do
    if tr '\0' '\n' <"/proc/$pid/environ" 2>/dev/null | grep -qx "AGENT_MODE=$mode"; then echo "$pid"; fi
  done
}

stop_target() { # name
  local name="$1" pid n=0
  if [ "$name" = orchestrator ]; then
    if pkill -f 'iqe_orchestrator\.main' 2>/dev/null; then echo "  - $name 已停"; else echo "  · $name 未运行"; fi
    return
  fi
  for pid in $(pids_of_target "$name"); do
    kill "$pid" 2>/dev/null && n=$((n + 1))
  done
  if [ "$n" -gt 0 ]; then echo "  - $name 已停（$n 个进程）"; else echo "  · $name 未运行"; fi
}

do_stop() {
  local targets=("$@") t
  if [ ${#targets[@]} -eq 0 ]; then targets=(orchestrator "${MODE_KEYS[@]}"); fi
  echo "[dev] 停止：${targets[*]}"
  for t in "${targets[@]}"; do stop_target "$t"; done
  if command -v tmux >/dev/null 2>&1 && tmux has-session -t "$SESSION" 2>/dev/null; then
    tmux kill-session -t "$SESSION" && echo "  - tmux 会话 $SESSION 已关闭"
  fi
  sleep 1
  local left
  left="$(ss -ltn 2>/dev/null | grep -cE ':(8080|81(0[9]|[1-2][0-9])) ')"
  echo "[dev] 剩余相关监听端口：$left"
}

do_status() {
  local name port code
  printf '  %-22s %-7s %-7s %s\n' '服务(mode)' 端口 状态 队列/绑定
  if curl -fsS -m 2 http://127.0.0.1:8080/readyz >/dev/null 2>&1; then code=ready; else code=down; fi
  printf '  %-22s %-7s %-7s %s\n' orchestrator :8080 "$code" '12×ci.result.<mode> / q.dlq'
  for name in "${MODE_KEYS[@]}"; do
    port="${MODE_PORT[$name]}"
    if curl -fsS -m 1 "http://127.0.0.1:$port/healthz" >/dev/null 2>&1; then code=up; else code=-; fi
    printf '  %-22s %-7s %-7s %s\n' "$name" ":$port" "$code" \
      "${MODE_ACCOUNT[$name]} → q.agent.$name ← ci.cmd.$name"
  done
  printf '  （%s 个 mode 进程：1 mode = 1 进程 = 1 条命令队列 + 1 条回传队列，另有 q.dlq 与 2 条审计镜像）\n' "${#MODE_KEYS[@]}"
}

do_attach() {
  command -v tmux >/dev/null 2>&1 || die "没装 tmux（当前窗口模式是 gnome/plain），不需要 attach"
  if ! tmux has-session -t "$SESSION" 2>/dev/null; then
    die "会话 $SESSION 不存在，先 scripts/dev_console.sh"
  fi
  exec tmux attach -t "$SESSION"
}

# ---------------------------------------------------------------- main
parse_args "$@"
case "$SUBCMD" in
  stop) do_stop "${AGENTS[@]}"; exit 0 ;;
  status) require_modes; do_status; exit 0 ;;
  attach) do_attach ;;
esac

require_modes
if [ ${#AGENTS[@]} -eq 0 ]; then AGENTS=("${MODE_KEYS[@]}"); fi
mapfile -t AGENTS < <(expand_targets "${AGENTS[@]}")
if [ ${#AGENTS[@]} -eq 0 ]; then die "目标展开后为空，检查你写的 mode/stage 名"; fi
ensure_fmt
load_creds
detect_window
echo "[dev] 窗口模式=$WINDOW  库=${PG_DSN##*/}  IO 载荷=$([ "$LOG_IO" = 1 ] && echo 开 || echo 关)"
preflight
start_all "${AGENTS[@]}"
