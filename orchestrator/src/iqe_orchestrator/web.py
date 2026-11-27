"""Vue SPA（web-ui 子项目产物）的托管与路径解析。

生产形态：orchestrator 与 SPA 同进程同端口（8080），SPA 挂在 ``/ui/`` 前缀下。
根路径 ``/`` 302 到 ``/ui/``：NodePort 上的书签与部署提示都写在根路径。
``web-ui/dist`` 的查找顺序（每项独立）：

1. 显式环境变量 ``IQE_WEB_DIST``
2. ``<cwd>/web-ui/dist``（editable 安装、仓库根布局）
3. 包内资源 ``<package>/web_dist``（镜像把 dist 拷到这里）

SPA 深链接（/ui/cases/xxx 等）由回落到 index.html 实现；服务端前缀
（/api/*、/healthz、/readyz、/metrics、docs）绝不回落——否则 curl 探活
会被 HTML 壳骗过。挂载必须是最后一条路由：先注册的 API/探活先匹配。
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
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404:
                raise
            # 前端路由（/ui/cases/xxx、/ui/plans）：回落到 SPA 壳
            index = Path(str(self.directory)) / self._index_name
            if index.is_file():
                return FileResponse(index, media_type="text/html")
            raise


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
