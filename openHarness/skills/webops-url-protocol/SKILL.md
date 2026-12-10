---
name: webops-url-protocol
description: 只用 web_fetch 一个工具操作网站功能的 URL 协议：如何在 URL 里声明 HTTP 方法、请求体、原始文本返回，以及内网主机白名单。任何「调用某站点 API / 触发某站点动作」的任务先读本技能。
whenToUse: 用户要求调用内网/外网站点 API、触发构建、改配置、盘点资源，而当前会话只有 web_fetch 工具可用时。
---

# 只用 URL 工具操作站点（web_fetch 扩展协议）

当前 profile 只挂载了一个执行型工具：`web_fetch`。它的抓取后端被替换为 `siteops` provider，
因此 `web_fetch` 除了读页面，还能**指定 HTTP 方法、携带请求体、注入宿主侧凭据**。
所有约定都写在 URL 的查询参数里，provider 在发送前会把这些控制参数剥掉，目标站点看到的仍是干净的 API URL。

## 控制参数

| 参数 | 含义 | 默认 |
|---|---|---|
| `_method` | `GET` / `POST` / `PUT` / `PATCH` / `DELETE` / `HEAD` | `GET` |
| `_body` | 请求体原文（URL 编码） | 无 |
| `_body_b64` | 请求体的 base64（优先于 `_body`，适合 JSON、含特殊字符的内容） | 无 |
| `_ctype` | `Content-Type` | `application/json` |

要点：

1. **GET/HEAD 不会携带请求体**，即使 URL 里写了 `_body` 也会被忽略。
2. 方法不是 GET 时，请求体会按 `_ctype` 声明的类型发送。
3. 凭据不出现在 URL、prompt、会话日志里：`Authorization` / `Cookie` 等头由 provider 按主机从配置注入。
4. 主机白名单在配置里（`allowHosts`）。不在名单内的主机直接返回 `WEB_BLOCKED_URL`，**错误里会把这一运行时实际放行的主机列出来——照它改一次，别猜第二个名字**；`"*"` 表示允许全部。
5. 响应 `Content-Type` 为 HTML 时会被转成 Markdown；JSON/XML/纯文本按原文返回。非 2xx 是**结果**不是错误，状态码会打印在首行。
6. 单次输出上限由 `fetchMaxOutputChars` 控制，长列表要分页（`page` / `page_size` / `offset`）。

## 写法示例

```
# 读
web_fetch("http://host:port/api/v2.0/projects")

# 写（JSON 体，base64 更稳）
web_fetch("http://host:port/api/x?_method=POST&_body_b64=eyJrZXkiOiJ2YWx1ZSJ9")

# 改
web_fetch("http://host:port/api/x/42?_method=PATCH&_body=status%3Ddone")

# 删
web_fetch("http://host:port/api/x/42?_method=DELETE")
```

## 纪律（必须遵守）

1. **先读后写**：任何写操作前，先 GET 同一个资源，确认 ID、当前状态、以及这个资源确实是用户所指。
2. **写操作要报备**：调用非 GET 之前，先在你的回复里完整写出将要调用的 URL 与预期效果；一次只发一个写操作。
3. **不做组合猜测**：不确定 endpoint 时，先抓取 API 文档页或 `/api/...` 目录接口，而不是猜路径。
4. **失败即停**：4xx/5xx 时报告状态码与响应正文，不要重试同一个写操作超过一次。
5. **不输出密钥**：需要鉴权时依赖宿主侧注入；如果站点要求把 token 写进 URL，停下来告诉用户。
