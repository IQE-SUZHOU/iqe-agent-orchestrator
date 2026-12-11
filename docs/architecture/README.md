# CI 失败分诊 Agent 流水线 — 架构设计

> **12 个阶段 / 两条分支 / 三道闸门**，由 **8 个 Agent × 12 个 mode** 承载（日报不是 agent mode，
> 由编排层汇总，不再经消息总线派单）；编排层用封存计划
> （YAML）驱动，Agent 之间只经 RabbitMQ 通信。8 个 Agent 均为 Mock 实现：只做
> 「订阅命令 → 按 mode 跑剧本 → 回结果」，不实现真实 Jenkins/Jira/复现逻辑。

读者：架构 / 平台 / Agent 开发。代码是唯一权威，文档与代码冲突时以代码为准。

---

## 1. 一句话架构

> 编排层（Python + LangGraph）先定下「走哪几步」（一份 plan YAML：命中预定义 workflow 则实例化，
> 未命中则让 LLM 写同构的一份），再把命令投到消息总线；8 个 Agent 各自消费自己的 durable 队列、
> 按 `payload.mode` 干完活把结果发回总线；编排层按结果里的结论词（approve / internal / regression /
> needs_info …）选下一步，分支与回炉全部由计划里的 `next` / `jump` 表达。

## 2. 12 个阶段

| 阶段 | 执行单元 | 说明 |
|---|---|---|
| 1 失败发现 | `monitor:scan` | 扫 CI feed，算指纹与签名族，去噪后判 `signal=none/error` |
| 2 根因分诊 | `triage:classify` | 分类组件/类型、检索知识库、判 internal/external、给 `duplicate_of` |
| 3 **闸门 1** | `reviewer:gate1` | 批准路径：internal 走 4a–6a，external 走 4b–8b |
| 4a 自动修复 | `remediation:fix` | 采纳知识库方案，产出改动与 ADO 工作项 |
| 5a 修复验证 | `reproduction:verify` | 应用 4a 改动重跑，给 `fix_verified` |
| 6a **闸门 2** | `reviewer:gate2` | 复核「修复 + 验证」，可 rework 回 4a |
| 4b 受控复现 | `reproduction:evidence` | 锁机 + 同参重跑 + 复现矩阵 |
| 5b 回归判定 | `regression:check` | 是否回归；非回归跳过 6c |
| 6c 二分定位 | `regression:bisect` | 定位可疑 commit/PR（检索知识库） |
| 7b 建单 | `ticketing:create` | 组装段落、定优先级/负责人、查重关联 |
| 8b **闸门 3** | `reviewer:gate3` | 复核工单，可 needs_info 回 7b |
| 9 报告与回写 | `reporting.subtask` | 结案报告，`kb_writes` 由编排层落库；日报由编排层汇总，不再经消息总线派单 |

测试类失败（签名族 `test:*`）不占重跑机位：external 分支从 5b 开始（`s3_test_no_repro`）。

## 3. 部署单元

| # | 单元 | 形态 | 对外接口 | 副本 |
|---|---|---|---|---|
| 1 | `message-bus`（RabbitMQ 4.1 + management） | 容器 | `5672` / `15672` / `15692` | 1 |
| 2 | `state-store`（Postgres 16） | 容器 | `5432` | 1 |
| 3 | `orchestrator` | Deployment | `8080` API + UI | 1（单活） |
| 4–11 | `agent-{monitor,triage,reviewer,remediation,reproduction,regression,ticketing,reporting}` | Deployment | 各自 `8080/healthz` | 各 1 |

> 9 个 Deployment = 1 编排 + 8 Agent，同一镜像换 command；中间件复用集群现有 RabbitMQ / Postgres。
> Agent 之间不互相调用，也不直连编排层；Agent 不暴露业务 HTTP，只暴露健康检查。

## 4. 核心设计决策（摘要）

| 决策点 | 结论 | 理由 |
|---|---|---|
| 拓扑 | 星型：只有编排层决定「下一个执行单元」 | 分支、回炉、审计集中在一处 |
| 阶段承载 | 8 个 Agent 代码模块 × mode，共 12 个执行单元（日报由编排层汇总） | 同 Agent 的多 mode 共享技能与夹具，但**队列与 MQ 账号按 mode 划分**（12+12），跨团队边界落在 broker 权限上 |
| 总线 | RabbitMQ 4.1（topic + durable queue + 声明式 DLX） | 声明式死信零代码；权限可强制「只有编排层发命令」 |
| 编排 | LangGraph `StateGraph` + Postgres checkpointer，图结构固定 | 计划显式化、可审可回放；执行期零模型调用 |
| 计划载体 | YAML（`workflows/` 人工定义 + `plans/` 运行产物） | 可读可 diff；人工与模型共用同一 schema/校验器/执行器 |
| 计划校验 | JSON Schema + V0–V9（白名单/顺序/路由方向/回炉上限/分支闭合/防注入） | 非法计划永不执行；LLM 两次不过则降级内置安全网 |
| 分支表达 | `next`（前向，含跳过 6c）与 `jump`（回炉，只能更早） | 双分支与三闸门回炉用同一套路由语义 |
| step 输出 | 按 `step_id` 存 | 同一张计划里 reviewer 跑三次，按 stage 存会互相覆盖 |
| Agent 实现 | Mock：夹具剧本 + 可调延迟/失败率 | 先跑通交互层，替换内部逻辑不改契约 |
| 写权 | Agent 只写 `evidence`；业务表由编排层收结果后写 | 记账口径唯一，Agent 无跨表副作用 |

## 5. 文档地图

| 文件 | 内容 |
|---|---|
| [00-代码结构与拆分.md](00-代码结构与拆分.md) | 代码布局、两个子项目拆分、共享层真源/副本/门禁、设计条目 ↔ 代码位置 |
| [01-架构总览.md](01-架构总览.md) | 组件拓扑、两分支时序、状态机、设计原则 |
| [02-消息总线与消息契约.md](02-消息总线与消息契约.md) | exchange/queue/binding、subject 注册表、Envelope、幂等、DLX、权限矩阵 |
| [03-编排层LangGraph设计.md](03-编排层LangGraph设计.md) | 计划来源、统一 YAML 流水线、Validator V0–V9、分支/回炉、Dispatch-Await、恢复重放 |
| [04-Mock-Agent设计.md](04-Mock-Agent设计.md) | 8 个 Agent 代码模块 × 12 mode 的剧本、夹具、证据与结论词 |
| [05-数据模型与部署演示.md](05-数据模型与部署演示.md) | 表的写权分工、目录骨架、部署拓扑、演示脚本、观测 |
| [06-边界与待确认.md](06-边界与待确认.md) | 非目标、风险、从 Mock 到真实的替换点 |
| [07-通信契约总表.md](07-通信契约总表.md) | **面向改契约的人**：拓扑/账号权限、信封逐字段、12 阶段逐一收发契约、事件、失败矩阵、北向 HTTP 与指标清单 |
| [08-后端请求与编排逻辑.md](08-后端请求与编排逻辑.md) | **面向读代码的人**：进程装配、HTTP 层规则、触发链、Dispatch–Await 全链路与幂等分层、计划三级来源与 V0–V9、五节点图语义与状态机、持久化与并发、已知缺陷清单 |
| [09-编排层节点元数据化与热更新方案.md](09-编排层节点元数据化与热更新方案.md) | **规划稿（未执行）**：节点全自定义的 `nodes.json` 规格、契约补到 mode 粒度、三层热更新与在飞 task 版本 pin、编辑/校验/发布接口、P0–P6 实施与验收 |
| [10-前端编排驱动执行与路由DSL规划.md](10-前端编排驱动执行与路由DSL规划.md) | **v4（P1 已落地）**：前端 DAG 即执行依据——契约按 mode 版本化（版本号系统生成的 UTC 时间戳 + sha256 指纹，账本 `contract-versions.json`，改契约必须带变更说明，`make gen-check` 拦），workflow 用 `contract_pin` 钉完整版本，运行期两层硬校验（契约漂移 `drift` 阻断、`compatible` 落后只告警、出参缺字段/类型/枚举越界即 `output_contract_drift`）；余下：`routes` 字段路由 DSL + `shape: free`、DAG→steps 编译器、N8 反向门禁（批次 1b–5，聊天域不做） |
| [11-前后端部署与交付链路.md](11-前后端部署与交付链路.md) | 前端到底部署在哪、生产镜像怎么打怎么上、all-in-one 是什么口径、三种部署形态怎么选，以及 Jenkins 全自动链路的触发与回滚 |
| [12-队列按mode拆分与跨团队强制边界.md](12-队列按mode拆分与跨团队强制边界.md) | 把「合同」从消息字段搬到 broker 边界：12+12 队列 + 12 个 agent 进程（8101–8112）+ 星型账号权限，L1 不可路由 / L2 越权 403 / L3 回程独占，三层强制的现网自证 |
| [13-3D大屏后端接口实现与差异裁决.md](13-3D大屏后端接口实现与差异裁决.md) | 大屏分支要的全部后端接口（快照 / WS 实时通道 / 队列速率 / peek / e2e）落地记录，两份接口文档的冲突裁决 D1–D10，以及「集成测试与现场探针互抢」这类实测坑 |
| [14-合并jsd_web_ui_3d与巡检深度验收.md](14-合并jsd_web_ui_3d与巡检深度验收.md) | 合并 `feature/jsd_web_ui_3d`（巡检重做 + 大屏同源 + Event Bus 页）：6 处冲突怎么判、巡检五种策略的真语义、深度测试矩阵与实测数（466/43/待办 0/mypy 96）、无人值守部署实况（6 次部署里 1 次崩、最后 22 项线上验收全过）、抓出的 4 类真缺陷（含信封枚举缺码、**镜像漏装大屏**）、线上形态与配置真相（30680 才是入口、30099 已失效） |
| [15-巡检统一下发条目与盯构建自动停止.md](15-巡检统一下发条目与盯构建自动停止.md) | 巡检形状统一（`feature/jsd_Inspection`）：计划/扫描/命令三层统一条目 `{url, build?, env_id?}`（url 硬必填、存量作废 422 点名、mock 兜底删除）；「盯构建（watch）」状态机——`building=true` 按策略续轮、`false` 收口自动停计划（FAILURE/ABORTED 立案 triage）、`max_watch_s` 兜底；monitor 契约 v2 重签与会话存储 `plans.watch_state` |
| [16-Checkpoint-Pause-Review标准API与测试策略.md](16-Checkpoint-Pause-Review标准API与测试策略.md) | **分析稿（待拍板）**：C2 只有操作面 5 端点、LangGraph 原生 checkpoint 历史 API 零使用；为 trace/replay 预留的 A1–A5 标准 API 形态、replay 三态契约（IC-D-02）、日志现状评价（格式达标/产品化未做）、负向与端到端测试空白及四层补齐策略 |
| [schemas/stage-contracts.json](../../orchestrator/src/iqe_orchestrator/common/data/schemas/stage-contracts.json) | mode 归属与出入参形状（唯一权威） |
| [schemas/plan.schema.json](../../orchestrator/src/iqe_orchestrator/common/data/schemas/plan.schema.json) | 计划契约：steps / on 路由 / validator 版本 |
| [schemas/envelope.schema.json](../../orchestrator/src/iqe_orchestrator/common/data/schemas/envelope.schema.json) | 消息信封 |

## 6. 术语

- **task（任务）**：台账里唯一一级的实体——一个被跟踪的 CI 失败/回归/异常，从建行到 `closed` / `closed_rejected` / `blocked` 的全生命周期。
  标识是三段式 taskid `task_<32位时间戳>_<16位随机>_<0 或另一个16位随机>`，规则的唯一真源是 [common/ids.py](../../orchestrator/src/iqe_orchestrator/common/ids.py)（口径见 [07 §0.1](07-通信契约总表.md)）。
  `case_id` / `Case` 是 **007 之前的历史别名**，只出现在旧库与旧文档里，本套文档不再用它当术语。
- **下发批次（dispatch）**：一次「向 monitor 下发扫描」的触发，id 是 `task_<32位时间戳>_<16位随机>`。它**不占 `tasks` 表行**，只归档在 `scans.dispatch_task_ids` 与每条派生 task 的 `dispatch_task_id` 列。
- **Plan**：一条 task 的执行路径（YAML）。`source=workflow`（命中 `workflows/*.yaml`）或 `source=llm`。
- **Workflow**：可复用的流程定义（`key/title/enabled/priority/match` + `steps`），人工编写、PR 评审。
- **Step**：计划里的一步 = 一个 Agent + 一个 mode（`id` 在计划内唯一，输出按 `id` 存放）。
- **Execution unit**：`stage:mode`，共 13 个（monitor 1 / triage 1 / reviewer 3 / remediation 1 /
  reproduction 2 / regression 2 / ticketing 1 / reporting 2）。
- **Verb**：result 里的结论词，路由用它选下一步：`internal/external/approve/rework/needs_info/reject/
  regression/not_regression/blocked/end`。
- **Signal**：Monitor 对一次构建的判定（`none` / `error`）。
- **Signature**：失败指纹，`component:error_code`，签名族用于去噪、查重与计划匹配。

## 7. 明确不做（v1 边界）

- 不做真实 Jenkins/Jira 写操作、真实受控重跑（全部 Mock 化）。
- 不做多总线节点、多编排实例高可用、跨机房。
- 不做人工审批 UI（闸门是 Agent 内部的结论，可在 UI 看结论但不在 UI 点批）。
- 不做 Agent 之间的直接通信或 Agent 自选下游；不做 LLM 自由 DAG。
