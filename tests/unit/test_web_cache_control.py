"""为什么这组测试存在：SPA 壳被浏览器缓存住，发版后用户看到的还是上一版页面。

线上真实踩过：新版浅色 UI 已经部署进 Pod（`/ui/` 返回的 index.html 与资产 md5
都和新构建逐字节一致），用户打开 http://<host>:30099/ui/ 仍是上一版黑色控制台，
Network 面板里一个请求都没有。根因是 /ui/* 的响应只带 ETag / Last-Modified，
没有 Cache-Control——浏览器于是按启发式 `(now - Last-Modified) / 10` 自定新鲜期，
而镜像里 index.html 的 mtime 是构建时间，新鲜期轻松到小时级。

钉死三件事：
1) HTML 壳（`/ui/`、`/ui/index.html`、深链回落）必须 `no-cache`，每次都回源校验；
2) 只有带内容哈希的 `/ui/assets/*` 才允许 immutable 长缓存；
3) 服务端前缀不受影响：`/api/*` 未命中仍是 404，绝不吐 HTML 壳骗过探活。
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from iqe_orchestrator.web import (
    CACHE_IMMUTABLE,
    CACHE_NO_CACHE,
    cache_control_for,
    mount_web_ui,
)

pytestmark = pytest.mark.unit


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    """造一份最小 dist，用 IQE_WEB_DIST 指给 find_dist（优先级最高）。"""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text(
        '<!doctype html><title>IQE ORCHESTRATOR</title><div id="app"></div>', encoding="utf-8"
    )
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    monkeypatch.setenv("IQE_WEB_DIST", str(tmp_path))

    app = FastAPI()

    @app.get("/api/ping")
    async def ping() -> dict:
        return {"ok": True}

    assert mount_web_ui(app) == tmp_path
    return TestClient(app)


def test_cache_control_for_pure_function() -> None:
    assert cache_control_for("assets/index-abc123.js") == CACHE_IMMUTABLE
    assert cache_control_for("index.html") == CACHE_NO_CACHE
    assert cache_control_for("") == CACHE_NO_CACHE  # /ui/ 本身
    assert cache_control_for("subtasks/01ABC") == CACHE_NO_CACHE  # 回落壳


def test_html_shell_is_no_cache(client: TestClient) -> None:
    for path in ("/ui/", "/ui/index.html"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert "text/html" in resp.headers["content-type"], path
        assert resp.headers["cache-control"] == CACHE_NO_CACHE, path


def test_deep_link_fallback_shell_is_no_cache(client: TestClient) -> None:
    """深链回落到壳：拿到的仍是 HTML，也必须 no-cache，否则刷新也出不来新壳。"""
    resp = client.get("/ui/subtasks/01M8NGX4R0AG3MYRS555F6SFYG")
    assert resp.status_code == 200
    assert 'id="app"' in resp.text
    assert resp.headers["cache-control"] == CACHE_NO_CACHE


def test_hashed_assets_may_cache_forever(client: TestClient) -> None:
    resp = client.get("/ui/assets/index-abc123.js")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == CACHE_IMMUTABLE


def test_server_prefixes_never_return_html(client: TestClient) -> None:
    """回归保护：缓存改动不能把 /api/* 变成 HTML 壳。"""
    assert client.get("/api/ping").json() == {"ok": True}
    miss = client.get("/api/nope")
    assert miss.status_code == 404
    assert "text/html" not in miss.headers.get("content-type", "")
