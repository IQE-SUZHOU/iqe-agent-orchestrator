# iqe-web-ui —— 编排层 Web 前端（Vue 3 + Naive UI）

`python_langgraph_os_demo/code` 的**第三个自包含子项目**：单页应用（SPA），取代原来编排层里的
Jinja 模板页面。它不依赖任何 Python 代码，运行时只调用编排层的 `/api/*` 接口。

* 框架：Vue 3（`<script setup>` + TypeScript strict）+ **Naive UI**（darkTheme + 自定义 themeOverrides）
* 构建：Vite 5，`base: "/ui/"`，产物 `dist/` 由编排层挂载到 `/ui/*`
* 路由：`createWebHistory("/ui/")` —— 深链（如 `/ui/cases/<id>`）由后端回退到 index.html

## 页面

| 路由（SPA 内） | 页面 | 数据来源 |
|---|---|---|
| `/` | 任务总览：KPI、手动扫描 / 生成日报、Case 列表（含计划步骤链）、最近扫描、Workflow 注册表 | `/api/totals` `/api/cases` `/api/scans` `/api/workflows` `/api/config` |
| `/cases/:id` | Case 详情：状态与进度、trace 时间线、三道闸门、修复/验证/回归、工单、证据、计划 YAML（一次请求取齐） | `/api/cases/{id}/detail` |
| `/plans` | 编排计划：Workflow 定义 + 已封存计划 | `/api/workflows` `/api/plans` |
| `/health` | 运行状态：Stage 执行情况、DLQ、Prometheus 计数 | `/api/stats` `/api/dlq` `/api/counters` |

## 开发与构建

```bash
npm install                # 或仓库根：make web-ui（install + build）
npm run dev                # http://127.0.0.1:5173/ui/ —— 代理 /api /healthz /readyz /metrics → 127.0.0.1:8080
npm run build              # vue-tsc 类型检查 + vite build → dist/
npm run typecheck          # 只跑 vue-tsc
npm run preview            # 预览 dist
```

开发时后端不必构建前端：`vite.config.ts` 已把 `/api/*` 等代理到本机编排层（默认 `8080`）。

## 与后端的契约（托管方式）

* 编排层 `web.py::mount_web_ui(app)` 把构建产物挂到 `/ui/*`（**必须最后注册**，不劫持 API）：
  dist 查找顺序 `IQE_WEB_DIST` → `<cwd>/web-ui/dist` → 包内 `web_dist/`（镜像路径）。
* 未命中的 `/ui/<深链>` 回退 index.html；`api` `healthz` `readyz` `metrics` `docs` 等服务器前缀
  直接 404，不被 SPA 接管。根路径 `/` 只做 302 → `/ui/`（书签与部署提示都写在根上）。
* dist 缺失时 `/ui/*` 不挂载，编排层只警告不报错 —— 本地先 `make web-ui`。
* 契约回归：`PG_DSN=... make ui-check`（`iqe_orchestrator.tools.api_contract_check`）断言
  `/api/*` 响应形状；SPA 托管行为由 `tests/integration/test_e2e_monitor_scenarios.py` 覆盖。

## 目录

```text
web-ui/
├── index.html                      # <div id="app">
├── vite.config.ts                  # base=/ui/、@ → src、dev proxy → :8080
├── tsconfig{,.app,.node}.json      # strict + noUnusedLocals；vue-tsc
└── src/
    ├── main.ts  router.ts  App.vue # App.vue 内 themeOverrides 统一配色
    ├── api/{client.ts types.ts}    # ApiError + 全部 /api/* 封装与响应类型
    ├── utils/format.ts             # tagType / 时间格式化 / 输出摘要
    ├── components/                 # AppShell（导航 + 探针）/ StatusTag / StepChain
    └── pages/                      # Overview / CaseDetail / Plans / Health / NotFound
```

## 新增一个接口的用法

1. `src/api/types.ts` 加响应类型；
2. `src/api/client.ts` 加方法（统一走 `request<T>()`，404 等错误抛 `ApiError`）；
3. 页面里 `await api.xxx()` 调用；后端聚合接口的形状变化先跑 `make ui-check` 暴露。
