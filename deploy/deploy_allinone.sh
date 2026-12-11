#!/usr/bin/env bash
# 把「全自包含镜像」部署成 BRANCH 对应的 all-in-one 环境，或只看现状 / 回滚。
#
# 与 deploy/deploy_image.sh 的分工：
#   deploy_image.sh      → 只发无状态 orchestrator，PG/MQ 用 infra-database 里的
#   deploy_allinone.sh   → 发内含 PG + RabbitMQ + 编排层（不含 Agent）的 all-in-one 环境
#
# 环境 = 分支单例（「每个分支只允许存在一个环境」）：
#   分支 → 环境的唯一来源是 deploy/allinone_env.sh 的矩阵：
#     develop  → dev      （ns ci-triage，       资源名 allinone）
#     dev_red  → dev_red  （ns ci-triage-red，   资源名 allinone-red）
#     dev_blue → dev_blue （ns ci-triage-blue，  资源名 allinone-blue）
#   重部署同名替换（Deployment Recreate + 同名 PVC/PV），不会累积出多套环境；
#   矩阵里没有的分支直接拒绝——要给新分支建环境，先在 allinone_env.sh 矩阵加一行。
#
# 分工：本脚本是 Jenkins allinone-deploy 的入口，负责 Harbor 校验、dev 环境与形态 A 的
#   互斥 scale（含 .allinone_prev 锚点）、##ENV/##NS/##NAME 收口标记；渲染/apply/rollout/
#   暴露/自证全部委托 deploy/allinone_env.sh（别在这里复制它的逻辑）。
#
# 互斥（只对 dev/develop 生效）：dev 与形态 A（20-orchestrator.yaml，共用 infra-database）
#   同时跑会重复处置业务；MODE=deploy 先把它们 scale 到 0，原副本数写进 deploy/.allinone_prev，
#   MODE=restore 按它恢复。red/blue 在独立 ns，不影响形态 A。
#
# 用法（Jenkins allinone-deploy 传 MODE/IMAGE_TAG/CONFIRM/BRANCH；手工同形）：
#   MODE=status  bash deploy/deploy_allinone.sh                                  # 只读现状
#   MODE=dry-run IMAGE_TAG=<tag> BRANCH=develop bash deploy/deploy_allinone.sh   # 渲染，只读
#   MODE=deploy CONFIRM=yes IMAGE_TAG=<tag> BRANCH=develop bash deploy/deploy_allinone.sh
#   MODE=restore CONFIRM=yes BRANCH=develop bash deploy/deploy_allinone.sh
#
# 变量：
#   BRANCH     默认 develop（决定部署到哪个环境）
#   IMAGE_TAG  MODE≠status/restore 时必填（构建段 ##TAG=）
#   IMAGE      可选，完整引用；不带 tag 的解析错误会被拦下
set -euo pipefail
cd "$(dirname "$0")/.."

MODE="${MODE:-${1:-status}}"
BRANCH="${BRANCH:-develop}"
REGISTRY="${HARBOR_REGISTRY:-172.31.0.3:7777}"
REGISTRY="${REGISTRY#http://}"; REGISTRY="${REGISTRY#https://}"
REPO="${ALLINONE_REPO:-$REGISTRY/iqe-agent-orchestrator/iqe-agent-orchestrator-allinone}"
# 回滚锚点必须放在 SCM 目录之外：取码步骤每次都 `git clean -qfdx`，仓库内的文件会被清掉。
# 这一课 marker 早就学到了（jenkinsfile 里写着"marker 必须放在 clone 目录之外"），锚点没学到
# → 2026-12-10 连踩三次：锚点被抹掉后，下一次部署只能记到"现在 orchestrator 是 0"，
# MODE=restore 就把形态 A「恢复」成 0。放在 $HOME 下才能活过每次取码。
# 换机器/换用户跑想换位置，给 ALLINONE_PREV_FILE 一个绝对路径即可。
LEGACY_PREV="$(dirname "$0")/.allinone_prev"
PREV="${ALLINONE_PREV_FILE:-${HOME:-/tmp}/.iqe-allinone/allinone_prev}"
if [ ! -f "$PREV" ] && [ -f "$LEGACY_PREV" ]; then
  mkdir -p "$(dirname "$PREV")" 2>/dev/null || true
  cp "$LEGACY_PREV" "$PREV" 2>/dev/null || true   # 旧位置那份一次性迁过来；之后只认 $PREV
fi
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT

case "$MODE" in
  status|dry-run|deploy|restore) ;;
  *) echo "✗ MODE 只支持 status / dry-run / deploy / restore（收到：$MODE）"; exit 2 ;;
esac

# ── 分支 → 环境（唯一来源 allinone_env.sh；矩阵里没有的分支在这里被拦下）─────
read -r ENV_NAME ENV_NS ENV_RES < <(bash deploy/allinone_env.sh info-of-branch "$BRANCH") \
  || { echo "✗ 分支 ${BRANCH} 解析不到环境"; exit 1; }
[ -n "${ENV_NAME:-}" ] || { echo "✗ 分支 ${BRANCH} 解析不到环境（见上一行报错）"; exit 1; }
echo "== 分支 ${BRANCH} → 环境 ${ENV_NAME}（ns=${ENV_NS}，资源名=${ENV_RES}；每分支一个环境，重部署同名替换）"

A_NS=ci-triage                      # 形态 A（20-orchestrator.yaml）所在 namespace
ka() { kubectl -n "$A_NS" "$@"; }   # 动形态 A
ke() { kubectl -n "$ENV_NS" "$@"; } # 动分支环境

# ── 要部署哪个镜像（status/restore 之外都要）──────────────────────────────
if [ "$MODE" != "status" ] && [ "$MODE" != "restore" ]; then
  [ -n "${IMAGE_TAG:-}" ] || { echo "✗ MODE=$MODE 需要 IMAGE_TAG（构建段结尾的 ##TAG=）"; exit 2; }
  IMAGE="${IMAGE:-$REPO:$IMAGE_TAG}"
  case "$IMAGE" in
    *-allinone:*) ;;
    *) echo "✗ IMAGE 必须来自 *-allinone 仓库（收到 $IMAGE）；生产主镜像请走 deploy_image.sh"; exit 1 ;;
  esac
fi

# ── 只读：现状 ────────────────────────────────────────────────────────────
if [ "$MODE" = "status" ]; then
  echo "== 形态 A（ns=${A_NS}，infra-database 那套）现状"
  ka get deploy -o custom-columns=NAME:.metadata.name,READY:.status.readyReplicas,DESIRED:.spec.replicas,IMAGE:.spec.template.spec.containers[0].image
  echo
  bash deploy/allinone_env.sh status "$ENV_NAME"
  echo
  echo "-- Harbor 上的 allinone tag（末尾最新；列不出来通常是 Harbor 不可达或没只读权限）"
  TAGS=$(curl -fsS --noproxy '*' -m 15 ${HARBOR_USER:+"-u"} ${HARBOR_USER:+${HARBOR_USER}:${HARBOR_PASS}} \
    "http://$REGISTRY/v2/${REPO#"$REGISTRY"/}/tags/list" 2>/dev/null |
    sed 's/.*"tags":\[//; s/\].*//' | tr -d '"' | tr ',' '\n' | sed 's/^ *//' | grep -v '^$' | sort || true)
  if [ -n "$TAGS" ]; then printf '%s\n' "$TAGS" | tail -8; else echo "   （未取到 tag 列表）"; fi
  echo "##MODE=status"
  exit 0
fi

# ── 回滚：删分支环境 + （dev）恢复被 scale 的形态 A ─────────────────────────
if [ "$MODE" = "restore" ]; then
  [ "${CONFIRM:-}" = "yes" ] || { echo "✗ MODE=restore 必须 CONFIRM=yes（会删 ${ENV_NAME} 环境；dev 还要恢复形态 A 副本数）"; exit 2; }
  echo "== 删除 ${ENV_NAME} 环境的工作负载（PV 与 NFS 数据保留，重建环境数据还在）"
  ke delete deploy "$ENV_RES" --ignore-not-found
  ke delete svc "$ENV_RES" "${ENV_RES}-external" --ignore-not-found
  if [ "$ENV_NAME" = "dev" ]; then
    [ -f "$PREV" ] || { echo "✗ 没有 $PREV：不是本脚本 deploy 过的环境，拒绝猜副本数"; exit 2; }
    echo "== 按 $PREV 恢复形态 A 副本数"
    while IFS='=' read -r name n; do
      [ -n "$name" ] || continue
      ka scale deploy "$name" --replicas="$n"
    done < "$PREV"
    ka rollout status deploy/orchestrator --timeout=240s || true
  else
    echo "（${ENV_NAME} 在独立 ns，不涉及形态 A）"
  fi
  echo "##RESTORED=ok"
  exit 0
fi

# ── 只读：dry-run ─────────────────────────────────────────────────────────
if [ "$MODE" = "dry-run" ]; then
  echo "== 1) 渲染 ${ENV_NAME} 环境的清单（镜像 ${IMAGE_TAG}；PV / 工作负载 / NodePort 三份）"
  bash deploy/allinone_env.sh render "$ENV_NAME" "$IMAGE_TAG"
  echo "== 2) 真部署（MODE=deploy CONFIRM=yes）会额外做的事："
  echo "   a) Harbor 校验镜像 manifest 存在"
  if [ "$ENV_NAME" = "dev" ]; then
    echo "   b) 把形态 A（ns=${A_NS} 的 orchestrator + agent-*）scale 到 0，原副本数记进 $PREV"
  else
    echo "   b) ${ENV_NAME} 在独立 ns，不动形态 A"
  fi
  echo "   c) 委托 allinone_env.sh deploy：NFS 目录 / ns / Secret → PV → 工作负载 → rollout → NodePort → 容器内自证"
  echo "##DRYRUN=ok"
  echo "##IMAGE=$IMAGE"
  exit 0
fi

# ── 真部署 ───────────────────────────────────────────────────────────────
[ "${CONFIRM:-}" = "yes" ] || {
  echo "✗ MODE=deploy 必须 CONFIRM=yes（会更新 ${ENV_NAME} 环境；dev 环境还会先把形态 A scale 到 0）"
  exit 2
}
ke auth can-i update deployments >/dev/null 2>&1 || { echo "✗ 当前 kubeconfig 无权改 ${ENV_NS} 的 Deployment"; exit 2; }

echo "== 1) 校验镜像存在于 Harbor：$IMAGE"
if [ -n "${HARBOR_USER:-}" ]; then
  CODE=$(curl -s --noproxy '*' -m 15 -o /dev/null -w '%{http_code}' -u "${HARBOR_USER}:${HARBOR_PASS:-}" \
    -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
    "http://$REGISTRY/v2/${REPO#"$REGISTRY"/}/manifests/$IMAGE_TAG" || echo 000)
  case "$CODE" in
    200) echo "   ✓ Harbor 返回 200" ;;
    404) echo "   ✗ Harbor 里没有这个 tag → 先跑 Jenkins 的 allinone-image 任务"; exit 1 ;;
    *)   echo "   ! 预检没拿到明确结果（HTTP $CODE），继续" ;;
  esac
fi

if [ "$ENV_NAME" = "dev" ]; then
  echo "== 2) 互斥（只 dev 有这步）：记录形态 A 副本数 → $PREV，再 scale 到 0"
  ka get deploy -o jsonpath='{range .items[*]}{.metadata.name}={.spec.replicas}{"\n"}{end}' \
    | grep -v -E '^allinone(-[A-Za-z0-9._-]+)?=' > "$PREV.now" || true
  # 锚点取「旧值与本次观测的较大者」，不能直接覆盖（2026-12-10 连踩三次）：
  # 第一次 all-in-one 部署把 orchestrator=1 写进锚点再 scale 到 0；此后每次部署看到的都已经是 0，
  # 直接覆盖就把锚点写成了 orchestrator=0——MODE=restore 会「恢复」成 0，形态 A 等于被永久停用。
  # 锚点该记的是"互斥之前它有几份"，不是"现在它有几份"。
  # 拿不到实况（kubectl 失败/形态 A 本来就没有）就不动锚点：空锚点比旧锚点更糟，restore 会谁都不恢复。
  if [ -s "$PREV.now" ]; then
    if [ -f "$PREV" ]; then
      awk -F= 'NR==FNR { if ($2+0 > 0) old[$1]=$2+0; next }
               { n = ($1 in old && old[$1] > $2+0) ? old[$1] : $2+0; print $1 "=" n }' \
        "$PREV" "$PREV.now" > "$PREV.merged" && mv "$PREV.merged" "$PREV"
    else
      mv "$PREV.now" "$PREV"
    fi
  else
    echo "   ! 没拿到形态 A 的副本数实况，保留现有锚点不动"
  fi
  rm -f "$PREV.now" "$PREV.merged"
  cat "$PREV"
  ka scale deploy orchestrator --replicas=0 2>/dev/null || true
  ka scale deploy -l app=ci-triage-agent --replicas=0 2>/dev/null || true
  # 等 Pod 真消失再更新环境：旧 orchestrator 还在时业务会被重复处置
  ka wait --for=delete pod -l app=ci-triage-agent --timeout=120s 2>/dev/null || true
  ka wait --for=delete pod -l app=ci-triage-orchestrator --timeout=120s 2>/dev/null || true
else
  echo "== 2) 跳过互斥：${ENV_NAME} 在独立 ns（${ENV_NS}），不影响形态 A"
fi

echo "== 3) 委托 allinone_env.sh deploy（NFS 目录 / ns / Secret / PV / 工作负载 / NodePort / 自证）"
bash deploy/allinone_env.sh deploy "$ENV_NAME" "$IMAGE_TAG"

echo "== 4) 收口（供 Jenkins 解析验收目标）"
echo "##ENV=$ENV_NAME"
echo "##NS=$ENV_NS"
echo "##NAME=$ENV_RES"
echo "##NP_HTTP=$(bash deploy/allinone_env.sh np-http "$ENV_NAME")"
echo "##IMAGE=$IMAGE"
echo "##MODE=deploy"
echo "##ROLLOUT=ok"
echo "回滚：MODE=restore CONFIRM=yes BRANCH=$BRANCH bash deploy/deploy_allinone.sh"
