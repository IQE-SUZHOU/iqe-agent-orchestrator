#!/usr/bin/env bash
# 只构建镜像 + 推 Harbor，**从不接触集群**。
#
# 用法：
#   bash deploy/build_image.sh                      # 自动生成 tag，构建并推送
#   PUSH=0 bash deploy/build_image.sh               # 只构建验证，不推 Harbor
#   TAG=v1.2.3 bash deploy/build_image.sh           # 指定 tag（构建号 = tag 去掉版本前缀那段）
#
# tag 长这样（v<version>-<build number>）：
#   v0.8.0-20261204-1612-8191864-cdd54d08a60c
#   └ 版本来自仓库根 VERSION（手动维护，make version-set V=x.y.z）
#   └ 后半段就是 Build Number：设置页「关于」显示它，Harbor 按 tag 搜它就到这次构建
#
# 谁在调这个脚本：
#   * 人工（或 make deploy → deploy/deploy.sh，它会接着调 deploy_image.sh）
#   * Jenkins 任务 iqe-agent-orchestrator_build-image —— 那个任务的全部工作就是跑本脚本，
#     所以 tag 规则、自检门禁只有这一份出处，CI 与人工不会各写一套然后漂移。
#
# 产出：
#   * 结尾打印机器可读行 ##IMAGE= / ##TAG= / ##VERSION= / ##BUILD_NUMBER= / ##DIGEST= /
#     ##PUSHED=（Jenkins 靠它们取结果）
#   * 同一份内容落 deploy/.last_build（已 gitignore），供 deploy_image.sh 与下游任务取用
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PY:-../.venv/bin/python}"
PUSH="${PUSH:-1}"

# 版本与构建号的计算只用 stdlib，干净克隆没有 ../.venv 也能跑（Jenkins 上就是这种情形）。
STAMP_PY="$PY"
command -v "$STAMP_PY" >/dev/null 2>&1 || STAMP_PY="python3"

# ── 凭据来源（优先级）：显式 SECRETS_ENV → 仓库内 deploy/secrets.env → 仓库外固定路径 ──
# 已经在环境里的变量优先（CI 显式传值时不会被本机文件盖掉）。
# 第三条不是冗余设计：Jenkins 从 GitHub 克隆出来的工作区里没有 gitignored 的
# deploy/secrets.env，只认仓库内路径的话，构建会一路跑到 docker login 才炸。
# 仓库外固定路径 = ~/.secrets/iqe-agent-orchestrator.env（600 权限，内容同 secrets.env.example）。
SECRETS_ENV="${SECRETS_ENV:-}"
if [ -z "$SECRETS_ENV" ]; then
  for _cand in deploy/secrets.env "$HOME/.secrets/iqe-agent-orchestrator.env"; do
    [ -f "$_cand" ] && { SECRETS_ENV="$_cand"; break; }
  done
fi
if [ -n "${SECRETS_ENV:-}" ] && [ -f "$SECRETS_ENV" ]; then
  set -a; . "$SECRETS_ENV"; set +a
  echo "== 0) 已载入 $SECRETS_ENV"
fi

REGISTRY="${HARBOR_REGISTRY:-172.31.0.3:7777}"
# 生产主镜像仓库（变量名与 all-in-one 的 ALLINONE_REPO 严格分开，见 secrets.env.example）
REPO="${IMAGE_REPO:-$REGISTRY/iqe-agent-orchestrator/iqe-agent-orchestrator}"
# 防呆：这里构建的是无状态生产镜像，推错仓库会把演示镜像盖到生产仓库上。
case "$REPO" in
  *-allinone)
    echo "✗ IMAGE_REPO 指向 all-in-one 仓库（$REPO）；演示镜像请走 deploy/build_allinone.sh"
    exit 1 ;;
esac

# ── 版本与构建号（唯一出处：仓库根 VERSION + tools/build_stamp.py）──────────────
# * Version：人手动改（make version-set V=0.9.0），构建脚本只读不猜。
# * Build Number：不另立台账，它就是 tag 去掉 v<version>- 之后那一段
#   （<时间>-<git 短 sha>[-dirty]-<内容哈希>）。于是「构建号 ↔ 镜像」是恒等关系：
#   在 Harbor 按 tag 搜 v<version>-<build number> 就能定位这次构建，digest 跟着 tag 走。
GIT_SHA="$(git rev-parse --short HEAD 2>/dev/null || echo nogit)$(git diff --quiet 2>/dev/null || echo -dirty)"
VERSION="$("$STAMP_PY" tools/build_stamp.py version)"
# 版本声明不一致就别打镜像：历史上 pyproject 写 0.2.0、__init__ 写 0.1.0，
# 那种镜像对外报的版本是假的，宁可在算 tag 这一步就停下。
"$STAMP_PY" tools/build_stamp.py check
if [ -n "${TAG:-}" ]; then
  # 显式给了 TAG：构建号取 tag 去掉 v<version>- 前缀之后那一段，两者始终对得上
  BUILD_NUMBER="${TAG#v"${VERSION}"-}"
  [ "$BUILD_NUMBER" = "$TAG" ] && BUILD_NUMBER="$TAG"
else
  BUILD_NUMBER="$("$STAMP_PY" tools/build_stamp.py build-number)"
  TAG="v${VERSION}-${BUILD_NUMBER}"
fi
# 内容哈希（build_stamp.py 里算，坑也在那边防住：缺失文件跳过 + 文件数不够 100 直接拒绝）。
# 必需：同 tag 重推时节点上的旧镜像缓存不会失效（Harbor 同 tag 覆盖不通知 kubelet）。
CONTENT_HASH="${BUILD_NUMBER##*-}"
IMAGE="$REPO:$TAG"

echo "== 1) 离线自检（不需要 broker / DB）"
if [ -x "$PY" ]; then
  $PY -m iqe_agents.tools.selfcheck
  $PY -c "import iqe_orchestrator.app, iqe_orchestrator.graph, iqe_agents.runtime; print('import OK')"
else
  # CI 上常见：干净的克隆没有 ../.venv。别硬失败——构建完在镜像里再检一遍，
  # 检的是真正要上线的那份代码和依赖，比宿主 venv 更算数。
  echo "   ! 宿主没有可用的 $PY（全新克隆很正常）→ 跳过宿主自检，改由镜像内自检兜底"
fi

echo "== 2) 构建镜像 $IMAGE"
docker build \
  --build-arg IQE_VERSION="$VERSION" \
  --build-arg IQE_BUILD_NUMBER="$BUILD_NUMBER" \
  --build-arg IQE_GIT_SHA="$GIT_SHA" \
  --build-arg IQE_BUILT_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --build-arg IQE_IMAGE="$IMAGE" \
  -t "$IMAGE" .

echo "== 3) 镜像内自检（校验装进镜像的那份代码与依赖）"
# --entrypoint 覆盖 CMD（镜像默认起编排进程）；-w /tmp + HOME=/tmp：镜像里跑的是 UID 10001，
# /build 不可写，selfcheck 万一要落临时文件会莫名其妙失败。
# 2026-12-08 收口：镜像不再含 agents，iqe_agents.tools.selfcheck 那行随打包口径一起退场。
docker run --rm --entrypoint python -w /tmp -e HOME=/tmp "$IMAGE" \
  -c "import iqe_orchestrator.app, iqe_orchestrator.graph, iqe_orchestrator.main, iqe_orchestrator.common.bus_config as b; assert b.mode_keys(); print('import OK', len(b.mode_keys()), 'modes')"

if [ "$PUSH" = "1" ]; then
  : "${HARBOR_USER:?缺少 HARBOR_USER：本机 cp deploy/secrets.env.example deploy/secrets.env，干净克隆/Jenkins 工作区放 ~/.secrets/iqe-agent-orchestrator.env}"
  : "${HARBOR_PASS:?缺少 HARBOR_PASS}"
  echo "== 4) 推送 Harbor（$REGISTRY，推送账号 $HARBOR_USER）"
  printf '%s' "$HARBOR_PASS" | docker login "$REGISTRY" -u "$HARBOR_USER" --password-stdin >/dev/null
  docker push "$IMAGE"
  PUSHED=1
else
  echo "== 4) PUSH=0 → 不推送（镜像只留在构建机本地）"
  PUSHED=0
fi

# digest 只在真推上去之后才报：containerd 镜像存储下，本地构建也会得到一个
# 「本地 manifest digest」，长得跟仓库 digest 一模一样，但没推过就没有追溯意义。
if [ "$PUSHED" = "1" ]; then
  DIGEST="$(docker inspect --format='{{index .RepoDigests 0}}' "$IMAGE" 2>/dev/null || echo 未取到)"
else
  DIGEST="未推送（本地 image id $(docker inspect --format='{{.Id}}' "$IMAGE" 2>/dev/null || echo ?)）"
fi

# 机器可读收口：下游（deploy_image.sh / Jenkins）从这里取，不要自己去猜 tag。
STATE="$(dirname "$0")/.last_build"
{
  echo "TAG=$TAG"
  echo "IMAGE=$IMAGE"
  echo "VERSION=$VERSION"
  echo "BUILD_NUMBER=$BUILD_NUMBER"
  echo "DIGEST=\"$DIGEST\""
  echo "GIT_SHA=$GIT_SHA"
  echo "CONTENT_HASH=$CONTENT_HASH"
  echo "PUSHED=$PUSHED"
  echo "BUILT_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
} > "$STATE"

echo "##IMAGE=$IMAGE"
echo "##TAG=$TAG"
echo "##VERSION=$VERSION"
echo "##BUILD_NUMBER=$BUILD_NUMBER"
echo "##DIGEST=$DIGEST"
echo "##GIT_SHA=$GIT_SHA"
echo "##CONTENT_HASH=$CONTENT_HASH"
echo "##PUSHED=$PUSHED"
