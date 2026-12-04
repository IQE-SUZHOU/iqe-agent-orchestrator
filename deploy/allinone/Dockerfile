# 全自包含演示镜像：Postgres + RabbitMQ + 编排层 + 12 个 Agent 进程装在同一镜像里。
#
# 用途：给实现人员/评审「docker run 一条命令就能跑完整 12 阶段流水线」的环境，
# 不需要连集群里的 infra-database（PG / MQ 都在容器内）。
#
#   docker build -f deploy/allinone/Dockerfile -t iqe-agent-orchestrator-allinone:dev .
#   docker run -d -p 18080:8080 -p 15672:15672 --name ci-allinone iqe-agent-orchestrator-allinone:dev
#
# 注意：镜像内跑的是 mock 剧本 + 演示口令（默认 ci-demo-pass），仅供演示/参考，
# 不要当作生产镜像使用（生产请用根目录 Dockerfile：无状态进程 + 外部 PG/MQ）。

# ---------- 前端构建阶段：web-ui（Vue3 + Naive UI） → web_dist 静态产物 ----------
FROM node:22-alpine AS webui
WORKDIR /build/web-ui
COPY web-ui/package.json web-ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web-ui/ ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8

# ---------- 构建指纹参数（由 deploy/build_allinone.sh 从 tools/build_stamp.py 取）----------
# 演示镜像也要能被问出「你是哪一版、哪一次构建」：演示现场报障时，这是第一句要问的话。
# 默认空串：留空时 buildinfo.py 退回包声明 __version__，界面写「没有构建号」而不是假 unknown。
ARG IQE_VERSION=""
ARG IQE_BUILD_NUMBER=""
ARG IQE_GIT_SHA=""
ARG IQE_BUILT_AT=""
ARG IQE_IMAGE=""

# postgresql：内置库（默认 15）；rabbitmq-server：内置 broker；curl 用于就绪探针
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        postgresql rabbitmq-server curl procps tini \
    && rm -rf /var/lib/apt/lists/* \
    && rabbitmq-plugins enable --offline rabbitmq_management

WORKDIR /build

# 先只拷打包所需文件：改代码不会让依赖安装层失效
COPY orchestrator/pyproject.toml orchestrator/MANIFEST.in orchestrator/README.md ./orchestrator/
COPY orchestrator/src ./orchestrator/src
# Vue SPA 产物随包安装（web.py find_dist：包内 web_dist）
COPY --from=webui /build/web-ui/dist ./orchestrator/src/iqe_orchestrator/web_dist
# Agent 代码照装（2026-12-01 合并时定）：develop 把 Agent 从镜像里删掉是对的——
# 业务自主对接之后，mock 不该抢真团队的命令。但 entrypoint 的 RUN_MOCK_AGENTS=1
# 要求镜像里能 import iqe_agents（演示、上线自证、冒烟都靠它把链路跑通）。
# 默认不起进程 = 行为与"不含 Agent 的镜像"完全一致；要跑才跑。
COPY agents/pyproject.toml agents/MANIFEST.in agents/README.md ./agents/
COPY agents/src ./agents/src
# 3D 大屏静态页（/bigscreen3d/）：容器里没有仓库根目录，只能按第 3 优先级装成包内
# bigscreen_dist。漏掉这行的现象：启动日志一句「bigscreen3d 目录不存在」+ 访问 404。
COPY bigscreen3d ./orchestrator/src/iqe_orchestrator/bigscreen_dist
RUN python -m pip install --no-cache-dir ./orchestrator ./agents && rm -rf /build

# 运行用户：python 进程用 10001（编排层 1 个 + RUN_MOCK_AGENTS=1 时的 12 个 mock）；
# postgres / rabbitmq 由各自的系统用户跑（entrypoint 里用 runuser 切）
RUN useradd -r -u 10001 appuser \
    && mkdir -p /var/lib/ci-triage/plans /var/log/ci-triage \
    && chown -R appuser:appuser /var/lib/ci-triage /var/log/ci-triage

COPY deploy/allinone/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

# ---------- 构建指纹落盘（放在 pip install / apt 之后，不打断依赖层缓存）----------
RUN mkdir -p /etc/iqe \
    && printf '{"version":"%s","build_number":"%s","git_sha":"%s","built_at":"%s","image":"%s"}\n' \
         "$IQE_VERSION" "$IQE_BUILD_NUMBER" "$IQE_GIT_SHA" "$IQE_BUILT_AT" "$IQE_IMAGE" \
         > /etc/iqe/build_info.json \
    && cat /etc/iqe/build_info.json
LABEL io.iqe.version="$IQE_VERSION" \
      io.iqe.build-number="$IQE_BUILD_NUMBER" \
      io.iqe.git-sha="$IQE_GIT_SHA" \
      org.opencontainers.image.title="iqe-agent-orchestrator-allinone" \
      org.opencontainers.image.revision="$IQE_GIT_SHA" \
      org.opencontainers.image.created="$IQE_BUILT_AT"
ENV IQE_VERSION=$IQE_VERSION \
    IQE_BUILD_NUMBER=$IQE_BUILD_NUMBER \
    IQE_GIT_SHA=$IQE_GIT_SHA \
    IQE_BUILT_AT=$IQE_BUILT_AT \
    IQE_IMAGE=$IQE_IMAGE

# 演示口令：可用 -e CI_DEMO_PASS=xxx 覆盖；PG 口令同源（容器内只监听 127.0.0.1）
ENV CI_DEMO_PASS=ci-demo-pass \
    HTTP_PORT=8080 \
    PLANS_DIR=/var/lib/ci-triage/plans \
    MOCK_SCENARIO=default \
    MOCK_LLM_ENABLED=true \
    LOG_JSON=false \
    LOG_LEVEL=info \
    REPORT_TZ=UTC \
    SCHEDULER_ENABLED=true \
    MONITOR_SCAN_INTERVAL_S=3600 \
    SCAN_STARTUP_DELAY_S=3600 \
    STAGE_TIMEOUT_S=30 \
    STAGE_MAX_ATTEMPTS=2 \
    MAX_REVIEW_LOOPS=2

EXPOSE 8080 5432 5672 15672 15692

# tini 做 PID 1：容器里的 postgres/rabbitmq 都是后台子进程，需要有人收尸
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]