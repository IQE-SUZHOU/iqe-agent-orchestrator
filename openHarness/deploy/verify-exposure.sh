#!/usr/bin/env bash
# 助手实例对外发布后的验收：把"该通的通了、该关的关着"一次跑完。
#
#   ./deploy/verify-exposure.sh                                  # 默认直连本机助手 3401
#   BASE=http://127.0.0.1:3411 OH_TOKEN=<你的> ./deploy/verify-exposure.sh
#   ORCH_BASE=http://127.0.0.1:8080 ./deploy/verify-exposure.sh  # 顺带验编排层那一侧
#   SKIP_LLM=1 ./deploy/verify-exposure.sh                       # 不打模型（秒级）
#
# 判定口径来自这条线的正式形态（openHarness/README.md §14）：**浏览器只打编排层，不直连助手**。
# 所以 `allowOrigins: []`、`enableWs: false` 是期望值而不是缺陷——脚本先读实例自己报的能力集，
# 再决定该验什么：能力清单里没有的东西，出现了才是问题。
#
# 另外两条口径：
# * SSE 首帧必须 <2s 到达。中间挂了反代而忘了 `proxy_buffering off` 时这条会超时：
#   `meta` 帧不到 1KB，缓冲层会一直攒着不推。
# * 编排层的 `POST /api/chat` 不带任何凭据，且事件流里绝不该出现助手的 token。
set -uo pipefail
BASE="${BASE:-http://127.0.0.1:3401}"
TOKEN="${OH_TOKEN:-${DSH_TOKEN:-svc-demo-token}}"
ORCH_BASE="${ORCH_BASE:-}"
ORIGIN_BAD="http://evil.example.com"
# 端口要从 host:port 里取，不能"到第一个冒号为止"：`http://127.0.0.1:3411` 里有两种冒号，
# 老写法取出来的是 127.0.0.1，于是监听面这一节永远查不到东西。
HOSTPORT="$(printf '%s' "$BASE" | sed -E 's#^[a-zA-Z]+://##; s#/.*##')"
PORT="${HOSTPORT##*:}"
case "$PORT" in
  ''|*[!0-9]*) PORT="$([ "${BASE#https}" != "$BASE" ] && echo 443 || echo 80)" ;;
esac
H="Authorization: Bearer $TOKEN"
pass=0; fail=0
ok()   { printf '  \033[32m✓\033[0m %s\n' "$1"; pass=$((pass+1)); }
bad()  { printf '  \033[31m✗\033[0m %s\n' "$1"; fail=$((fail+1)); }
note() { printf '  ⓘ %s\n' "$1"; }
# 超时走 CODE_TIMEOUT，不用位置参数：`code -H "$H" "$URL"` 里 $3 就是 URL 本身，
# 老写法把 URL 喂给了 -m —— curl 报 "expected a proper numerical parameter"，
# 于是这一项被判成"带 token 未 200"，看起来像鉴权坏了。
code() { curl -sk -o /dev/null -w '%{http_code}' -m "${CODE_TIMEOUT:-10}" "$@"; }

echo "== 助手：$BASE（端口 ${PORT}）=="

echo "1. 能力自报（后面每一步该不该验，以此为准）"
J="$(curl -sk -m 10 -H "$H" "$BASE/health")"
if [ -z "$J" ]; then
  bad "/health 没有响应：服务没起，或端口不对（ss -ltnp | grep :${PORT}）"; exit 1
fi
CAP="$(printf '%s' "$J" | python3 -c '
import json,sys
d=json.load(sys.stdin)
print(" ".join(d.get("endpoints") or []))
print("|".join(d.get("allow_origins") or []))
print(str(d.get("maxConcurrent"))+"|"+str(d.get("model")))
')"
ENDPOINTS="$(printf '%s' "$CAP" | sed -n '1p')"
ORIGINS="$(printf '%s' "$CAP" | sed -n '2p')"
printf '  能力面：%s\n' "$ENDPOINTS"
printf '  allow_origins=%s  maxConcurrent|model=%s\n' "${ORIGINS:-（空）}" "$(printf '%s' "$CAP" | sed -n '3p')"
printf '%s' "$ENDPOINTS" | grep -q "/ask/stream" && ok "/ask/stream 在能力面里" || bad "缺 /ask/stream：这一族靠它，profile 少装了插件"

echo "2. 监听面"
if command -v ss >/dev/null 2>&1; then
  # 只看 ss 的「本地地址」那一列（第 4 列）：整行里还有"对端 0.0.0.0:*"，
  # 拿整行去匹配 0.0.0.0 会把只绑回环的服务误报成绑了全网。
  L="$(ss -ltn 2>/dev/null | awk -v p=":${PORT}\$" '$4 ~ p {print $4}' || true)"
  if [ -z "$L" ]; then
    note "ss 里查不到 :${PORT} 在听（服务没起，或 BASE 写错）"
  elif printf '%s\n' "$L" | grep -qE '^(0\.0\.0\.0|\*|\[::\])'; then
    note "绑了 0.0.0.0/::：整个内网可达。这条线的正式形态是 ClusterIP only（不出集群），确认不是误配"
  else
    note "只绑回环（$(printf '%s' "$L" | tr '\n' ' ')）：只有同机的编排层能打到它"
  fi
fi

echo "3. 鉴权"
[ "$(code "$BASE/health")" = 401 ] && ok "无 token → 401" || bad "无 token 未返回 401（谁能连谁就能用这个 agent 打内网）"
[ "$(code -H "$H" "$BASE/health")" = 200 ] && ok "带 token → 200" || bad "带 token 未 200（token 不对或服务没起）"
[ "$(code -H "Authorization: Bearer definitely-wrong" "$BASE/health")" = 401 ] && ok "错 token → 401" || bad "错 token 居然通过"

echo "4. CORS：按 allowOrigins 实际配的是什么来判"
if [ -z "$ORIGINS" ]; then
  R="$(curl -sk -m 10 -D - -o /dev/null -X OPTIONS -H "Origin: $ORIGIN_BAD" -H 'Access-Control-Request-Method: POST' "$BASE/ask")"
  if printf '%s' "$R" | grep -qi 'access-control-allow-origin'; then
    bad "allowOrigins 是空的却回了 ACAO：配置与脚本对不上，等于给浏览器开了直连"
  else
    ok "allowOrigins 空 → 任何 Origin 都不回 ACAO（浏览器直连这条路是关着的）"
  fi
else
  R="$(curl -sk -m 10 -D - -o /dev/null -X OPTIONS -H "Origin: ${ORIGINS%%|*}" -H 'Access-Control-Request-Method: POST' "$BASE/ask")"
  printf '%s' "$R" | grep -qi 'access-control-allow-origin' && ok "白名单 Origin 预检放行" || bad "白名单 Origin 被拒：与自报不一致"
  R2="$(curl -sk -m 10 -D - -o /dev/null -X OPTIONS -H "Origin: $ORIGIN_BAD" -H 'Access-Control-Request-Method: POST' "$BASE/ask")"
  printf '%s' "$R2" | grep -qi 'access-control-allow-origin' && bad "邪恶 Origin 竟回了 ACAO（allowOrigins 写宽了）" || ok "邪恶 Origin 不回 ACAO"
fi

echo "5. OpenAI 兼容面"
M="$(curl -sk -m 10 -H "$H" "$BASE/v1/models")"
printf '%s' "$M" | grep -q '"object":"list"' && ok "/v1/models → $(printf '%s' "$M" | head -c 90)" || bad "/v1/models 异常：$(printf '%s' "$M" | head -c 120)"

echo "6. SSE 首帧（反代缓冲检查）"
python3 - "$BASE" "$TOKEN" <<'PY'
import socket, ssl, sys, time, urllib.parse
base, tok = sys.argv[1], sys.argv[2]
u = urllib.parse.urlparse(base); tls = u.scheme == "https"
host, port = u.hostname, u.port or (443 if tls else 80)
body = b'{"q":"\xe8\xaf\xb4\xe4\xb8\x89\xe4\xb8\xaa\xe5\xad\x97"}'
s = socket.create_connection((host, port), timeout=25)
if tls:
    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    s = ctx.wrap_socket(s, server_hostname=host)
req = (f"POST /ask/stream HTTP/1.1\r\nHost: {host}:{port}\r\nAuthorization: Bearer {tok}\r\n"
       f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\nAccept: text/event-stream\r\n\r\n")
s.sendall(req.encode() + body)
t0 = time.time(); head = b""
while b"event: meta" not in head:
    try:
        chunk = s.recv(4096)
    except socket.timeout:
        chunk = b""
    if not chunk and time.time() - t0 > 20:
        break
    head += chunk
    if b"429" in head.split(b"\r\n", 1)[0]:
        # 助手是单路并发（maxConcurrent=1）：前一轮问答可能还在模型上跑，这一项就不是反代问题。
        print("  ⓘ 429：单路并发被占满（前一轮还没结束）。这一项先跳过，等前一轮跑完再跑")
        s.close()
        sys.exit(0)
    if time.time() - t0 > 20:
        break
dt = time.time() - t0
s.close()
if b"event: meta" in head and dt < 2:
    print(f"  \033[32m✓\033[0m meta 帧 {dt:.2f}s 到达 → 中间没有缓冲层（挂了反代就是 proxy_buffering off 生效）")
else:
    print(f"  \033[31m✗\033[0m {dt:.2f}s 仍没拿到 meta 帧 → 中间有人在缓冲（反代加 proxy_buffering off; gzip off; Accept-Encoding \"\"）")
    print("     首包：" + head[:160].decode("utf-8", "ignore").replace("\r\n", " | "))
    sys.exit(1)
PY
case "$?" in 0) : ;; *) fail=$((fail+1)) ;; esac

echo "7. WebSocket：这条线不用它，能握手反而说明配置不对"
if printf '%s' "$ENDPOINTS" | grep -q "/ws"; then
  note "能力面里报了 /ws：本分支 profile 的 enableWs 应当是 false，检查 cordis.patch.yml"
else
  CODE_TIMEOUT=10
  WS_CODE="$(code -H "Connection: Upgrade" -H "Upgrade: websocket" -H "Sec-WebSocket-Version: 13" -H "Sec-WebSocket-Key: dGVzdA==" "$BASE/ws")"
  case "$WS_CODE" in
    101) bad "WS 竟然握手成功（101）：与 enableWs=false 不符" ;;
    000) note "WS 请求连状态码都没拿到（curl 自己先失败），按不通处理" ;;
    *)   ok "WS 不握手（${WS_CODE}）" ;;
  esac
fi

if [ -n "$ORCH_BASE" ]; then
  echo "8. 编排层这一侧（浏览器实际打的入口）"
  HC="$(code "$ORCH_BASE/api/chat/health")"
  BODY="$(curl -sk -m 10 "$ORCH_BASE/api/chat/health")"
  case "$HC" in
    200) ok "GET /api/chat/health → 200 $(printf '%s' "$BODY" | head -c 120)" ;;
    503) note "503：这台编排层没配 DSH_BASE，整条助手是关闭的（$(printf '%s' "$BODY" | head -c 120)）" ;;
    *)   bad "GET /api/chat/health 返回 $HC（只允许 200 或 503）" ;;
  esac
  S="$(curl -sk -m 30 -N -X POST -H 'content-type: application/json' -H 'accept: text/event-stream' \
        --data '{"message":"只回答两个字：在吗"}' "$ORCH_BASE/api/chat")"
  printf '%s' "$S" | grep -q '^data: ' && ok "POST /api/chat 不带任何凭据也能通（$(printf '%s' "$S" | grep -c '^data: ') 帧）" || bad "POST /api/chat 没出事件流"
  if [ -n "$TOKEN" ] && printf '%s' "$S" | grep -qF "$TOKEN"; then
    bad "事件流里出现了助手的 token！凭据泄漏到浏览器了"
  else
    ok "事件流里没有 token（凭据只在服务端）"
  fi
  case "$HC" in
    200) printf '%s' "$S" | grep -q '"done"' && ok "流以 done 收尾" || bad "流没有 done 收尾" ;;
  esac
fi

if [ "${SKIP_LLM:-0}" != 1 ]; then
  echo "9. 真跑一轮 /ask（会打到本地模型，约 10–40s；单路并发时别和别的问答挤在一起）"
  A="$(curl -sk -m 120 -X POST -H "$H" -H 'content-type: application/json' --data '{"q":"用一句话说你是谁"}' "$BASE/ask")"
  printf '%s' "$A" | grep -q '"ok":true' && ok "/ask → $(printf '%s' "$A" | head -c 110)…" || bad "/ask 失败：$(printf '%s' "$A" | head -c 160)"
fi

echo
echo "== 通过 $pass 项，失败 $fail 项 =="
[ "$fail" = 0 ] || echo "⚠ 先查：服务在不在（ss -ltnp | grep :${PORT}）、token 对不对（.dsh/env.sh 与 DSH_TOKEN）、中间有没有反代在缓冲"
exit "$fail"
