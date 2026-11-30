# 大屏 `/bigscreen`（12 agent 三维拓扑 · 独立子应用）

科幻风格 3D 大屏：**独立 URL、独立构建产物、不进 `/ui` 侧栏、页面之间不跳转**。
展示内容：12 个 agent 的拓扑（取自 workflow 编排的 `default_flow`）、agent 间实时数据流转、
每个 agent 的「等待处理数据量」仪表与「处理速度」仪表、吞吐曲线、死信明细。

## 跑起来

```bash
cd web-ui
npm run dev:bigscreen          # → http://127.0.0.1:5174/bigscreen/
npm run build:bigscreen        # 产物 web-ui/dist-bigscreen/（base 已是 /bigscreen/）
npm run typecheck:bigscreen    # 独立 tsconfig，不参与主 SPA 的 vue-tsc -b
```

开发端口 `5174`（与主 SPA 的 `5173` 分开），`/api`、`/healthz`、`/metrics`、`/ws` 由这份
`bigscreen/vite.config.ts` 代理到本机 orchestrator `:8080`。生产托管方式（后端挂载 `dist-bigscreen/`）
写在 [docs/bigscreen-api.md](../docs/bigscreen-api.md) §6 —— **后端目前没挂，也还没有这两个接口**。

## 现在页面上的数字从哪来（2026-11-30 实测）

| 内容 | 来源 | 状态 |
|---|---|---|
| 12 节点 / 13 边拓扑 + 分支条件 | `GET /api/workflows/modes` 的 `default_flow` | ✅ 真（接口不可用时退回本机镜像，徽章会写明「本机镜像」） |
| 处理速度（条/分钟） | `GET /api/counters` 的 `ci_dispatch_total{mode,stage}` 两次轮询差 | ✅ 真 |
| 完成 / 迟到 / 阻塞 / 平均耗时 | `GET /api/stats` 的 `stages[]`（按 stage 计） | ✅ 真 |
| 案例 / 阶段执行 / 证据 / 死信总数、死信明细 | `GET /api/totals`、`GET /api/dlq` | ✅ 真 |
| 每个 agent 等待处理数据量 | 需要 `GET /api/bus/queues`（实测 404） | ⛔ 只能演示：带「演示」标记 + 斜纹环；关掉「演示补位」显示「未接入」 |
| agent 间逐条实时流转 | 需要 `WS /ws/bigscreen`（实测握手失败） | ⛔ 现在用计数器增量；多前驱节点不归因，只标「编排层 → 该 agent」 |

## 与主 SPA 的边界

- 目录独立（`bigscreen/`），入口独立，样式独立（`bigscreen/src/theme.css` 是这份页面唯一的色值来源），
  组件、路由、Naive UI、`/ui` 的令牌一概不引；只共用同一份 `vue` 依赖与同一台后端。
- 主 SPA 侧栏没有「大屏」入口，大屏里也没有回 `/ui` 的链接（按要求）。
- 硬规则沿用主 SPA 那套禁令：无 emoji、无外部图标库、状态 = 饱和色点 + 文字、色值集中在一个 CSS 文件里。
- 3D 是 `src/engine3d.ts` 自写的透视投影 + 画家算法 + 粒子（**没有 three.js 等外部依赖**）。

## 交互

拖拽旋转 · 滚轮缩放 · 点节点看该 agent 的详情卡（速度 / 平均耗时 / 等待量 / 死信 / 前驱）·
「自动旋转」「重置视角」开关 · 顶栏「演示补位」开关（关掉后未接入的项显示「未接入」）。

## 待补接口的完整契约

[web-ui/docs/bigscreen-api.md](../docs/bigscreen-api.md)：`WS /ws/bigscreen` 的帧类型与字段口径、
`GET /api/bus/queues` 的形状（含 broker 不可达要回 503）、可选 `GET /api/bigscreen/snapshot`、
以及验收清单。缺口同时登记在 [docs/backend-api-gaps.md](../docs/backend-api-gaps.md) §13。
