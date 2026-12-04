#!/usr/bin/env bash
# 构建并推送「全自包含镜像」：前端 dist + 编排层 + Agent 代码 + Postgres + RabbitMQ 同一镜像。
# Agent 代码装了但默认不起进程（entrypoint 的 RUN_MOCK_AGENTS=0），演示时设 1 才起 12 个 mock。
#
# 用法：
#   bash deploy/build_allinone.sh              # 构建 + 推送（tag 与 latest）
#   TAG=dev-001 bash deploy/build_allinone.sh  # 指定 tag
#   PUSH=0 bash deploy/build_allinone.sh       # 只构建、不推送（验证用）
#
# 谁在调它：
#   * Jenkins 任务 iqe-agent-orchestrator_allinone-image —— 全部工作就是跑本脚本
#   * 人工排障（本地开发请走 scripts/dev_console.sh 源码起进程，不要每次打镜像）
#
# 与 deploy/build_image.sh 的分工：
#   build_image.sh       → 无状态生产镜像（外部 PG/MQ），供 deploy_image.sh 上线
#   build_allinone.sh    → 内含 PG/MQ 的演示镜像（不含 Agent），供 30-allinone.yaml 或 docker run
#
# 产出（机器可读，Jenkins 从这里取结果，不要自己猜 tag）：
#   ##IMAGE= / ##TAG= / ##VERSION= / ##BUILD_NUMBER= / ##DIGEST= / ##PUSHED=
#   同一份内容落 deploy/.allinone_build（已 gitignore）
set -euo pipefail
cd "$(dirname "$0")/.."

SECRETS_ENV="${SECRETS_ENV:-deploy/secrets.env}"
if [ -f "$SECRETS_ENV" ]; then
  set -a; . "$SECRETS_ENV"; set +a
fi
# 回退：deploy/secrets.env 被 gitignore，自动链路的全新 clone 里永远没有它；
# jsd 这台构建机的常驻凭据在 ~/.secrets/iqe-agent-orchestrator.env（机器级，不受 git clean 影响）。
if [ -z "${HARBOR_USER:-}" ] && [ -f "$HOME/.secrets/iqe-agent-orchestrator.env" ]; then
  set -a; . "$HOME/.secrets/iqe-agent-orchestrator.env"; set +a
fi
REGISTRY="${HARBOR_REGISTRY:-172.31.0.3:7777}"
REGISTRY="${REGISTRY#http://}"; REGISTRY="${REGISTRY#https://}"
REPO="${ALLINONE_REPO:-$REGISTRY/iqe-agent-orchestrator/iqe-agent-orchestrator-allinone}"

# 防呆：all-in-one 镜像（内含 PG + RabbitMQ）绝不能进生产主镜像仓库。
# 曾经 secrets.env 里一个共用的 REPO 变量让默认值失效，把演示镜像推成了生产 latest。
case "$REPO" in
  *-allinone) ;;
  *)
    echo "✗ ALLINONE_REPO 指向 $REPO，不是 *-allinone 仓库 → 拒绝推送（会覆盖生产主镜像）"
    exit 1 ;;
esac

# tag 长这样（v<version>-<build number>，与 deploy/build_image.sh 同一套规则）：
#   v0.8.0-20261204-1612-8191864-cdd54d08a60c
# 后半段就是 Build Number：演示镜像里 GET /api/config 的 build.build_number 就是它，
# 拿它去 Harbor 按 tag 搜就能定位这次构建。
GIT_SHA="$(git rev-parse --short HEAD 2>/dev/null || echo nogit)$(git diff --quiet 2>/dev/null || echo -dirty)"
STAMP_PY="${PY:-../.venv/bin/python}"
command -v "$STAMP_PY" >/dev/null 2>&1 || STAMP_PY="python3"
VERSION="$("$STAMP_PY" tools/build_stamp.py version)"
"$STAMP_PY" tools/build_stamp.py check
if [ -n "${TAG:-}" ]; then
  BUILD_NUMBER="${TAG#v"${VERSION}"-}"
  [ "$BUILD_NUMBER" = "$TAG" ] && BUILD_NUMBER="$TAG"
else
  BUILD_NUMBER="$("$STAMP_PY" tools/build_stamp.py build-number)"
  TAG="v${VERSION}-${BUILD_NUMBER}"
fi
IMAGE="$REPO:$TAG"
PUSH="${PUSH:-1}"

echo "== 镜像：$IMAGE"
echo "== 1) 构建（3-6 分钟：apt 装 postgresql + rabbitmq-server 是主要耗时）"
docker build -f deploy/allinone/Dockerfile \
  --build-arg IQE_VERSION="$VERSION" \
  --build-arg IQE_BUILD_NUMBER="$BUILD_NUMBER" \
  --build-arg IQE_GIT_SHA="$GIT_SHA" \
  --build-arg IQE_BUILT_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --build-arg IQE_IMAGE="$IMAGE" \
  -t "$IMAGE" .

DIGEST="未推送（本地 image id $(docker inspect --format='{{.Id}}' "$IMAGE" 2>/dev/null || echo ?)）"
PUSHED=0
if [ "$PUSH" = "1" ]; then
  : "${HARBOR_USER:?缺少 HARBOR_USER：deploy/secrets.env 或 ~/.secrets/iqe-agent-orchestrator.env}"
  : "${HARBOR_PASS:?缺少 HARBOR_PASS}"
  echo "== 2) 推送 Harbor（$REGISTRY，账号 $HARBOR_USER）"
  printf '%s' "$HARBOR_PASS" | docker login "$REGISTRY" -u "$HARBOR_USER" --password-stdin >/dev/null
  docker push "$IMAGE"
  # latest 只作为「方便手工 docker run」的浮标；部署请永远用带 tag 的全引用
  docker tag "$IMAGE" "$REPO:latest"
  docker push "$REPO:latest"
  PUSHED=1
  # digest 只在真推上去之后才有追溯意义（containerd 下本地构建也会给出一个长得一样的 digest）
  DIGEST="$(docker inspect --format='{{index .RepoDigests 0}}' "$IMAGE" 2>/dev/null || echo 未取到)"
else
  echo "== 2) PUSH=0 → 不推送（镜像只留在构建机本地）"
fi

STATE="$(dirname "$0")/.allinone_build"
{
  echo "TAG=$TAG"
  echo "IMAGE=$IMAGE"
  echo "VERSION=$VERSION"
  echo "BUILD_NUMBER=$BUILD_NUMBER"
  echo "DIGEST=\"$DIGEST\""
  echo "GIT_SHA=$GIT_SHA"
  echo "PUSHED=$PUSHED"
  echo "BUILT_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
} > "$STATE"

echo "== 3) 完成（PUSHED=$PUSHED）"
echo "##IMAGE=$IMAGE"
echo "##TAG=$TAG"
echo "##VERSION=$VERSION"
echo "##BUILD_NUMBER=$BUILD_NUMBER"
echo "##DIGEST=$DIGEST"
echo "##GIT_SHA=$GIT_SHA"
echo "##PUSHED=$PUSHED"
echo "拉取：docker pull $IMAGE"
echo "运行：docker run -d --name ci-allinone -p 18080:8080 -p 18072:15672 $IMAGE"
