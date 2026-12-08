#!/usr/bin/env bash
# 把一个**已经在 Harbor 里的镜像**部署到 ci-triage：只管 orchestrator 这一个 Deployment。
# 不构建镜像（那是 build_image.sh 的事）。
#
# 范围（已定）：12 个 Agent 进程（一个 mode 一个进程）不在 k8s 部署。
#   * deploy/k8s/21-agents.yaml 仍然留在仓库里当参考，但本脚本**不 apply、不 rollout、也不删**它管的东西；
#     集群里现存的 agent-* Deployment 原样保留（真要动它们，自己手动 kubectl apply -f 21-agents.yaml）。
#   * 后果要提前知道：agent 进程是 q.agent.<stage> 唯一的消费者。k8s 侧没有 agent 时，
#     Case 会停在第一个 stage 一直 running —— 这是"没人干活"，不是部署失败。
#     所以验收只看 orchestrator 的 rollout + /readyz + /api/config，不看端到端流程。
#
# 用法（三种模式，默认最危险的那个都不在默认位上）：
#   MODE=status  bash deploy/deploy_image.sh                      # 只看现状，只读
#   MODE=dry-run IMAGE_TAG=<tag> bash deploy/deploy_image.sh      # 渲染清单 + kubectl diff，只读
#   MODE=deploy  IMAGE_TAG=<tag> bash deploy/deploy_image.sh      # 真部署
#   IMAGE_TAG=<上一个 tag> SETUP=0 MODE=deploy …                  # 回滚 = 把旧 tag 再部署一次
#   MODE=deploy  BUILD_NUMBER=<构建号> bash deploy/deploy_image.sh # 用构建号指定（对不上就拒绝）
#
# 谁在调这个脚本：
#   * 人工（或 make deploy → deploy/deploy.sh，它先跑 build_image.sh 再跑本脚本）
#   * Jenkins 任务 iqe-agent-orchestrator_deploy-image
#
# 变量：
#   IMAGE / IMAGE_TAG  要部署的镜像（IMAGE 可写完整引用含 registry；都不给则取 deploy/.last_build）
#   BUILD_NUMBER       只报构建号时用：与 .last_build 里那次构建的 tag 对得上才部署
#   SETUP              1（默认）= 一并做 broker vhost/账号、建库建表、生成 Secret；
#                      0 = 只 apply 清单 + 滚动（只换镜像 / 回滚时更保守，不碰数据和口令）
set -euo pipefail
cd "$(dirname "$0")/.."

# Python：默认用仓库同级 .venv；干净克隆（Jenkins 工作区）旁边没有它，退回项目主 venv。
# 不管用哪个解释器，PYTHONPATH 一律指到本次取码的源码上：建表 SQL 和 broker 初始化
# 必须与这一代清单/镜像同源，否则会拿另一个克隆里的 migrations 去迁库。
PY="${PY:-../.venv/bin/python}"
if [ ! -x "$PY" ]; then
  for _cand in "${IQE_PY:-}" "$HOME/sut-target-os/python_langraph_os_demo/.venv/bin/python"; do
    [ -n "$_cand" ] && [ -x "$_cand" ] && { PY="$_cand"; break; }
  done
fi
export PYTHONPATH="$PWD/orchestrator/src:$PWD/agents/src${PYTHONPATH:+:$PYTHONPATH}"
NS="${NS:-ci-triage}"
MODE="${MODE:-deploy}"
SETUP="${SETUP:-1}"
case "$MODE" in
  status|dry-run|deploy) ;;
  *) echo "✗ MODE 只支持 status / dry-run / deploy（收到：$MODE）"; exit 2 ;;
esac
[ "$MODE" = status ] || [ -x "$PY" ] || {
  echo "✗ 找不到可用的 Python（试过 ../.venv 与项目主 venv）：broker 初始化与建库建表要用项目的 Python 环境"
  echo "  用 PY=/abs/path/to/python 或 IQE_PY=/abs/path/to/python 指定后重跑"; exit 1
}

# ── 凭据来源（优先级）：显式 SECRETS_ENV → 仓库内 deploy/secrets.env → 仓库外固定路径 ──
# 第三条给"干净克隆"用：Jenkins 从 GitHub 拉出来的工作区里没有 gitignored 的 deploy/secrets.env。
# 仓库外固定路径 = ~/.secrets/iqe-agent-orchestrator.env（600 权限）。
SECRETS_ENV="${SECRETS_ENV:-}"
if [ -z "$SECRETS_ENV" ]; then
  for _cand in deploy/secrets.env "$HOME/.secrets/iqe-agent-orchestrator.env"; do
    [ -f "$_cand" ] && { SECRETS_ENV="$_cand"; break; }
  done
fi
if [ -n "${SECRETS_ENV:-}" ] && [ -f "$SECRETS_ENV" ]; then
  set -a; . "$SECRETS_ENV"; set +a
  echo "== 0) 已载入 $SECRETS_ENV"
elif [ "$MODE" = deploy ]; then
  echo "✗ 没找到凭据文件：deploy/secrets.env（本机克隆）和 ~/.secrets/iqe-agent-orchestrator.env（干净克隆）都不存在"
  echo "  本机：cp deploy/secrets.env.example deploy/secrets.env 后填真实值；Jenkins/干净克隆：把同一份内容放 ~/.secrets/iqe-agent-orchestrator.env（600）"
  exit 1
fi

REGISTRY="${HARBOR_REGISTRY:-172.31.0.3:7777}"
REPO="${IMAGE_REPO:-$REGISTRY/iqe-agent-orchestrator/iqe-agent-orchestrator}"

# mode 名单现在只剩一处用途：往 Secret 里写 AMQP_<STAGE>_<MODE> 键（账号 ci_agent_<stage>_<mode>）。
# 队列按 mode 拆分之后一个 mode 一个 broker 账号：给 A 团队发的 gate1 凭证物理上打不开 gate2 的
# 队列，所以凭证也得按 mode 发，不能再按 stage 发一份大家共用的。
# 来源是 bus-queues.json 的 modes 表（与 broker 账号同源），不拿 21-agents.yaml 当准。
MODES="${MODES:-$("$PY" -c 'from iqe_orchestrator.common import bus_config; print(" ".join(bus_config.mode_keys()))' 2>/dev/null || true)}"
# 兜底：venv 不干净时从出厂数据文件反解（q.agent.<stage>.<mode> 就是权威名单本身）。
[ -n "${MODES// /}" ] || MODES="$(grep -oE '"q\.agent\.[a-z]+\.[a-z0-9]+"' \
                     agents/src/iqe_agents/common/data/bus-queues.json 2>/dev/null |
                     tr -d '"' | sed 's/^q\.agent\.//' | sort -u | tr '\n' ' ')"
[ -n "${MODES// /}" ] || {
  echo "✗ 解析不到 mode 名单（$PY 里 import 不到 bus_config，bus-queues.json 也读不出来）"
  echo "  宁可停下：名单为空会把 Secret 里的 AMQP_* 键写没，下次 Pod 重建全是 CreateContainerConfigError。"
  exit 1
}

# 本机直连 Postgres 只能走 ClusterIP 10.96.75.0（172.31.0.3:5432 被 pg_hba 拒绝）
PG_ADMIN="${PG_ADMIN:-postgresql://postgres:${PG_PASSWORD:-}@10.96.75.0:5432/ci_triage}"
PG_CLUSTER_HOST="${PG_CLUSTER_HOST:-postgres.infra-database.svc.cluster.local}"
PG_PORT="${PG_PORT:-5432}"
AMQP_HOST="${AMQP_HOST:-rabbitmq.infra-database.svc.cluster.local}"
AMQP_PORT="${AMQP_PORT:-5672}"
NODE_BASE="${NODE_BASE:-http://172.31.0.3:30099}"

# ── 只读模式：看现状（不需要镜像参数，所以排在镜像解析之前）──
if [ "$MODE" = status ]; then
  echo "== 现状（$NS）"
  kubectl -n "$NS" get deploy \
    -o custom-columns=NAME:.metadata.name,READY:.status.readyReplicas,DESIRED:.spec.replicas,IMAGE:.spec.template.spec.containers[0].image
  echo "   注：本流水线只负责 orchestrator；上面 agent-* 只是现状展示，不会被 apply / 滚动 / 删除。"
  echo "-- Harbor 里可回滚的 tag（按名字序，最新在末尾）："
  # 响应形如 {"name":"…","tags":["a","b"]}：只把 tags 数组里的字符串抠出来，
  # 别整个 JSON 往上糊（早先用 tr -d '[]"' 会把 name/tags 两个键名也吐出来，很难看）。
  TAGS=$(curl -fsS --noproxy '*' -m 15 ${HARBOR_USER:+"-u"} ${HARBOR_USER:+${HARBOR_USER}:${HARBOR_PASS}} \
    "http://$REGISTRY/v2/${REPO#"$REGISTRY"/}/tags/list" 2>/dev/null |
    sed 's/.*"tags":\[//; s/\].*//' | tr -d '"' | tr ',' '\n' | sed 's/^ *//' | grep -v '^$' | sort || true)
  if [ -n "$TAGS" ]; then printf '%s\n' "$TAGS" | tail -12; else
    echo "   （列不出来：缺 Harbor 只读权限或 Harbor 不可达，不影响上面的现状）"
  fi
  echo "UI  $NODE_BASE/ui/    API $NODE_BASE/api/cases"
  echo "##MODE=status"
  exit 0
fi

# ── 要部署哪个镜像 ──
# 用户报的构建号要先存下来：deploy/.last_build 里也有一行 BUILD_NUMBER=…，
# 直接 source 会把你刚报的那个覆盖掉（实测踩过一次：报错了构建号显示成上一次构建的）。
WANTED_BUILD_NUMBER="${BUILD_NUMBER:-}"
if [ -z "${IMAGE:-}" ]; then
  if [ -z "${IMAGE_TAG:-}" ] && [ -f "$(dirname "$0")/.last_build" ]; then
    # shellcheck disable=SC1091
    . "$(dirname "$0")/.last_build"   # 同一次构建刚跑完时，直接沿用它的 tag
    echo "== 沿用上一次构建的 tag：${TAG:-（空）}"
  fi
  # 也可以只报构建号（就是设置页「关于」里那个 Build Number）：构建号 = tag 去掉
  # v<version>- 之后那一段，所以能对上刚才那次构建。对不上就明说，绝不用 latest 顶替。
  if [ -z "${IMAGE_TAG:-}" ] && [ -n "$WANTED_BUILD_NUMBER" ]; then
    if [ -n "${TAG:-}" ] && [ "${TAG#*"${WANTED_BUILD_NUMBER}"}" != "$TAG" ]; then
      IMAGE_TAG="$TAG"
      echo "== 按构建号 ${WANTED_BUILD_NUMBER} 定位到本次构建的 tag：$IMAGE_TAG"
    else
      echo "✗ 构建号 ${WANTED_BUILD_NUMBER} 与 deploy/.last_build 里那次构建（${TAG:-无}）对不上"
      echo "  要么改传 IMAGE_TAG=<完整 tag>，要么先跑 deploy/build_image.sh；"
      echo "  查历史构建号：python3 tools/find_image_by_build.py --build-number ${WANTED_BUILD_NUMBER}"
      exit 2
    fi
  fi
  [ -n "${IMAGE_TAG:-}" ] || {
    echo "✗ 没给 IMAGE_TAG：先跑 deploy/build_image.sh（结尾会打印 ##TAG=），或 MODE=status 看现成镜像"
    exit 2
  }
  IMAGE="$REPO:$IMAGE_TAG"
fi
case "$IMAGE" in
  "$REGISTRY"/*) ;;
  *) echo "✗ IMAGE 必须是从 $REGISTRY 拉的全引用（收到 $IMAGE）"; exit 1 ;;
esac
TAG_PART="${IMAGE##*:}"
# 带端口的仓库地址（172.31.0.3:7777/foo/bar）不带 tag 时，上面那行会截出 "7777/foo/bar"，
# 看着像 tag 其实不是——必须用「含 /」判掉，否则会拿这个垃圾串去查 Harbor manifest。
case "$TAG_PART" in
  */*|"") echo "✗ IMAGE 少了 tag（收到 $IMAGE）"; exit 2 ;;
esac

# ── 部署前先确认镜像真在 Harbor 里（否则 Pod 只会 ErrImagePull，20 分钟后才看出来）──
echo "== 1) 校验镜像存在于 Harbor：$IMAGE"
CODE=$(curl -s --noproxy '*' -m 15 -o /dev/null -w '%{http_code}' \
  ${HARBOR_USER:+"-u"} ${HARBOR_USER:+${HARBOR_USER}:${HARBOR_PASS}} \
  -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.docker.distribution.manifest.list.v2+json' \
  "http://$REGISTRY/v2/${REPO#"$REGISTRY"/}/manifests/$TAG_PART" || echo 000)
case "$CODE" in
  200) echo "   ✓ Harbor 返回 200" ;;
  401|403) echo "   ! Harbor 认证不通（$CODE）—— 无法预检 tag，继续（可能拉不到镜像）" ;;
  404) echo "   ✗ Harbor 里没有这个 tag（$IMAGE）→ 先跑 deploy/build_image.sh，别急着部署"; exit 1 ;;
  *)   echo "   ! 预检没拿到明确结果（HTTP $CODE），继续";  ;;
esac

# 防漂移：ConfigMap 里的计划步数上限必须 ≥ 最长内置 workflow。
# 曾经钉在 8 而 s2_full 有 11 步：线上每个长计划都被校验器 V1 判非法、Case 变 blocked，
# 本机却不读 ConfigMap（代码默认 24）测试全绿——只有部署前自检能挡住这类"线上配置滞后代码"。
WF_DIR="orchestrator/src/iqe_orchestrator/common/data/workflows"
longest=$(grep -c '^  - id:' "$WF_DIR"/*.yaml 2>/dev/null | awk -F: '{if ($2 > m) m = $2} END {print m + 0}')
cm_steps=$(sed -n 's/^[[:space:]]*MAX_PLAN_STEPS:[[:space:]]*"\([0-9]*\)".*/\1/p' deploy/k8s/00-infra.yaml)
if [ -n "$cm_steps" ] && [ "$longest" -gt 0 ] && [ "$longest" -gt "$cm_steps" ]; then
  echo "   ✗ ConfigMap MAX_PLAN_STEPS=$cm_steps < 最长内置 workflow $longest 步 → 长计划会被判非法，拒绝部署"
  exit 1
fi
echo "   计划步数上限 ${cm_steps:-（未设，用代码默认）} ≥ 最长内置 workflow $longest 步"

# 同 tag 已在跑 → 说清楚（这是"同 tag 重推不生效"那个坑的现场版）
CUR=$(kubectl -n "$NS" get deploy orchestrator -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null || echo none)
if [ "$CUR" = "$IMAGE" ]; then
  echo "   ! 线上已经在跑这个 tag（$IMAGE）。若你刚才覆盖重推过它，kubelet 不会重新拉，"
  echo "     节点上还是旧镜像——要真更新就换个 tag 重新构建（构建脚本的 tag 自带内容哈希，正常不会撞）。"
fi

# 清单渲染（IMAGE_TAG → 真实 tag）放到临时目录，apply / diff 都用它
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
for f in deploy/k8s/*.yaml; do sed "s|IMAGE_TAG|$TAG_PART|g" "$f" > "$TMP/$(basename "$f")"; done

# ── 只读模式：渲染 + diff，不动集群 ──
if [ "$MODE" = dry-run ]; then
  echo "== 2) dry-run：kubectl diff（只读；不建 Secret、不 apply、不滚动）"
  echo "   范围只有 00-infra + 20-orchestrator；21-agents.yaml 不在部署范围内（12 个 mode 的 mock agent 不上 k8s）。"
  RC_ALL=0
  for f in 00-infra 20-orchestrator; do
    echo "-- diff $f.yaml"
    set +e; kubectl -n "$NS" diff -f "$TMP/$f.yaml"; RC=$?; set -e
    # kubectl diff 的 1 表示"有差异"，不是错误；≥2 才是真失败
    [ "$RC" -le 1 ] || { echo "   ✗ $f.yaml diff 失败（rc=$RC）"; RC_ALL=$RC; }
    [ "$RC" -eq 1 ] && echo "   （$f.yaml 有差异 → 真部署会改这些）"
  done
  echo "-- 不受本流水线管辖、但集群里还活着的 agent Deployment（部署后不会有任何变化）："
  kubectl -n "$NS" get deploy -l app=ci-triage-agent \
    -o custom-columns=NAME:.metadata.name,READY:.status.readyReplicas,IMAGE:.spec.template.spec.containers[0].image \
    2>/dev/null || echo "   （没有，或读不到）"
  [ "$RC_ALL" -eq 0 ] && { echo "##DRYRUN=ok"; echo "##IMAGE=$IMAGE"; } || exit 1
  exit 0
fi

# ── 真部署 ──
: "${PG_APP_USER:?缺少 PG_APP_USER：cp deploy/secrets.env.example deploy/secrets.env 后填真实值}"
: "${PG_APP_PASS:?缺少 PG_APP_PASS（本系统专属库角色口令）}"
: "${CI_APP_PASS:?缺少 CI_APP_PASS（编排层与 12 个 Agent 进程共 13 个 MQ 账号共用的口令；agent 不在 k8s 跑也要建，本机跑的 agent 要用）}"
: "${RABBITMQ_ADMIN_PASS:?缺少 RABBITMQ_ADMIN_PASS}"
: "${HARBOR_USER:?缺少 HARBOR_USER}"
: "${HARBOR_PASS:?缺少 HARBOR_PASS}"
PG_APP_DSN="${PG_APP_DSN:-postgresql://${PG_APP_USER}:${PG_APP_PASS}@${PG_CLUSTER_HOST}:${PG_PORT}/ci_triage}"
PG_APP_DSN_LOCAL="${PG_APP_DSN_LOCAL:-postgresql://${PG_APP_USER}:${PG_APP_PASS}@10.96.75.0:5432/ci_triage}"

if [ "$SETUP" = "1" ]; then
  echo "== 2) 前置：vhost /ci + 1 编排账号 + $(echo $MODES | wc -w) 个 mode 账号 + 目标数据库"
  echo "   （mode 账号照建：broker 权限和本机跑的 agent 都要用；这里只是不发 agent 的 Deployment）"
  kubectl -n infra-database port-forward svc/rabbitmq 15690:15672 >/dev/null 2>&1 &
  PF=$!; trap 'kill $PF 2>/dev/null || true; rm -rf "$TMP"' EXIT; sleep 2
  $PY -m iqe_orchestrator.tools.setup_broker --mgmt http://127.0.0.1:15690
  # 建库需要超户（库已存在时这步只是确认）；建表用专属角色，跑在本机 ClusterIP 连接上。
  PG_DSN="$PG_ADMIN" $PY -c "import asyncio; from iqe_orchestrator.migrate import ensure_database; asyncio.run(ensure_database())"
  PG_DSN="$PG_APP_DSN_LOCAL" $PY -m iqe_orchestrator.migrate

  echo "== 3) 生成 Secret（凭证来源：deploy/secrets.env）"
  kubectl -n "$NS" create secret docker-registry harbor-pull \
    --docker-server="$REGISTRY" --docker-username="$HARBOR_USER" --docker-password="$HARBOR_PASS" \
    --dry-run=client -o yaml | kubectl apply -f -
  CREDS=$(mktemp)
  {
    echo "PG_DSN=$PG_APP_DSN"
    echo "AMQP_ORCH=amqp://ci_orch:${CI_APP_PASS}@${AMQP_HOST}:${AMQP_PORT}/ci"
    for m in $MODES; do
      # reviewer.gate2 → AMQP_REVIEWER_GATE2 / amqp://ci_agent_reviewer_gate2@...
      # 点必须先换成下划线再大写：${m^^} 会把点原样留着，而 Secret 键将来是 envFrom 注入的
      # 环境变量名，带点的名字 kubelet 会当成 InvalidVariableNames 直接跳过 ——
      # 现象是 Pod 起来了、进程读不到 AMQP_URL，报「环境变量缺失」。
      key="${m//./_}"
      echo "AMQP_${key^^}=amqp://ci_agent_${key}:${CI_APP_PASS}@${AMQP_HOST}:${AMQP_PORT}/ci"
    done
  } > "$CREDS"
  # 口令只走 --from-env-file 文件，绝不 echo 到日志里
  kubectl -n "$NS" create secret generic ci-triage-credentials --from-env-file="$CREDS" \
    --dry-run=client -o yaml | kubectl apply -f -
  rm -f "$CREDS"
else
  echo "== 2/3) SETUP=0 → 跳过 broker / 建库建表 / Secret，只换镜像与清单"
fi

echo "== 4) 应用清单（镜像 $TAG_PART，只碰 orchestrator）"
CMV=$(kubectl -n "$NS" get cm ci-triage-config -o jsonpath='{.metadata.resourceVersion}' 2>/dev/null || echo none)
SECV=$(kubectl -n "$NS" get secret ci-triage-credentials -o jsonpath='{.metadata.resourceVersion}' 2>/dev/null || echo none)
kubectl apply -f "$TMP/00-infra.yaml"
kubectl apply -f "$TMP/20-orchestrator.yaml"
# 21-agents.yaml 故意不 apply：12 个 mode 进程已决定不在 k8s 部署，
# 集群里现存的 agent-* Deployment 保持原镜像原样跑（既不滚动也不删除）。
# 也不再清理"遗留"Deployment —— 那条逻辑的前提（我们拥有 agent-* 的全部生命周期）已经不成立。
echo "  不受管的 agent Deployment（本次不做任何改动）："
kubectl -n "$NS" get deploy -l app=ci-triage-agent \
  -o custom-columns=NAME:.metadata.name,READY:.status.readyReplicas,IMAGE:.spec.template.spec.containers[0].image \
  2>/dev/null || echo "   （没有，或读不到）"

# ConfigMap / Secret 变了不会自动重启 Pod：改了 MAX_PLAN_STEPS 这类上限或轮换口令后，
# 线上进程还带着旧环境变量继续跑。这里比对 apply 前后的 resourceVersion，变了就滚动一次。
# 注意只滚动 orchestrator：裸 `rollout restart deployment` 会连 agent-* 一起重启，越界了。
CMV2=$(kubectl -n "$NS" get cm ci-triage-config -o jsonpath='{.metadata.resourceVersion}' 2>/dev/null || echo none)
SECV2=$(kubectl -n "$NS" get secret ci-triage-credentials -o jsonpath='{.metadata.resourceVersion}' 2>/dev/null || echo none)
if [ "$CMV" != "$CMV2" ] || [ "$SECV" != "$SECV2" ]; then
  echo "  ConfigMap/Secret 有变更（$CMV→$CMV2 / $SECV→$SECV2）→ 滚动 orchestrator，让新环境变量生效"
  kubectl -n "$NS" rollout restart deployment/orchestrator
fi

echo "== 5) 等滚动完成（只有 orchestrator）"
kubectl -n "$NS" rollout status deployment/orchestrator --timeout=240s

echo "== 6) 当前镜像（回滚锚点，请记下 digest）"
kubectl -n "$NS" get deploy -o custom-columns=NAME:.metadata.name,IMAGE:.spec.template.spec.containers[0].image
echo "##IMAGE=$IMAGE"
echo "##SCOPE=orchestrator"
echo "##ROLLOUT=ok"
echo "UI  $NODE_BASE/ui/ （根路径 / 会 302 跳到这里）"
echo "API $NODE_BASE/api/cases"
echo "回滚 = 把上一个 tag 再部署一次：IMAGE_TAG=<旧 tag> SETUP=0 MODE=deploy bash deploy/deploy_image.sh"
