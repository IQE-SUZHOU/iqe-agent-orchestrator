"""Vue SPA 托管行为冒烟：不连 Postgres、不连 broker，用 ASGI 直连验证 web.py 的托管契约。

为什么单独一个工具：`make test-integration` 要 broker 才跑得起，而 SPA 托管这类错误
（深链不回落、/api 被 HTML 壳骗过、vite base 与 history base 不一致）应该几秒内可判定。
它只依赖已构建的 dist：先 `make web-ui`，或用 ``IQE_WEB_DIST`` 指定目录。

用法：
  make ui-hosting                              # 按 cwd 找 web-ui/dist
  IQE_WEB_DIST=/path/to/dist make ui-hosting
"""

from __future__ import annotations

import asyncio
import os
import re
import sys

import httpx
from fastapi import FastAPI

from iqe_orchestrator.web import mount_bigscreen3d, mount_web_ui

app = FastAPI()


@app.get("/api/cases")
async def fake_cases() -> dict:
    return {"items": [], "note": "fake api route"}


@app.get("/healthz")
async def fake_healthz() -> dict:
    return {"status": "ok"}


dist = mount_web_ui(app)  # 必须最后注册（内部实现如此）
if dist is None:
    print("FAIL: dist 未找到（先 npm run build）")
    sys.exit(1)
print(f"dist = {dist}")

bigscreen = mount_bigscreen3d(app)
if bigscreen is None:
    print("SKIP: bigscreen3d 目录不存在，本轮不校验 /bigscreen3d（IQE 本身不受影响）")
else:
    print(f"bigscreen3d = {bigscreen}")

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'} {name} {detail}")
    if not ok:
        failures.append(name)


async def main() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.get("/", follow_redirects=False)
        check(
            "GET / 302 → /ui/",
            r.status_code == 302 and r.headers.get("location") == "/ui/",
            f"({r.status_code} {r.headers.get('location')})",
        )

        r = await c.get("/ui/")
        html = r.text
        check(
            "GET /ui/ 返回 SPA 壳",
            r.status_code == 200 and 'id="app"' in html,
            f"({r.status_code}, {len(html)} 字节)",
        )

        asset = re.search(r'src="(/ui/assets/[^"]+\.js)"', html)
        check(
            "index.html 引用 /ui/assets/*.js（vite base 正确）",
            asset is not None,
            f"({asset.group(1) if asset else '没有 script'})",
        )

        if asset:
            r = await c.get(asset.group(1))
            check(
                "真实 JS 资产直出",
                r.status_code == 200 and "text/javascript" in r.headers.get("content-type", ""),
                f"({r.status_code} {r.headers.get('content-type')})",
            )

        css = re.search(r'href="(/ui/assets/[^"]+\.css)"', html)
        if css:
            r = await c.get(css.group(1))
            check("真实 CSS 资产直出", r.status_code == 200, f"({r.status_code})")

        # /ui/bus（Event Bus 配置页）、/ui/debug（「点我试试」）、/ui/scans（巡检计划页）也在名单里：
        # 页面在接口缺失时用本机兜底数据渲染，所以刷新必须落回 SPA 壳而不是 404。
        for deep in [
            "/ui/tasks",
            "/ui/reports",
            "/ui/ops",
            "/ui/cases/abc123",
            "/ui/settings",
            "/ui/bus",
            "/ui/debug",
            "/ui/scans",
            "/ui/不存在的路由",
        ]:
            r = await c.get(deep)
            check(
                f"深链回落 {deep}",
                r.status_code == 200 and 'id="app"' in r.text,
                f"({r.status_code})",
            )

        r = await c.get("/ui/api/cases")
        check(
            "服务端前缀不被 SPA 接管（/ui/api/*）",
            r.status_code == 404 and "not found" in r.text,
            f"({r.status_code})",
        )

        r = await c.get("/api/cases")
        check(
            "API 优先于 SPA（/api/cases 命中 API 路由）",
            r.status_code == 200 and r.json().get("note") == "fake api route",
            f"({r.status_code})",
        )

        r = await c.get("/healthz")
        check(
            "探活端点未被劫持",
            r.status_code == 200 and r.json().get("status") == "ok",
            f"({r.status_code})",
        )

        r = await c.get("/nope")
        check("非 /ui 前缀的未知路径 404", r.status_code == 404, f"({r.status_code})")

        r = await c.get("/ui")
        check("GET /ui（无斜杠）可用", r.status_code in (200, 307), f"({r.status_code})")

        r = await c.get("/bigscreen3d")
        check(
            "默认入口仍是 IQE：/bigscreen3d 无斜杠时 302 到 /bigscreen3d/",
            r.status_code == 302 and r.headers.get("location") == "/bigscreen3d/",
            f"({r.status_code} {r.headers.get('location')})",
        )

        if bigscreen is not None:
            r = await c.get("/bigscreen3d/")
            # 判据用大屏自己的标题：bigscreen3d/index.html 里也有 id="app"，不能拿它当 SPA 判据
            check(
                "GET /bigscreen3d/ 返回的是大屏页（标题对得上）",
                r.status_code == 200 and "星际驿站" in r.text and "three" in r.text.lower(),
                f"({r.status_code}, {len(r.text)} 字符)",
            )

            r = await c.get("/bigscreen3d/js/main.js")
            check(
                "大屏 JS 直出且 MIME 正确",
                r.status_code == 200 and "text/javascript" in r.headers.get("content-type", ""),
                f"({r.status_code} {r.headers.get('content-type')})",
            )

            # 大屏吃真数据靠这一个模块；它没被托管出去，屏上就还是模拟数
            r = await c.get("/bigscreen3d/js/live.js")
            check(
                "实时层 live.js 在托管范围内（且真带着接口地址）",
                r.status_code == 200
                and "text/javascript" in r.headers.get("content-type", "")
                and "/ws/bigscreen" in r.text
                and "/api/bigscreen/snapshot" in r.text,
                f"({r.status_code})",
            )

            r = await c.get("/bigscreen3d/不存在.js")
            check(
                "大屏路径不做 SPA 回落（缺失文件 404 而不是 HTML 壳）",
                r.status_code == 404 and 'id="app"' not in r.text,
                f"({r.status_code})",
            )

    print()
    if failures:
        print(f"结果：{len(failures)} 项失败 -> {failures}")
        sys.exit(1)
    print("结果：托管契约全部通过")


if __name__ == "__main__":
    print(
        "dist 查找：IQE_WEB_DIST =",
        os.environ.get("IQE_WEB_DIST") or "(未设置，按 cwd 找 web-ui/dist)",
    )
    asyncio.run(main())
