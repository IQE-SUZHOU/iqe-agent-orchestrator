#!/usr/bin/env bash
# 一条龙：构建 → 推 Harbor → 部署到 ci-triage（复用 infra-database 的 RabbitMQ / Postgres）。
# 用法：bash deploy/deploy.sh        TAG=xxx bash deploy/deploy.sh
#
# 两段各自也能单独跑（Jenkins 就是这么拆开的，别在这里另写一套）：
#   bash deploy/build_image.sh                       # 只构建 + 推 Harbor，不碰集群
#   IMAGE_TAG=<tag> bash deploy/deploy_image.sh      # 只把一个已有镜像部署上去
# 两个任务的分工见 deploy/jenkins/README.md。
set -euo pipefail
cd "$(dirname "$0")/.."

bash deploy/build_image.sh

# build_image.sh 把 tag / digest 落在 .last_build 里，这里取来接着部署（不要自己猜 tag）
# shellcheck disable=SC1091
. deploy/.last_build
export TAG IMAGE
bash deploy/deploy_image.sh
