# 文档索引

三层：**用户与功能文档**（怎么装、怎么点）、**架构文档**（为什么要这样设计）、
**接口文档**（前端/调用方怎么对接）与**运行手册**（怎么排障、踩过哪些坑）。

## 入口四篇（按角色选读）

| 文档 | 读它来回答 |
|---|---|
| [用户手册.md](用户手册.md) | **拿到环境先干什么**：三种形态与入口、健康自检、10 分钟本机上手、13 个页面逐页操作、7 个典型剧本（R1–R7）、配置项、20 条排错、运维速查 |
| [功能说明.md](功能说明.md) | 界面上有什么、每个功能长什么样——逐页截图讲解（工作台/台账/巡检弹层/画布/总线/大屏/助手…） |
| [架构说明.md](架构说明.md) | 4+1 视图总览：场景/逻辑/进程/开发/物理，一页看懂再进专题 |
| [architecture/views/](architecture/views/README.md) | 五视图详解（每视图独立成文，交叉引用）：[01 场景](architecture/views/01-场景视图.md) · [02 逻辑](architecture/views/02-逻辑视图.md) · [03 进程](architecture/views/03-进程视图.md) · [04 开发](architecture/views/04-开发视图.md) · [05 物理](architecture/views/05-物理视图.md) |

> 分工：**用户手册**讲「你要完成什么」（命令 + 验收口径）；
> **功能说明**讲「界面有什么」（截图）；**架构说明 / 五视图**讲「为什么这样设计」。

## 架构文档 `architecture/`

| 文档 | 读它来回答 |
|---|---|
| [00 · 代码结构与拆分](architecture/00-代码结构与拆分.md) | 设计概念落在哪个文件？为什么拆成两个子项目？共享层怎么同步？改契约要动哪几处？ |
| [README · 设计总览](architecture/README.md) | 一句话架构、9 个部署单元、核心决策表、术语 |
| [01 · 架构总览](architecture/01-架构总览.md) | 12 阶段两分支三闸门、组件拓扑、task 状态机、设计原则 |
| [02 · 消息总线与消息契约](architecture/02-消息总线与消息契约.md) | exchange/queue/binding、subject → routing key、信封、幂等键、DLX、权限矩阵 |
| [03 · 编排层 LangGraph 设计](architecture/03-编排层LangGraph设计.md) | 两级编排来源、计划驱动的图、Validator V0–V9、LLMPlanner、Dispatch-Await、恢复与重放 |
| [04 · Mock Agent 设计](architecture/04-Mock-Agent设计.md) | 8 个 Agent 代码模块 × 12 个 mode 的订阅/发布契约、剧本与夹具、闸门预检 |
| [05 · 数据模型与部署演示](architecture/05-数据模型与部署演示.md) | 21 张业务表 DDL、部署拓扑与 env、演示脚本 D1–D16、观测 |
| [07 · 通信契约总表](architecture/07-通信契约总表.md) | 消息 + 北向接口的全景索引表（权威定义在各专项文档） |
| [08 · 后端请求与编排逻辑](architecture/08-后端请求与编排逻辑.md) | 一个 HTTP 请求进来后，编排层内部走哪几步？ |
| [09 · 编排层节点元数据化与热更新方案](architecture/09-编排层节点元数据化与热更新方案.md) | 图节点怎么从硬编码变成元数据驱动、配置热更新怎么做？ |
| [10 · 前端编排驱动执行与路由 DSL 规划](architecture/10-前端编排驱动执行与路由DSL规划.md) | 画布草稿接管执行：发布即生效、版本钉住、`branch_map` 路由 |
| [11 · 前后端部署与交付链路](architecture/11-前后端部署与交付链路.md) | 前端到底部署在哪？三种形态（生产 / all-in-one / 本地源码）怎么打怎么上？Jenkins 四个任务各干什么？出问题怎么验收与回滚？ |
| [12 · 队列按 mode 拆分与跨团队强制边界](architecture/12-队列按mode拆分与跨团队强制边界.md) | 为什么靠字段约束挡不住跨团队越权？12+12 队列 / 12 个进程（8101–8112）/ 星型账号权限，L1 不可路由、L2 越权 403、L3 回程独占怎么现网自证？ |
| [13 · 3D 大屏后端接口实现与差异裁决](architecture/13-3D大屏后端接口实现与差异裁决.md) | 大屏要的快照 / WS 实时通道 / 队列速率 / peek / e2e 怎么落地？两份接口文档冲突时怎么裁决（D1–D10）？ |
| [14 · 合并 jsd_web_ui_3d 与巡检深度验收](architecture/14-合并jsd_web_ui_3d与巡检深度验收.md) | 巡检五种策略的真语义、深度测试矩阵与实测数、抓出的 4 类真缺陷（含镜像漏装大屏）、线上形态与部署口径真相、无人值守部署实况 |
| [15 · 巡检统一下发条目与盯构建自动停止](architecture/15-巡检统一下发条目与盯构建自动停止.md) | `{url, build?}` 统一下发形状怎么定？watch（盯构建）的状态机、自动停与 `watch_bad_output` 契约验收怎么落地？ |
| [06 · 边界与待确认](architecture/06-边界与待确认.md) | 非目标、风险清单、开放问题、从 Mock 到真实实现的替换点 |

> 文档里的路径一律按**当前代码布局**书写：`common/data/schemas/` 指包内资源目录
> （`orchestrator/src/iqe_orchestrator/common/data/schemas/`，agents 侧同构副本）。

## 接口文档 `api/`

| 文档 | 读它来回答 |
|---|---|
| [api/README · 北向接口总表](api/README.md) | 全部 HTTP 端点的请求/响应字段、错误码、真实样例；前端对接的唯一入口 |
| [api/CHANGELOG · 接口变更日志](api/CHANGELOG.md) | 本版接口改了什么（🆕/♻️/⚠️/🗑️/❌ 标记），前端要跟着改哪几处 |
| `api/openapi.snapshot.json` | 上次被认可的 OpenAPI 基线，审计工具用它做参数级 diff |

> 改了 `app.py` / `web.py` / `web-ui/src/api` 就跑 `make api-audit`：**未标注的变更会被拦下**（退出 1）。

## 设计与运行手册

| 文档 | 内容 |
|---|---|
| [design/llm-config-dsh-gateway.md](design/llm-config-dsh-gateway.md) | LLM 配置推送：IQE 发布 → 模型网关 → DSH 免重启跟着走 |
| [operations.md](operations.md) | 场景表、演示步骤、权限矩阵、验收数据、历史踩坑记录 |
| [../deploy/THREE_ENVS.md](../deploy/THREE_ENVS.md) | dev / dev_red / dev_blue 三环境矩阵、部署与回滚实况 |

## 与代码同步的约定

* 契约的**唯一权威**是 `common/data/schemas/` 下的 JSON 文件；文档解释它，不改写它。
* 队列拓扑的唯一权威是 `common/data/bus-queues.json`；本文与五视图中的 39 队列均由它推导。
* 新增/修改计划结构、subject、表结构时，先改 schema 与 `migrations/`，再回填文档。
* HTTP 端点的权威描述在 [api/README.md](api/README.md)，每次改动必须在 [api/CHANGELOG.md](api/CHANGELOG.md) 打标；
  [07 · 通信契约总表](architecture/07-通信契约总表.md) 的北向接口表只是索引。
* 拆分相关规则（共享层真源、同步命令、门禁测试）见 [00 · 代码结构与拆分](architecture/00-代码结构与拆分.md)。
* 改完文档按 [用户手册 §9](用户手册.md#9-文档索引) 自检链接与事实口径。
