# IQE CI 失败分诊流水线（orchestrator + agents + web-ui）

CI Staging 失败分诊的可运行实现：**1 个编排层**（Python + LangGraph）、**12 个按 mode 拆分的 Mock Agent**
（一 mode 一进程一队列对，参考实现）、**Vue 3 单页界面**（中英文全站切换），以及 **openHarness DSH 助手**
落地包。日常部署形态是 **all-in-one 镜像**（一个容器 = PG + RabbitMQ + 编排层，可选 DSH 助手），
跑在集群的 dev / dev_red / dev_blue 三个隔离环境。

> **动手前先读 [AGENTS.md](AGENTS.md)**：六条架构不变量、改契约/改接口的流程、已踩过的坑清单、以及协作硬约束。

## 业务口径：12 个阶段、两条分支、三道闸门

阶段用 **12 个 mode** 承载——一 mode 一进程（`AGENT_MODE` 认领，独占队列对 `q.agent.<stage>.<mode>` +
`q.reply.<stage>.<mode>`），本地全链路共 **13 个进程**（12 Agent + 1 编排层）：

```text
1 Monitor(scan) ─► 2 Triage(classify) ─► 3 Reviewer(gate1) ─┬─ internal ─► 4a Remediation(fix)
                                                            │              ─► 5a Reproduction(verify)
                                                            │              ─► 6a Reviewer(gate2) ─┐
                                                            └─ external ─► 4b Reproduction(evidence)
                                                                           ─► 5b Regression(check)
                                                                           ─► 6c Regression(bisect)
                                                                           ─► 7b Ticketing(create)
                                                                           ─► 8b Reviewer(gate3) ─┤
                                                                                                  ▼
                                                                             9 Reporting(case)
```

* **三道闸门**：闸门 1 决定 internal/external；闸门 2 复核「修复 + 验证」；闸门 3 复核工单。
  任一闸门可 `needs_info` / `rework` 回炉（jump 更早的 step，受 `MAX_REVIEW_LOOPS` 限制）或 `reject` 结案。
* **两条分支**：internal 走「自动修复 + 修复验证」；external 走「受控复现 + 回归判定 + 建单」，
  测试类失败（签名族 `test:*`）跳过受控复现，取证合并进 5b。
* 知识库在 2（历史同类）、4a（修复方案）、6c（可疑补丁）三处检索，9 阶段回写。

Agent 业务是夹具驱动的 mock，但**消息拓扑、计划校验、分支路由、幂等、超时重试、闸门回炉、DLQ、记账**
都是真的。设计与取舍见 [`docs/architecture/`](docs/architecture/README.md)。

## 巡检计划与任务台账（北向入口）

* **巡检计划**（`/api/inspections`）：定时扫描 Jenkins job，支持五种调度策略；条目统一下发形状
  `{url, build?}`——不带 `build` 是窗口扫描，带 `build` 是**盯构建（watch）**：轮询该 build 的
  `building` 进度位，构建结束自动停计划；`FAILURE` 时直接立分诊任务。表单分两类：
  **传统巡检**（job 地址条目列表）与 **triager**（一个地址 + 构建号下拉，「刷新」按钮现拉最近
  构建倒序、默认最新，无数据允许手填）。契约 `monitor.scan` v2，详见
  [15 · 巡检统一下发条目与盯构建自动停止](docs/architecture/15-巡检统一下发条目与盯构建自动停止.md)。
* **任务台账**：两级 subtask 已废除，**一级 task + 三段式 taskid**（时间戳 + 下发随机），
  下发批次走 `dispatch_task_id` / `trigger_rand` 反查；台账页时间倒序 + 阶段轨，详情页可开 Harness 会话。
* **编排画布**：workflow YAML 可被前端画布接管——发布即生效、执行按版本钉住、引擎 `branch_map` 路由。
* **LLM 配置推送**：IQE 发布 → 模型网关 → DSH 免重启跟着走，见
  [design/llm-config-dsh-gateway.md](docs/design/llm-config-dsh-gateway.md)。
* **3D 大屏**：快照 + WS 实时通道 + 队列速率，见 [13 · 3D 大屏后端接口](docs/architecture/13-3D大屏后端接口实现与差异裁决.md)。

## 仓库布局

| 子项目 | 说明 |
|---|---|
| [`orchestrator/`](orchestrator/README.md) | 子项目 1（`iqe-orchestrator`）：LangGraph 状态机、计划层、巡检/盯构建、HTTP API、Vue SPA 托管、迁移 |
| [`agents/`](agents/README.md) | 子项目 2（`iqe-agents`）：Agent 消费循环、契约校验、四层幂等、12 mode 剧本与夹具（8 stage 剧本包）|
| [`web-ui/`](web-ui/README.md) | 子项目 3：Vue 3 + Naive UI SPA（Vite），页面含总览/台账/详情/巡检计划/编排画布/总线/大屏/报告/设置/助手 |
| [`openHarness/`](openHarness/README.md) | DSH 助手落地包：profile 三档写闸门、三技能、离线 vendor——all-in-one 镜像内**同镜像同容器**运行，快速上手见 [QUICKSTART.md](openHarness/QUICKSTART.md) |
| [`bigscreen3d/`](bigscreen3d/) | 3D 大屏静态前端（编排层托管） |

### 共享层：一份源码、两处副本

总线、DB、信封/幂等、契约、配置、健康探针、知识库这些底座在 `<子项目>/src/<pkg>/common/`。
为满足「两个子项目完全独立」，**common 每个子项目各存一份**：

* 唯一真源 `orchestrator/src/iqe_orchestrator/common/`；同步命令 `make sync-common`
* 防漂移门禁 `tests/contract/test_common_parity.py` 对两份做 sha256 全量比对

```text
.
├── orchestrator/          # 子项目 1（common 真源 + app/graph/plan/dispatch/inspection/scan/… + migrations）
├── agents/                # 子项目 2（common 副本 + runtime + 8 个 stage 剧本包 + selfcheck）
├── web-ui/                # 子项目 3（src/{api,components,pages,i18n}/；dist 由编排层挂到 /ui/*）
├── openHarness/           # DSH 助手（profiles/skills/runtime/vendor/install.sh）
├── bigscreen3d/           # 3D 大屏静态资源
├── demos/                 # 8 个 Agent 的单文件 demo（自包含，可拷走跑）
├── docs/                  # architecture/ api/ design/ operations.md
├── deploy/                # 镜像与部署：build_allinone / allinone_env（三环境矩阵）/ jenkins/ / k8s/
├── scripts/               # run_local / dev_infra / sync_common / check_secrets
├── tests/                 # 跨子项目 unit / contract / integration
├── Makefile               # 门禁与常用入口
└── Dockerfile             # node 构建 web-ui + 一个镜像装两个 Python 子项目
```

## 快速开始（本机全链路）

```bash
make install-dev                                  # editable 安装两个 Python 子项目
make web-ui                                       # 前端构建（产物由编排层挂 /ui/*）

# 中间件二选一：
#   a) 本机 docker（推荐）：scripts/dev_infra.sh 起 PG/RabbitMQ（容器 ci-dev-infra）
#   b) 复用集群：source deploy/secrets.env 里带集群 PG_DSN / AMQP_HOST
LOCAL_INFRA=1 bash scripts/run_local.sh           # 13 个进程：编排 :8080 + 12 Agent :8101-8112

open http://127.0.0.1:8080/ui/                    # UI（API 同在 :8080，本机栈无鉴权）
cd web-ui && npm run dev                          # 前端开发模式 :5173/ui/（/api 代理到 8080）
```

改代码后的门禁（离线为主）：

```bash
make test                 # 单元 + 契约（共享层一致性 / 计划 schema / 契约形状）
make lint                 # ruff（含两个子项目 tests）
make gen-check            # 生成物漂移检查（契约 schema / bus-queues 派生物）
make src-check            # 结构与引用一致性
make selfcheck            # 8 stage / 12 mode 行为断言 + CI feed + 计划夹具
make api-audit            # 改了 app.py/web.py/web-ui/src/api 必跑：未标注的接口变更会被拦下
make ui-check             # /api/* 契约断言（真实数据 + 空库合成各一遍）
make test-integration     # 需要编排栈在跑：ORCH_BASE_URL=http://127.0.0.1:8080 PG_DSN=…
```

## 单文件 Agent demo（给接入人员）

`demos/` 按 Agent 组织，8 个目录各一个 `demo.py`（信封校验、十步流程、收发端、夹具与 mock 算法
全在一个文件里，不 import 仓库模块，除 `aio_pika` 只用标准库）：

```bash
export AMQP_URL='amqp://ci_demo:<口令>@<broker>/<vhost>'   # 必配；没配会提示并退出 2
make demos-check                              # 只验 MQ 配置 / 连通 / 权限
make demos                                    # 8 个 Agent 默认场景各跑一遍全链路
python demos/07-ticketing/demo.py --list      # 列 mode / step（唯一不需要 MQ 的入口）
```

契约（入参/出参必填字段）内联在各文件第 0 段；真源仍是
`agents/src/iqe_agents/common/data/schemas/stage-contracts.json`。详见 [`demos/README.md`](demos/README.md)。

## 计划层（编排的核心）

```text
触发信息（signal / job / signature）
        │
        ├─ 命中 registry（common/data/workflows/*.yaml）──→ 实例化 plan.yaml（source=workflow，零 LLM）
        └─ 未命中 ────────────────────────────────────────→ LLM 写同构 plan.yaml（source=llm）
                                                              │
                        safe_load → JSON Schema → V0–V9 校验 ─┘
                                     │
                    step / cursor 确定性推进（执行期零模型调用）
```

* 分支用 `next` 表达，回炉用 `jump`（只能指向更早 step）；V9 强制闸门路由闭合。
* step 输出按 **step_id** 存放（reviewer 一计划跑三道闸门，按 stage 存会互相覆盖）。
* 画布草稿真正接管执行：发布即生效、版本钉住、`branch_map` 路由（[10 · 前端编排驱动执行](docs/architecture/10-前端编排驱动执行与路由DSL规划.md)）。

## 部署（当前主形态：all-in-one 三环境）

```bash
bash deploy/allinone_env.sh list                    # 环境矩阵
bash deploy/allinone_env.sh deploy dev <TAG>        # dev / dev_red / dev_blue
```

| 环境 | git 分支 | namespace | NodePort（UI / AMQP / 管理台） |
|---|---|---|---|
| dev（日常） | `develop` | `ci-triage` | 30680 / 30672 / 30673 |
| dev_red | `dev_red` | `ci-triage-red` | 30681 / 30682 / 30683 |
| dev_blue | `dev_blue` | `ci-triage-blue` | 30684 / 30685 / 30686 |

* 一个容器 = PostgreSQL + RabbitMQ + 编排层（DSH 助手同镜像可选）；镜像 tag
  `YYYYmmdd-HHMM-<git sha>`，无人值守走 Jenkins `…allinone-image` / `…allinone-deploy` 两任务。
* **2026-12-08 收口口径**：mock agent 不再打入 allinone 镜像、不起进程——消费端属外部服务；
  要跑消费闭环就单独构建 `agents/` 连各环境 AMQP NodePort。
* **回滚锚点**在 SCM 目录之外：`~/.iqe-allinone/allinone_prev`（`ALLINONE_PREV_FILE` 可覆盖），
  不会被后续部署覆盖成 0。
* 环境隔离、验收与踩坑全在 [deploy/THREE_ENVS.md](deploy/THREE_ENVS.md)；交付链路三种形态见
  [11 · 前后端部署与交付链路](docs/architecture/11-前后端部署与交付链路.md)。
* 经典拆分形态（k8s 只跑 orchestrator Deployment，`deploy/deploy.sh`）保留可用；
  `k8s/21-agents.yaml` 仅参考、**勿 apply**（mock 消费者会抢业务队列）。

## 文档

| 文档 | 读它来回答 |
|---|---|
| **[docs/功能说明.md](docs/功能说明.md)** | 界面上有什么、每个功能怎么用（逐页截图讲解） |
| **[docs/架构说明.md](docs/架构说明.md)** | 4+1 视图总架构：场景/逻辑/进程/开发/物理，一图流 + 指针 |
| [docs/README.md](docs/README.md) | 文档总索引（架构 / 接口 / 运行手册三层） |
| [docs/architecture/](docs/architecture/README.md) | 架构文档 00–15：总览、总线契约、LangGraph、Mock Agent、数据模型、mode 拆分边界、3D 大屏、巡检 watch、部署链路 |
| [docs/api/README.md](docs/api/README.md) | 北向 HTTP 接口总表（前端对接唯一入口）+ [CHANGELOG](docs/api/CHANGELOG.md) 变更标记 |
| [docs/design/llm-config-dsh-gateway.md](docs/design/llm-config-dsh-gateway.md) | LLM 配置推送 → 模型网关 → DSH |
| [docs/operations.md](docs/operations.md) | 运行手册：场景表、权限矩阵、验收数据、踩坑 |
| [deploy/THREE_ENVS.md](deploy/THREE_ENVS.md) | 三环境矩阵、部署与回滚实况 |
| [AGENTS.md](AGENTS.md) | 架构不变量、改契约流程、坑清单、协作硬约束 |
| [demos/README.md](demos/README.md) | 8 个 Agent 单文件 demo 的跑法与坑 |
