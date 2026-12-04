# 一份镜像装三个子项目：orchestrator + agents + web-ui（Vue SPA 静态产物），
# 靠不同 console script 起 13 个进程（1 编排 + 12 个 Agent，一个 mode 一个进程）；
# 编排层在 /ui/* 托管 Vue SPA，在 /bigscreen3d/* 托管 3D 大屏静态页。
# 需要真正隔离时，可分别用 orchestrator/ 或 agents/ 单独构建（各自都带一份 common 层）。

# ---------- 前端构建阶段：web-ui（Vue3 + Naive UI） → web_dist 静态产物 ----------
FROM node:22-alpine AS webui
WORKDIR /build/web-ui
COPY web-ui/package.json web-ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web-ui/ ./
RUN npm run build          # vue-tsc 类型检查 + vite build → dist/

# ---------- 运行时镜像 ----------
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# ---------- 构建指纹参数（由 deploy/build_image.sh 从 tools/build_stamp.py 取）----------
# Version 来自仓库根 VERSION（手动维护）；Build Number 就是这次构建的镜像 tag 去掉
# v<version>- 之后那一段，于是「构建号 ↔ 镜像」是恒等关系：Harbor 里按 tag 搜就到那次构建。
# 默认空串而不是 "unknown"：留空时 buildinfo.py 会退回包声明 __version__，
# 界面显示的是真实包版本 + 「没有构建号」，而不是一个假的 unknown。
ARG IQE_VERSION=""
ARG IQE_BUILD_NUMBER=""
ARG IQE_GIT_SHA=""
ARG IQE_BUILT_AT=""
ARG IQE_IMAGE=""

WORKDIR /build

# 先只拷打包所需文件：改代码不会让依赖安装层失效
COPY orchestrator/pyproject.toml orchestrator/MANIFEST.in orchestrator/README.md ./orchestrator/
COPY orchestrator/src ./orchestrator/src
COPY agents/pyproject.toml agents/MANIFEST.in agents/README.md ./agents/
COPY agents/src ./agents/src
# Vue SPA 产物拷进包内资源目录（pip install 时随包一起装进 site-packages；
# web.py 的 find_dist 第 3 优先级：包内 web_dist）
COPY --from=webui /build/web-ui/dist ./orchestrator/src/iqe_orchestrator/web_dist
# 3D 大屏静态页（/bigscreen3d/）。仓库根目录不进镜像，所以 web.py 的第 2 优先级
# （cwd/bigscreen3d，本机跑 scripts/run_local.sh 时用的就是它）在线上命中不了，
# 必须按第 3 优先级装成包内 bigscreen_dist；漏掉这一行的现象是
# 启动日志一句 "bigscreen3d 目录不存在，/bigscreen3d 不挂载" + 访问 404。
COPY bigscreen3d ./orchestrator/src/iqe_orchestrator/bigscreen_dist
RUN python -m pip install --no-cache-dir ./orchestrator ./agents

RUN useradd -r -u 10001 appuser \
    && mkdir -p /var/lib/ci-triage \
    && chown -R appuser:appuser /var/lib/ci-triage

# ---------- 构建指纹落盘（放在 pip install 之后）----------
# 这几个参数每次构建都变；放在依赖层之前会让 docker 每次都重装依赖。
# /etc/iqe/build_info.json 是 buildinfo.py 的第 2 优先级（第 1 是环境变量，第 3 是包目录）。
RUN mkdir -p /etc/iqe \
    && printf '{"version":"%s","build_number":"%s","git_sha":"%s","built_at":"%s","image":"%s"}\n' \
         "$IQE_VERSION" "$IQE_BUILD_NUMBER" "$IQE_GIT_SHA" "$IQE_BUILT_AT" "$IQE_IMAGE" \
         > /etc/iqe/build_info.json \
    && cat /etc/iqe/build_info.json
ENV IQE_VERSION=$IQE_VERSION \
    IQE_BUILD_NUMBER=$IQE_BUILD_NUMBER \
    IQE_GIT_SHA=$IQE_GIT_SHA \
    IQE_BUILT_AT=$IQE_BUILT_AT \
    IQE_IMAGE=$IQE_IMAGE
# 让「构建号 → 镜像」在 docker inspect / Harbor 里也能直接看到（不用跑起来问接口）：
# io.iqe.build-number 与镜像 tag 去掉 v<version>- 之后那一段是同一个字符串。
LABEL io.iqe.version="$IQE_VERSION" \
      io.iqe.build-number="$IQE_BUILD_NUMBER" \
      io.iqe.git-sha="$IQE_GIT_SHA" \
      org.opencontainers.image.title="iqe-agent-orchestrator" \
      org.opencontainers.image.revision="$IQE_GIT_SHA" \
      org.opencontainers.image.created="$IQE_BUILT_AT"

# runAsNonRoot: true 时 kubelet 必须能验证「运行用户不是 root」：
# USER 写用户名（appuser）会被拒绝——"image has non-numeric user (appuser)"。写 UID。
USER 10001

EXPOSE 8080
# 默认是编排层；12 个 Agent 由 Deployment 覆盖 command（AGENT_MODE=<mode> + ci-agent-<stage>）
CMD ["ci-orchestrator"]
