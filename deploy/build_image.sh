#!/usr/bin/env bash
# 只构建镜像 + 推 Harbor，**从不接触集群**。
#
# 用法：
#   bash deploy/build_image.sh                      # 自动生成 tag，构建并推送
#   PUSH=0 bash deploy/build_image.sh               # 只构建验证，不推 Harbor
#   TAG=v1.2.3 bash deploy/build_image.sh           # 指定 tag
#
# 谁在调这个脚本：
#   * 人工（或 make deploy → deploy/deploy.sh，它会接着调 deploy_image.sh）
#   * Jenkins 任务 iqe-agent-orchestrator_build-image —— 那个任务的全部工作就是跑本脚本，
#     所以 tag 规则、自检门禁只有这一份出处，CI 与人工不会各写一套然后漂移。
#
# 产出：
#   * 结尾打印机器可读行 ##IMAGE= / ##TAG= / ##DIGEST= / ##PUSHED=（Jenkins 靠它们取结果）
#   * 同一份内容落 deploy/.last_build（已 gitignore），供 deploy_image.sh 与下游任务取用
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PY:-../.venv/bin/python}"
PUSH="${PUSH:-1}"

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

# ── tag 规则（唯一出处）：时间 + git 短 sha + 构建内容哈希 ──
# 内容哈希是必需的：同 tag 重推时节点上的旧镜像缓存不会失效（Harbor 同 tag 覆盖不通知 kubelet）。
GIT_SHA="$(git rev-parse --short HEAD 2>/dev/null || echo nogit)$(git diff --quiet 2>/dev/null || echo -dirty)"
# 内容哈希只对工作区里真实存在的 tracked 文件计算。
# 曾经踩过：有人删了文件还没提交（git status 里的 D），sha256sum 打不开 → xargs 退 123 →
# pipefail 把发布打死在算 tag 这一步，报错还看不出跟镜像有什么关系。
# 另外必须防"输入为空"：空集算出来的 sha256（e3b0c442…）是个看起来正常的哈希，
# 会让不同构建拿到同一个 tag，那就彻底失去追溯意义了。
HASH_INPUT=$(git ls-files -z 2>/dev/null | sort -z |
  xargs -0 -r -I{} sh -c 'test -f "$1" && sha256sum "$1" || :' _ {} 2>/dev/null)
HASH_COUNT=$(printf '%s' "$HASH_INPUT" | grep -c '' || true)
[ "${HASH_COUNT:-0}" -ge 100 ] || {
  echo "✗ 构建内容哈希输入异常（只数到 ${HASH_COUNT:-0} 个文件，仓库 tracked 文件应远超此数）"
  exit 1
}
CONTENT_HASH="${CONTENT_HASH:-$(printf '%s\n' "$HASH_INPUT" | sha256sum | cut -c1-12)}"
TAG="${TAG:-$(date +%Y%m%d-%H%M)-${GIT_SHA}-${CONTENT_HASH}}"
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
docker build -t "$IMAGE" .

echo "== 3) 镜像内自检（校验装进镜像的那份代码与依赖）"
# --entrypoint 覆盖 CMD（镜像默认起编排进程）；-w /tmp + HOME=/tmp：镜像里跑的是 UID 10001，
# /build 不可写，selfcheck 万一要落临时文件会莫名其妙失败。
docker run --rm --entrypoint python -w /tmp -e HOME=/tmp "$IMAGE" -m iqe_agents.tools.selfcheck
docker run --rm --entrypoint python -w /tmp -e HOME=/tmp "$IMAGE" \
  -c "import iqe_orchestrator.app, iqe_orchestrator.graph, iqe_agents.runtime; print('import OK')"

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
  echo "DIGEST=$DIGEST"
  echo "GIT_SHA=$GIT_SHA"
  echo "CONTENT_HASH=$CONTENT_HASH"
  echo "PUSHED=$PUSHED"
  echo "BUILT_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
} > "$STATE"

echo "##IMAGE=$IMAGE"
echo "##TAG=$TAG"
echo "##DIGEST=$DIGEST"
echo "##GIT_SHA=$GIT_SHA"
echo "##CONTENT_HASH=$CONTENT_HASH"
echo "##PUSHED=$PUSHED"
