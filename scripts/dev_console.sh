#!/usr/bin/env bash
# dev_console.sh —— 源码方式启动编排层 / 指定 Agent，每个进程一个独立窗口实时打印日志。
#
# 用法：
#   scripts/dev_console.sh                     # 编排层 + 8 个 Agent（默认全部）
#   scripts/dev_console.sh triage reviewer     # 只起这两个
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

STAGES=(monitor triage reviewer remediation reproduction regression ticketing reporting)
AGENTS=()
WINDOW_MODE="${WINDOW_MODE:-auto}"
WINDOW=""
LOG_IO="${LOG_IO:-1}"
MQ_PASS="${MQ_PASS:-ci-demo-pass}"
# 本机口径：默认回环地址，刻意不读取外部 AMQP_HOST/PG_DSN——CI 机器上它们常指向集群，
# 会把“源码本机调试”悄悄连到集群库去。要连别处用 --amqp-host / --pg-dsn 或 CI_DEV_*。
PG_HOST="${CI_DEV_PG_HOST:-127.0.0.1:5432}"
AMQP_HOST="${CI_DEV_AMQP_HOST:-127.0.0.1:5672}"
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

port_of() {
  local i=8100 s
  for s in "${STAGES[@]}"; do
    i=$((i + 1))
    [ "$s" = "$1" ] && { echo "$i"; return; }
  done
  return 1
}

is_stage() {
  local s
  for s in "${STAGES[@]}"; do [ "$s" = "$1" ] && return 0; done
  return 1
}

parse_args() {
  while [ $# -gt 0 ]; do
    case "$1" in
      -h|--help) usage; exit 0 ;;
      -a|--agents) IFS=', ' read -r -a _list <<<"$2"; AGENTS+=("${_list[@]}"); shift 2 ;;
      --all) AGENTS=("${STAGES[@]}"); shift ;;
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
  local s
  for s in "${AGENTS[@]}"; do is_stage "$s" || die "未知 agent：$s（可选：${STAGES[*]}）"; done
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
      [ -n "${!k:-}" ] || export "$k=${BASH_REMATCH[2]}"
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
start_one() { # name module amqp_url port svc
  local name="$1" module="$2" amqp="$3" port="$4" svc="$5"
  local cmd
  cmd="cd '$HERE'; env PG_DSN='$PG_DSN' AMQP_URL='$amqp' SVC='$svc' HTTP_PORT='$port' \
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
    port="$(port_of "$name")"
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
    start_one "$name" "iqe_agents.$name.main" "amqp://ci_agent_$name:$MQ_PASS@$AMQP_HOST/ci" "$port" "agent-$name"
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
stop_target() { # name
  local name="$1" pat
  if [ "$name" = orchestrator ]; then pat='iqe_orchestrator\.main'; else pat="iqe_agents\.$name\.main"; fi
  if pkill -f "$pat" 2>/dev/null; then echo "  - $name 已停"; else echo "  · $name 未运行"; fi
}

do_stop() {
  local targets=("$@") t
  if [ ${#targets[@]} -eq 0 ]; then targets=(orchestrator "${STAGES[@]}"); fi
  echo "[dev] 停止：${targets[*]}"
  for t in "${targets[@]}"; do stop_target "$t"; done
  if command -v tmux >/dev/null 2>&1 && tmux has-session -t "$SESSION" 2>/dev/null; then
    tmux kill-session -t "$SESSION" && echo "  - tmux 会话 $SESSION 已关闭"
  fi
  sleep 1
  local left
  left="$(ss -ltn 2>/dev/null | grep -cE ':(8080|810[1-8]) ')"
  echo "[dev] 剩余相关监听端口：$left"
}

do_status() {
  local name port code
  printf '  %-14s %-7s %-7s %s\n' 服务 端口 状态 队列/绑定
  if curl -fsS -m 2 http://127.0.0.1:8080/readyz >/dev/null 2>&1; then code=ready; else code=down; fi
  printf '  %-14s %-7s %-7s %s\n' orchestrator :8080 "$code" 'q.orch.results / q.dlq'
  for name in "${STAGES[@]}"; do
    port="$(port_of "$name")"
    if curl -fsS -m 1 "http://127.0.0.1:$port/healthz" >/dev/null 2>&1; then code=up; else code=-; fi
    printf '  %-14s %-7s %-7s %s\n' "$name" ":$port" "$code" "q.agent.$name  ← ci.cmd.$name.#"
  done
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
  status) do_status; exit 0 ;;
  attach) do_attach ;;
esac

if [ ${#AGENTS[@]} -eq 0 ]; then AGENTS=("${STAGES[@]}"); fi
ensure_fmt
load_creds
detect_window
echo "[dev] 窗口模式=$WINDOW  库=${PG_DSN##*/}  IO 载荷=$([ "$LOG_IO" = 1 ] && echo 开 || echo 关)"
preflight
start_all "${AGENTS[@]}"
