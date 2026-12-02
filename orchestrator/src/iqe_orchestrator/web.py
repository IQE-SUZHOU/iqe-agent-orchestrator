"""Vue SPA（web-ui 子项目产物）的托管与路径解析。

生产形态：orchestrator 与 SPA 同进程同端口（8080），SPA 挂在 ``/ui/`` 前缀下。
根路径 ``/`` 302 到 ``/ui/``：NodePort 上的书签与部署提示都写在根路径。
``web-ui/dist`` 的查找顺序（每项独立）：

1. 显式环境变量 ``IQE_WEB_DIST``
2. ``<cwd>/web-ui/dist``（editable 安装、仓库根布局）
3. 包内资源 ``<package>/web_dist``（镜像把 dist 拷到这里）

SPA 深链接（/ui/subtasks/xxx 等）由回落到 index.html 实现；服务端前缀
（/api/*、/healthz、/readyz、/metrics、docs）绝不回落——否则 curl 探活
会被 HTML 壳骗过。挂载必须是最后一条路由：先注册的 API/探活先匹配。

缓存：带内容哈希的 /ui/assets/* 长缓存（immutable），HTML 壳一律 ``no-cache``
每次回源校验。缺了这条，浏览器会按 Last-Modified 启发式缓存 index.html，
发版后用户仍看到上一版页面且不发任何请求（详见 CACHE_NO_CACHE 注释）。

大屏（仓库根 ``bigscreen3d/``，纯静态）挂在**同源子路径 ``/bigscreen3d/``**：根路径 ``/`` 仍然
302 到 ``/ui/``，也就是默认入口永远是 IQE，大屏只能从设置页那个入口跳过去。它**不做 SPA 回落**
——打不开就该看见 404。查找顺序同 dist：``IQE_BIGSCREEN_DIR`` → ``<cwd>/bigscreen3d`` → 包内资源。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import FileResponse, Response
from starlette.staticfiles import StaticFiles

log = logging.getLogger("orchestrator.web")

PKG_DIR = Path(__file__).resolve().parent

#: 这些首段路径属于服务端，SPA 不得接管（未命中路由时返回 404 而不是 HTML 壳）。
SERVER_PREFIXES = ("api", "healthz", "readyz", "metrics", "docs", "openapi.json", "redoc")

#: 缓存策略。vite 产物文件名带内容哈希（``assets/index-<hash>.js``），可永久缓存；
#: SPA 壳（``index.html`` 与深链回落到的同一份）必须每次回源校验。
#: 不显式写 Cache-Control 时，浏览器按 Last-Modified 启发式自定新鲜期
#: （约 ``(now - last-modified) / 10``）；镜像里 index.html 的 mtime 是构建时间，
#: 于是发版后旧壳能赖在浏览器里好几个小时且完全不发请求——真踩过：
#: 新版浅色 UI 已上线，用户看到的仍是上一版黑色页面。
CACHE_IMMUTABLE = "public, max-age=31536000, immutable"
CACHE_NO_CACHE = "no-cache"


def cache_control_for(path: str) -> str:
    """带内容哈希的静态资源走 immutable，其余（HTML 壳与回落壳）走 no-cache。"""
    return CACHE_IMMUTABLE if path.startswith("assets/") else CACHE_NO_CACHE


def find_dist() -> Path | None:
    explicit = os.environ.get("IQE_WEB_DIST", "").strip()
    candidates = [Path(explicit).expanduser()] if explicit else []
    candidates += [Path.cwd() / "web-ui" / "dist", PKG_DIR / "web_dist"]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return None


class SpaStaticFiles(StaticFiles):
    """/ui/{path} 下：真实静态文件直出；SPA 前端路由回落到 index.html。"""

    def __init__(self, directory: Path, html_index: str = "index.html") -> None:
        self._index_name = html_index
        super().__init__(directory=str(directory), html=True)

    async def get_response(self, path: str, scope) -> Response:
        first = path.split("/", 1)[0]
        if first in SERVER_PREFIXES:
            return PlainTextResponse("not found", status_code=404)
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404:
                raise
            # 前端路由（/ui/subtasks/xxx、/ui/plans）：回落到 SPA 壳
            index = Path(str(self.directory)) / self._index_name
            if index.is_file():
                return FileResponse(
                    index,
                    media_type="text/html",
                    headers={"Cache-Control": CACHE_NO_CACHE},
                )
            raise
        response.headers.setdefault("Cache-Control", cache_control_for(path))
        return response


def mount_web_ui(app: FastAPI) -> Path | None:
    """把 Vue dist 挂到 /ui/*；返回实际使用的 dist 目录，未构建则只挂提示页。"""
    dist = find_dist()
    if dist is None:
        log.warning(
            "web-ui dist 不存在：先 `cd web-ui && npm run build`，或用 IQE_WEB_DIST 指定 dist 目录"
        )

        @app.get("/")
        async def ui_missing() -> PlainTextResponse:
            return PlainTextResponse(
                "web-ui 未构建：cd web-ui && npm run build（或 IQE_WEB_DIST 指定 dist 目录）",
                status_code=503,
            )

        return None

    # 最后注册：/api/* 与探活端点等先匹配，其余 /ui/* 走静态文件 + SPA 回落。
    app.mount("/ui", SpaStaticFiles(dist), name="ui")

    # 根路径是大家的实际入口（NodePort 书签、deploy.sh 提示都写在根上）。
    # 挂 SPA 之后根路径本身没有路由，浏览器打开 http://<host>:30099/ 会拿到
    # 一坨 JSON 404，所以统一 302 到 /ui/。用 RedirectResponse 而不是 rewrite：
    # SPA 的 vite base 与 history base 都是 /ui/，地址栏留在 /ui/ 才不会有
    # 相对资源解析问题。
    @app.get("/", include_in_schema=False)
    async def ui_root() -> RedirectResponse:
        return RedirectResponse(url="/ui/", status_code=302)

    log.info("web_ui_mounted dist=%s", dist)
    return dist


def find_bigscreen3d() -> Path | None:
    explicit = os.environ.get("IQE_BIGSCREEN_DIR", "").strip()
    candidates = [Path(explicit).expanduser()] if explicit else []
    candidates += [Path.cwd() / "bigscreen3d", PKG_DIR / "bigscreen_dist"]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return None


def mount_bigscreen3d(app: FastAPI) -> Path | None:
    """把大屏静态目录挂到 /bigscreen3d/*（IQE 同源子路径）。

    与 SPA 的区别：这里**没有回落**。静态文件打不开就是 404，不能拿 IQE 的 HTML 壳冒充大屏可用。
    """
    directory = find_bigscreen3d()
    if directory is None:
        log.warning(
            "bigscreen3d 目录不存在，/bigscreen3d 不挂载（IQE_BIGSCREEN_DIR 可显式指定；没有大屏不影响 IQE）"
        )
        return None

    @app.get("/bigscreen3d", include_in_schema=False)
    async def bigscreen_redirect() -> RedirectResponse:
        # 没有尾斜杠时，index.html 里的相对资源（css/style.css、js/main.js）会解析到根路径上
        return RedirectResponse(url="/bigscreen3d/", status_code=302)

    app.mount("/bigscreen3d", StaticFiles(directory=str(directory), html=True), name="bigscreen3d")
    log.info("bigscreen3d_mounted dir=%s", directory)
    return directory
