---
name: harbor-site-ops
description: 用 web_fetch 操作内网 Harbor 镜像仓库（172.31.0.3:7777）：盘点项目/仓库/标签、查 artifact 详情。读操作默认允许，删标签等写操作必须先向用户报备。
whenToUse: 用户提到 Harbor、镜像仓库、registry、镜像标签盘点，且会话只有 web_fetch 工具时。
---

# Harbor 站点操作（只靠 web_fetch）

基址：`http://172.31.0.3:7777`（需已在 `siteops` 的 `allowHosts` 中）。
Harbor API 前缀：`/api/v2.0`。所有响应是 JSON，按原文返回。

## 只读盘点（可直接调用）

| 目的 | URL |
|---|---|
| 项目列表 | `/api/v2.0/projects?page=1&page_size=20` |
| 某项目的仓库 | `/api/v2.0/projects/{project}/repositories?page=1&page_size=20` |
| 某仓库的标签 | `/api/v2.0/projects/{project}/repositories/{repo}/artifacts?page=1&page_size=20` |
| 某 tag 是否存在 | `/api/v2.0/projects/{project}/repositories/{repo}/artifacts?tags={tag}` |
| artifact 详情（含 size/push_time） | `/api/v2.0/projects/{project}/repositories/{repo}/artifacts/{artifact_id}` |
| 全局搜索仓库 | `/api/v2.0/search?q={keyword}` |
| 系统健康 | `/api/v2.0/health` |

仓库名含 `/` 时（如 `library/ci-triage-allinone`），在 URL 里写成 `%2F`：
`/api/v2.0/projects/library/repositories/ci-triage-allinone/artifacts`

## 写操作（先报备，一次一个）

| 目的 | URL |
|---|---|
| 删除某个 artifact（即删标签） | `.../artifacts/{artifact_id}?_method=DELETE` |
| 删除整个仓库 | `/api/v2.0/projects/{project}/repositories/{repo}?_method=DELETE` |
| 给标签打 tag | `.../artifacts/{artifact_id}/tags?_method=POST&_body_b64=<base64 of {"name":"new-tag"}>` |

纪律：删除类操作前必须先 GET 到该 artifact 的 `id`、`size`、`push_time`，并在回复中把完整 URL 与影响范围写出来。

## 常见坑

- 未鉴权时写操作返回 401/403：此时应报告「需要宿主侧注入凭据」，不要尝试在 URL 里塞 token。
- 分页默认很小，长列表用 `page_size=100` 并翻页，不要指望一次拿全。
- Harbor 的 `current_user_role_ids: null` 表示当前身份无该项目权限。
