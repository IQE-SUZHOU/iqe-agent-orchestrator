# 全自包含演示镜像：Postgres + RabbitMQ + 编排层 + DSH 助手装在同一镜像里。
# **不含 agents（2026-12-08 收口）**：消费端（mock 或真实）不属于编排层服务；
# q.agent.* 没人消费时任务停在「等待补料」，要闭环就用仓库 agents/ 单独构建。
#
# **含 DSH 助手（2026-12-10 用户口径：助手与编排层同一镜像）**：聊天页要调的助手
# （openHarness 精简运行时，profile webfetch-webapi）就跑在本容器里，只监听 127.0.0.1:3401，
# 不进 Service、不给 NodePort —— 它的工具闸门（web_fetch 白名单、只读 SQL、写侧守卫）因此
# 留在容器内部，对外只见 8080；助手反过来用回环打编排层的模型网关与库（问数顺带就通了：
# 分体形态时 all-in-one 的 PG 只对内监听，别的 pod 根本连不上）。
#
# 用途：给实现人员/评审「docker run 一条命令就能跑起编排层 + 台账 + UI + 大屏」的环境，
# 不需要连集群里的 infra-database（PG / MQ 都在容器内）。
#
#   docker build -f deploy/allinone/Dockerfile -t iqe-agent-orchestrator-allinone:dev .
#   docker run -d -p 18080:8080 -p 15672:15672 --name ci-allinone iqe-agent-orchestrator-allinone:dev
#   （助手端口不映射：它在容器回环上，只有同容器的编排层调得到）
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

# ---------- 助手侧 node 运行时基座 ----------
# 只要 node 本体，不要 npm：DSH 需要 node 22（fetch、新 API），Debian 自带的是 18。
# node:22-slim 与 python:3.12-slim 同为 Debian 12（同一 glibc / libstdc++ 族），二进制拷过去能跑；
# 下面紧跟一条 `node -v` 当场自证，不兼容就构建失败，不留到运行时才发现。
FROM node:22-slim AS nodert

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
# agents 不再拷装（2026-12-08 收口，用户口径：消费端不需要打入编排层服务）。
# 历史上的 RUN_MOCK_AGENTS 开关已随 entrypoint 一起删除；mode 清单（账号/队列）改从
# iqe_orchestrator.common.bus_config 读——星型权限的 13 个账号照建，q.agent.* 留给外部 Agent。
# 3D 大屏静态页（/bigscreen3d/）：容器里没有仓库根目录，只能按第 3 优先级装成包内
# bigscreen_dist。漏掉这行的现象：启动日志一句「bigscreen3d 目录不存在」+ 访问 404。
COPY bigscreen3d ./orchestrator/src/iqe_orchestrator/bigscreen_dist
RUN python -m pip install --no-cache-dir ./orchestrator && rm -rf /build

# 运行用户：python 进程用 10001（只有编排层 1 个）；
# postgres / rabbitmq 由各自的系统用户跑（entrypoint 里用 runuser 切）
RUN useradd -r -u 10001 appuser \
    && mkdir -p /var/lib/ci-triage/plans /var/log/ci-triage \
    && chown -R appuser:appuser /var/lib/ci-triage /var/log/ci-triage

COPY deploy/allinone/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

# ---------- DSH 助手（openHarness 精简运行时）：与编排层同容器、只听 127.0.0.1 ----------
# 依赖树不走 npm：直接解 openHarness/vendor 里那份离线运行时包（先验 SHA256SUMS 再解）。
# 两个好处写明白：① 构建不需要 registry（离线环境可复现）；② 镜像里的依赖树就是本机
# 验收过的那棵树（239 包、审计脚本 0 缺口），不会构建期又解析出另一套版本来。
COPY --from=nodert /usr/local/bin/node /usr/local/bin/node
COPY openHarness/vendor/ /tmp/ohvendor/
RUN mkdir -p /app/openHarness/runtime \
    && cd /tmp/ohvendor && sha256sum -c SHA256SUMS \
    && tar -xzf "$(ls openHarness-runtime-*.tar.gz | head -1)" -C /app/openHarness/runtime \
    && rm -rf /tmp/ohvendor \
    && node -v \
    && ls /app/openHarness/runtime/node_modules/@deepseek-ai/dsh/lib/bin.js
# profile（含 siteops-fetch / write-guard / web-integration 的 .mjs）与技能目录；
# profiles/webfetch-webapi/node_modules 是指向运行时树的符号链接（profile 就地 require）。
COPY openHarness/profiles/ /app/openHarness/profiles/
COPY openHarness/skills/ /app/openHarness/skills/
# 只带这一支脚本：entrypoint 要用它把技能里的 <BASE> 换成本实例的编排层地址。
# 整棵 scripts/ 不进镜像（那是开发用的探针与测试），漏了这一支就是"改了但线上不生效"。
COPY openHarness/scripts/render-skills.sh /app/openHarness/scripts/render-skills.sh
RUN ln -sfn /app/openHarness/runtime/node_modules /app/openHarness/profiles/webfetch-webapi/node_modules \
    && mkdir -p /data/dsh-home \
    && chown -R appuser:appuser /app/openHarness /data/dsh-home
# 为什么连 /app/openHarness 整棵都要 chown 给 appuser（2026-12-10 实测）：harness 启动时会把
# 合并后的 cordis.yml 与 .plugin-manager **写回 profile 目录**，profile 归 root 时助手当场
# `Error: EACCES: permission denied, open '/data/dsh-home/profiles/webfetch-webapi/cordis.yml'`
# 退出（看门狗拉到第 6 次放弃）。这些写入是短命的容器态，不需要 PVC。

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

# 助手开关与端口（entrypoint 读它）。DSH_ASSISTANT=off 就完全不起助手进程——
# 想只要编排层的环境（比如给外部 agent 做对接测试）用这一条关掉，不用改镜像。
ENV DSH_ASSISTANT=on \
    DSH_ASSISTANT_PORT=3401

# 3401 故意不写进 EXPOSE，也不进 Service / NodePort：助手只跑在容器回环上。
EXPOSE 8080 5432 5672 15672 15692

# tini 做 PID 1：容器里的 postgres/rabbitmq 都是后台子进程，需要有人收尸
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]