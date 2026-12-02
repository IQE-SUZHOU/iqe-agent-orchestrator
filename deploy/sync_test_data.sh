#!/usr/bin/env bash
# 把本地 dev 栈（scripts/dev_infra.sh 那套 PG + 本地 orchestrator）里的测试数据配置
# 同步到线上 dev / dev_red / dev_blue。
#
#   bash deploy/sync_test_data.sh dev            # 只同步 dev
#   bash deploy/sync_test_data.sh all            # 三个环境依次同步
#
# 同步内容 = PostgreSQL 整库（cases/scans/plans/evidence/stage_runs/kb_entries/
# workflows/config_revisions/checkpoints…共 20 张表）+ .plans 目录里的计划文件。
#
# 为什么文件和库必须一起搬：plans.file_path 存的是**绝对路径**，本地是
# $REPO/.plans/<case>/<plan>.yaml，容器里是 /var/lib/ci-triage/plans/<case>/<plan>.yaml。
# 只恢复库的话，UI 上"查看计划/plan.yaml"会全部 404，所以恢复完必须改写这一列。
#
# 两个必须知道的坑：
#   1) dump 一定要 --no-owner --no-privileges。本地库把表授权给了 ci_triage_app，
#      而 allinone 容器里应用用的是 postgres（见 entrypoint.sh 的 PG_DSN），线上
#      没有 ci_triage_app 这个角色，带上 ACL 恢复会直接报 role does not exist。
#   2) allinone 是单容器（PG 和 orchestrator 同容器，且 entrypoint 任一子进程退出
#      就整容器退出），没法只停应用不停库。所以恢复期间 orchestrator 是在跑的，
#      --clean 的 DROP/CREATE 会让它个别在途查询报错——恢复完立刻重建 pod 收尾。
set -euo pipefail
export PATH=$PATH:/usr/local/bin

REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
LOCAL_PLANS_DIR="${LOCAL_PLANS_DIR:-$REPO_ROOT/.plans}"
LOCAL_PG_HOST="${LOCAL_PG_HOST:-127.0.0.1}"
LOCAL_PG_PORT="${LOCAL_PG_PORT:-5432}"
LOCAL_PG_PASS="${LOCAL_PG_PASS:-ci-dev-pass}"   # dev_infra.sh 的 DEV_PG_ROOT_PASS 默认值
LOCAL_INFRA_CONTAINER="${LOCAL_INFRA_CONTAINER:-ci-dev-infra}"
REMOTE_PLANS_PREFIX='/var/lib/ci-triage/plans/'
DUMP=/tmp/sync_ci_triage.dump
PLANS_TGZ=/tmp/sync_plans.tgz
STAMP=$(date +%Y%m%d-%H%M)

log() { printf '\033[36m== %s\033[0m\n' "$*"; }
die() { printf '\033[31m!! %s\033[0m\n' "$*" >&2; exit 1; }

of_ns()   { case $1 in dev) echo ci-triage;;    dev_red) echo ci-triage-red;; dev_blue) echo ci-triage-blue;; esac; }
of_name() { case $1 in dev) echo allinone;;     dev_red) echo allinone-red;;  dev_blue) echo allinone-blue;; esac; }
of_http() { case $1 in dev) echo 30680;;        dev_red) echo 30681;;         dev_blue) echo 30684;; esac; }

# ── 1. 从本地导出（只做一次，三个环境共用同一份快照）────────────────────
dump_local() {
  command -v docker >/dev/null || die "需要 docker（本地 dev 栈在容器里）"
  docker inspect "$LOCAL_INFRA_CONTAINER" >/dev/null 2>&1 \
    || die "本地 dev 栈没在跑（找不到容器 $LOCAL_INFRA_CONTAINER）。先 bash scripts/dev_infra.sh up"
  [ -d "$LOCAL_PLANS_DIR" ] || die "找不到本地计划目录 $LOCAL_PLANS_DIR（可用 LOCAL_PLANS_DIR= 指定）"

  log "导出本地库（--no-owner --no-privileges，线上没有 ci_triage_app 角色）"
  docker exec -e PGPASSWORD="$LOCAL_PG_PASS" "$LOCAL_INFRA_CONTAINER" \
    pg_dump -h "$LOCAL_PG_HOST" -p "$LOCAL_PG_PORT" -U postgres --no-owner --no-privileges -Fc -d ci_triage \
    > "$DUMP"
  log "打包本地计划文件 $LOCAL_PLANS_DIR"
  tar -C "$LOCAL_PLANS_DIR" -czf "$PLANS_TGZ" .

  log "本地基准（同步后每个环境都该等于这组数）"
  docker exec -e PGPASSWORD="$LOCAL_PG_PASS" "$LOCAL_INFRA_CONTAINER" \
    psql -h "$LOCAL_PG_HOST" -p "$LOCAL_PG_PORT" -U postgres -d ci_triage -tAc "
      select 'cases='||(select count(*) from cases)||
             ' stage_runs='||(select count(*) from stage_runs)||
             ' plans='||(select count(*) from plans)||
             ' evidence='||(select count(*) from evidence)||
             ' dlq='||(select count(*) from dlq)"
  printf '  dump=%s  plans yaml=%s\n' "$(du -h "$DUMP" | cut -f1)" \
    "$(tar tzf "$PLANS_TGZ" | grep -c '\.yaml$')"
}

# ── 2. 灌到某个环境 ─────────────────────────────────────────────────────
sync_one() { # $1=env
  local e=$1 ns dep pod newpod cid
  ns=$(of_ns "$e"); dep=$(of_name "$e"); 
  pod=$(kubectl -n "$ns" get pod -l "app.kubernetes.io/name=$dep" -o jsonpath='{.items[0].metadata.name}') \
    || die "$ns 里没有 $dep 的 pod"
  log "[$e] ns=$ns pod=$pod"

  log "[$e] 1/6 送入 dump 与计划包"
  kubectl -n "$ns" cp "$DUMP" "$pod:/tmp/ci_sync.dump"
  kubectl -n "$ns" cp "$PLANS_TGZ" "$pod:/tmp/plans.tgz"

  log "[$e] 2/6 现网先备份（NFS 卷 backups/ 下，误同步可用它退回）"
  kubectl -n "$ns" exec "$pod" -- sh -c "
    set -e
    mkdir -p /var/lib/ci-triage/backups
    PGPASSWORD=\"\$CI_DEMO_PASS\" pg_dump -h 127.0.0.1 -U postgres -Fc -d ci_triage \
      -f /var/lib/ci-triage/backups/pre_sync_$STAMP.dump
    ls -l /var/lib/ci-triage/backups/pre_sync_$STAMP.dump"

  log "[$e] 3/6 恢复整库（--clean 覆盖同名表，--disable-triggers 绕外键）"
  kubectl -n "$ns" exec "$pod" -- sh -c '
    set -e
    export PGPASSWORD="$CI_DEMO_PASS"
    pg_restore -h 127.0.0.1 -U postgres -d ci_triage \
      --clean --if-exists --no-owner --no-privileges --disable-triggers /tmp/ci_sync.dump'

  log "[$e] 4/6 展开计划文件"
  kubectl -n "$ns" exec "$pod" -- sh -c '
    set -e
    mkdir -p /var/lib/ci-triage/plans
    tar -xzf /tmp/plans.tgz -C /var/lib/ci-triage/plans
    chown -R appuser:appuser /var/lib/ci-triage/plans 2>/dev/null || true
    echo "  yaml 文件数 = $(find /var/lib/ci-triage/plans -name "*.yaml" | wc -l)"'

  log "[$e] 5/6 改写 plans.file_path（本地绝对路径 → 容器内路径）"
  printf "update plans set file_path = replace(file_path, '%s/', '%s') where file_path like '/%%/code/.plans/%%';\n" \
    "$LOCAL_PLANS_DIR" "$REMOTE_PLANS_PREFIX" > /tmp/sync_rewrite.sql
  kubectl -n "$ns" cp /tmp/sync_rewrite.sql "$pod:/tmp/sync_rewrite.sql"
  kubectl -n "$ns" exec "$pod" -- su postgres -c 'psql -d ci_triage -v ON_ERROR_STOP=1 -f /tmp/sync_rewrite.sql'
  kubectl -n "$ns" exec "$pod" -- su postgres -c \
    "psql -d ci_triage -tAc \"select '  残留本地路径行数='||count(*) from plans where file_path like '%/code/.plans/%';\""

  log "[$e] 6/6 重建 pod（让 orchestrator 干净地接到新库）"
  kubectl -n "$ns" delete pod "$pod" --wait=true >/dev/null
  kubectl -n "$ns" rollout status "deploy/$dep" --timeout=300s | tail -1

  newpod=$(kubectl -n "$ns" get pod -l "app.kubernetes.io/name=$dep" -o jsonpath='{.items[0].metadata.name}')
  cid=$(kubectl -n "$ns" exec "$newpod" -- su postgres -c \
    "psql -d ci_triage -tAc 'select case_id from plans order by created_at desc limit 1;'" 2>/dev/null)
  log "[$e] 验收"
  printf '  /api/totals   %s\n' "$(curl -s -m 20 "http://172.31.0.3:$(of_http "$e")/api/totals")"
  printf '  /readyz nodes %s\n' "$(curl -s -m 20 "http://172.31.0.3:$(of_http "$e")/readyz" \
    | python3 -c 'import json,sys;print(json.load(sys.stdin).get("nodes_version"))' 2>/dev/null)"
  printf '  用例 %s → detail=%s evidence=%s plan.yaml=%s\n' "$cid" \
    "$(curl -s -o /dev/null -m 20 -w '%{http_code}' "http://172.31.0.3:$(of_http "$e")/api/cases/$cid/detail")" \
    "$(curl -s -o /dev/null -m 20 -w '%{http_code}' "http://172.31.0.3:$(of_http "$e")/api/cases/$cid/evidence")" \
    "$(curl -s -o /dev/null -m 20 -w '%{http_code}' "http://172.31.0.3:$(of_http "$e")/api/cases/$cid/plan.yaml")"
}

case "${1:-}" in
  dev|dev_red|dev_blue) dump_local; sync_one "$1" ;;
  all)                  dump_local; for e in dev dev_red dev_blue; do sync_one "$e"; done ;;
  *) echo "用法：bash deploy/sync_test_data.sh <dev|dev_red|dev_blue|all>"
     echo "     可选环境变量 LOCAL_PLANS_DIR / LOCAL_PG_HOST / LOCAL_PG_PORT / LOCAL_PG_PASS" ;;
esac
