#!/usr/bin/env bash
# 三个 all-in-one 环境（dev / dev_red / dev_blue）的渲染与部署
#
#   bash deploy/allinone_env.sh list
#   bash deploy/allinone_env.sh status [env]              # 只读
#   bash deploy/allinone_env.sh render  dev_red <TAG>     # 只打印清单，不碰集群
#   bash deploy/allinone_env.sh deploy  dev_red <TAG>     # 建 ns/Secret + apply + 等就绪
#   bash deploy/allinone_env.sh expose  dev_red           # 只 (重新) apply NodePort 那份
#   bash deploy/allinone_env.sh env-of-branch <branch>    # 打印分支对应的环境名（未知分支报错）
#   bash deploy/allinone_env.sh info-of-branch <branch>   # 打印 "env namespace 资源名"（deploy_allinone.sh 用）
#   bash deploy/allinone_env.sh np-http <env>             # 打印该环境的 UI NodePort
#
# 环境矩阵——唯一来源就是下面这四行，改端口/换 namespace 只改这里：
#
#   env       分支        namespace       资源名        NFS 目录前缀          NodePort http/amqp/mgmt
#   dev       develop     ci-triage       allinone      ci-triage-dev-        30680 / 30672 / 30673
#   dev_red   dev_red     ci-triage-red   allinone-red  ci-triage-red-        30681 / 30682 / 30683
#   dev_blue  dev_blue    ci-triage-blue  allinone-blue ci-triage-blue-       30684 / 30685 / 30686
#
# dev 吃 deploy/k8s/{30,31,32}-allinone*.yaml 原文；red/blue 由同一批 dev 清单做
# 定点替换生成（只换 namespace、资源名、NFS 目录前缀、NodePort、镜像 tag）。
# 不要复制出三份 yaml——那玩意一改就漏改，三环境的隔离靠这张表，不靠自觉。
#
# 每套都是「一个容器里自带 PG + RabbitMQ + 编排层」（2026-12-08 收口：agents 不再打入镜像，
# 消费端 = 外部 agent 服务，用 ci_agent_* 账号连各套的 AMQP NodePort），所以：
# - 三套 broker 彼此不通气，q.agent.* 同名也不冲突（各自的容器网络命名空间）。
# - 但 dev 与形态 A（20-orchestrator.yaml 那套，共用集群 infra-database 的 MQ）互斥，
#   同时跑会让 q.agent.* 出现两个消费者。dev 与形态 A 只能活一个。
#   走 deploy/deploy_allinone.sh（Jenkins 入口）时它已自动处理：MODE=deploy 先把形态 A
#   scale 到 0 并把原副本数写进回滚锚点（默认 ~/.iqe-allinone/allinone_prev，故意放在仓库外：
#   取码步骤每次 git clean -qfdx，仓库里的 deploy/.allinone_prev 会被清掉），MODE=restore 按锚点恢复。
#   只有直接调本脚本 deploy 时才需要自己缩：kubectl -n ci-triage scale deploy/orchestrator --replicas=0。
#   red/blue 在独立 ns，不影响形态 A。
# - 三个环境的 PV 各自独立（32 那份里 claimRef 一对一钉死），删一套不碰另一套的数据。
#
# 全部钉在 dell-r7625（172.31.0.3）：那台既是 Harbor 又是 NFS 所在机，还配了
# insecure registry；换节点会直接 ErrImagePull 或挂不上 PV。
set -euo pipefail
cd "$(dirname "$0")/.."
REPO_ROOT=$(pwd)

PV_YAML=deploy/k8s/32-allinone-pv.yaml
DEPLOY_YAML=deploy/k8s/30-allinone.yaml
NP_YAML=deploy/k8s/31-allinone-nodeport.yaml
NODE=dell-r7625
TMP=""
trap 'rm -rf "${TMP}"' EXIT
NFS_HOST=172.31.0.3
NFS_BASE=/mnt/data1/nfs/k8s

env_known() { case "$1" in dev | dev_red | dev_blue) return 0 ;; *) return 1 ;; esac; }
of_ns() { case "$1" in dev) echo ci-triage ;; dev_red) echo ci-triage-red ;; dev_blue) echo ci-triage-blue ;; esac; }
of_name() { case "$1" in dev) echo allinone ;; dev_red) echo allinone-red ;; dev_blue) echo allinone-blue ;; esac; }
of_suf() { case "$1" in dev) echo dev ;; dev_red) echo red ;; dev_blue) echo blue ;; esac; }
of_br() { case "$1" in dev) echo develop ;; dev_red) echo dev_red ;; dev_blue) echo dev_blue ;; esac; }
of_np_http() { case "$1" in dev) echo 30680 ;; dev_red) echo 30681 ;; dev_blue) echo 30684 ;; esac; }
of_np_amqp() { case "$1" in dev) echo 30672 ;; dev_red) echo 30682 ;; dev_blue) echo 30685 ;; esac; }
of_np_mgmt() { case "$1" in dev) echo 30673 ;; dev_red) echo 30683 ;; dev_blue) echo 30686 ;; esac; }

die() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
info() { printf '\033[36m== %s\033[0m\n' "$*"; }

# 把 dev 清单改成某个环境的清单。dev 自己只做镜像 tag 替换。
render_file() { # $1=src $2=env $3=tag
  local src=$1 env=$2 tag=$3 ns name suf
  ns=$(of_ns "$env"); name=$(of_name "$env"); suf=$(of_suf "$env")
  sed \
    -e "s|^\( *\)namespace: ci-triage\$|\1namespace: ${ns}|
        s|-n ci-triage |-n ${ns} |g
        s|name: ci-triage-dev-|name: ci-triage-${suf}-|g
        s|${NFS_BASE}/ci-triage-dev-|${NFS_BASE}/ci-triage-${suf}-|g
        s|iqe.sut/env: dev\$|iqe.sut/env: ${env}|
        s|^  name: allinone\$|  name: ${name}|
        s|^        - name: allinone\$|        - name: ${name}|
        s|name: allinone-pgdata|name: ${name}-pgdata|g
        s|name: allinone-plans|name: ${name}-plans|g
        s|claimName: allinone-|claimName: ${name}-|g
        s|app.kubernetes.io/name: allinone\$|app.kubernetes.io/name: ${name}|
        s|name: allinone-external|name: ${name}-external|g
        s|nodePort: 30680|nodePort: $(of_np_http "$env")|g
        s|nodePort: 30672|nodePort: $(of_np_amqp "$env")|g
        s|nodePort: 30673|nodePort: $(of_np_mgmt "$env")|g
        s|IMAGE_TAG|${tag}|g" "$src"
}

# 服务端目录：Pod 挂不上时 kubelet 只会给一句 No such file or directory，
# 所以部署前先把目录建好（能 ssh 就顺手建，不能就把命令打给人工）。
ensure_nfs_dirs() { # $1=env
  local suf=$1 d
  if ssh -o BatchMode=yes -o ConnectTimeout=6 -o StrictHostKeyChecking=accept-new \
       "amd@${NFS_HOST}" true >/dev/null 2>&1; then
    ssh -o BatchMode=yes "amd@${NFS_HOST}" \
      "mkdir -p ${NFS_BASE}/ci-triage-${suf}-pgdata ${NFS_BASE}/ci-triage-${suf}-plans; \
       chmod 0777 ${NFS_BASE}/ci-triage-${suf}-{pgdata,plans} 2>/dev/null || true; \
       ls -ld ${NFS_BASE}/ci-triage-${suf}-*" | sed 's/^/  /'
  else
    printf '  ！ssh 不到 %s，手工执行：\n  mkdir -p %s/ci-triage-%s-{pgdata,plans} && chmod 0777 %s/ci-triage-%s-{pgdata,plans}\n' \
      "$NFS_HOST" "$NFS_BASE" "$suf" "$NFS_BASE" "$suf"
  fi
}

ensure_ns_infra() { # $1=env
  local ns=$1
  kubectl get ns "$ns" >/dev/null 2>&1 || kubectl create ns "$ns"
  # harbor-pull：清单里写死的拉取凭证，新 namespace 要有一份（从 dev 抄）。
  # 用 python 重建一个只带 name/namespace/type/data 的最小对象——以前是
  # grep -v 逐行删服务端字段，删掉 last-applied-configuration 的值之后
  # 留下个空的 annotations:，kubectl 直接报
  # "cannot unmarshal object into Go struct field ObjectMeta.metadata.annotations"。
  if ! kubectl -n "$ns" get secret harbor-pull >/dev/null 2>&1; then
    kubectl -n ci-triage get secret harbor-pull -o json \
      | NAMESPACE="$ns" python3 -c 'import json,os,sys
d = json.load(sys.stdin)
json.dump({"apiVersion": "v1", "kind": "Secret",
           "metadata": {"name": d["metadata"]["name"], "namespace": os.environ["NAMESPACE"]},
           "type": d["type"], "data": d["data"]}, sys.stdout)' \
      | kubectl -n "$ns" apply -f - >/dev/null
    info "  已从 ci-triage 复制 secret/harbor-pull 到 ${ns}"
  fi
  # 口令：每个环境一份，独立口令，互不通用
  if ! kubectl -n "$ns" get secret allinone-credentials >/dev/null 2>&1; then
    kubectl -n "$ns" create secret generic allinone-credentials \
      --from-literal=CI_DEMO_PASS="$(openssl rand -base64 40 | tr -d '/+=' | cut -c1-28)" >/dev/null
    info "  已为 ${ns} 生成随机口令 secret/allinone-credentials（不回显）"
    printf '  取口令：kubectl -n %s get secret allinone-credentials -o jsonpath="{.data.CI_DEMO_PASS}" | base64 -d\n' "$ns"
  fi
  # 聊天页助手的凭据（30-allinone.yaml 里 DSH_TOKEN 指的就是这一份）。
  # 为什么在这里生成、而不是"上线前手工建一次"：清单里的 secretKeyRef 缺这份时，Pod 会直接
  # 卡在 ContainerCreating——比"助手不可用"严重得多，整个环境都起不来。新环境必须有这一份。
  if ! kubectl -n "$ns" get secret dsh-assistant >/dev/null 2>&1; then
    kubectl -n "$ns" create secret generic dsh-assistant \
      --from-literal=token="$(openssl rand -hex 16)" >/dev/null
    info "  已为 ${ns} 生成助手 token secret/dsh-assistant（不回显）"
  fi
}

cmd_list() {
  printf '%-9s %-10s %-15s %-14s %-22s %s\n' ENV BRANCH NAMESPACE 资源名 NFS目录前缀 "NodePort(http/amqp/mgmt)"
  for e in dev dev_red dev_blue; do
    printf '%-9s %-10s %-15s %-14s %-22s %s/%s/%s\n' \
      "$e" "$(of_br "$e")" "$(of_ns "$e")" "$(of_name "$e")" \
      "ci-triage-$(of_suf "$e")-" "$(of_np_http "$e")" "$(of_np_amqp "$e")" "$(of_np_mgmt "$e")"
  done
}

# 分支 → 环境 的反向查询：Jenkins 自动链路（allinone-deploy 按 BRANCH 部署）从这里拿定位，
# 保证「每个分支只允许存在一个环境」的命名唯一来源还是上面那张矩阵——新分支要环境，
# 先在矩阵加行（namespace/资源名/NFS 目录/NodePort），再来这里查；矩阵里没有的分支直接拒绝。
cmd_env_of_branch() { # $1=分支名 → 打印环境名
  local b=$1 e
  for e in dev dev_red dev_blue; do
    [ "$(of_br "$e")" = "$b" ] && { echo "$e"; return 0; }
  done
  die "分支 $b 没有对应环境（矩阵：develop→dev / dev_red→dev_red / dev_blue→dev_blue）；要给新分支建环境先在 allinone_env.sh 矩阵加一行"
}
cmd_info_of_branch() { # $1=分支名 → 打印 "<env> <namespace> <资源名>"
  local e; e=$(cmd_env_of_branch "$1")
  echo "$e $(of_ns "$e") $(of_name "$e")"
}

cmd_status() {
  local e ns name
  for e in ${1:-dev dev_red dev_blue}; do
    env_known "$e" || die "未知环境 $e（dev / dev_red / dev_blue）"
    ns=$(of_ns "$e"); name=$(of_name "$e")
    info "[$e] ns=${ns} name=${name} NodePort $(of_np_http "$e")/$(of_np_amqp "$e")/$(of_np_mgmt "$e")"
    kubectl -n "$ns" get deploy "$name" -o wide --no-headers 2>/dev/null | awk '{printf "  deploy  %-18s %s/%s  image=%s\n",$1,$2,$3,$6}' || true
    kubectl -n "$ns" get pods -l "app.kubernetes.io/name=${name}" -o wide --no-headers 2>/dev/null \
      | awk '{printf "  pod     %-40s %-18s restarts=%s node=%s\n",$1,$3,$4,$8}' || true
    kubectl -n "$ns" get pvc --no-headers 2>/dev/null | awk '{printf "  pvc     %-20s %-8s %s\n",$1,$2,$3}' || true
    kubectl get pv --no-headers 2>/dev/null | grep -E "^ci-triage-$(of_suf "$e")-" \
      | awk '{printf "  pv      %-28s %-9s %s\n",$1,$5,$7}' || true
  done
}

cmd_render() {
  local e=$1 tag=$2
  env_known "$e" || die "未知环境 $e"
  [ -n "$tag" ] || die "render 需要 IMAGE_TAG（构建段结尾的 ##TAG=）"
  for f in "$PV_YAML" "$DEPLOY_YAML" "$NP_YAML"; do
    printf '# ---- %s（环境 %s）\n' "$f" "$e"
    render_file "$f" "$e" "$tag"
  done
}

cmd_deploy() {
  local e=$1 tag=$2 ns name tmp
  env_known "$e" || die "未知环境 $e"
  [ -n "$tag" ] || die "deploy 需要 IMAGE_TAG（构建段结尾的 ##TAG=）"
  ns=$(of_ns "$e"); name=$(of_name "$e")
  info "部署环境 $e（ns=${ns}，name=${name}，tag=${tag}）"
  TMP=$(mktemp -d)
  render_file "$PV_YAML" "$e" "$tag" > "$TMP/pv.yaml"
  render_file "$DEPLOY_YAML" "$e" "$tag" > "$TMP/deploy.yaml"
  render_file "$NP_YAML" "$e" "$tag" > "$TMP/np.yaml"

  info "1) NFS 目录（${NFS_HOST}）"
  ensure_nfs_dirs "$(of_suf "$e")"
  info "2) namespace 与 Secret"
  ensure_ns_infra "$ns"
  info "3) PV/PVC"
  kubectl apply -f "$TMP/pv.yaml"
  info "4) 工作负载"
  kubectl apply -f "$TMP/deploy.yaml"
  info "5) 等就绪（最长 5 分钟）"
  if ! kubectl -n "$ns" rollout status "deploy/${name}" --timeout=300s; then
    printf '\033[31m✗ 没起来。先看这三处：\033[0m\n'
    printf '   kubectl -n %s get pods -l app.kubernetes.io/name=%s -o wide   # 落在哪个节点、是不是 ErrImagePull\n' "$ns" "$name"
    printf '   kubectl -n %s describe pod -l app.kubernetes.io/name=%s | sed -n "/Events:/,\$p"   # 挂不上 PV 看这里\n' "$ns" "$name"
    printf '   kubectl -n %s logs deploy/%s --tail=60\n' "$ns" "$name"
    exit 1
  fi
  info "6) 对外暴露"
  kubectl apply -f "$TMP/np.yaml"
  info "7) 容器内自证"
  # 用业务账号真查一次队列列表：匿名访问管理台返回 401 是正常加固，但把
  # "401"打在部署输出末尾会让人以为部署失败，所以直接验业务能不能看到东西。
  kubectl -n "$ns" exec "deploy/${name}" -- sh -c \
    "curl -fsS -m 5 http://127.0.0.1:8080/readyz && echo" 2>&1 | sed 's/^/  /' || true
  kubectl -n "$ns" exec "deploy/${name}" -- sh -c \
    'n=$(curl -s -m 5 -u "ci_integration:${CI_DEMO_PASS}" "http://127.0.0.1:15672/api/queues/${MQ_VHOST:-ci}" | tr "," "\n" | grep -c "\"name\"")
     echo "管理台 ci_integration 可列队列：${n} 个（HTTP 200 才算通）"' 2>&1 | sed 's/^/  /' || true
  info "完成。外部入口："
  printf '  UI    http://%s:%s/ui/\n  AMQP  amqp://ci_orch:<口令>@%s:%s/ci\n  控制台 http://%s:%s/ （ci_integration / <口令>）\n' \
    "$NFS_HOST" "$(of_np_http "$e")" "$NFS_HOST" "$(of_np_amqp "$e")" "$NFS_HOST" "$(of_np_mgmt "$e")"
  printf '  口令  kubectl -n %s get secret allinone-credentials -o jsonpath="{.data.CI_DEMO_PASS}" | base64 -d\n' "$ns"
}

cmd_expose() {
  local e=$1 ns tmp
  env_known "$e" || die "未知环境 $e"
  TMP=$(mktemp -d)
  render_file "$NP_YAML" "$e" "${IMAGE_TAG:-placeholder}" > "$TMP/np.yaml"
  kubectl apply -f "$TMP/np.yaml"
}

case "${1:-list}" in
  list) cmd_list ;;
  status) cmd_status "${2:-}" ;;
  render) cmd_render "${2:-}" "${3:-}" ;;
  deploy) cmd_deploy "${2:-}" "${3:-}" ;;
  expose) cmd_expose "${2:-}" ;;
  env-of-branch) cmd_env_of_branch "${2:?用法: env-of-branch <branch>}" ;;
  info-of-branch) cmd_info_of_branch "${2:?用法: info-of-branch <branch>}" ;;
  np-http) e="${2:?用法: np-http <env>}"; env_known "$e" || die "未知环境 $e（dev / dev_red / dev_blue）"; of_np_http "$e" ;;
  *) die "用法: $0 {list|status [env]|render <env> <TAG>|deploy <env> <TAG>|expose <env>|env-of-branch <branch>|info-of-branch <branch>|np-http <env>}" ;;
esac
