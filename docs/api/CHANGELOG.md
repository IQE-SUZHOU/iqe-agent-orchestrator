# 接口变更历史 — Orchestrator API

> 前端只读这个文件即可。标记含义见 [README.md §0](README.md#0-变更标记规范前端只需看这个)。
> **当前 API_VERSION：`v1.0.0`**（与 [README.md](README.md) 顶部、`openapi.snapshot.json` 的 `x_api_version` 必须一致）。

标记：🆕 ADDED · ♻️ COMPAT · ⚠️ BREAKING · 🗑️ DEPRECATED · ❌ REMOVED · 📝 DOCS

---

## 未发布（checkpoint 标准 API A1–A5：快照链 / 时间旅行 / 暂停上下文 / replay 三态 / 交叉视图）— 目标 `v1.4.0`

> 分支：`feature/zx_review-pauses`。规格：`docs/architecture/16-Checkpoint-Pause-Review标准API与测试策略.md` §3.2。
> 原则：以 LangGraph 原语为准（get_state_history / get_state / checkpoint_id），不自造 second source of truth。
> 契约冻结：`thread_id = task_id#gen`、`pause_id = task_id#gen:step_id:attempt`；`checkpoint_id` 由 checkpointer 生成。

### ♻️ COMPAT（评审暂停语义收敛三件套 F1/F2/F4，2026-12-11）

- `POST /api/review-breakpoints`：blocked 任务从放行（201）改为 409
  `{detail:{code:"task_not_advancing", status:"blocked"}}`——blocked 属终态词表
  （human rejected 等业务终态不该再收新断点）；graph_crash 崩溃现场的自动续跑
  是内核恢复语义，不影响断点守卫。前端动作：无需（`checkpoints.err.*` 已有映射）。
- `GET /api/review-pauses`：`limit` 夹取到 `[1,500]`——负数在 PG 里语义是
  「不限行数」（全表泄漏），0/超大值同样兜住。前端动作：无需（默认 50 不受影响）。
- `POST /api/review-pauses/{pause_id}/resume`：resuming 残留收敛——同 decision 重试时，
  若任务已换代（pause.gen ≠ 任务当前 gen）或已终态，直接收尾回
  `202 {status:"done", pause_id}`（decision 原样保留可审计），不再 409 永久卡死；
  任务同 gen 且推进中仍 409 `task_not_waiting_review`。前端动作：可选优化——
  收到 `status:"done"` 时把该行从待办列表标记为已收敛。
- `POST /api/tasks/{task_id}/replay`（mode=new_gen）：作废循环同时补收
  resuming 且 decision.action=abandoned_by_replay 的残留行（finish_pause，
  不改 decision）——claim→finish 之间崩溃不再留悬空台账行。

### 📝 DOCS（/api/config 增加 crash_point 字段，L4 故障注入旋钮可见性，2026-12-11）

- `GET /api/config` 响应新增 `crash_point`（字符串，默认空串）：L4 故障注入崩溃点
  （`after_dispatch` / `after_decision` / `before_artifacts` / `before_finish_pause`，
  命中即编排进程 SIGKILL 自杀，doc 16 §5）。空串 = 未武装。前端动作：无需
  （运维用——演练实例上要能一眼看出进程带着「随时会自杀」的旋钮）。

### 📝 DOCS（review-pauses 错误 detail 中文化修复，2026-12-10）

- 评审暂停组端点的错误 detail 从写死的中文句子改为**稳定错误码**（前端按 code 走 i18n，
  英文界面下不再显示中文提示）：`POST /api/review-breakpoints` 终态 409 →
  `{detail:{code:"task_not_advancing", status:"…"}}`；`resume` 组 422/409 →
  `invalid_resume_request` / `reject_no_output` / `override_requires_output` /
  `decision_immutable` / `task_not_waiting_review` / `{code:"pause_not_waiting", status:"…"}`；
  `review_not_ready`（503）。前端动作：无需（`CheckpointsPage` 已按 code 映射文案，
  未知码回落原样 detail）。

### 🆕 ADDED（台账聚合，编号 66）

- `GET /api/review-pauses/counts`：按 task 聚合暂停台账——
  200 → `{"items": [{"task_id","waiting","done","latest_created_at"}]}`，按
  `latest_created_at` 倒序；resuming 等过渡态不计入 waiting/done 口径，但 task 行
  仍出现（group by 语义）。全量分组不分页（行数 = 有台账的 task 数）。
  **前端动作**：任务下拉「暂停×N」徽标数据源（`client.ts` 新增 `reviewPauseCounts`）；
  与「待复核」收件箱（全局 waiting 列表）口径互补，对账走 /metrics。
  ⚠️ 端点注册在 `/api/review-pauses/{pause_id}` 之前（FastAPI 按注册序匹配）。

### 📝 DOCS（文档欠账补登 + api-audit 工具修复，2026-12-10）

- 补登记 Jenkins 环境 5 端点（`GET/POST /api/jenkins/envs`、`PUT/DELETE
  /api/jenkins/envs/{env_id}`、`POST /api/jenkins/envs/{env_id}/test`，路由在
  `jenkins_env_api.py` 经 include_router 挂载，此前审计扫描不到）；`/api/bus/queues`
  索引补「前端在调」标记。前端动作：无需。
- `tools/api_doc_audit.py` 两处修复：① 后端路由扫描清单补入 `jenkins_env_api.py`
  （此前该模块路由全盲，登记后反报 GONE）；② 路径模板插值归一化把反引号模板里的
  三元查询串（`` `?prefix=…` ``）误判成 `{}` 幽灵路径——引号类字符补反引号。

### ♻️ COMPAT（stats 命中率接真值 + review_breakpoints 软删审计 N5，2026-12-10）

- `GET /api/review-pauses/stats` 的 `hit_rate` 从恒 null 变为真实值：
  `round(命中拆除的岗（removed_reason=hit） / review_breakpoints 全表行数, 4)`，≤100%，
  分母 0 仍回 null。口径仅覆盖 API 一次性断点；声明式岗哨常驻不落表、不计入。
  ⚠️ 刻意不用 review_pauses 行数当分子：台账混着声明式岗哨暂停与 N5 前旧数据，
  会算出爆表值（实测 733%），2026-12-10 已修正。
  同批新增 `hit_rate_factors`（`{placed, hits}` 分子分母原样下发，前端 hover
  口径气泡展示真实命中/设岗数；db 缺席为 null）。
- 支撑改动（`POST/DELETE /api/review-breakpoints` **形状零变化**）：`review_breakpoints`
  改软删除（migrations/009，`status/removed_at/removed_reason`），命中拆 `reason=hit`、
  手工拆 `reason=manual`，拆后再设同一 (task, step) = 复活同一行不涨分母；
  `GET` 列表仍只回在岗行，DELETE 404 语义不变。
- **部署注意**：需先跑 `ci-db-migrate`（009 为加列幂等，存量数据自动回填 `standing`）。
- **前端动作**：无需（命中率为 null 时整枚隐藏的规则不变；null 仅出现在全新库）。

### 🆕 ADDED（4 个端点，编号 61–64）

- `GET /api/tasks/{task_id}/checkpoints`（A1）：状态快照链——`get_state_history(thread_id=task_id#gen)`
  倒序全量，`?gen=` 选代（缺省 progress.gen）、`?limit=`（默认 100）。trace 页「状态快照链」数据源，
  与 `stage_runs` 按 `(task_id, gen, step_id, attempt)` 对齐。
- `GET /api/tasks/{task_id}/checkpoints/{checkpoint_id}`（A2）：时间旅行查看任意快照——
  `get_state(config with checkpoint_id)`，单项形状同 A1。⚠️ checkpointer 查无此 checkpoint 时
  config 回显请求值，判真实性看 `created_at`。
- `GET /api/review-pauses/{pause_id}`（A3）：待裁决卡片完整上下文——pause 行 + task 行 +
  `get_state.tasks[].interrupts` 载荷（pause_id/agent_output/step_id/verb）+ 节点声明（nodes.json）+
  断点来源（declarative / api_breakpoint / reentry）。`pause_id` 含 `#`，URL 须 percent-encode。
- `GET /api/tasks/{task_id}/pauses`（A5）：`review_pauses` 交叉视图——每次暂停交叉出
  `checkpoint_id`（来自快照历史 interrupt 载荷，含已裁决行）与 `checkpoint_thread_id`。

### ♻️ COMPAT（`POST /api/tasks/{task_id}/replay` 三态扩展）

- Body 新增可选 `{"mode":"new_gen|from_checkpoint|golden_dataset", "from_checkpoint_id"?, "include_pauses"?}`；
  **不带 body 的老调用方行为零变化**（= new_gen）。
- `mode=from_checkpoint`：同 gen 时间旅行重放（`from_checkpoint_id` 必填）——checkpoint 之前不重跑、
  之后全重放（interrupt 重新触发），响应含 `mode/checkpoint_id`，gen 不变。
- `mode=golden_dataset` → 422（归 D2 批量评测，契约 IC-D-02 不混用参数空间）。
- **暂停中任务（waiting_review）replay 默认放行**（2026-12-10 拍板，doc 16 §6-2）：
  `mode=new_gen` 直通换代，且旧 gen 等待中的暂停一并作废（pause 行终态 done +
  `action=abandoned_by_replay, actor=system` 决定落库）；
  `mode=from_checkpoint` 对暂停中任务仍 409（`paused_task_replay`，与在途 interrupt 冲突须先裁决）；
  `include_pauses` 仅显式入参位。
- **前端动作**：现有 replay 调用无需改动；若要做「从快照重放」入口，先调 61 拿 checkpoint_id，
  处理新增的 409（暂停中 + from_checkpoint）/404（checkpoint_not_found）/422 分支；
  暂停任务的 replay 入口不再需要拦截弹窗（后端已放行并作废旧暂停，前端可展示「将作废旧暂停」提示）。

### 🆕 ADDED（效能口径，编号 65）

- `GET /api/review-pauses/stats`（doc 16 §5.3）：检查点页副标题行内联 KPI 的数据源，一行三枚指标。
  200 → `{"hit_rate": null, "latency_seconds": {"p50","p90","samples"}, "recovery": {"scanned","resumed","success_rate"}}`。
  - `latency_seconds`：已裁决暂停的响应时延 P50/P90（秒，1 位小数；排除 replay 放行作废行
    `abandoned_by_replay`——系统瞬时落账不代表人工响应速度，见 `db.pause_decided_lags`）。
  - `recovery`：`resume_incomplete` 启动恢复扫描的 scanned/resumed 累计——**进程内计数器，重启归零**，
    不是持久指标；`success_rate = resumed/scanned`（分母 0 时 null）。
  - `hit_rate`：恒 null——分母需 N5 设岗审计列（断点谁设的），落地前不下发假数据（前端 null 整枚隐藏）。
- **前端动作**：CheckpointsPage 副标题行内联三枚指标（断点命中率 / 人工响应时延 · 中位 / 恢复成功率），
  hover 浮出口径说明；`hit_rate` 为 null 时整枚隐藏；`success_rate`、p50/p90 为 null 时同规则。

### 📝 DOCS（同批）

- README §2 索引表补 61–65、replay（#18）条目改写；新增「checkpoint 标准 API（观测面）」正文节。
- `orchestrator/src/iqe_orchestrator/app.md` / `graph.md`、`orchestrator/tests/test_checkpoint_api.py.md`
  旁路文档同步；`docs/architecture/07-通信契约总表.md` 补 4 行。

---

## 未发布（评审暂停：断点 + 人工裁决 confirm/override/reject + 可观测指标）— 目标 `v1.4.0`

> 分支：`feature/zx_review-pauses`。设计稿 §6/§7/§12（本地留档，不入库）。端点形状不变（5 个），
> 本轮语义扩展：`resume` 的 `action` 从 `confirm|override` 增加 `reject`。

### ♻️ COMPAT（行为口径）

- `POST /api/review-pauses/{pause_id}/resume` 的 `action` 新增 **`reject`**：人工废弃任务——
  不写业务产物、不推进路由，任务转终态 `blocked`（`blocked_reason=human rejected: <reason>`），
  pause 落 `done`，decision 完整审计。reject 不得带 `output`（带了 422）；reject 后任务为终态，
  再次 resume 返回 **409**。confirm / override 既有语义零变化。
- 首次 claim 路径补终态守卫：`task` 非 `waiting_review` 时 resume 返回 **409**（此前只在幂等重投递分支检查）。
- `GET /api/review-pauses/stats` 的 `recovery` 口径持久化（migrations/011）：`resume_incomplete`
  每次启动扫描落一行 `recovery_scans` 审计表（scanned/resumed/recovery_failed/skipped_busy），
  stats 改读全表 SUM——**不再随重启归零丢历史**（旧口径 = 进程内计数器，只覆盖最近一次启动扫描；
  编号 65 条目留档）。响应形状不变，`hit_rate` / `latency_seconds` 零变化。
  **前端动作**：仅 i18n 口径气泡文案改「每次启动扫描落库持久累计」，其余无需改动。
- `/metrics` 新增 4 个指标：`review_pauses_waiting`、`review_pauses_oldest_waiting_seconds`、
  `review_pauses_decisions_total{action}`、`tasks_recovery_failed_total`。响应格式不变，纯新增行。
- **前端动作**：checkpoints 页已在用这 5 个端点，需把 `resumeReview` 的 `action` 类型扩为含 `reject`
  并提供废弃入口；其他页面无需改动。

### 📝 DOCS（同批）

- 补登记 5 个此前 UNDOC 的端点（`POST/GET /api/review-breakpoints`、`DELETE /api/review-breakpoints/{task_id}/{step_id}`、
  `GET /api/review-pauses`、`POST /api/review-pauses/{pause_id}/resume`），消除本特性 UNDOC 与 UI-CALL。
## 未发布（巡检统一：下发条目 {url,build?} + 盯构建 watch 自动停）— 目标 `v1.4.0`

> 分支：`feature/jsd_Inspection`。口径全览见 [15 篇](../architecture/15-巡检统一下发条目与盯构建自动停止.md)。
> **一句话**：巡检/扫描的下发形状统一成 `{url, build?, env_id?}`（`url` 硬必填，构建地址 = `{url}{build}/`），
> mock 兜底与字符串旧形状**整批作废（假设无存量，不做兼容读）**；新增「盯构建（watch）」计划——
> 每轮问一次 agent 侧 `building`，job 跑完自动停本计划，`FAILURE/ABORTED` 自动立案 triage。

### ⚠️ BREAKING（存量全部作废，422 点名，不静默兜底）

| # | 变更 | 前端要改什么 |
|---|---|---|
| B14 | `POST /api/inspections`、`PUT /api/inspections/{plan_id}` 的 `pipelines`：只收对象 `{url, build?, env_id?}`；字符串 / `{name,url}` 旧形状 → **422** | 表单产出条目对象；`url` 拼不出就挡住保存 |
| B15 | `POST /api/scan`：`jobs_filter` 删除；`pipelines` 必填（空/缺失 → 422）；条目带 `build` → 422（watch 只能走计划） | 删 `jobs_filter`；条目 `{url, build:null, env_id?}` |
| B16 | 计划/执行台账响应 `pipelines` 同为条目；计划加 `watched` + `watch_state`，执行行加 `watched` | 列表徽标/台账按新字段渲染 |
| B17 | `monitor.scan` 契约重签（`monitor.scan → 2026.12.09.102904`）：agent 区 input `{scan_id, task_id?, lookback, url, build}`（`jobs_filter`/`pipeline` 作废）；output 为 anyOf〔扫描分支 `{scan_id,observations,counts}`，watch 分支 `{url,build,building}`〕，echo 字段 `pipeline`/`source` 删除 | 只有 agent 侧受影响；工作流若钉过旧 monitor.scan 版本会 `output_contract_drift` |

### 🆕 ADDED

- **watch 计划**：条目 `build` 正整数 = 盯这个构建、`"auto"` = 盯最新构建（下发前读 `{url}api/json?tree=lastBuild[number]` 只读定号）。
  一个计划最多 1 条 watch 条目且不能与扫描条目混排（422）。步骤名 `watch{round}`，会话存 `inspection_plans.watch_state`
  （`{build,round,session,started_at,dispatch_task_id}`，迁移 `008_inspection_unify.sql`），编排层重启续盯。
- 状态机：`building=true` → 本轮 done + 按策略排下一轮；`building=false` → 收口（`enabled=false`、`next_run_at=null`、`watch_state=null`，
  可手动启用复活），`result ∈ FAILURE/ABORTED` 立案一条 triage 任务（SUCCESS 只关计划）。
- `params.max_watch_s`（所有策略可传；默认 86400 秒，范围 300 ~ 604800）：超时 → blocked(`watch_timeout`) + 停计划；
  ok 但回执缺 `building` → blocked(`watch_bad_output`)（保会话，人工处理）；定号失败 → blocked（不落会话）。
- `POST /api/inspections/{plan_id}/run` 对 watch 计划可回 `status:"watching"`；watch 轮 `counts` = `{round,build,build_resolved?,tasks_created,building,result}`。
- watch 签名（url, build）在 PUT 里变化 → `watch_state` 自动重置。
- `GET /api/jenkins/builds`：巡检表单 triager 分支的「刷新」按钮用——用户手填 job 地址（`url` 必填，`env_id` 可选取凭据），
  返回最近构建**倒序** `{ok,url,builds:[{number,building,result}]}`（`limit` 默认 50，夹 `1..200`），页面默认填最新一个；
  地址填错 / 连不上**也回 200** `ok:false` + 人话 `error`（只有 `env_id` 不存在才 404）。见 [README](README.md#get-apijenkinsbuilds)。

### ♻️ COMPAT（行为口径）

- 五种策略、`lookback` 口径、`strategy_text`、调度 tick 语义不变；watch 只是把「条目怎么下发、何时停」换了形状。
- 一次性巡检（`POST /api/scan`）读 Jenkins 真值，不再有任何夹具路径；`scenario` 降级为纯溯源标记。
## 未发布（模型连通性探针：点保存之前先问一遍这份模型能不能用）

> 分支：`feature/jsd_openHarness`。实现 `orchestrator/src/iqe_orchestrator/llm_probe.py`，
> 界面入口是「设置 → 模型」里「发布」按钮左边的「测试连通性」。口径详见 [README §14.6](README.md)。
> **一句话**：`base_url` 或 `model` 写错一个字符，页面毫无异常，要到真提问时才炸——这条端点把判定点搬回到写错的地方。

### 🆕 ADDED（1 个端点）

| # | 端点 | 说明 |
|---|---|---|
| A34 | `POST /api/llm/config/probe` | 探**请求里这份草稿**（不是已发布那一代）：先用上游 `GET /v1/models` 核对 model 名，再真跑一小口（`max_tokens=24`，同时最多探 3 份）。只读——不落库、不换指针、不推总线，探十次也不会多出一个世代。逐份回 `level`（`ok`/`warn`/`fail`）＋ `stage` ＋ 原因；名字不在上游清单里时，原因里直接给出它那边真实的 id 与最接近的写法。**一律 200**（只有 `doc` 不是对象才 422），草稿形状不合法也照探，原因进 `doc_errors`。响应与日志不含 api_key（上游回显的凭据一律脱敏）。 |

**前端要吸收的口径**：`warn` 不是坏了（上游没有 `/v1/models`、正文被自带 reasoning 吃空、引擎被占着排队，都只算 warn），
所以按钮只警告不拦发布；草稿一改，上一次探测结果在界面上当场清空，不许把旧结论当新的看。

---

## 未发布（画布接管执行：草稿发布 → 版本钉住 → 引擎 branch_map 路由 → 大屏联动）— 目标 `v1.3.0`

> 分支：`feature/jsd_canvas_exec`。全链路与口径见 [10 篇 §14](../architecture/10-前端编排驱动执行与路由DSL规划.md)、大屏帧见 [13 篇 §5.2](../architecture/13-3D大屏后端接口实现与差异裁决.md)。
> **一句话**：WorkflowPage 的画布草稿从「保存回显」变成「发布即接管执行」——新版本落 `workflow_revisions` 并立即 active，
> 之后每个新任务（含重放）钉住当下 active 版本，按画布 branch_map 路由；大屏 snapshot 帧带画布节点流转。

### 🆕 ADDED（5 个端点）

| # | 端点 | 说明 |
|---|---|---|
| A20 | `POST /api/workflows/drafts/{key}/publish` | 草稿 → 编译形状（`canvas_from_draft`）→ 全量校验（V0–V12，画布口径豁免 V4/V9）→ 新版本立即生效。版本名 `v{YYYYMMDD-HHMMSS}-{version}`（不重复）。422 回 `{ok:false,errors:[{path,message}]}`（`$.canvas` 画布违规 / `$.plan` 计划违规），发布按钮逐条展示 |
| A21 | `GET /api/workflows/versions` | `{key,takeover,items:[{version,status,active,title,sha256,note,step_count}]}`，新→旧 |
| A22 | `POST /api/workflows/versions/{version}/activate` | 回滚/切换生效版本（404 = 版本不存在） |
| A23 | `POST /api/workflows/deactivate` | 撤下接管：active → retired，之后新任务回落内置/registry 链路 |
| A24 | `GET /api/workflows/active` | `{takeover,key,version,sha256,title,step_count,published_at}`；WorkflowPage 徽标与大屏共用 |

### 🆕 ADDED（LLM 模型网关，3 个端点）

| # | 端点 | 说明 |
|---|---|---|
| A25 | `POST /api/llm/gateway/v1/chat/completions` | OpenAI 兼容网关：现读当前 published 那一代 → 选 `models[active]` 或指名池内某份 → 注入 key、改写 `model` → 转发；`stream` 原样透传 SSE。`model` 池外 400（不做跳板）、没发布过 503、那份停用/端点没配 409、上游错 502（带 `upstream_status`）、超时 504。响应附 `iqe:{version,sha,model_name,active,upstream_host}`。**存在理由**：DSH 只配一路永久 provider `iqe-llm`/`iqe-active`，于是 IQE 发布新一代后 DSH **免重启**就用上（改 DSH 配置文件这条路实测不热生效）。 |
| A26 | `GET /api/llm/gateway/v1/models` | `iqe-active` ＋ 池内名字，`owned_by: "iqe:<version>"` |
| A27 | `GET /api/llm/gateway/status` | 世代/指纹/active/池内每份（只露 host:port）＋ 消费方记账（`X-IQE-Client`、来源、用过哪一代、时间） |

### ♻️ COMPAT（`POST /api/llm/config` 的 api_key 口径）

发布时 `api_key` **省略**或等于打码哨兵 `"***"` → 沿用上一代**同一位置**的密钥；`"-"` → 显式清空。
之前留空会把密钥擦成空串（设置页的「留空表示保持现有密钥」在承诺这件事，后端没有兑现）。
指纹计算排在继承之后，所以「只改温度不改 key」仍是 `noop=false` 但密钥不会丢。
前端无需改动：卡片本来就不回显真实密钥、也不发送它（`ModelProfileCard.vue:89`）。

### 🆕 ADDED（wire 形状，只加不减）

- `snapshot` 帧（WS 首帧 + `GET /api/bigscreen/snapshot`）新增 **`workflow`** 段：`{version,title,sha,published_at,takeover,running_tasks,nodes[],edges[]}`；无生效画布/无库 = `null` 键恒在。3D 右栏与 2D 驾驶舱的「编排画布」面板只吃这一段。
- 草稿 `branches[]` 透传可选 `set_status`/`max_loops`；`edges[]` 新增可选 `kind:"jump"`（回炉线不参与草稿成环检测，编译成 `jump_to` 分支）。
- `task.progress` 新增 `workflow_version`（画布计划任务）；`plan.source` 枚举新增 `canvas`。

### ♻️ COMPAT（行为口径）

- **默认无变化**：没发布过画布版本前，新建任务仍走内置/registry 链路；开关 `CI_CANVAS_TAKEOVER`（默认开）关掉即整链回落。
- 画布任务的分支没命中 → 任务 `blocked`（`画布分支没有命中 step=…`），不做内置兜底；回炉耗尽 → `blocked`（`{key} 回炉超过 {n} 轮`）。
- `validate_plan` 新增关键字参数 `canvas_exempt`（仅画布链路传 True，豁免 V4/V9；V5/V6 照常）；外部调用方不传 = 行为不变。
- **部署口径追加（2026-12-08）：消费端不再打入编排层镜像**。两个编排层镜像（根与 allinone）不再安装 `agents`，
  allinone 的 `RUN_MOCK_AGENTS` 开关删除——k8s 里 `q.agent.*` 的消费者数从 12 变 0，案件在外部 agent 接入前
  停在 `blocked`（等待补料）。API 形状不变；`/api/bus/topology`、`/api/bus/queues` 的 consumers 字段成为第一排障入口。
- **mock agent 只连 MQ（2026-12-08 同日追加，feature/jsd_debug）**：`AGENT_NO_DB` 默认开——agent 进程不连 PG，
  库内幂等改由编排层 `mark_late` 兜底。结果信封的 `evidence_refs[]` 条目新增可选 `body`/`truncated`/`scan_id`
  （无库模式下正文内联回传；有库模式不变）。巡检台账在无消费者线上的正常终态为 `blocked`+`error.code=timeout`。

### 📝 DOCS（同批）

- 架构 [10 篇](../architecture/10-前端编排驱动执行与路由DSL规划.md) 新增 §14「画布接管执行的落地」；[13 篇](../architecture/13-3D大屏后端接口实现与差异裁决.md) §5.2 增 `snapshot.workflow` 键说明。
- 测试：`test_workflow_runtime.py`（38）/ `test_workflows_publish.py`（10）/ `test_graph_canvas.py`（6）/ `test_bigscreen_workflow.py`（4）。

---

## 未发布（MQ 消息 payload 两段式：orchestrator 区 / agent 区）— 目标 `v2.0.0`（与任务标识换代同批发布）

> 分支：`feature/jsd_contract_format_v3`。格式声明的权威真源是 `stage-contracts.json` 顶层 `x-payload-format` 键；
> 包/拆各一个边界单点：[common/envelope.py](../../orchestrator/src/iqe_orchestrator/common/envelope.py) 的
> `wrap_input/unwrap_input/wrap_output/unwrap_output`。
> **一句话**：MQ 上的 `payload.input` / `payload.output` 换成 `{orchestrator:…, agent:…}` 两段式；
> 进程内部（graph/handler）与台账（`stage_runs.output`、probe 响应）**仍是扁平业务字段**——两段式止步于 MQ。
> 入参宽进（业务字段按需填写，偏差只回显 advisory），出参严出（出参契约继续硬校验 + 回显一致性硬比对）。

### ⚠️ BREAKING

| # | 变更 | 细节 | 前端/外部动作 |
|---|---|---|---|
| B10 | ⚠️ MQ 命令消息 `payload.input` 换两段式 | 形状：`{"mode": …, "input": {"orchestrator": {"task_id"（必填，须与信封一致）, "run_id"?, "step_id"?, "attempt"?, "scenario_hint"?}, "agent": {业务字段，按需}}}`。包装单点在 `make_command`：扁平 input 自动包；显式两段式原样透传；非 dict 的坏 input 不包、留给 agent 硬拒。agent 侧拆包后才交给 handler；切换窗口的旧形状消息宽松接受并计数（`ci_payload_legacy_input_total`） | 自编消息 / 外部探针要按新形状发；页面、台账、graph 不用改 |
| B11 | ⚠️ MQ 结果消息 `payload.output` 换两段式（带**回显**） | agent 发结果前包成 `{orchestrator:{task_id, step_id, attempt, produced_by, duration_ms}, agent:{结论字段}}`；编排层拆包后落库——`stage_runs.output`、`/api/dev/agents/{stage}/send` 回执的 `output`、graph state 与旧版完全同形。回显 `task_id` 与信封不一致 = 串线：结果被 nack 进 DLQ（台账 reason 走 x-death 定性 `consumer_rejected`，编排日志 `result_echo_mismatch`，计数 `ci_result_echo_mismatch_total`） | 消费 `q.audit.results` 的外部探针要拆包（audit 镜像的是原始 wire 信封） |
| B12 | ⚠️ `POST /api/dev/agents/{stage}/send` 校验语义收窄 + 200 响应换键 | **422 只剩硬类**：mode 不属于该 stage、契约文档不可用（`contract_errors` 仍只出现在 422）。业务字段（agent 区）与 hint 契约不符**不再拦**：200 照投，回执新增 `advisory_warnings: [{path,message}]`（agent 侧处理同一条数据并计 `ci_input_contract_advisories_total`）。`skip_validation` 新语义：跳过 advisory 对照，**不豁免硬类**。`input` 允许直接给两段式（`orchestrator` 故意写错就能演练 agent 硬拒收） | `MockSendResult.contract_errors` 只可能来自 422；200 读新键 `advisory_warnings`；`DebugPage.vue` 已改（advisory 标黄、本机不再拦截发送） |
| B13 | ⚠️ `POST /api/ops/inject` 的 `bad_payload` 演练机制换硬类，DLQ 原因文本变 | 旧机制（空 input → 契约拒收 → `reason=contract_violation…`）随入参 advisory 化失效。新机制：投一条 `orchestrator.task_id` 故意与信封不一致的两段式 → agent 硬拒收 → nack → DLQ，`reason=orchestrator_task_mismatch: 下发回显 task_id=… 与信封 task_id=… 不一致`。`bad_command`（unroutable）与 `duplicate_command` 不变 | DLQ 面板 / 演练脚本不要断言旧 reason 前缀 |

### 🆕 ADDED（DLQ reason 新枚举 + 计数）

- DLQ `reason` 新增：`orchestrator_task_mismatch`（下发回显与信封不一致）、`missing_orchestrator`（wire 形状但缺 orchestrator 区）。
  旧 `contract_violation` 保留给**旧形状在途消息**的定性（切换窗口口径）。
- 新计数：`ci_input_contract_advisories_total`（agent）、`ci_payload_legacy_input_total` / `ci_payload_legacy_result_total`（切换窗口流量）、
  `ci_result_echo_mismatch_total` / `ci_result_echo_missing_total`（编排）。

### 📝 DOCS（同批）

- 架构文档 [02-消息总线与消息契约.md](../architecture/02-消息总线与消息契约.md) 增「payload 两段式」节；
  [07-通信契约总表.md](../architecture/07-通信契约总表.md) 的 input/output 表按新口径重写；
  [web-ui/docs/debug-send-api.md](../../web-ui/docs/debug-send-api.md) 按 422-硬类/advisory 语义更新。
- `stage-contracts.json` 新增顶层 `x-payload-format` 声明键。**字段契约本身没动**（业务 input/output 的 schema 原样），
  所以 `make contract-version` 判定「有效字段契约没有变化，不发新版本」——这是预期结果，不是漏盖戳。
- **agent 设置页样例数据（包内 `mode_samples/` 12 对 input/output JSON）按当前架构迁移 id 口径**：
  链路 `task_id` 换三段式、`scan_id` 换裸 ULID、`obs_id` 换 `obs-<scan_id>-<build>`（旧 `demo-task-external` /
  `scan-demo-*` 全部退役）。当时口径「样例本体保持扁平」已被本批末节 **两段式口径改版** 取代。
  新增钉子测试 `tests/contract/test_mode_samples.py`，`web-ui/src/data/agent-contracts.ts`
  离线兜底与 `web-ui/docs/agent-contracts-api.md` 同步（顺带修掉文档里残留的 `case_id` 上上代口径）。
- `openapi.snapshot.json` 本批刷新（`make api-audit-update`）。

### ♻️ COMPAT（同批追加：agent 设置页样例改「完整 MQ 报文」两段式存储）

- **样例本体口径反转**：包内 `mode_samples/` 12 对 JSON 与前端离线兜底改为两段式——
  `{"orchestrator": {"task_id"}, "agent": {业务字段}}`（output 的 orchestrator 区多带 `produced_by + duration_ms` 回显）。
  **字段契约与执行路径没有任何变化**（`stage-contracts.json`、agent 运行时、dispatch 零改动，契约账本继续不盖戳）；
  变的只是「设置页/接口展示的样例内容」：`GET /api/agents/contracts` 的 `input/output/custom_*/sample_*` 键值随存随取。
- `POST /api/agents/contracts/validate` 与 `PUT …/{mode_key}/{direction}` 门两段式感知：`orchestrator` 区只硬校验
  `task_id` 非空字符串（`run_id / step_id / attempt / scenario_hint / produced_by / duration_ms` 出现时核查类型）；
  `agent` 区按字段表核（错误路径带 `$.agent.` 前缀）；**旧扁平形状的存量定制依旧合法**，无需被迫迁移。
- 「点我试试」试投补强（纯前端）：发送前把 `orchestrator.task_id` 换成新的 `mock-…` 信封 id（每次真投都换，
  顺带避开 agent 幂等去重的 timeout 假象）；手改过的业务 `task_id`（如 reporting 指真实台账任务）保留不覆盖。
- 钉子测试重定义：`tests/contract/test_mode_samples.py` 12 mode × 4 关（样例本身即合法 wire / agent 区 advisory
  零告警 / output 的 agent 区过硬契约 / 回显区完整且与 input 同链）；`orchestrator/tests/test_agents_api.py`
  新增两段式与半壳拒收用例。

### ♻️ COMPAT（同批追加：保存门放宽——硬校验只保留两段式 + orchestrator.task_id）

- `POST /api/agents/contracts/validate` 与 `PUT …/{mode_key}/{direction}` 的**保存门**只硬拦两条：
  ① content 必须两段式（`orchestrator`/`agent` 两区都存在且为对象）；② `orchestrator.task_id` 非空字符串。
  不过即 422。其余（agent 区缺必填/类型/枚举/未知字段；orchestrator 区上下文键的未知键与类型偏差）
  全部降为 **advisory**：保存成功，响应回显 `advisory_warnings: [{path, message}]`（validate 响应同时新增该键）。
- 扁平形状的 content 不能再保存（缺两段式结构 → 422，提示「可点恢复默认」）；**库里旧扁平 custom 仍可读、
  页面仍兼容显示**，只是再保存要转成两段式。
- 依据：定制内容不进执行路径（agent 出参校验、路由 verb 策略、画布字段白名单都读 `stage-contracts.json`）。
  **运行时检测逻辑零改动**——mock-send 预检、agent 出入参硬校验、DLQ 定性口径全部不变。
- 页面：保存成功但有业务偏离 → 黄条「已保存（v…），但 N 处与契约字段表有出入」；编辑器黄条不变（advisory 提示）。

## 未发布（自然语言入口：把聊天页接到助手服务）

> 代码节点：本分支 `feature/jsd_openHarness`。后端实现是独立模块
> [chat_api.py](../../orchestrator/src/iqe_orchestrator/chat_api.py)（`POST /api/chat` 事件流 + `GET /api/chat/health`），
> 端点正文见 [README.md §13](README.md#13-自然语言入口聊天页)，前端契约见
> [chat-contract.md](../../web-ui/docs/chat-contract.md)，接入形态见 [openHarness/README.md](../../openHarness/README.md)。
> **一句话**：聊天页此前一直是前端自己演的假回复；现在同一源问一句话，编排层把它转给助手服务，
> 助手去调本编排层的只读接口取数，答案与「它查了什么」一起以事件流推回页面。
>
> **为什么不 bump 版本号**：这批只**新增**端点，现有端点的请求/响应形状一个都没动（聊天页原来用的
> `POST /api/chat` 在后端根本不存在）。按末尾「版本递增」规则属 MINOR，等与 `v2.0.0` 一起发布时并入。

### 🆕 ADDED

| # | 变更 | 细节 | 前端动作 |
|---|---|---|---|
| A1 | 🆕 `POST /api/chat`（事件流） | 请求体 `{message, session_id?, subtask_id?}`；响应恒 200 + `text/event-stream`，帧为 `meta/text/reasoning/trace/usage/error/done` + `data: [DONE]`。**上游出事也是 200**，坏消息在流里（`{"error":"…"}`），不再有 5xx | 契约原来只有 `text/done/error`。新增帧**必须能忽略**（不认识就跳过），不能因为多认一个键就报错；`text` 仍是正文唯一来源 |
| A2 | 🆕 `GET /api/chat/health` | 助手可用性探针：200 带 `provider/model/max_concurrent`，503 带 `{"ok":false,"error":"…"}`。页面挂载时探一次，据此决定真助手还是本地演练 | 必须运行时探测：`dist` 是构建期产物，靠重新打镜像开关不现实 |
| A3 | 📝 `chat-contract.md` 的 `case_id` 纠偏 | 契约文档 §4 的示例还写 `case_id`，代码里早就是 `subtask_id`（命名换代后的历史字段名） | 已在文档里改齐；自研脚本照文档写的会拿到 422 |
| A4 | 📝 助手能力由环境变量决定，默认关闭 | `DSH_BASE` 空 = 助手未启用：`POST /api/chat` 仍返回 200 + 一句「助手未启用」的 error 帧，`GET /api/chat/health` 返回 503 | 页面必须把「未启用」显示出来并退回本地演练，不许静默假装有助手 |
| A5 | 📝 撤掉 `tools/api_doc_audit.py` 里 `/api/chat` 的 PLANNED 登记 | 后端实现之前它挂在 `PLANNED_CALLS`（意思是「契约已定、后端未实现」）。现在这一族改由索引表 + §13 正文记账，并且这两行的前端行号改拿 `web-ui/src/api/chat.ts` 校验（聊天页有自己的适配器，不走 `client.ts`，拿 client.ts 校验必然对不上） | 不用改代码。`make api-audit` 对这一族的口径从「PLANNED 提示」变成「🆕 路径新增」，待办数不变 |

### ⚠️ 前端要防御的两件事

| # | 现实 | 建议 |
|---|---|---|
| 1 | 一轮助手回答**以十秒计**（它会自己去调好几个接口取数） | 发送按钮要能变成「停止」；`AbortController` 断流后已收到的正文要保留 |
| 2 | 助手侧的会话上下文可能在你下一次提问时已经是新的（助手重启/会话过期） | 首帧 `meta.new_session=true` 且本页已有历史 → 明确提示「服务端上下文已重置」，不要假装连续 |

### ♻️ COMPAT（这一路的可见性：保活注释帧 + 每轮完成记账）— 2026-12-09

> 现场：界面报「流中断：…」而服务端日志一个字都没有。根因是浏览器那一跳被掐（助手/中继被重启、
> 中间层按空闲断开、用户关标签页），而中继过去**每一轮都不记账**，断在哪一段只能靠猜。

| # | 变更 | 细节 | 前端动作 |
|---|---|---|---|
| B1 | `POST /api/chat` 安静时补 SSE 注释帧 | 超过 `DSH_KEEPALIVE_S`（默认 `5` 秒，`0` = 关掉）没有新帧，就吐一行 `: ping`。SSE 注释行不承载数据 | **无**（`chat.ts` 只处理 `data:` 开头的行，注释行天然被忽略）。可选：把它当「服务端还在等」用来转圈而不报断流 |
| B2 | 每一轮结束落一行 INFO 日志（`svc=orchestrator`） | `助手转发完成：会话=… 结果=… 用时=…s 数据帧=… 保活帧=… 首帧=…ms`。`结果` 取 `完成 / 上游报错 / 上游返回 4xx / 助手这一轮超时 / 助手不可达 / 转发异常 / 客户端先挂 / 未配置助手` | **无**。排障用：界面报断流而这一行写着 `结果=客户端先挂` = 断在浏览器/网络；写着 `助手不可达` = 断在助手服务 |

响应帧的集合**一个都没变**（`meta/text/reasoning/trace/usage/error/done` + `data: [DONE]`），只多了注释行与一行日志。
测试：`tests/unit/test_chat_api.py` 新增 5 条（保活出现、可关掉、不污染数据帧、每轮一行记账、`客户端先挂` 也留痕）。

## 未发布（LLM 配置推送：HTTP 永远最新 + 总线逐 agent 独立消费）— 目标 `v1.2.0`

> 代码分支：`feature/jsd_llm_api`。真源 = `config_revisions(kind='llm')`（002 建的表，**无新迁移**）；
> 总线新增 `ci.cfg` 交换机与 `q.cfg.<mode_key>` 12 条（队列合同 27→39，对外 25→37）。
> 端点正文见 [README.md §13](README.md#13-llm-配置推送v120--未发布)；消息契约见
> [02-消息总线与消息契约](../architecture/02-消息总线与消息契约.md)。
> **前端动作：无。** 四个新端点前端都没在用；`GET /api/config` 多出的 `llm` 段按需显示。
>
> **broker 侧要重备**：升级后跑一次 `python -m iqe_orchestrator.tools.setup_broker`（allinone 的
> entrypoint 会自动检测旧卷并重建）；没重建前发布照样成功，`mq` 里逐 mode 显示 `unroutable`，
> agent 靠周期 HTTP 拉取收敛（延迟最多 `LLM_PULL_INTERVAL_S`，默认 300s）。

### 🆕 ADDED

| # | 端点 | 用途 | 前端接入点 |
|---|---|---|---|
| A30 | `GET /api/llm/config` | 最新发布的一代 LLM 配置；`?agent=<mode_key>` 附三层合并的 `effective`。一代没发过时 `published=false` **回 200**（agent 靠它决定沿用自己的环境变量）；`agent` 写错 → 400 | —（agent / 运维 curl） |
| A31 | `POST /api/llm/config` | 发布一代：校验 → 落库 → 物化 → 换指针 → 逐 mode 推总线；响应带 `noop` 与 `mq`（逐 mode `ok`/`unroutable`/`error:…`）。同内容重发 = noop；422 = 文档不合法；503 = 库没起来 | — |
| A32 | `GET /api/llm/config/history` | 发布历史（新→旧，`limit` 1~100）；**doc 里 api_key 一律 `"***"`** | — |
| A33 | `POST /api/llm/config/rollback` | 把历史某版的**内容**作为**新世代**重发（不是翻指针）；库里没有 → 404 | — |

### ♻️ COMPAT

| # | 端点 | 变更 | 前端动作 |
|---|---|---|---|
| C9 | `GET /api/config` | 新增 `llm` 段：`{published, version, sha(前12位), published_at, actor, agents_overridden, degraded}`。**没有 api_key**，打码逻辑在 `llm_publish.status()` | 运行状态页可显示「LLM 配置： vX / 未发布 / 退化」 |

> 指标新增：`ci_llm_config_published_total`、`ci_llm_config_publish_rejected_total`、
> `ci_llm_config_notify_failed_total`、`ci_llm_config_degraded_total{why}`（编排层侧）与
> `ci_llm_config_applied_total{mode,via}`、`ci_llm_config_pull_failed_total{mode,status}`、
> `ci_llm_config_dlq_total{mode,reason}`（agent 侧）。`GET /metrics` 自动带出。

---

## 未发布（任务标识换代：取消两级 taskid · 信封 v2）— 目标 `v2.0.0`

> 代码节点：`364b5b8` 「P0.5 任务标识换代：取消 subtask 二级概念，taskid 三段式一把尺」（提交原文里的 subtask 指被取消的历史二级概念；含库内迁移 `migrations/007_single_task_id.sql`），
> 前置 `0472fe4` 「任务标识成为信封一等字段」。id 规则的权威真源是 [common/ids.py](../../orchestrator/src/iqe_orchestrator/common/ids.py)，
> 端点正文见 [README.md §12](README.md#12-下发批次与-taskid-反查v200)，数据字典见 [05 §1](../architecture/05-数据模型与部署演示.md)。
> **一句话**：库里只有一张 `tasks` 表、只有一把 id（taskid），「一次下发给 monitor 的触发」不再是表里的一行。
>
> **版本号怎么算**：本批有 BREAKING（端点族改名 + 旧族下线），按末尾「版本递增」规则取 MAJOR。
> 下面两个未发布 block（`v1.2.0` / `v1.1.0`）与本批在同一次发布里一起放出去，**发布版本号是 `v2.0.0`**，不再单独定版。
> 本文件顶部「当前 API_VERSION：`v1.0.0`」不动：那一行记的是**已发布基线**，必须与 README 顶部、`openapi.snapshot.json` 的 `x_api_version` 三处一致
> （判据：`make api-audit` 的 VERSION 检查，[tools/api_doc_audit.py:440-446](../../tools/api_doc_audit.py#L440)）；发布时才 bump。

### ⚠️ BREAKING

| # | 变更 | 细节 | 前端动作 |
|---|---|---|---|
| B5 | ❌ `/api/subtasks*` 一族端点下线（8 个） | 取消二级概念后 `subtasks` 表被 007 重命名成 `tasks`，路由同步改名：`/api/subtasks`、`/api/subtasks/{subtask_id}`、`…/detail`、`…/trace`、`…/plan`、`…/plan.yaml`、`…/evidence`、`…/replay` 全部改为 `/api/tasks…` 同名端点。更早一代的 `/api/cases*` 也已下线（004 之前的历史名） | `web-ui/src/api/client.ts` 已改（`:123-156`）；自研脚本 / 排障 curl 要一并改路径，旧路径现在是 **404**（FastAPI 路由不存在，返回 `{"detail":"Not Found"}`） |
| B6 | ⚠️ id 只有一把尺：`task_id` 三段式 | `task_<32位时间戳>_<16位随机>_<0 或另一个16位随机>`；下发触发 id `task_<ts32>_<rand16>` **不占 `tasks` 行**，只出现在 `tasks.dispatch_task_id` 与 `scans.dispatch_task_ids` | 详情页不要再假设"触发 id 一列 + 派生 task 一列"两级结构；要按批次对账就显示 `dispatch_task_id`，按最后一 16 位搜索就走 `GET /api/trigger/{rand16}` |
| B7 | ⚠️ 信封升到 v2：`task_id` 是硬要求 | 命令/结果信封 `schema` 常量 `v2`、`task_id` 必填；缺任务标识的结果消息直接被编排层 nack 进 `q.dlq`（`reason=missing_task_ref`）。**不再有 `subtask_id` 字段**，也**不再有「`task_id` 与 `subtask_id` 至少一个非空」这条旧规则**（那条是 `0472fe4` 世代的过渡口径，已废弃） | 只影响自己造消息的一方：`POST /api/ops/inject`（`task_id` 不给会自动生成 `inject-…`）、`POST /api/dev/agents/{stage}/send`、以及消费 `q.audit.*` 的外部探针。注入样例必须带 `task_id`，否则演示的是"进死信"而不是"跑通" |
| B8 | ⚠️ 大屏帧里的键换代 | `flow` / `node_status` / `dlq` 帧里的历史键 `subtask_id` 换成 `task_id` + `dispatch_task_id`；legacy 行给 `null`（不是空串） | `bigscreen3d` 取键要改；裁决记录见 [13 文档 D11](../architecture/13-3D大屏后端接口实现与差异裁决.md) |
| B9 | ⚠️ `POST /api/tasks/{task_id}/replay` 会清空 `progress` | 重放把 `progress` 整体覆盖成 `{"gen":…,"replayed_at":…}`（[graph.py:258-260](../../orchestrator/src/iqe_orchestrator/graph.py#L258)），旧键先没、随下一步 `_persist` 长回来 | 详情页读 `progress` 要按"键可能缺"处理，不要缓存整块 |

### ❌ REMOVED

| # | 端点 | 替代 |
|---|---|---|
| R1 | `GET /api/subtasks`（含 8 个子路径；已废弃的旧端点族） | `GET /api/tasks` 与 `GET /api/tasks/{task_id}/…`（字段表见 README §5） |
| R2 | 响应键 `counts.cases_created`、`POST /api/scan` 响应里的 `cases` 数组（都已废弃） | `counts.tasks_created` 与 `tasks`；下发层另有 `dispatch_task_ids` / `dispatch_detail`（README §4） |
| R3 | `GET /api/dispatches` 之前没有对等物：旧 pipeline 级 `tasks` 表（004 建、007 drop） | `GET /api/dispatches`（A27） |

### 🆕 ADDED

| # | 端点 | 用途 | 前端接入点 |
|---|---|---|---|
| A27 | `GET /api/dispatches` | 下发批次台账：`trigger_rand` / `dispatch_count` / `dispatch_task_id` / `task_count` / `closed_count` / `first_at` / `last_at`（legacy 行会聚成一行 `trigger_rand:""`） | `client.ts:145-146` → 下发批次视图 |
| A28 | `GET /api/trigger/{rand16}` | 只记得 taskid 最后 16 位时反查那次下发与它的 task；不是 16 位小写 hex → **422** `rand16 需要 16 位十六进制小写`，查不到 → **404** `trigger_rand_not_found` | `client.ts:147-149` → 搜索框 |
| A29 | `GET /api/scans/{scan_id}` | 单轮巡检下钻：`scan` + `dispatch_task_ids` + `trigger_rands` + `tasks` + `count`；404 `scan_not_found` | `client.ts:150-151` → 巡检页下钻 |

### ♻️ COMPAT

| # | 端点 | 变更 | 前端动作 |
|---|---|---|---|
| C4 | `GET /api/tasks` | 新增 `scan_id`、`dispatch_task_id` 两个过滤参数（既有 `status` / `signal` / `plan_source` / `limit` 不变） | 按批次对账直接传 `dispatch_task_id=task_<ts32>_<rand16>` |
| C5 | `GET /api/tasks/{task_id}` | 响应新增 `dispatch_task_id` 与 `trigger_rand`（legacy 行是 `null`）；`task` 对象里多出 `task_report` / `pipeline` / `pipeline_url` / `dispatch_task_id` 四个列 | 只读展示；类型上加"可空" |
| C6 | `GET /api/totals` | `cases` 键保留为 `tasks` 的**同值别名**（大屏 wire 契约），并新增 `tasks` / `e2e_avg_ms` / `e2e_n` | 新代码读 `tasks`；`cases` 留给没改的页面 |
| C7 | `GET /api/dlq` | 行字段历史名 `subtask_id` → `task_id`（007 改名循环覆盖 `dlq` 表） | DLQ 面板取键改名 |
| C8 | `GET /api/config` | 响应新增 `build` 段（构建指纹：`version` / `build_number` / `tag` / `git_sha` / `built_at` / `image` / `origin` / `fingerprint_broken`）。既有 6 个开关与 `nodes` 段不变 | 设置页「关于」直接显示版本与构建号；**取不到的字段是 `null`**（本机源码运行没有构建号），界面照实写，别当 0 或空串处理 |

> v1.1.0 block 里的 C3 写的是 `GET /api/cases/{id}/detail`：那是当时的路径名，同一份 `progress.nodes_version` 语义不变，
> 现名是 `GET /api/tasks/{task_id}/detail`。**不要**照 C3 的旧路径写代码。

### 📝 DOCS（同批）

- 端点索引 46 → 49 行（README §2），新增 §12「下发批次与 taskid 反查」；§5 全部正文按 `tasks` 表 23 列 + 2 计算列重写，
  并修正了 `client.ts` 的 UI 行号（任务族：131 / 141 / 144 / 156 / 153）。
- 架构文档 02（消息契约、信封 v2、taskid 三段式）、05（数据字典对齐 001+007）、07（契约总表 §0.1 与北向接口表）、13（大屏 D11 裁决）按新口径重写。
- **mode 名暂时不变**：结案报告这个 mode 现在仍叫 `reporting.subtask`（队列名 `q.agent.reporting.subtask` 同），
  mode 身份换代是另一批事，本批**没有**把它改成 `reporting.task`。看到 `reporting.subtask` 不要当成文档没改干净。
- `openapi.snapshot.json` **本轮未刷新**（刷新要 `make api-audit-update` 连一个跑着新代码的后端，属代码侧动作）。
  当前快照仍是旧端点集：里面还有已废弃的 `/api/subtasks*`、没有 `/api/tasks/{task_id}/detail` 等改名后的路径，也没有 A27-A29。
  **判据**：读现状用 README §2 与代码，别拿快照当现状；快照与 README 不一致时，先怀疑快照过期。
- 已知工具盲区：后端没写 `response_model`，响应字段变动 `make api-audit` 扫不到，本文件必须人工标注（C5/C6/C8 就是人工标注）。

---

## 未发布（合并 `jsd_web_ui_3d`：巡检 + 消息总线 + 大屏）— 目标 `v1.2.0`

> **全是新增端点**，一个既有字段都没动、一个既有参数都没改。合并进来的前端（`/ui/inspections`、`/ui/bus`、`/ui/debug`、`/bigscreen3d`）
> 等的就是这批接口；正文与实测响应见 [README.md §10](README.md#10-巡检计划与-jenkinsv120) / [§11](README.md#11-消息总线调试投递与大屏v120)。
> 下面的示例都来自本地实跑（PG + RabbitMQ 27 队列 + 12 个 agent 进程 + 真 Jenkins `172.31.0.3:30080`，45 条 pipeline）。

### 🆕 ADDED

| # | 端点 | 用途 | 前端接入点 |
|---|---|---|---|
| A11 | `GET /api/inspections` | 巡检计划列表 + `strategies` + `inspection_tick_s` + `scheduler_enabled` | `client.ts:65` → InspectionsPage |
| A12 | `POST /api/inspections` | 建计划，成功 **201** | `client.ts:67` → InspectionsPage |
| A13 | `PUT /api/inspections/{plan_id}` | 改计划 / 启停（只改传上来的字段；改了策略会重新排期） | `client.ts:69` → InspectionsPage |
| A14 | `DELETE /api/inspections/{plan_id}` | 删计划（历史 case 与执行台账保留） | `client.ts:74` → InspectionsPage |
| A15 | `POST /api/inspections/{plan_id}/run` | 人工立刻跑一轮，`?wait=true` 等案件跑完；**不挪** `next_run_at` | `client.ts:78` → InspectionsPage |
| A16 | `GET /api/inspections/{plan_id}/execs` | 某计划的执行台账 | `client.ts:83` → InspectionsPage |
| A17 | `GET /api/inspection-executions` | 跨计划的执行台账（页面下方"最近执行"） | `client.ts:86` → InspectionsPage |
| A18 | `GET /api/jenkins/status` | Jenkins 配了没 / 连得上没（`configured` / `reachable` / `jobs`） | `client.ts:87` → InspectionsPage、SettingsPage |
| A19 | `GET /api/jenkins/pipelines` | 建计划时选的 pipeline（**失败也 200**，按 `ok` 分支） | `client.ts:89` → InspectionsPage |
| A20 | `POST /api/dev/agents/{stage}/send` | 「点我试试」：投一条调用方指定的数据并把产出读回来 | `client.ts:167` → DebugPage |
| A21 | `GET /api/bus/topology` | 交换机 + 12 条 mode 边界 + 共享队列现值 | `client.ts:176` → BusPage |
| A22 | `PUT /api/bus/agents/{key}` | 下发一条边界的队列配置（`?dry_run=true` / `?recreate=true`） | `client.ts:184` → BusPage |
| A23 | `GET /api/bus/queues` | broker 队列堆积现值（`?prefix=q.agent.`） | — 排障 / 大屏 |
| A24 | `GET /api/bus/queues/{queue}/peek` | 队列里最近几条命令（**编排层内存摘要**，`source:"orchestrator-memory"`） | — 大屏"收件室" |
| A25 | `GET /api/bus/changes` | 总线配置变更审计流水 | — 审计 / 排障 |
| A26 | `GET /api/bigscreen/snapshot` | 大屏一帧全量（与 `WS /ws/bigscreen` 的 `snapshot` 帧同字段） | — `bigscreen3d/js/live.js` |

**前端只需要记住的四件事**：

1. **计划类接口全部 201 / 200，错误看 `detail`**：422 的 `detail` 是一句中文（不是 FastAPI 的 `loc/msg/type` 数组），可以直接显示。
   每种策略只认自己那几个 `params` 键，给 `once` 传 `cron` 会被挡下来而不是静默忽略。
2. **`POST …/run` 与 `/api/jenkins/pipelines` 失败也返回 200**：前者判 `body.status`（`done` / `blocked` + `error.code ∈ jenkins_*`），
   后者判 `body.ok`。巡检拿不到 Jenkins 时**不会**拿夹具冒充，会把原因原样带回来。
3. **`PUT /api/bus/agents/{key}` 能改的只有 4 个字段**（`prefetch` / `message_ttl_ms` / `dlq_exchange` / `dlq_binding_key`）：
   队列名、交换机、绑定键、账号是跨团队合同，改成别的值直接 422；改了后三个还要 `?recreate=true` 才生效
   （否则 `applied:"pending_recreate"`，页面上要写清"尚未生效"）。`applied` 六取值见 README §11。
4. **`peek` 与 `topology` 的数据源要显示出来**：`peek` 只有编排层自己发出去的消息、进程重启即清空；
   `topology` 的 `source` 字符串说明这次读的是 broker 实时值还是仓库默认配置。

### 📝 DOCS（同批）

- 接口审计工具 `tools/api_doc_audit.py` 现在会连 `bus_api.py`（`APIRouter(prefix="/api/bus")`）与 `bigscreen.py` 上的路由一起扫，
  并把 `${wait ? "?wait=true" : ""}` 这类**拼查询串的三元**归一化成 query，不再造成 `/api/…/{}` 幽灵端点。
- README §2 索引表 30 → 46 行，`client.ts` 行号全部按当前文件重标（审计会核对，UI-LINE）。
- `/bigscreen3d` 属页面入口（302 + 静态挂载，`include_in_schema=False`），与 `/`、`/ui/*` 一样不进索引表，写在 README §7。

---

## 未发布（编排节点配置世代，doc 09 P4）— 目标 `v1.1.0`

> 与 P5 的 `/api/admin/*` 一并定版；下面 3 条**只加字段、不动既有字段**，前端现在就能读。
> 背景：编排节点的语义从代码搬进了 JSON（P3），生效版本存在 PG `config_revisions`（P4）。

### ♻️ COMPAT

| # | 端点 | 变更 | 前端动作 |
|---|---|---|---|
| C1 | `GET /readyz` | 200 响应新增 `nodes_version`（生效的节点配置世代，形如 `2026-11-27.4`）与 `degraded_config`（`true` = PG 里的版本没读上来，正在跑镜像内基线） | 健康页可展示"配置世代"；`degraded_config=true` 要显式告警，**别当 ready 的正常态** |
| C2 | `GET /api/config` | 新增 `nodes` 对象：`nodes_version` / `nodes_sha`（前 12 位）/ `nodes_origin` / `degraded_config` / `nodes_history[]`（本进程换过的世代，新 → 旧） | 只读展示即可；编辑入口等 P5，不要自己拼 PUT |
| C3 | `GET /api/cases/{id}/detail`（历史路径名，现名 `GET /api/tasks/{task_id}/detail`） | `progress` 新增 `nodes_version`：这条 task **开跑时**钉住的配置世代（在飞期间发布新配置不会变） | 详情页可显示；**老任务没有这个键**，按缺省处理（呼应 §9「progress 键集随运行状态变化」） |

---

### 🆕 ADDED

前端 `/ui/agents`（Agent 契约设置）与 `/ui/workflows`（编排画布）从"纯前端模拟数据"改为真调后端。

| # | 端点 | 用途 | 前端接入点 |
|---|---|---|---|
| A5 | `GET /api/agents/contracts` | 12 个 agent 的默认输入/输出字段 + demos 样例 + 已定制内容 | `client.ts:117` → AgentSettingsPage |
| A6 | `PUT /api/agents/contracts/{mode_key}/{direction}` | 保存某 mode 某方向契约（字段级 422 校验） | `client.ts:125` → AgentSettingsPage |
| A7 | `POST /api/agents/contracts/validate` | 只校验不落库，口径与 PUT 一致 | `client.ts:133` → AgentSettingsPage |
| A8 | `GET /api/workflows/modes` | 画布 palette（12 mode 输出端口 + 建议分支）+ 内置默认流程 | `client.ts:139` → WorkflowPage |
| A9 | `GET /api/workflows/drafts/{key}` | 读编排草稿（`default` 是内置只读流程） | `client.ts:142` → WorkflowPage |
| A10 | `PUT /api/workflows/drafts/{key}` | 保存编排草稿（服务端复核环/引用/分支） | `client.ts:145` → WorkflowPage |

**字段来源（不是手写）**：字段名/类型/必填/枚举取 `stage-contracts.json`（与执行期 `_check_output` 同口径），
输入字段来源取 `nodes.json` 的 `input.fields`，编号与职责取 `AGENTS_CATALOG`。
**存储复用** `config_revisions`：`kind=agent_contracts`（单世代 published，行锁合并）/ `kind=workflow_drafts`（多档并存）。
**没连 PG 时**：GET 照常返回默认值 + `storage:"none"`；PUT 在字段校验通过后才 503，页面可降级只读。

**前端要改的一处**（已在本次前端提交内完成）：mode 键从自造别名改为后端真名——
`triage.route→triage.classify`、`remediation.propose→remediation.fix`、`ticketing.file→ticketing.create`、`reporting.daily→reporting.case`（历史 mode 名；`reporting.daily` 仍是日报模式的真实键，只是不属于这 12 个 agent）。

### 🔧 FIXED（2026-11-30 全接口联调）

> 本节是联调记录，**历史口径**：下面 F1/F4 里提到的 `case_id`、`/api/cases/{id}` 是当时的字段与路径名，现已废弃（现名 `task_id` / `/api/tasks/{task_id}`）。

对着真后端（PG + RabbitMQ + 8 个 Agent）把前端 26 个调用逐个打过一遍，修掉的都是**文档与前端**的问题，接口本身没有改动：

| # | 对象 | 现象 | 处理 |
|---|---|---|---|
| F1 | README 索引表 UI 列 | **14 行行号漂移**（如 `/api/config` 标 `client.ts:39`，那里是 `q()` 辅助函数）；`/api/ops/inject`、`/api/daily-report` 在用却标「—」；`/api/cases/{id}`（历史路径名）标了「前端在用」，但前端只调 `/detail`（4 段详情早已被 11 段 detail 取代） | 按当前 `client.ts` 重新生成行号；两处补 ✅；`/api/cases/{id}` 改标「前端未用」，正文同步说明留给排障脚本 |
| F2 | `tools/api_doc_audit.py` | 只发现「标了在用但搜不到」，发现不了「行号指到别的接口」和「标了未用却在调」 | 新增 `UI-LINE`（行号必须落在调用本端点的那一行 ±1）与 `UI-MARK`（标 — 却在调）两类检查；`/api/chat` 进 `PLANNED_CALLS`（契约已定、后端未实现，前端默认 mock）、`/metrics` 进 `LINK_ONLY`（只作地址速查外链） |
| F3 | `web-ui/src/api/client.ts` | `workflowDraft()` 默认 key 是 `default` —— 那是内置只读流程，照着默认值 PUT 必 403 | 默认改 `draft`，与画布、后端可写草稿键一致 |
| F4 | `web-ui/src/pages/OpsPage.vue` | `bad_command` 若复用已被消费过的幂等键，消息在 Agent 的 claim/`has_result` 层就 ack 了，走不到契约校验，**不进 DLQ**，页面仍报「注入完成」 | 改为 warning：提示换 `task_id`（当时还叫 `case_id`，历史名）/ `step_id` / `attempt` 再试；种类说明补「幂等键必须没被消费过」 |

> 联调口径：`/api/workflows/drafts/draft` 首次 GET 404 属正常（还没存过草稿），前端落回内置流程；`/api/daily-report` 404 = 该日无日报，页面显示「没有日报」而不是报错。

---

## v1.0.0 — 2026-11-27（当前基线，代码 `f0004df`，线上 `e429b0f7`）

> **本节是已发布基线的历史记录**：里面的 `case` / `/api/cases*` / `/ui/cases/{case_id}` 都是当时的名词与路径名，
> 现已废弃（现行名词见本文件顶部的 v2 块与 README §2）。保留原文是为了让老脚本能对上前端当时的行为，不要照抄到新代码。

**这是接口文档首次成文。** 自本条起，24 个端点被冻结为基线，任何改动都必须在此追加条目。

### ⚠️ BREAKING（本版本引入，来自提交 `f0004df` Web 前端重构）

| # | 变更 | 细节 | 前端动作 |
|---|---|---|---|
| B1 | ❌ `GET /` 不再是服务端 HTML 页面 | 原来是 `HTMLResponse` 首页；现在 **302 → `/ui/`**，且 `include_in_schema=False`，**不再出现在 `/openapi.json`** | 不要用 `fetch("/")` 解析 HTML。要拿数据用 `/api/totals` |
| B2 | ❌ `GET /ui/cases/{case_id}`（历史路径名）不再返回服务端渲染 HTML | URL 保留但由 SPA 回落到 `index.html`（对无 JS 客户端 / 抓取器是破坏的） | 直接跳 `#/` 外的 SPA 路由即可；需要数据用 `/api/cases/{id}/detail` |
| B3 | ❌ `GET /ui/plans`、`GET /ui/health` 同上 | 服务端渲染页被删，改由 SPA 接管同名路径 | 同上 |
| B4 | ⚠️ Jinja 模板层整体下线 | `app.py` 不再 import `Jinja2Templates` | 任何依赖 HTML 页面的脚本/测试都要改用 `/api/*` |

### 🆕 ADDED（本版本引入，来自 `f0004df`）

| # | 端点 | 用途 | 前端接入点 |
|---|---|---|---|
| A1 | `GET /api/cases/{id}/detail`（历史路径名） | 详情页 11 段一次取齐（替代服务端拼装） | `client.ts:73` → CaseDetailPage |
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

> 追溯条目，**历史口径**：里面的 `Case` 与 `/api/cases/{id}/plan.yaml` 都是当时的名词与路径名，现已废弃。

> 接口文档此前不存在，**更早的变更没有完整记录**。下面是从 git 里能确证的、对前端有影响的节点，仅作背景，不作为契约依据。

| 提交 | 影响 | 追溯标记 |
|---|---|---|
| `619386c` refactor: 8 Agent / 13 mode 新模型 | `mode_rules` 从 6 stage 扩到 8 stage × 13 mode；`/api/workflows` 的 `mode_rules` 内容变化 | ⚠️ 消费 `mode_rules` 的代码要按 13 mode 遍历 |
| `619386c` 同上 | `status` 词表扩到 16 个（当时实体还叫 Case，历史口径） | ♻️ 前端状态映射表需补齐（未知状态要有兜底显示） |
| `b41bf24` refactor: 拆分为 orchestrator / agents 两个自包含子项目 | `GET /api/cases/{id}/plan.yaml`（历史路径名）引入（此前无计划原文下载） | 🆕 |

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
| B1 | `GET /api/xxx` 删除字段 `foo` | 该字段自本版本起不再返回 | `types.ts` 删 `foo`；`TaskDetailPage.vue` 的显示改为 … |

### 🆕 ADDED
…

### ♻️ COMPAT / 🗑️ DEPRECATED / 📝 DOCS
…
```

**版本递增**：有 BREAKING → MAJOR；有 ADDED → MINOR；只有 DOCS → PATCH。三处版本号（README 顶、本文件顶、`openapi.snapshot.json` 的 `x_api_version`）必须同步，`make api-audit` 会检查一致性。
