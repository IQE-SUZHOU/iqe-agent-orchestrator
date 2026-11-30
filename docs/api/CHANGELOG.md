# 接口变更历史 — Orchestrator API

> 前端只读这个文件即可。标记含义见 [README.md §0](README.md#0-变更标记规范前端只需看这个)。
> **当前 API_VERSION：`v1.0.0`**（与 [README.md](README.md) 顶部、`openapi.snapshot.json` 的 `x_api_version` 必须一致）。

标记：🆕 ADDED · ♻️ COMPAT · ⚠️ BREAKING · 🗑️ DEPRECATED · ❌ REMOVED · 📝 DOCS

---

## 未发布（编排节点配置世代，doc 09 P4）— 目标 `v1.1.0`

> 与 P5 的 `/api/admin/*` 一并定版；下面 3 条**只加字段、不动既有字段**，前端现在就能读。
> 背景：编排节点的语义从代码搬进了 JSON（P3），生效版本存在 PG `config_revisions`（P4）。

### ♻️ COMPAT

| # | 端点 | 变更 | 前端动作 |
|---|---|---|---|
| C1 | `GET /readyz` | 200 响应新增 `nodes_version`（生效的节点配置世代，形如 `2026-11-27.4`）与 `degraded_config`（`true` = PG 里的版本没读上来，正在跑镜像内基线） | 健康页可展示"配置世代"；`degraded_config=true` 要显式告警，**别当 ready 的正常态** |
| C2 | `GET /api/config` | 新增 `nodes` 对象：`nodes_version` / `nodes_sha`（前 12 位）/ `nodes_origin` / `degraded_config` / `nodes_history[]`（本进程换过的世代，新 → 旧） | 只读展示即可；编辑入口等 P5，不要自己拼 PUT |
| C3 | `GET /api/cases/{id}/detail` | `progress` 新增 `nodes_version`：这条 case **开跑时**钉住的配置世代（在飞期间发布新配置不会变） | 详情页可显示；**老 case 没有这个键**，按缺省处理（呼应 §9「progress 键集随运行状态变化」） |

---

## v1.0.0 — 2026-11-27（当前基线，代码 `f0004df`，线上 `e429b0f7`）

**这是接口文档首次成文。** 自本条起，24 个端点被冻结为基线，任何改动都必须在此追加条目。

### ⚠️ BREAKING（本版本引入，来自提交 `f0004df` Web 前端重构）

| # | 变更 | 细节 | 前端动作 |
|---|---|---|---|
| B1 | ❌ `GET /` 不再是服务端 HTML 页面 | 原来是 `HTMLResponse` 首页；现在 **302 → `/ui/`**，且 `include_in_schema=False`，**不再出现在 `/openapi.json`** | 不要用 `fetch("/")` 解析 HTML。要拿数据用 `/api/totals` |
| B2 | ❌ `GET /ui/cases/{case_id}` 不再返回服务端渲染 HTML | URL 保留但由 SPA 回落到 `index.html`（对无 JS 客户端 / 抓取器是破坏的） | 直接跳 `#/` 外的 SPA 路由即可；需要数据用 `/api/cases/{id}/detail` |
| B3 | ❌ `GET /ui/plans`、`GET /ui/health` 同上 | 服务端渲染页被删，改由 SPA 接管同名路径 | 同上 |
| B4 | ⚠️ Jinja 模板层整体下线 | `app.py` 不再 import `Jinja2Templates` | 任何依赖 HTML 页面的脚本/测试都要改用 `/api/*` |

### 🆕 ADDED（本版本引入，来自 `f0004df`）

| # | 端点 | 用途 | 前端接入点 |
|---|---|---|---|
| A1 | `GET /api/cases/{id}/detail` | 详情页 11 段一次取齐（替代服务端拼装） | `client.ts:73` → CaseDetailPage |
| A2 | `GET /api/totals` | 首页 5 个 KPI | `client.ts:53` → OverviewPage |
| A3 | `GET /api/counters` | 指标文本走 `/api` 前缀 | `client.ts:50` → HealthPage |
| A4 | `GET /api/config` | 4 个开关快照 | `AppShell.vue:39`（**裸 fetch，未走 client.ts**） |

### 📝 DOCS

- 首次成文：24 个端点的字段表、错误码、实抓响应样例。
- 记录了 8 条"前端需防御的契约现实"（README §9），其中 4 条是本次通读代码时新发现的隐性差异：
  `progress` 键集随运行状态变化、列表与详情的字段集不同、`evidence` 只有 400 字 `excerpt`、`limit=-1` 直接 500。
- 新增审计工具 `tools/api_doc_audit.py` + `make api-audit` / `api-audit-live` / `api-audit-update`，
  以本文件与 `openapi.snapshot.json` 为基线做四方比对（代码 / 文档 / `web-ui/src` / 线上 OpenAPI）。
  **前端动作：把 `make api-audit` 当接口变更门禁**——它退出 1，说明有人改了接口却没在这里登记。
- 已知边界：后端未写 `response_model`，**响应字段变动工具扫不到**，仍须人工在本文件标注。

---

## v0 — 2026-11-27 之前（未成文，仅追溯 3 条）

> 接口文档此前不存在，**更早的变更没有完整记录**。下面是从 git 里能确证的、对前端有影响的节点，仅作背景，不作为契约依据。

| 提交 | 影响 | 追溯标记 |
|---|---|---|
| `619386c` refactor: 8 Agent / 13 mode 新模型 | `mode_rules` 从 6 stage 扩到 8 stage × 13 mode；`/api/workflows` 的 `mode_rules` 内容变化 | ⚠️ 消费 `mode_rules` 的代码要按 13 mode 遍历 |
| `619386c` 同上 | Case `status` 词表扩到 16 个 | ♻️ 前端状态映射表需补齐（未知状态要有兜底显示） |
| `b41bf24` refactor: 拆分为 orchestrator / agents 两个自包含子项目 | `GET /api/cases/{id}/plan.yaml` 引入（此前无计划原文下载） | 🆕 |

---

## 待发布（未合入代码，前端先别动）

| 计划项 | 预期标记 | 影响 |
|---|---|---|
| `/api/admin/nodes` 一族（节点定义编辑/校验/发布/回滚），来自 [09 方案](../architecture/09-编排层节点元数据化与热更新方案.md) P5 | 🆕 ADDED（新增端点） + ⚠️ BREAKING（**全部写接口加 `IQE_ADMIN_TOKEN` 鉴权**） | 现有 `POST /api/scan`、`/api/ops/inject` 是否一并纳入鉴权，P5 定稿时在本表更新 |
| `/api/workflows` 的 `mode_rules` 读取源从 Python 常量改为 `stage-contracts.json` | ♻️ COMPAT | 字段与结构不变 |
| `GET /api/config` 收编进 `client.ts` | ♻️ COMPAT（前端侧） | 后端不变，审计工具的 `UI-CALL` 检查会少一条豁免 |

---

## 追加条目的模板

```markdown
## vX.Y.Z — YYYY-MM-DD（代码 <sha>，线上 <sha>）

### ⚠️ BREAKING
| # | 变更 | 细节 | 前端动作 |
|---|---|---|---|
| B1 | `GET /api/xxx` 删除字段 `foo` | 该字段自本版本起不再返回 | `types.ts` 删 `foo`；`CaseDetailPage.vue` 的显示改为 … |

### 🆕 ADDED
…

### ♻️ COMPAT / 🗑️ DEPRECATED / 📝 DOCS
…
```

**版本递增**：有 BREAKING → MAJOR；有 ADDED → MINOR；只有 DOCS → PATCH。三处版本号（README 顶、本文件顶、`openapi.snapshot.json` 的 `x_api_version`）必须同步，`make api-audit` 会检查一致性。
