#!/usr/bin/env bash
# 线上验收（docs/architecture/14 §7 的可执行版）：22 项判定，全程只读——
# 巡检只读 Jenkins，**绝不触发构建**；对集群也只读，唯一写入是建/改一条巡检计划。
#
# 用法：bash deploy/acceptance_online.sh [BASE]
#   BASE 默认 http://172.31.0.3:30680（形态 A 的 30099 已失效，别再往那儿打）
# 退出码：0 = 全过；1 = 有失败项（失败行里有期望值，照着看就行）
set -uo pipefail
BASE="${1:-http://172.31.0.3:30680}"
PY=/home/amd/sut-target-os/python_langraph_os_demo/.venv/bin/python
PLAN_NAME="线上验收-每小时巡检"
Q() { curl -s -m 25 --noproxy '*' "$@"; }
code() { curl -s -o /dev/null -w '%{http_code}' -m 25 --noproxy '*' "$1"; }
pass=0; fail=0
ck() { if [[ "$2" == "$3"* ]]; then echo "  ✓ $1 → ${2:0:110}"; pass=$((pass+1));
       else echo "  ✗ $1 → ${2:0:220}（期望 $3）"; fail=$((fail+1)); fi; }

echo "== 1. 存活与线上代码版本（$BASE）"
ck "GET /healthz"  "$(Q $BASE/healthz)"                 '{"status":"ok"'
ck "GET /readyz"   "$(Q $BASE/readyz | head -c 60)"     '{"status":"ready"'
ck "nodes_version" "$(Q $BASE/api/config | grep -o '"nodes_version":"[^"]*"' | head -1)" '"nodes_version":"2026-12-07.1"'

echo "== 2. 前端 / 3D 大屏是否真在镜像里（漏装就 404）"
ck "/ui/"                    "$(code $BASE/ui/)"                       "200"
ck "/bigscreen3d/"           "$(code $BASE/bigscreen3d/)"              "200"
ck "/bigscreen3d/js/live.js" "$(code $BASE/bigscreen3d/js/live.js)"    "200"

echo "== 3. Jenkins 只读连通"
ck "status"    "$(Q "$BASE/api/jenkins/status" | grep -o '"configured":[a-z]*,"reachable":[a-z]*' | head -1)" '"configured":true,"reachable":true'
ck "pipelines" "$(Q "$BASE/api/jenkins/pipelines?limit=2" | grep -o '"configured":true,"items":' | head -1)" '"configured":true,"items":'   # 形状即契约（5066399 起）：未配置才是 configured=false

echo "== 4. 巡检契约"
IN=$(Q "$BASE/api/inspections")
ck "五种策略" "$(echo "$IN" | grep -o '"strategies":\[[^]]*\]')" '"strategies":["once","at","interval","daily","cron"]'
ck "tick=15s" "$(echo "$IN" | grep -o '"inspection_tick_s":[0-9]*')" '"inspection_tick_s":15'

echo "== 5. 总线拓扑（27 队列 / 12 mode 迁移自证）"
TOPO=$(Q "$BASE/api/bus/topology")
ck "queues_missing=[]" "$(echo "$TOPO" | grep -o '"queues_missing":\[[^]]*\]')" '"queues_missing":[]'
ck "mode 数=12"        "$(echo "$TOPO" | tr ',' '\n' | grep -c '"mode_key"')"   "12"

echo "== 6. 大屏快照"
BS=$(Q "$BASE/api/bigscreen/snapshot")
ck "type=snapshot"    "$(echo "$BS" | grep -o '"type":"snapshot"')"    '"type":"snapshot"'
ck "reply_queue 字段" "$(echo "$BS" | grep -o '"reply_queue"' | head -1)" '"reply_queue"'

echo "== 6.5 契约页样例是否真在镜像里（mode_samples 打包回归，漏装就是空）"
AC=$(Q "$BASE/api/agents/contracts")
ck "契约 12 条" "$(echo "$AC" | grep -o '"count":[0-9]*' | head -1)" '"count":12'
ck "样例都带出来" "$(echo "$AC" | "$PY" -c '
import json,sys
its = json.load(sys.stdin).get("items") or []
empty = [a.get("mode_key") or a.get("key") for a in its if not (a.get("sample_input") or {})]
print("none" if (its and not empty) else ("缺样例:" + ",".join(map(str, empty)) if empty else "items为空"))' 2>/dev/null)" 'none'

echo "== 7. 建（或复用）一条真计划并立刻跑一轮（读真 Jenkins，不触发构建）"
# 选 pipeline：挑近期真有构建的那批。挑到 notbuilt 的，observed 恒 0，等于没测。
PIPESEL=$(Q "$BASE/api/jenkins/pipelines?limit=60" | "$PY" -c '
import json,sys
ACTIVE = ("report-boot", "trigger_job", "dsh_branch_Image_Build", "jenkins_test_consumer")
names = [p["name"] for p in (json.load(sys.stdin).get("items") or []) if p.get("name")]
sel = [n for n in ACTIVE if n in names] or names[:3]
print(json.dumps(sel[:3], ensure_ascii=False))')
echo "  · 本轮观测的 pipeline：$PIPESEL"
[[ "$PIPESEL" != "[]" ]] || { echo "  ✗ 拿不到 Jenkins pipeline 名"; fail=$((fail+1)); }

EXISTING=$(Q "$BASE/api/inspections" | "$PY" -c '
import json,sys
n=sys.argv[1]
for p in (json.load(sys.stdin).get("items") or []):
    if p.get("name") == n:
        print(p["plan_id"]); break' "$PLAN_NAME" 2>/dev/null)

if [[ -n "${EXISTING:-}" ]]; then
  ID="$EXISTING"; echo "  · 复用已有计划 id=$ID"
  BODY=$("$PY" -c 'import json,sys
print(json.dumps({"pipelines": json.loads(sys.argv[1]), "lookback": "2h", "enabled": True}, ensure_ascii=False))' "$PIPESEL")
  UPD=$(Q -XPUT "$BASE/api/inspections/$ID" -H 'content-type: application/json' -d "$BODY")
  ck "PUT 计划生效" "$(echo "$UPD" | grep -o '"lookback":"[0-9a-z]*"' | head -1)" '"lookback":"2h"'
else
  BODY=$("$PY" -c 'import json,sys
print(json.dumps({"name":sys.argv[2],"strategy":"interval","params":{"interval_s":3600},
                  "pipelines":json.loads(sys.argv[1]),"lookback":"2h","enabled":True}, ensure_ascii=False))' "$PIPESEL" "$PLAN_NAME")
  CREATE=$(Q -XPOST "$BASE/api/inspections" -H 'content-type: application/json' -d "$BODY")
  ID=$(echo "$CREATE" | "$PY" -c 'import json,sys
try: print(json.load(sys.stdin).get("plan_id",""))
except Exception: print("")' 2>/dev/null)
  [[ -n "${ID:-}" ]] && echo "  ✓ 新建计划 id=$ID" || { echo "  ✗ 建计划失败：${CREATE:0:220}"; fail=$((fail+1)); }
fi

if [[ -n "${ID:-}" ]]; then
  # wait=true 会挂到整轮结束：Jenkins 拉取 + monitor 那一段本身有 30s 等待窗口，
  # 25s 的通用超时会把"其实跑完了"读成空响应（线上真踩过），这里单独给 180s。
  RUN=$(curl -s -m 180 --noproxy '*' -XPOST "$BASE/api/inspections/$ID/run?wait=true")
  # 台账才是真相：run 响应可能因超时/代理为空，exec 记录一定落库。
  # 判定串一律用紧凑 JSON：ck 的期望串是 "$3"*，引号包住的 * 是字面量而不是通配符，
  # 所以期望值必须和实际字节完全一致（json.dumps 默认带空格，会判成不等）。
  EX=""
  for _ in $(seq 1 18); do
    EX=$(Q "$BASE/api/inspections/$ID/execs" | "$PY" -c '
import json,sys
its = (json.load(sys.stdin).get("items") or [])
for e in its:
    if e.get("fire_reason") == "manual":
        print(json.dumps({"status": e.get("status"), "error": e.get("error"),
                          "observed": (e.get("counts") or {}).get("observed", -1),
                          "promoted": (e.get("counts") or {}).get("promoted", -1)},
                         separators=(",", ":")))
        break' 2>/dev/null)
    [[ -n "$EX" ]] && ! echo "$EX" | grep -qE '"status":"(running|pending|queued)"' && break
    sleep 10
  done
  echo "  · 台账（manual 那一轮）：${EX:0:220}"
  # 2026-12-08 消费端收口口径：线上没有人消费 q.agent.*，巡检下发 monitor 后等不到回执，
  # 台账终态 blocked + timeout(30s) 是**正确形态**。消费闭环判据移到了 deploy/verify_agents_local.sh
  # （本机起 12 个 mock 连线上 broker，那一轮台账会是 done + observed>=1——部署后必须跑它）。
  ST=$(echo "$EX" | grep -o '"status":"[a-z_]*"' | head -1)
  if [[ "$ST" == '"status":"done"' ]]; then
    ck "台账 done" "$ST" '"status":"done"'
    ck "台账 error=null" "$(echo "$EX" | grep -o '"error":null' | head -1)" '"error":null'
    OBS=$(echo "$EX" | "$PY" -c 'import json,sys
try: print(json.load(sys.stdin).get("observed", -1))
except Exception: print(-1)' 2>/dev/null)
    if [[ "${OBS:-x}" =~ ^[0-9]+$ ]] && (( OBS >= 1 )); then
      echo "  ✓ observed=$OBS（窗口内真 Jenkins 构建条数）"; pass=$((pass+1))
    else
      echo "  ✗ observed=$OBS：status=done 却没抓到构建——这不对，查 monitor 消费链"; fail=$((fail+1))
    fi
  elif [[ "$ST" == '"status":"blocked"' ]] && echo "$EX" | grep -q '"code":"timeout"'; then
    echo "  ✓ 台账 blocked+timeout：无消费者线上形态的正常终态（消费闭环判据见 verify_agents_local.sh）"
    pass=$((pass+1))
  else
    echo "  ✗ 台账未达预期终态：${ST:-<无>}（期望 done，或 blocked+timeout 无消费者常态）"; fail=$((fail+1))
  fi
  # run 的响应里**没有** source 字段（只有 exec_id/scan_id/status/counts/error）；
  # 「数据是不是真 Jenkins」要看落库案件的 source，别在 run 响应上找——踩过一次。
  # 但「有案件」的前提是本轮真有可提升的构建（promoted>0）：窗口内构建全成功时 promoted=0、
  # 案件不新增是**正确行为**，硬判 jenkins 会假失败（2026-12-08 实测）。
  PROM=$(echo "$EX" | "$PY" -c 'import json,sys
try: print(json.load(sys.stdin).get("promoted", -1))
except Exception: print(-1)' 2>/dev/null)
  JCASE=$(Q "$BASE/api/cases?limit=12" | "$PY" -c '
import json,sys
sel = set(json.loads(sys.argv[1]))
its = json.load(sys.stdin).get("items") or []
hit = [c for c in its if c.get("source") == "jenkins" and (c.get("job") in sel or c.get("pipeline") in sel)]
print("jenkins" if hit else ("none/" + str(len(its))))' "$PIPESEL" 2>/dev/null)
  if [[ "$JCASE" != jenkins && "${PROM:-x}" == "0" ]]; then
    echo "  ✓ 案件 source=jenkins → 本轮 promoted=0（窗口内构建全成功，无可提升案件，判据空转通过）"; pass=$((pass+1))
  else
    ck "案件 source=jenkins" "$JCASE" 'jenkins'
  fi
  ck "台账 manual 轮" "$(Q "$BASE/api/inspections/$ID/execs" | grep -o '"fire_reason":"[a-z_]*"' | head -1)" '"fire_reason":"manual"'
fi

echo "== 画布接管面（v1.3.0 批次；只读，不发布不撤下）"
ck "GET /api/workflows/active"   "$(Q $BASE/api/workflows/active)"                          '{"takeover":'
ck "GET /api/workflows/versions" "$(Q $BASE/api/workflows/versions | head -c 40)"          '{"key":"orchestration"'
ck "snapshot 带 workflow 键"     "$(Q $BASE/api/bigscreen/snapshot | grep -o '"workflow":' | head -1)" '"workflow":'

echo
echo "通过 $pass 项 / 失败 $fail 项"
[[ $fail -eq 0 ]]
