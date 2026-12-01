#!/usr/bin/env bash
# 线上验收（docs/architecture/14 §7 的可执行版）：20 项判定，全程只读——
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
ck "nodes_version" "$(Q $BASE/api/config | grep -o '"nodes_version":"[^"]*"' | head -1)" '"nodes_version":"2026-12-01.2"'

echo "== 2. 前端 / 3D 大屏是否真在镜像里（漏装就 404）"
ck "/ui/"                    "$(code $BASE/ui/)"                       "200"
ck "/bigscreen3d/"           "$(code $BASE/bigscreen3d/)"              "200"
ck "/bigscreen3d/js/live.js" "$(code $BASE/bigscreen3d/js/live.js)"    "200"

echo "== 3. Jenkins 只读连通"
ck "status"    "$(Q "$BASE/api/jenkins/status" | grep -o '"configured":[a-z]*,"reachable":[a-z]*' | head -1)" '"configured":true,"reachable":true'
ck "pipelines" "$(Q "$BASE/api/jenkins/pipelines?limit=2" | head -c 10)" '{"ok":true'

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
  RUN=$(Q -XPOST "$BASE/api/inspections/$ID/run?wait=true")
  ck "status=done"  "$(echo "$RUN" | grep -o '"status":"[a-z_]*"' | head -1)" '"status":"done"'
  ck "error=null"   "$(echo "$RUN" | grep -o '"error":null' | head -1)"       '"error":null'
  # 注意：run 的响应里**没有** source 字段（只有 exec_id/scan_id/status/counts/error）。
  # 「数据是不是真 Jenkins」要看落库案件的 source，别在 run 响应上找——踩过一次。
  OBS=$(echo "$RUN" | "$PY" -c 'import json,sys
try: print((json.load(sys.stdin).get("counts") or {}).get("observed", -1))
except Exception: print(-1)' 2>/dev/null)
  if [[ "${OBS:-x}" =~ ^[0-9]+$ ]] && (( OBS >= 1 )); then
    echo "  ✓ observed=$OBS（窗口内真 Jenkins 构建条数）"; pass=$((pass+1))
  else
    echo "  ✗ observed=$OBS：窗口内没抓到构建，或 Jenkins 调用有问题"; fail=$((fail+1))
  fi
  ck "案件 source=jenkins" "$(Q "$BASE/api/cases?limit=12" | "$PY" -c '
import json,sys
sel = set(json.loads(sys.argv[1]))
its = json.load(sys.stdin).get("items") or []
hit = [c for c in its if c.get("source") == "jenkins" and (c.get("job") in sel or c.get("pipeline") in sel)]
print("jenkins" if hit else ("none/" + str(len(its))))' "$PIPESEL" 2>/dev/null)" 'jenkins'
  ck "台账 manual 轮" "$(Q "$BASE/api/inspections/$ID/execs" | grep -o '"fire_reason":"[a-z_]*"' | head -1)" '"fire_reason":"manual"'
fi

echo
echo "通过 $pass 项 / 失败 $fail 项"
[[ $fail -eq 0 ]]
