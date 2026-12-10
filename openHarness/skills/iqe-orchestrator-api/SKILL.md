---
name: iqe-orchestrator-api
description: 用 web_fetch 驱动 IQE 编排层（iqe-agent-orchestrator）的 REST 接口全目录：扫描巡检、任务台账（只有一把 taskid，没有第二级）、下发对账与触发反查、计划与工作流编排（s1/s2/s3 + 画布草稿）、12 个 agent 的契约读取、Event Bus 积压与拓扑、DLQ、日报与大屏快照；含体量纪律与读写出手分档（G0 只读 / G1 受控写 / G2 禁止）。当用户提到"编排层 API"、"调编排层"、"调接口看任务"、"触发一次扫描"、"手动跑 s2_full"、"看这条任务卡在哪"、"队列积压多少"、"重放这条任务"、"编排层有哪些接口"、"这批下发跑出什么了"时触发。
user-invocable: true
---

# IQE 编排层 API 目录（agent 侧口径：只有 `skill` + `web_fetch`）

你在这个运行时里只有两个工具：**`skill`**（读本文件这类技能文档）与 **`web_fetch`**（唯一的执行出口，只能发一个 URL）。
所以「能不能答对」取决于你调哪几个接口、带不带 `limit`、以及有没有把数字回到只读接口去验收。

**本文件只描述运行态接口。** 没有源码可查、没有凭据文件可读、没有本地端口可试。凡是以前的「先跑一圈端口找实例」「去 grep 代码核对」「DSN 从 secrets.env 取」这类退路，在这里都不存在——**别去找它们，找不到**。

## 0. 主机与身份自证

- **主机已经写死在本文件里**：本文件里每个 URL 前缀都是宿主注入的真实地址（与编排层同一个 pod 时是 `http://127.0.0.1:8080`，分开部署时是编排层服务名）。照抄就行——**别自己拼服务名、别猜端口、别换 host**。host 白名单在宿主侧配置里放行，**不由你决定，也不能换**。打不通就说打不通。
- **被 fence 拒了照报错改一次就够**：`web_fetch` 拒绝一个 host 时，报错会把这一运行时实际放行的主机列出来。照那个改一次；别连着猜第二个名字（实测过一次：猜 `orchestrator:8080` → 被拒 → 改走问数，本该一次就改对）。
- **没有鉴权头**：编排层的 `/api/*` 不吃 `Authorization`。web_fetch 直接 GET 即可。
- **身份自证靠 `GET /readyz` 的 `nodes_version`**：它回答「我现在打的是哪一套编排层、它跑的是哪一代节点配置」。同一次回答里换了 host，`nodes_version` 变了就是换了一套实例——必须说出来。
- SPA 挂在 `/ui/*`，`GET /` 是 302 → `/ui/`。**未注册的 `/api/...` 路径会被 SPA 回落成 HTML**（不是 404 JSON）。先看 `content-type`：拿到 HTML 就是路径写错了，别把页面内容当数据。

## 1. 体量纪律（先读这节，它决定你会不会把上下文撑爆）

1. **列表类接口必须带 `limit`，且自己降到 `limit≤50`。** 服务端多数不夹取 `limit`（只有 `/api/bus/queues/{queue}/peek` 有 1–50 的范围校验、`/api/bus/changes` 夹到 1–200），你写多少它就传进 SQL 多少。
2. **禁止 `limit=-1`。** 全量台账可达数百 KB，并且会 500（`payload`/`progress` 两列都是 jsonb，行数一多服务端直接炸）。要"全部"就分页取或先聚合（`/api/totals`、`/api/stats`）。
3. **`GET /api/agents/contracts` 单次响应可达 100 KB 量级**：它没有按 mode 过滤的参数，一次就回 12 个 mode 的完整字段表 + 样例。**一次回答里最多取它一次**；只想要某个 mode 的字段，就取一次后自己筛，别反复调。轻量的替代品是 `GET /api/workflows/modes`。
4. **一次回答最多取 3–4 个接口。** 想要更多结论，优先用聚合接口（`/api/totals` `/api/stats`），而不是把明细一条条拉进来。
5. `/metrics` 与 `/api/counters` 是 **text/plain**，按文本读，别当 JSON 解析。
6. 单条任务的大块视图（`/detail`）比它的分块接口（`/trace` `/evidence` `/plan`）贵得多。**先用分块，后考虑 `/detail`**。

## 2. 接口目录（按方法分组）

每条给：**干什么 / 关键参数 / 返回里有什么 / 注意事项**。写操作的纪律见技能 `iqe-ops-actions`。

### 2.1 GET — 健康 / 自省 / 指标

- **`GET /healthz`** — 进程活着没有。参数：无。返回：`status, svc("orchestrator"), started_at, plan_mode, scheduler_enabled`。注意：`status:"ok"` 只说明进程活着，不代表能干活。
- **`GET /readyz`** — **你的第一站**：这套实例是否可用、是哪一代配置。参数：无。返回：`status("ready"), svc, workflows(注册表条数), plan_mode, nodes_version, degraded_config`。注意：没就位时返回 **503 + `{"status":"starting"}`**；`degraded_config=true` 表示跑的是镜像里的基线节点配置而不是库里的版本——这会影响你后面所有结论的解释方式，要写进回答。
- **`GET /api/config`** — 只读配置快照（含"我是哪一版、哪一次构建"）。参数：无。返回：`plan_mode, scan_interval_s, inspection_tick_s, jenkins_configured, repro_enabled, ticket_autocreate, nodes{…}, build{version,build_number,git_sha,…}`。注意：`jenkins_configured:false` 说明服务端没配 Jenkins 环境变量，此时"扫描"走的是 mock 数据源——这决定了你说的是真 Jenkins 还是仿真。
- **`GET /api/counters`** — 进程内计数器（Prometheus 文本的独立取用口）。参数：无。返回：**text/plain**。注意：不是 JSON。常见计数 `ci_dispatch_total`、`ci_results_inbound_total`、`ci_events_published_total`、`ci_plan_rejected_total`、`ci_dispatch_wait_seconds_{avg,count,max}`、`ci_nodes_config_degraded_total`。
- **`GET /metrics`** — 同一份计数器的 Prometheus 口。参数：无。返回：**text/plain**。注意：与 `/api/counters` 同源，别两个都取。

- **`GET /api/llm/config`** — 当前生效的**那一代 LLM 配置**（`defaults` / `models` 池 / `active`；**`api_key` 在这一条里是原值**——内网信任域，agent 拿不到原值就没法调端点；打码版在 `/api/llm/config/history` 与 `/api/config` 的 `llm` 摘要里）。参数：query `agent=<mode_key>` 时额外回 `effective`（这条 mode 实际解析到的值：本代 → `defaults` → 出厂默认）。**一代都没发布过时回 200 + `published=false`/`doc=null`**（不是 404：事实不是错误）。**回答「现在 agent 用的是哪个模型/哪一代配置」就靠它**；问「DSH 用的是不是同一代」用 `GET /api/llm/gateway/status`。
- **`GET /api/llm/config/history`** — 发布历史（新→旧）。参数：query `limit`（1~100，越界 422）。返回里每版带 `version/actor/published_at`，`api_key` 同样打码。

### 2.2 GET — 台账与聚合

- **`GET /api/totals`** — 首页 KPI 计数，**问"现在总共多少/跑得快不快"首选它**。参数：无。返回：`cases, tasks(与 cases 同值的 wire 别名), stage_runs, plans, evidence, dlq, e2e_avg_ms, e2e_n`。注意：**只有一级任务**，`cases` 与 `tasks` 同值，别把它解释成两级概念；`e2e_avg_ms` 只统计 `closed`/`closed_rejected`（`blocked` 是停在门口等人，算进去会把"系统跑多久"变成"人多久回来"）；**没有关单时是 `null`，不是 0**。
- **`GET /api/stats`** — 一张全量聚合表，**回答"分布"类问题的首选**（比自己写 SQL 便宜）。参数：无。返回：`tasks[{status,signal,plan_source,n}]`、`stages[{stage,status,n,avg_ms}]`、`tickets[{ticket_status,n}]`、`reviews[{gate,verdict,n}]`、`remediations[{change_type,n}]`、`regressions[{mode,is_regression,n}]`、`kb_entries[{kind,n}]`、`plans[{source,degraded,n}]`、`counters`(文本)。注意：没有 time 窗，数字是**全库**口径；要"最近 7 天"就别用它，改用库侧问数（技能 `iqe-orchestrator-db`）。
- **`GET /api/tasks`** — **唯一任务台账**（一行就是一条任务）。参数：`status` `signal` `plan_source` `scan_id` `dispatch_task_id`（都是等值过滤，可选）、`limit`（服务端默认 100，**自己降到 ≤50**）。返回：`items[]`（`tasks` 表整行：`task_id, run_id, scan_id, dispatch_task_id, pipeline, pipeline_url, source, job, build, signal, signature, status, workflow_key, plan_id, plan_source, priority, scenario_hint, progress{}, payload{}, blocked_reason, task_report{}, workflow_version, workflow_sha256, nodes_version, cursor, created_at, updated_at`，外加现算的 `stage_count, last_at`）+ `count`。注意：行里带 `progress`/`payload` 两个 jsonb，20 条就可能几十 KB；只想看状态就带 `status=` 过滤。按下发对账用 `dispatch_task_id=task_<ts32>_<rand16>`，按批次对账用 `scan_id`。
- **`GET /api/scans`** — 巡检批次台账。参数：`limit`（默认 30，降到 ≤20）。返回：`items[]`（`scan_id, run_id, scenario, started_at, finished_at, status, counts{}, error{}, dispatch_task_ids[]`）。注意：`counts` 的键是 `dispatches, observed, promoted, suppressed, tasks_created, errors_promoted, observed_only`（`+ plan_id` 当这轮来自某条巡检计划）——**没有 `cases_created` 这种旧键**。
- **`GET /api/scans/{scan_id}`** — 一次批次的全貌：批次行 + 它的下发 id 列表 + 这些下发派生出的任务。参数：路径里的 `scan_id`。返回：`scan{…}, dispatch_task_ids[], trigger_rands[], tasks[], count`。注意：内部固定取 **最多 200 条 task**，响应可能很大；只需要 task 列表时改用 `GET /api/tasks?scan_id=…&limit=50`。404 语义：`scan_not_found`。
- **`GET /api/dlq`** — 死信台账。参数：`limit`（默认 20）。返回：`items[]`：`id, stage, idempotency_key, task_id, reason, body(截到 600 字), original_routing_key, redelivered, created_at`。注意：`reason` 的含义不同——`contract_violation` 是真进了 `q.dlq`（agent 契约拒收），`unroutable_command` 只是补台账行、**没有**进 `q.dlq`。
- **`GET /api/plans`** — 钉住的计划台账。参数：`limit`（默认 50）。返回：`items[]`：`plan_id, task_id, source, workflow_key, degraded, file_path, yaml_sha256, validator, steps[], rationale, model, workflow_version, created_at`。注意：`degraded=true` 表示走了内置安全网（LLM 规划两次校验失败），这会影响"为什么这条只有 2 步"。
- **`GET /api/daily-report`** — 取某天已生成的日报正文。参数：`day=YYYY-MM-DD`（**缺省取 `REPORT_TZ` 下的今天**，默认 UTC）。返回：`daily_reports` 行：`day, report_md, metrics{}, tasks[], published_at`。注意：没生成过就是 **404 `{"detail":"没有 <日期> 的日报"}`**，这不是故障；要生成走 `POST /api/report/daily`（G1，需确认）。
- **`GET /api/scenarios`** — 可用的仿真数据源名单。参数：无。返回：`feed_scenarios[]`、`agent_scenarios{stage:[…]}`、`plans[]`、`note`。注意：只有走 mock 时这些名字才有意义；`scenario` 参数喂给 `/api/scan`。

### 2.3 GET — 单条 task 的四个切面（排障主力）

前提：手上必须有一把完整 `task_id`（三段式 `task_<32位时间戳>_<16位随机>_<尾段>`）。**没有第二级 id 可查**。

- **`GET /api/tasks/{task_id}`** — 一条任务的基本盘。参数：路径。返回：`task{…整行}`, `dispatch_task_id`, `trigger_rand`, `plan`, `trace[]`, `evidence[]`。注意：一次给三块，比单独取 `/trace`+`/evidence` 大；只是想确认状态就用它一次，别再补刀。404：`task_not_found`。
- **`GET /api/tasks/{task_id}/trace`** — 每一步的执行台账（"卡在哪一步"就看它）。参数：路径。返回：`items[]` = `stage_runs` 整行：`id, task_id, run_id, scan_id, stage, step_id, mode, attempt, status, idempotency_key, started_at, finished_at, latency_ms, output{}, error{}, branch_id, next_step_id, workflow_version`。注意：`task_id` 为 null 且 `stage='monitor'` 的那几行属于同一 `run_id` 的 Monitor 步骤，也会被带回来（这不是脏数据）；`output` 可能很大，只要状态就别整包读。
- **`GET /api/tasks/{task_id}/evidence`** — 这条任务留下的证据。参数：路径。返回：`items[]`：`id, task_id, scan_id, stage, kind, uri, meta{}, excerpt(正文前 400 字), created_at`。注意：`body` 被截成 `excerpt`，**看不到全文**；要全文就去 `uri` 指向的地方（通常是 `db://evidence/<id>`，此时改走问数技能查 `evidence.body` 的片段）。
- **`GET /api/tasks/{task_id}/plan`** — 这条任务钉的那一版计划。参数：路径。返回：`plans` 行（同 `/api/plans` 的项形状）。注意：404 语义两条——`plan_not_found`（没有计划行）与"计划存在但文件不在"要用 `/plan.yaml` 才能区分。
- **`GET /api/tasks/{task_id}/plan.yaml`** — 计划原文。参数：路径。返回：**`application/yaml` 文本**（`plan_id/version/source/workflow_key/steps[…]`）。注意：`plan_not_found` vs `plan_file_missing`（行在、文件不在，通常是 `PLANS_DIR` 被清过——直说，别猜计划内容）。
- **`GET /api/tasks/{task_id}/detail`** — 详情页聚合，**一次取齐 11 块**：`task, plan, plan_yaml, trace, evidence, tickets, reviews, remediations, verifications, regressions, kb_entries`。注意：这是本目录里最贵的只读接口（十几张表的行 + jsonb 全给）。**默认不要用它**；只有用户明确要"这条任务的全部产物"时才用，且用完别再调别的明细接口。

### 2.4 GET — 下发对账与触发反查（007 之后的新入口）

换代后**下发 id 不占任务表行**：一次 monitor 触发会产出一把 `dispatch_task_id`（`task_<ts32>_<rand16>`），它派生出 1..N 条 `task`（只有一个 job 时尾段固定 `0`，多个 job 时每条各带新的 16 位随机）。

- **`GET /api/dispatches`** — 一次下发的聚合台账（旧的 pipeline 级任务由它承接）。参数：`limit`（默认 50）。返回：`items[]`：`trigger_rand(16 位), dispatch_count, dispatch_task_id, task_count, closed_count, first_at, last_at` + `count`。注意："跑了一批，各批跑出多少条"用它，不要用它去数单条任务。
- **`GET /api/trigger/{rand16}`** — **只记得 taskid 最后 16 位时的反查**（日志、DLQ、大屏点击最常给的就是这 16 位）。参数：路径里的 `rand16`（必须 16 位小写十六进制，否则 422 `rand16 需要 16 位十六进制小写`）。返回：`trigger_rand, dispatch_task_id, task_count, items[]`（`task_id, dispatch_task_id, job, build, signal, status, scan_id`）。注意：查不到是 **404 `trigger_rand_not_found`**——直接说"这个随机段在当前台账里没有对应任务"，别去拼别的 id 试。

### 2.5 GET — 工作流 / 契约 / 画布草稿

- **`GET /api/workflows`** — 注册表里有哪些可跑的 workflow。参数：无。返回：`items[]`（`key, title, enabled, priority, match{}, steps[], source, version, updated_at, active_version, canvas{}, step_count`）、`registry_dir`、`mode_rules{stage:[mode…]}`、`path_matrix{}`。注意：当前可跑的就是包内注册的那几条（`s1_observe_only` / `s2_full` / `s3_test_no_repro`）。`mode_rules` 是回答"这个 stage 允许哪些 mode"的**权威出口**，别背。
- **`GET /api/workflows/modes`** — 12 个 mode 的画布 palette（比 `/api/agents/contracts` 轻得多，问 mode 相关字段优先用它）。参数：无。返回：`version, count(12), items[{mode_key, agent, mode, name, label, role, order, icon, lane, summary, duties, output_fields[{name,type,enum?}], branch_hints, required_input[]}], default_flow{}`。注意：`output_fields` 给出枚举取值，这比猜状态词可靠。
- **`GET /api/workflows/drafts/{key}`** — 读画布草稿。参数：路径 `key`（`draft` 或自定义 key；`default` 是内置只读图流程，不在库里）。返回：`{key, title, nodes[], edges[], notes[], source, saved_at}`；`key=default` 时返回内置 `default_flow`。注意：404 `draft_not_found`（含 PG 没连上时）。**草稿只是草稿**：读它不能证明某条 workflow 能跑；能跑的要在 `/api/workflows` 里出现。
- **`GET /api/workflows/versions`** — 画布版本列表（新→旧）。参数：query `limit`（默认 50）。返回：`{key, takeover(bool), items[{version,status,active,title,sha256,note,step_count}]}`。注意：PG 没连上 → 503 `db_not_ready`；**回答「现在跑的是哪一版」要靠它加下一条，不要从 `/api/workflows` 的 `active_version` 猜**。
- **`GET /api/workflows/active`** — 当前接管状态与生效版本（页面徽标与大屏共用那个）。参数：无。返回：`{takeover,key,version,sha256,title,step_count,published_at}`；没接管时 `takeover:false`。**这是「画布有没有在接管执行」的唯一权威出口**。
- **`GET /api/agents/contracts`** — 12 个 agent 的契约字段表 + 样例 + 面板定制。参数：无（**没有按 mode 过滤的参数**）。返回：`{version, count(12), items[…含 input/output/sample_input/sample_output/custom_input/custom_output/required_input/required_output/fields/contract/source_kind/updated_at], config_kind, storage}`。注意：**响应可达 100 KB 量级，一次回答最多取一次**；`storage:"none"` 表示 PG 没连上、契约存不住（只读能看、保存会失败）。要单个 mode 的字段，先看 `/api/workflows/modes`。

### 2.6 GET — 巡检与 Jenkins

- **`GET /api/inspections`** — 巡检计划列表。参数：`limit`（默认 50）。返回：`items[]`（`plan_id, name, pipelines[], strategy, params{}, strategy_text(人话说明下次什么时候跑), lookback, scenario, enabled, next_run_at, last_run_at, last_scan_id, last_error{}, run_count, created_at`）、`strategies["once","at","interval","daily","cron"]`、`inspection_tick_s`、`scheduler_enabled`。注意：这里**不顺手探 Jenkins**（列表要便宜）；可达性看 `/api/jenkins/status`。`strategy_text` 里的时区来自 `REPORT_TZ`，说时间时要把时区带上。
- **`GET /api/inspections/{plan_id}/execs`** — 这条计划的历史执行。参数：`limit`（默认 20）。返回：`items[]`：`exec_id, plan_id, scan_id, fire_reason("schedule"|"manual"), pipelines[], status, counts{}, error{}, started_at, finished_at`。
- **`GET /api/inspection-executions`** — 跨计划的执行台账。参数：`limit`（默认 30）。返回：`items[]`（同上形状）。注意：`fire_reason='manual'` 的行是有人按了"立即执行"或你走了 G1 的 `POST /api/inspections/{plan_id}/run`，别把它统计成"计划自己跑的"。
- **`GET /api/jenkins/status`** — Jenkins 配了没、连得上没。参数：无。返回：`{configured, reachable, jobs, detail}`。注意：读不到就直说读不到（服务端不会拿夹具冒充）。
- **`GET /api/jenkins/pipelines`** — 从 Jenkins 拉 pipeline（job）清单，folders 展开两层。参数：`limit`（默认 300，**降到 ≤100**）、`env_id`（用库里那条 Jenkins 环境的凭据；不传则走服务端环境变量）。返回：`{configured, message, items[]}`。注意：不带 `env_id` 且服务端没配 Jenkins → `configured:false`。404：`没有这个 Jenkins 环境：<env_id>`。
- **`GET /api/jenkins/envs`** — Jenkins 环境列表。参数：无。返回：`items[]`：`env_id, name, base_url, user, has_token(bool), created_at, updated_at`。注意：**token 不外露**（回显成 `has_token`）；别试图从这里推断口令，也不要向用户索取。
- **`GET /api/jenkins/envs/{env_id}`** — 单条环境（同样的掩码形状）。参数：路径 `env_id`。注意：404 `没有这个 Jenkins 环境：<env_id>`。

### 2.7 GET — Event Bus 运维（前缀是 `/api/bus`）

裸 `/queues`、`/topology`、`/changes` 都不存在（它们挂在 `/api/bus` 下）。

- **`GET /api/bus/queues`** — 每条队列的运行状况（看积压就用它）。参数：`prefix`（如 `q.agent.`）。返回：顶层 `vhost, collected_at, items[], broker{…}, counts{该有的/多出的/缺的…}, config_source`；`items[]` 每条含 `name, queue, category, expected, note, state, durable, messages, messages_ready, messages_unacknowledged, unacked, consumers, consumer_users, prefetch, arguments{}, bindings[{exchange,routing_key}], memory_bytes, deliver, ack, redeliver, publish_rate, deliver_rate`。注意：**没有 limit**（一次回全部队列，27 条上下）；判断"积压"看 `messages_ready` 与 `consumers`（`consumers:0` 说明没有消费者在吃）。`counts` 按 vhost 全量算、**不受 `prefix` 影响**——别把"筛完就干净了"当成结论。broker 不可达时返回错误（不是空列表）。
- **`GET /api/bus/topology`** — 拓扑现值（交换机 / agent 队列 / 共享队列）。参数：无。返回：`{vhost, exchanges[], agents[], shared_queues[], source, envelope_ttl_ms, queues_missing[]}`。注意：`prefetch`/`account` 取的是**正在消费的进程**的值，agent 没起来时退回配置文件期望值——所以每行带 `consumers`，0 就表示那是配置值不是运行值。
- **`GET /api/bus/queues/{queue}/peek`** — 队列里最近几条消息的**摘要**。参数：`limit`（**1–50，默认 10**，超范围 422）。返回：`{queue, source:"orchestrator-memory", collected_at, broker_reachable, total, items[]}`。注意：数据源是**编排层内存里投递时登记的信封摘要**，不是 broker 队列的真实内容；它只覆盖这个进程投递过的消息。404：`没有这条队列：<queue>`。
- **`GET /api/bus/changes`** — 谁在什么时候改了哪个字段、broker 那边落没落。参数：`limit`（默认 20，服务端夹到 1–200）、`stage`。返回：`items[]`（`stage, changed[], before{}, after{}, note, actor, applied("config"|"rebinding"|"recreated"|"dry_run"|"broker_error"), detail, created_at`）。注意：PG 没连上时返回 `{"items":[],"storage":"none","note":"PG 未连接，改动台账不可用。"}`——这是"查不到"，不是"没人改过"。

### 2.8 GET — 大屏与 WS

- **`GET /api/bigscreen/snapshot`** — 一次性大屏聚合快照（字段与 WS `snapshot` 帧同名）。参数：无。返回：`{type:"snapshot", ts, topology_version, agents[], totals{…}, e2e_avg_ms, e2e_n, broker_reachable, broker{…}}`。注意：`totals` 沿用大屏 wire 契约（含 `cases` 别名）；`e2e_*` 口径与 `/api/totals` 完全一致。两台大屏数字不一致时，先比 `broker{node,counts}`，别猜对方连了哪台。
- **`WS /ws/bigscreen`** — **不由你调用**：`web_fetch` 只能发 HTTP URL，WebSocket 握手不在你的能力范围内。需要实时大屏请看页面；你需要的瞬时数据用上面那个 GET。

### 2.9 POST — 干跑校验（语义只读，但**当前会被护栏拒**）

- **`POST /api/agents/contracts/validate`** — 校验一份契约内容合不合法，**不落盘、不改配置**。请求体：`{mode_key, direction("input"|"output"), content{…}}`。返回：`{ok: bool, errors[…]}`。
  它在宿主放行名单里（`allowWrites` 有这条），因为它**只回结论**：`validate_content()` 不写库、不改配置。
  但 `ok:false` 只是「这份契约内容不合法」的判定，**不是**线上契约变坏了——线上契约要变只能走 G2 那条 `PUT`（永久禁止）。

### 2.10 POST — G1 受控写（允许，但必须先复述+等"确认"，执行后必须回来验收）

**这七条的完整纪律（前置检查 / 确认话术 / 验收接口）在技能 `iqe-ops-actions` 里，先读它再动手。**

- **`POST /api/scan`** — 跑一轮扫描（真 Jenkins 或 mock，取决于服务端配置）。请求体：`{scenario?, lookback="24h", jobs_filter?[], pipelines?[{name,url?}], wait=true}`。返回：`{scan_id, status("done"|"blocked"), counts{dispatches,observed,promoted,suppressed,tasks_created,errors_promoted,observed_only}, dispatch_task_ids[], dispatch_detail[], tasks[], observations[], error{}, run_id}`。注意：`wait=true`（默认）会同步等到任务落库，慢的时候几十秒。
- **`POST /api/report/daily`** — 生成/重算某天日报并落库。请求体：`{day?}`。返回：`{day, status:"ok", output{day, report_md(截到 20000 字), metrics{}, kb_writes[]}, error, key("orch-daily:<day>")}`。注意：**按天 upsert**（`daily_reports.day` 是主键），重复调用会覆盖当天那份。
- **`POST /api/workflows/{key}/run`** — 手动触发一条已注册 workflow（绕过 match）。请求体：`{task_id?, from_step?, job?, build?, signal="error", scenario?, wait=false, timeout_s=900}`。返回：`{ok:true, workflow_key, task_id, dispatch_task_id, trigger_rand, run_id, from_step, start_cursor, start_step_id, status:"started"}`；`wait=true` 时 `status` 变成任务终态并附 `trace[]`，等待超时则 `status:"running"` + `detail` 提示去轮询 `/api/tasks/<id>`。注意：`signal` 不是 `none|error` → 422；`key` 不在注册表 → 404 `没有可运行的 workflow：<key>`；`from_step` 写错 → 422；引擎没就位 → 503。
- **`POST /api/tasks/{task_id}/replay`** — 重放这条任务（引擎内部 `replay_task` + `drain()`）。请求体：无。返回：引擎结果（含重放后的状态）。注意：失败是 **404**，`detail` 用引擎给的 `reason`（兜底 `replay_failed`）。
- **`POST /api/inspections`** — 新建一条巡检计划（201）。请求体：`{name, pipelines[](字符串或 `{env_id,name,url}`), strategy, params?{at|interval_s|daily_at|cron|tz}, lookback="24h", scenario?, enabled=true}`。返回：`_plan_public` 形状（见 2.6）。注意：非法 `strategy`/参数 → 422（`detail` 是人话），空 body 字段无所谓。
- **`POST /api/inspections/{plan_id}/run`** — 立即执行一条计划。参数：query `wait`（**默认 false**）。返回：`{exec_id, scan_id, status, counts{…含 plan_id}, error{}}`。注意：404 `没有这条巡检计划：<plan_id>`；**它不挪计划自己的下次时刻**（按点跑的是策略）。
- **`POST /api/jenkins/envs/{env_id}/test`** — 连通性测试（只读性质，但方法是 POST）。请求体：无。返回：`{ok, jobs, names[], error}`；失败也是 200 带 `ok:false`。注意：404 `没有这个 Jenkins 环境：<env_id>`。

### 2.11 画布接管这一族的写口子（默认拒绝，但**不是** G2）

编排层新加了「画布发布即接管执行」这一族。**读的那两条在上面已放行**；写的这三条**不在 G1 白名单里，
按「不在名单里的写」拒绝**——要放行必须由人显式加进 profile 的 `allowWrites`，不是你换个写法就能过：

- `POST /api/workflows/drafts/{key}/publish` — 草稿编译成版本并立即 active。422 回 `{ok:false,errors:[{path,message}]}`（`$.canvas` / `$.plan` 两类违规）。
- `POST /api/workflows/versions/{version}/activate` — 切换/回滚生效版本；版本不存在 404。
- `POST /api/workflows/deactivate` — 撤下接管，新任务回落内置链路；PG 没连上 503 `db_not_ready`。
- `POST /api/llm/config` — 发布一代 LLM 配置：落库 + 物化 12 个 agent 的配置文件 + 逐 mode 推总线，**当场改掉线上 agent 用的模型**。
  （`api_key` 口径：省略或 `"***"` = **沿用上一代同一位置的密钥**，`"-"` = 显式清空——留空不会把密钥擦掉。）
- `POST /api/llm/gateway/v1/chat/completions`、`GET /api/llm/gateway/v1/models`、`GET /api/llm/gateway/status` — **LLM 模型网关**：把当前那一代配置变成一路可以直接当 provider 用的 OpenAI 兼容端点（DSH 的 `iqe-llm` 就指这儿）。`model` 只认 `iqe-active` 与模型池里的名字，池外 400；没发布过 503；上游错 502、超时 504。status 里能看到「谁在用哪一代」（`consumers`）。**这几条是读档放行还是写档放行，看 §2.11 的闸门名单**。
- `POST /api/llm/config/rollback` — 把历史某版作为**新世代**重发（不是翻指针）；库里没有 404。

被问到这三条时的正确动作：**说明它属于「改线上执行链路」，默认不由你出手**，把动作交回人（并给出人该怎么走：
先在画布上核对草稿 → 发布 → 用 `GET /api/workflows/active` 自证生效的是哪一版）。

### 2.12 G2 — 永久禁止（不要试图越界，也不要换写法绕过）

以下接口**永远不由你出手**（写配置、动 broker、删数据、直投消息都会改变线上状态）：

- `PUT /api/agents/contracts/{mode_key}/{direction}`（改 agent 契约）
- `PUT /api/workflows/drafts/{key}`（写画布草稿；`default` 还会 403 `builtin_draft_readonly`）
- `PUT /api/bus/agents/{key}`（真会动 broker；校验不过回 `{"detail":"配置不合法","contract_errors":[…]}`）
- `POST /api/ops/inject`（故障注入三件套 `bad_command|bad_payload|duplicate_command`）
- `POST /api/dev/agents/{stage}/send`（直投一条模拟数据给某个 agent；`stage` 不认识时 404）
- `PUT /api/inspections/{plan_id}` / `DELETE /api/inspections/{plan_id}`（改/删巡检计划；空补丁 422 `没有任何要改的字段`）
- `POST /api/jenkins/envs` / `PUT /api/jenkins/envs/{env_id}` / `DELETE /api/jenkins/envs/{env_id}`（改 Jenkins 环境实体；被引用时 DELETE 回 409）
- **任何 `DELETE`**：本目录里没有一条安全的 DELETE。

被护栏拒绝时：**不要换写法重试**（改 URL 大小写、改成 query、拆成两步都不行）。直接告诉用户"这条被宿主策略禁止（G2）"，并给出只读的替代观察路径。

### 2.13 非 `/api` 的路（知道就行，别调）

`GET /` → 302 `/ui/`；SPA 挂在 `/ui/*` 且带回落；`GET /bigscreen3d` → 重定向 + 静态挂载；`WS /ws/bigscreen`。**这些都不是数据接口**：拿到 HTML 说明你的 API 路径写错了。

## 3. 术语与枚举（调接口前必须知道）

- **只有一级任务**：`task_id` 是唯一一把尺。曾经的 `case`/`subtask` 两级已换代删除，接口与表里都不存在（看到用户说 `subtask`，把它翻译成 `task` 并说明口径已换）。
- **8 个 stage**：`monitor triage reviewer remediation reproduction regression ticketing reporting`（`monitor` 只由调度器触发，不进计划）。
- **12 个 mode_key**（权威出口：`GET /api/workflows` 的 `mode_rules` 与 `GET /api/workflows/modes`；权威定义文件在 `common/data/schemas/stage-contracts.json` 的 `x-mode-authority`）：
  `monitor.scan` · `triage.classify` · `reviewer.gate1|gate2|gate3` · `remediation.fix` · `reproduction.evidence|verify` · `regression.check|bisect` · `ticketing.create` · `reporting.subtask`。
  注意：`stage_runs.mode` 存的是**短名**（`scan`/`classify`/`gate1`…），配合 `stage` 列一起读才是完整 mode。
- **任务状态词表**（权威：`orchestrator/src/iqe_orchestrator/plan.py` 的 `STATUS_ENUM`）：`created triaged routed_internal routed_external remediated fix_verified fix_approved reproduced regression_checked bisected ticketed ticket_approved reported closed closed_rejected blocked`。**终态只有三种**：`closed` `closed_rejected` `blocked`（`closed` 的内部子态收敛进 `closed`，细节在 `progress`/`blocked_reason`）。
- `signal ∈ none | error`（决定走哪条 workflow，也参与计划校验 V4）。
- `plan_source ∈ workflow | llm`；`plans.degraded=true` 表示降级到内置计划。
- `stage_runs.status ∈ dispatched | done | blocked | timeout | failed | expired`（初始 `dispatched`）。
- 巡检策略 `strategy ∈ once | at | interval | daily | cron`；`inspection_execs.fire_reason ∈ schedule | manual`。
- 队列命名：`q.agent.<stage>.<mode>` / `q.reply.<stage>.<mode>`，加共享 `ci.cmd ci.result ci.event ci.dlx q.dlq q.audit.results q.audit.events`。

## 4. 常用只读序列（这些 URL 的前缀已是本实例的真实地址，照抄）

**"今天跑得怎么样"**（三条就够，别再补）
```
GET <BASE>/readyz
GET <BASE>/api/totals
GET <BASE>/api/tasks?status=blocked&limit=20
```

**"这批下发跑出什么了"**
```
GET <BASE>/api/dispatches?limit=10
GET <BASE>/api/tasks?dispatch_task_id=task_1766000000_0123456789abcdef&limit=20
GET <BASE>/api/scans/<scan_id>          # 只要批次对账时用这条（注意它会带最多 200 条 task）
```

**"这条任务卡在哪"**
```
GET <BASE>/api/trigger/<16位随机>        # 只记得尾段时先反查
GET <BASE>/api/tasks/<task_id>/trace     # 看哪一步 blocked/timeout，看 attempt 与 error
GET <BASE>/api/tasks/<task_id>           # 看 status + blocked_reason（顺带拿 plan/evidence）
GET <BASE>/api/bus/queues?prefix=q.agent.   # 队列积压与 consumers 是否为 0
GET <BASE>/api/dlq?limit=20               # 有没有死信
```

**"契约/计划是怎么定的"**
```
GET <BASE>/api/workflows/modes           # 先看 palette（轻）
GET <BASE>/api/tasks/<task_id>/plan.yaml # 这条任务实际钉的那一版
```

## 5. 已知坑（踩过，别再踩）

1. **没有 `/api/cases*`、也没有 `/api/subtasks*`**。它们都属于已换代的两级模型。要台账就用 `/api/tasks*`，要下发对账用 `/api/dispatches`。
2. `/api/totals` 里的 `cases` 与 `tasks` **同值**，是老前端的 wire 别名，不是两级数据。别报成"120 个 case、120 个 task"。
3. `GET /api/trigger/{rand16}` 的路径参数必须 **16 位小写十六进制**，写错形状是 422（不是查不到）。
4. 列表接口的 `limit` 默认值各不相同（100/50/30/20/10），**服务端基本不夹取**——上限是你的纪律，不是它的。
5. `POST /api/scan` 的 `wait` 默认 **true**（会等）；`POST /api/inspections/{plan_id}/run` 的 `wait` 默认 **false**（不等）。两者相反。
6. `GET /api/daily-report` 不带 `day` 时取 `REPORT_TZ`（默认 **UTC**）的"今天"；跨时区团队的"今天"可能和你算的不一样。
7. `/metrics` 与 `/api/counters` 是 **text/plain**，按 JSON 解析会失败。
8. SPA 回落：写错的 `/api/...` 会拿到 HTML。先看 `content-type` 再解释内容。
9. 错误形状有两副面孔：契约类/草稿类/b 类回 `{"detail":"…","contract_errors":[…]}` 或 `{"ok":false,"errors":[…]}`；其余走 FastAPI 默认 `{"detail":[{"loc","msg","type"}]}`。判错时两种都要看，别只认一种。
10. **`GET /api/agents/contracts` 是整包**，没有按 mode 过滤的参数；别为了看一个 mode 连调三次。
11. `GET /api/bus/queues/{queue}/peek` 看的是编排层内存摘要，**不等于 broker 队列真实积压**——要判断积压用 `/api/bus/queues` 的 `messages_ready`。
12. 计划层的 `MAX_PLAN_STEPS`（服务端环境变量，默认 24）不够时，长计划会被整体判非法 → 任务 `blocked`、`blocked_reason` 里带 `V4`/校验编号。看到这个就直说，别归因到"任务失败"。

## 6. 护栏在哪里执法

- **分档（G0/G1/G2）由宿主侧的写闸门执行**：它挂在工具执行门（`tools/pre-execute` 之后、工具正文之前），后续任何环节都无法把拒绝翻回允许。判据是**改动能影响多远**，不是 HTTP 方法长什么样。
- 实际放行清单（profile 里）：
  - **G0**：`GET` / `HEAD` 默认放行。
  - **G1**：白名单逐条匹配 `method + path 正则`，就是 §2.10 那七条；每次放行都在 harness 侧留一行审计（`ALLOW … G1 <reason>`）。
  - **G2**：`denyAlways` 永久拒绝（含 `PUT /api/agents/contracts/`、`PUT /api/workflows/drafts/`、`PUT /api/bus/agents/`、`POST /api/ops/inject`、`POST /api/dev/agents/`、`PUT /api/inspections/`、**`DELETE` 任意路径**），连逃生开关也不给。
  - **不在名单里的写**：按「不在 G1 白名单」拒绝。（§2.9 那条 validate 在名单里，因为它不落盘；§2.11 那三条画布发布 / 切版本 / 撤下接管走的就是这一档——**默认拒绝但可以被人显式放行**，与 G2 不同。）
  - **问数虚拟主机 `http://db/` 上任何非 GET/HEAD 一律拒**（"问数通道只读"）。
- 拒绝消息里自带一句原话，照它行事：**"不要换写法绕过（换大小写、把路径藏进 query、先 GET 再 PUT 都不会改变判定）……要做的不是找别的写法，而是把这个动作交回人。"**
- **闸门只判定"能不能写"，判定不了"有没有确认过"。** G1 的"先复述、等确认、后验收"完全靠你自己在回答里做到（技能 `iqe-ops-actions`）。不要把"闸门放行了"读成"已经和用户确认过了"。

配套技能：**`iqe-orchestrator-db`**（换代后的数据字典 + 只读问数通道）、**`iqe-ops-actions`**（G1 逐条动作纪律、拒绝清单、回答纪律）。
