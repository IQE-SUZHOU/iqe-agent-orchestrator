# IQE Agent Orchestrator

**一条可运行的 CI 失败分诊流水线**：1 个编排层（Python + LangGraph）+ **12 个按 mode 拆分的 agent**
（一 mode 一进程一队列对，参考实现为夹具驱动 mock，真实实现按同一契约即插即用）+
Vue 3 中英双语单页应用 + 3D 实时大屏 + 可选 DSH 对话助手，打成**一个 all-in-one 镜像**
跑三套隔离环境（dev / dev_red / dev_blue）。

> **第一次来**：先读 [docs/用户手册.md](docs/用户手册.md)（怎么装、怎么点、怎么排错）。
> **要动手改**：先读 [AGENTS.md](AGENTS.md)（六条架构不变量 + 改契约流程 + 硬红线）。
> **只看界面**：[docs/功能说明.md](docs/功能说明.md)（13 张真实截图）。

<p align="center">
  <img src="docs/images/01-dashboard.png" width="880" alt="工作台">
</p>

---

## 1. 它解决什么问题

Jenkins 上的构建失败后，人工分诊要做的事是重复的：判断归谁、复现、定位可疑改动、决定修还是建单、
复核、归档。本项目把这套动作固化成**可运行、可观测、可回放**的流水线：

- **确定性优先**：路线由 plan 决定，执行期**零模型调用**；模型只在「计划生成」这一步兜底；
- **契约即验收**：agent 回执不合 JSON Schema 直接 `contract_violation`，不做宽容解析；
- **全链路可审计**：每次派发/回执/重试/DLQ 都有幂等键与台账，能重放、能对账；
- **失败有语义**：超时重试、闸门回炉（≤2 圈）、死信兜底，全部有明确状态而不是「卡住」。

## 2. 功能导览

| 页面 | 路由 | 一句话 |
|---|---|---|
| **助手** | `/ui/` | DSH 会话页：问任务、改计划、查线索；**模型按已发布配置可选**（跟随默认 / 点名某一份） |
| **工作台** | `/ui/dashboard` | 便签墙：最新任务进展、待处理（DLQ/blocked/degraded）、12 盏 agent 灯、台账总量 |
| **任务台账** | `/ui/tasks` | 一级台账 + 阶段轨；状态 `running / done / blocked / closed` |
| **任务详情** | `/ui/tasks/:id` | 阶段轨、证据、plan 与 plan.yaml、trace、重放 |
| **巡检计划** | `/ui/scans` | 五种调度策略；**triager 盯构建**：`building=false` 自动停，FAILURE 顺带立单 |
| **Workflow 编排** | `/ui/workflows` | 画布草稿**接管执行**：发布即生效、在途任务按版本钉住、`branch_map` 路由 |
| **Agent 设置** | `/ui/agents` | 契约查看/校验；LLM 配置发布 → 网关 → MQ 推送，**DSH 免重启换代** |
| **Event Bus** | `/ui/bus` | 5 exchange / 39 队列的拓扑、绑定键、并发度读写与 peek |
| **报告** | `/ui/reports` | 日/周/月：吞吐、成功率、卡点、DLQ 原因 |
| **运行状态** | `/ui/ops` | 组件探活、失败聚合、DLQ 现场与重放 |
| **点我试试** | `/ui/debug` | 给单个 mode 投模拟命令，验证「它能不能收/回」 |
| **3D 大屏** | `/bigscreen3d/` | 12 栋楼 = 12 mode，消息光点实时投递；可注入案件、投毒消息演练 |

界面细节与操作步骤：[用户手册 §4](docs/用户手册.md#4-逐页操作手册)；
逐页截图讲解：[功能说明](docs/功能说明.md)。

## 3. 核心流水线：8 stage / 12 mode / 2 分支 / 3 闸门

阶段（stage）由 **mode** 承载——一 mode 一进程一队列对（`q.agent.<stage>.<mode>` + `q.reply.<stage>.<mode>`）：

```text
        ┌─ internal ─► r1 fix ─► v1 verify ─► g2 gate2 ─┐
t1 classify ─► g1 gate1                                 ├─► p1 subtask（结案 + 知识库回写）
        └─ external ─► e1 evidence ─► c1 check ─┬─ regression ─► b1 bisect ─► k1 create ─► g3 gate3 ─┘
                                                 └─ not_regression ──────────► k1 ─► g3
```

- **12 mode**：`monitor.scan`、`triage.classify`、`reviewer.gate1|gate2|gate3`、`remediation.fix`、
  `reproduction.evidence|verify`、`regression.check|bisect`、`ticketing.create`、`reporting.subtask`；
- **三条内置路线**：`s1_observe_only`（只观察）、`s2_full`（全链路）、`s3_test_no_repro`（测试类失败跳过受控复现）；
- **闸门动作**：`approve / needs_info / rework / reject`；回炉走 `jump`，`max_loops=2`（`MAX_REVIEW_LOOPS`）；
- **知识库检索点**：triage（历史同类）、remediation（修复方案）、regression.bisect（可疑补丁）；reporting 回写。

## 4. 架构一页（4+1）

| 视图 | 一句话 | 文档 |
|---|---|---|
| **+1 场景** | S0 一条失败构建的完整旅程 + S1–S9 九个次要场景（watch / 分流 / 回炉 / 故障 / 配置 / 画布 / 观测 / 红蓝 / 助手） | [01 · 场景视图](docs/architecture/views/01-场景视图.md) |
| **逻辑** | 五层职责、21 张表、39 队列、8×12 契约矩阵 | [02 · 逻辑视图](docs/architecture/views/02-逻辑视图.md) |
| **进程** | 13 进程 / 单容器 / k8s 三形态；Dispatch-Await；watch 状态机；失败四件套 | [03 · 进程视图](docs/architecture/views/03-进程视图.md) |
| **开发** | 两个自包含 Python 子项目 + 双份 common 用 sha256 门禁锁死；测试 647 例 | [04 · 开发视图](docs/architecture/views/04-开发视图.md) |
| **物理** | 一套镜像三环境一台主机；发布链 / 回滚锚点 / inotify 事故 | [05 · 物理视图](docs/architecture/views/05-物理视图.md) |

一页纸综述（中文）：[docs/架构说明.md](docs/架构说明.md)；五视图索引：[views/README.md](docs/architecture/views/README.md)。

## 5. 仓库结构

| 目录 | 是什么 | 规模 |
|---|---|---|
| [`orchestrator/`](orchestrator/README.md) | `iqe-orchestrator`：LangGraph 引擎、计划层、巡检/watch、HTTP API（74 条路由）、SPA 托管、迁移 001–008 | ~21.5k 行 |
| [`agents/`](agents/README.md) | `iqe-agents`：消费循环、契约校验、四层幂等、8 stage 包 × 12 mode 剧本 | ~11.2k 行 |
| [`web-ui/`](web-ui/README.md) | Vue 3 + Naive UI + Vite（base `/ui/`），14 个页面，zh/en 词典 | — |
| [`openHarness/`](openHarness/README.md) | DSH 助手落地包（profiles / skills / runtime / vendor 离线依赖） | — |
| `bigscreen3d/` | 3D 大屏（Three.js，静态资源由编排层托管） | — |
| `demos/` | 8 个自包含单文件 agent 接入 demo（给外部团队照抄） | — |
| `docs/` · `deploy/` | 文档树 · 三环境部署与 Jenkins | — |

## 6. 快速开始（本机全栈）

```bash
make install-dev                        # editable 安装两个 Python 子项目
cd web-ui && npm install && npm run build && cd ..

bash scripts/dev_infra.sh up            # docker 起 PG :5432 + RabbitMQ :5672（管理台 :15673）
LOCAL_INFRA=1 bash scripts/run_local.sh # 13 进程：编排 :8080 + agent :8101–8112

open http://127.0.0.1:8080/ui/          # UI 与 API 同口（本机无鉴权）
# 前端开发模式：cd web-ui && npm run dev → :5173/ui/（/api 代理到 8080）
```

**助手（可选）**：另起 DSH（默认 `127.0.0.1:3401`），编排层带 `DSH_BASE=http://127.0.0.1:3401`
`DSH_TOKEN=<token>` 启动；不配 `DSH_BASE` 时聊天页自动降级「本地演练」，其余功能不受影响。
详见 [openHarness/QUICKSTART.md](openHarness/QUICKSTART.md) 与
[用户手册 §4.1](docs/用户手册.md#41-助手uidsh-对话页)。

## 7. 质量门（改代码后的最低集合）

```bash
make test           # 单元 + 契约（含 common 双份 sha256、plan schema、watch 分支）
make lint           # ruff（两个子项目）
make gen-check      # 生成物不漂移（stamp / bus 派生 / 契约版本）
make selfcheck      # 8 stage / 12 mode 行为断言 + 夹具
make api-audit      # 未标注的 HTTP / 前端 client 变更 → 退出 1
make ui-check       # /api 契约断言（活库 + 空库）
make test-integration   # 打真栈（ORCH_BASE_URL + PG_DSN）
```

当前基线：**647 个测试函数 / 60 个测试文件**；`web-ui` 侧 `vue-tsc` 零错 + i18n 审计全绿为基线。

## 8. 部署

```text
git push ─► Jenkins …allinone-image（deploy/build_allinone.sh，tag=YYYYmmdd-HHMM-<sha>）
        ─► Harbor 172.31.0.3:7777/library
        ─► Jenkins …allinone-deploy（deploy/allinone_env.sh deploy <env> <TAG>）
        ─► ns ci-triage(-red/-blue) rollout → Ready 自证
```

- 三环境 NodePort：**30680 / 30681 / 30684**（均在 `dell-r7625 = 172.31.0.3`）；
- 回滚：用上一次 TAG 再 deploy；锚点 `~/.iqe-allinone/allinone_prev`（**SCM 目录之外**，`ALLINONE_PREV_FILE` 可覆盖）；
- 自 2026-12-08 起 **mock agent 不进镜像**：消费端是外部服务，未接入时任务停在 blocked（等补料）；
- 权威矩阵与演练史：[deploy/THREE_ENVS.md](deploy/THREE_ENVS.md)、[11 · 交付链路](docs/architecture/11-前后端部署与交付链路.md)。

## 9. 文档地图

| 你想做什么 | 读这个 |
|---|---|
| 装起来、点一遍、排错 | [docs/用户手册.md](docs/用户手册.md)（含 7 个典型剧本 R1–R7 + 20 条 FAQ） |
| 看界面长什么样 | [docs/功能说明.md](docs/功能说明.md)（13 张截图） |
| 一页看懂架构 | [docs/架构说明.md](docs/架构说明.md) |
| 4+1 深挖 | [views/](docs/architecture/views/README.md)：[场景](docs/architecture/views/01-场景视图.md) · [逻辑](docs/architecture/views/02-逻辑视图.md) · [进程](docs/architecture/views/03-进程视图.md) · [开发](docs/architecture/views/04-开发视图.md) · [物理](docs/architecture/views/05-物理视图.md) |
| 专题设计 00–15 | [docs/architecture/README.md](docs/architecture/README.md)（总线契约 / LangGraph / 数据模型 / mode 隔离 / 大屏 / 巡检 / 交付…） |
| 对接 HTTP | [docs/api/README.md](docs/api/README.md) + [CHANGELOG](docs/api/CHANGELOG.md) |
| 运维与踩坑史 | [docs/operations.md](docs/operations.md) |
| 协作红线 | [AGENTS.md](AGENTS.md) |
| 写一个 agent 接进来 | [demos/README.md](demos/README.md)（单文件 demo）→ [04 · Mock Agent 设计](docs/architecture/04-Mock-Agent设计.md) |

---

## English summary

A runnable **CI-failure triage pipeline**: one Python + LangGraph orchestrator, **twelve mode-scoped
agents** on strict message contracts (fixture-driven mocks today, drop-in for real consumers), a
bilingual Vue 3 SPA, a 3D operations big-screen, and an optional in-container DSH assistant —
all shipped as a single all-in-one image across three isolated environments.

- **Deterministic by default**: routes come from a validated plan; zero model calls at execution
  time (the LLM only drafts a plan when no workflow matches).
- **Contract as acceptance**: receipts that violate `stage-contracts.json` become
  `contract_violation` / `watch_bad_output` — no lenient parsing.
- **Dispatch-Await** with four-layer idempotency, timeout-retry, gate rework (`max_loops=2`),
  dead-letter fallback and full accounting.
- **17 routes → 14 page components** (`/ui/*`), 75 HTTP endpoints under `/api` (73 unique
  paths), 21 active tables, 39 queues on 5 exchanges, 647 tests.

Start here: [User manual (zh)](docs/用户手册.md) · [Feature tour (zh)](docs/功能说明.md) ·
[Architecture in one page (zh)](docs/架构说明.md) · [4+1 views](docs/architecture/views/README.md) ·
[HTTP API](docs/api/README.md) · [AGENTS.md](AGENTS.md) (invariants, zh).

---

## 引用与出处

1. 版本：`VERSION` = `0.8.0`；镜像 tag 与构建号由 `tools/build_stamp.py` 生成。
2. 契约真源：`orchestrator/src/iqe_orchestrator/common/data/schemas/stage-contracts.json`（agents 侧同构副本）。
3. 队列真源：`.../common/data/bus-queues.json`（`setup_broker` 与 `run_local.sh` 都从这里推导，无第二份清单）。
4. 迁移链：`orchestrator/src/iqe_orchestrator/migrations/001–008.sql`（幂等重放）。
5. 本文中的数字（75 路由 / 21 活跃表 / 39 队列 / 12 mode / 647 用例）均取自 develop 分支代码实测。
