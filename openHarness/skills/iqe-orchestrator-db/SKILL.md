---
name: iqe-orchestrator-db
description: IQE 编排层（iqe-agent-orchestrator）PostgreSQL 数据字典与只读问数手册（换代后口径：只有一张 tasks 表 + 一把 taskid）：表与字段说明、状态/枚举取值的权威出处、jsonb 列内部键、tasks↔stage_runs↔evidence↔结论表 的 join 路径、大列名单、20 多条现成统计 SQL（吞吐、结局分布、卡点 top、端到端时延、门禁通过率、返工轮次、回归置信度、DLQ 归类、巡检健康度、知识沉淀），以及虚拟主机 `http://db/` 问数通道的用法。当用户提到"问数/统计"、"库里有哪些表"、"这张表什么字段"、"任务表 status 有哪些值"、"今天跑了多少条"、"哪一步 blocked"、"平均端到端耗时"、"DLQ 原因"、"查库出报表"、"progress/payload/counts 里存什么"时触发。只读问数，不改库。
user-invocable: true
---

# IQE 编排层数据字典与问数手册（只读）

**换代口径（先接受这条，否则每个数字都会答错）**：本分支只有一张任务表 `tasks`，只有一把 `task_id`。
`subtasks` / `cases` 表、`subtask_id` 列、"job 级挂在 pipeline 级任务下"这层外键，**已经由迁移 `007_single_task_id.sql` 取消**。
曾经属于 pipeline 级任务的信息没有丢：`pipeline` / `pipeline_url` 搬到 job 行，触发 id 归档到 `scans.dispatch_task_ids` 与 `tasks.dispatch_task_id`。

字段与约束的**权威来源**（按优先级）：
1. `orchestrator/src/iqe_orchestrator/migrations/001_init.sql` … `007_single_task_id.sql`（建表/改名/补列，`init_schema()` 每次启动按文件名全量重放，见 `common/db.py` 的 `init_schema`）
2. `orchestrator/src/iqe_orchestrator/common/db.py`（每张表实际写入/读取的列名、limit 拼法、截断规则）
3. 枚举的权威不在库里（几乎没有 CHECK），而在代码字面量：`plan.py`（任务状态词表）、`common/contracts.py` + `common/data/schemas/stage-contracts.json`（stage/mode 权威）、`dispatch.py`（stage_run 状态映射）、`inspection.py`（巡检策略）
4. 库里到底有什么：**以本次实查为准**。查不到就说查不到。

## 0. 怎么问数（虚拟主机，永远不要碰连接串）

问数走 `web_fetch` 打虚拟主机 `http://db/`，宿主把它翻译成一次**只读**查询：

| 要做的事 | 走哪个 GET |
|---|---|
| 有哪些库/别名可用 | `http://db/` |
| 列表与行数 | `http://db/<alias>/tables` |
| 看列定义 + 行数 + 3 行样例 | `http://db/<alias>/schema?table=tasks` |
| 跑一条 SQL（短） | `http://db/<alias>/query?sql=<URL 编码的单行 SQL>` |
| 跑一条 SQL（长，免转义） | `http://db/<alias>/query?_body_b64=<SQL 的 base64>` |

硬规则：
- **别名不由你决定**：先 `GET http://db/` 看宿主配了什么别名（当前服务档配的是 `orch` → Postgres；老的本机演示档是 `ops` → sqlite）。猜别名 = 404。
- **只读是两层执法，都不是口头约定**：① 宿主写闸门对虚拟主机 `http://db/` 上任何非 GET/HEAD 直接拒（审计里写作"问数通道只读"）；② provider 侧 `readOnly: true` 只放行 `SELECT` / `WITH` 开头。**别试图绕**：`INSERT/UPDATE/DELETE/CREATE`、`COPY`、多语句（`;` 分隔的第二条）都会被拒；被拒后直接告诉用户"这条被只读护栏拦了"，不要改写重试。
- **`maxRows` 会截断**（宿主配置，服务档里是 50）。所以 `LIMIT` 要写，而且要 ≤ `maxRows`，否则你看到的是被切过的结果。
- **拿不到也不要索取连接串**：不要问 DSN、不要问口令、不要问 `host:port`、不要要求"帮我配一下数据库别名"。DSN 只在宿主环境变量里（`IQE_PG_DSN`），你没有任何工具能读它，也不该读到。
- URL 里带引号的 SQL：单引号写成 `%27`、双引号写成 `%22`，整条写成一行；写不下去就换更简单的查询，别硬转义。

## 1. 表清单（按迁移重放后应有的形态）

**21 张业务表** + **4 张 LangGraph 状态表** = 25。业务表来自 `migrations/001…007`（其中 002/003/005/006 各补一张表），checkpoint 表由 `AsyncPostgresSaver.setup()` 自动创建（`app.py:242-243`）。

| 组 | 表 | 用途 |
|---|---|---|
| 核心台账 | `tasks` `scans` `stage_runs` `evidence` | 一轮扫描（含若干次下发）→ 一条 job 级任务 → 每一步执行 → 证据 |
| 结论与产物 | `reviews` `tickets` `remediations` `verifications` `regressions` `kb_entries` `daily_reports` | 三道门禁、工单、修复、复现验证、回归判定、知识沉淀、日报 |
| 计划与配置 | `plans` `workflows` `workflow_revisions` `config_revisions` `bus_config_changes` `jenkins_envs` | 钉住的计划、workflow 身份与生效版本投影、workflow 版本链、节点/契约/草稿版本历史、总线改动审计、Jenkins 环境 |
| 巡检 | `inspection_plans` `inspection_execs` | 巡检计划（策略驱动）与每次执行 |
| 消息可靠性 | `msg_dedup` `dlq` | 幂等去重、死信 |
| LangGraph 状态 | `checkpoints` `checkpoint_blobs` `checkpoint_writes` `checkpoint_migrations` | **图引擎自己的状态存储，不是业务数据**：别拿它问业务数 |

已换代删除（**别再用，也不要拿它们的存在与否推断业务结论**）：

| 旧名 | 现状 | 证据 |
|---|---|---|
| `subtasks` 表 / `cases` 表 | 不存在；`007` 把 job 级表 `rename to tasks`，并把残留的**空** `subtasks` 清掉（里面还有行就直接 `raise exception` 停下来要人看） | `migrations/007_single_task_id.sql:64, 75-81` |
| pipeline 级 `tasks` 表（`task_id, pipeline, pipeline_url, counts{subtasks_created}`） | 已被 `drop table … cascade`；它的状态与计数由 `scans(status/counts/error/dispatch_task_ids)` 承接 | 同上 `:57`（搬列在 `:36-38`） |
| `subtask_id` 列（10 张表里都有过：`dlq evidence kb_entries plans regressions remediations reviews tickets verifications stage_runs`） | 全部 `rename column … to task_id` | 同上 `:65`（tasks 自身）与 `:84-92`（其余 10 张） |
| `subtask_report` 列 | 改名 `task_report` | 同上 `:69`；写入处 `graph.py:908-918` |
| `daily_reports.subtasks` 列 | 改名 `daily_reports.tasks` | 同上 `:97` |
| 旧外键 `stage_runs_case_id_fkey` / `stage_runs_subtask_id_fkey` | 统一收敛为 `stage_runs_task_id_fkey`；**库里没有这条外键就补建**（缺了就 `add constraint … on delete cascade`） | 同上 `:103-119` |
| `scans.counts.cases_created` / `inspection_execs.counts.subtasks_created` | 现键名 `tasks_created` | `scan.py:237-243, 268-274` |
| 索引旧名（`idx_subtasks_status` `idx_evidence_subtask` `idx_reviews_subtask` `idx_stage_runs_subtask` `uniq_tickets_subtask_backend` …） | 逐个 rename 到 `idx_tasks_* / idx_*_task / uniq_tickets_task_backend`；`idx_subtasks_task_status` 被直接 drop | 同上 `:61, 122-139, 185-187` |

> 库可能比代码滞后（老库没重放 004/007）。**先探测再问数**：
> `SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY 1 LIMIT 40`
> 如果里面出现 `subtasks` 或 `cases`，说明这套库还是旧形态——**明确告诉用户口径不一致**，并按旧名查（列名可能是 `subtask_id`/`case_id`/`subtask_report`）。

## 2. `tasks` —— 唯一任务表，问数 90% 从它出发（27 列）

一行 = 一个 Jenkins job 的一条流程。来源：001 建表（当时叫 `subtasks`）+ 001/006 补列 + 007 改名与搬列。

| 列 | 类型 | 约束/默认 | 说明 |
|---|---|---|---|
| `task_id` | text | PK | 三段式：`task_<32位时间戳>_<16位随机>_<尾段>`；尾段 `0` 表示"这次下发只回了一个 job"，否则是新的 16 位随机（`common/ids.py`） |
| `run_id` | text | NOT NULL | 一次编排 run |
| `scan_id` | text | — | 来源扫描（手动触发为 NULL） |
| `dispatch_task_id` | text | — | 派生这条任务的**下发 id**（`task_<ts32>_<rand16>`，它自己不占行）。手动触发也是三段式才算得出；形状不对就是 NULL |
| `pipeline` / `pipeline_url` | text | — | 这条 job 属于哪个 Jenkins pipeline（从旧 pipeline 级表搬过来） |
| `source` | text | NOT NULL default `'mock'` | 实见 `mock` / `mock-jenkins` / `jenkins` / `manual`（`db.create_task` 默认 `mock`；手动触发写 `manual`） |
| `job` | text | NOT NULL | Jenkins job 名 |
| `build` | integer | — | 构建号 |
| `signal` | text | NOT NULL + **CHECK `in ('none','error')`** | 库里唯一硬枚举之一（`001_init.sql:18`）；决定走哪条 workflow 与计划校验 |
| `signature` | text | — | 签名；`test:` 前缀会命中 `s3_test_no_repro` |
| `status` | text | NOT NULL（无 CHECK） | 词表见 §5 |
| `workflow_key` | text | — | 命中哪条 workflow：`s1_observe_only` / `s2_full` / `s3_test_no_repro` |
| `plan_id` | text | — | → `plans.plan_id` |
| `plan_source` | text | — | `workflow`（注册表命中）/ `llm`（LLM 规划）；NULL 表示异常路径 |
| `priority` | integer | NOT NULL default 1 | |
| `scenario_hint` | text | — | 场景提示（mock 口径） |
| `progress` | jsonb | NOT NULL default `{}` | 见 §6，**大列** |
| `payload` | jsonb | NOT NULL default `{}` | 分诊输入原文 `{observation:{…}}`，**大列** |
| `blocked_reason` | text | — | 卡住原因（例：`plan_validation_failed: V4 …`、`graph_crash: …`） |
| `task_report` | jsonb | — | `{report_md(≤4000 字), written_at}`（旧名 `subtask_report`） |
| `workflow_version` | integer | — | 这条任务钉死的 workflow 版本号（006 落成列，可索引、可统计） |
| `workflow_sha256` | text | — | 那一版计划内容指纹 |
| `nodes_version` | text | — | 这一轮钉的节点配置世代（补上了"中途崩溃就查不到"的缺口） |
| `cursor` | integer | — | 续跑游标 |
| `created_at` / `updated_at` | timestamptz | NOT NULL default now() | **端到端时延的官方口径就是 `updated_at - created_at`**（与 `GET /api/totals` 一致） |

索引：`tasks_pkey(task_id)`、`idx_tasks_status(status)`、`idx_tasks_created(created_at desc)`、`idx_tasks_workflow_version(workflow_version)`、`idx_tasks_dispatch(dispatch_task_id)`、**`idx_tasks_trigger ((split_part(task_id,'_',3)))`**（表达式索引，16 位随机段反查就走它）。

## 3. 支撑表逐列

### `scans` —— 一轮扫描/巡检批次（9 列）
`scan_id` PK, `run_id` NOT NULL, `scenario`, `started_at`, `finished_at`, `status` default `'running'`（实见 `running`/`done`/`blocked`）, `counts` jsonb NOT NULL, `error` jsonb, **`dispatch_task_ids` jsonb NOT NULL default `'[]'`**（007 新增：这批下发的触发 id 列表）。
索引：PK、`idx_scans_dispatch_ids USING gin (dispatch_task_ids jsonb_path_ops)`。

### `stage_runs` —— 每一步执行（18 列，就是 API 里的 "trace"）
`id` bigserial PK, `task_id` text → `tasks(task_id)` **on delete cascade**（约束名 `stage_runs_task_id_fkey`）, `run_id` NOT NULL, `scan_id`, `stage` NOT NULL, `step_id` NOT NULL, `mode`, `attempt` NOT NULL default 1, `status` NOT NULL default `'dispatched'`, **`idempotency_key` text NOT NULL UNIQUE**（幂等就看它）, `started_at`, `finished_at`, `latency_ms`, `output` jsonb（**大列**）, `error` jsonb, `branch_id`（命中画布上哪个分支，含 fallback）, `next_step_id`（编译期已定的下一节点）, `workflow_version`。
索引：PK、`stage_runs_idempotency_key_key` UNIQUE、`idx_stage_runs_stage(stage, started_at desc)`、`idx_stage_runs_task(task_id, started_at)`。
注意：`GET /api/tasks/{id}/trace` 用的是 `select s.*`，并且会把 `task_id IS NULL AND stage='monitor' AND run_id=<同一次 run>` 的 Monitor 行一起带回来 —— 库里那些行本来就没有 `task_id`，不是脏数据。

### `evidence` —— 证据（9 列）
`id` PK, `task_id`, `scan_id`, `stage` NOT NULL, `kind` NOT NULL, `uri`, `meta` jsonb default `{}`, `body` text, `created_at`。
索引：PK、`idx_evidence_task(task_id, id)`、`idx_evidence_scan(scan_id, id)`。
写入侧截断：`common/db.py` 落库时 `body[:20000]`；API 出参把 `body` 换成 `left(body,400) AS excerpt`。所以**库里能拿到前 20000 字，API 只给前 400 字**。
`kind` 没有 CHECK。代码里出现的取值：`log_excerpt` `triage_note` `distilled_log` `review_record` `repro_log` `repro_plan` `remediation_plan` `regression_check` `regression_bisect` `ticket_payload` `skill_card` `kb_lookup` `report_md`。要真实分布就 `SELECT kind, count(*) FROM evidence GROUP BY 1 ORDER BY 2 DESC LIMIT 30`。

### `reviews` —— 三道门禁（10 列）
`id` PK, `task_id` NOT NULL, `verdict` NOT NULL, `reason_code`, `requested_info` jsonb default `'[]'`, `checks` jsonb default `'[]'`（每项 `{id,name,pass,detail,reason_code}`）, `quality` jsonb default `{}`（`{path, overall, evidence, consistency, checks_total, checks_passed}`）, `loop_seq` NOT NULL default 1（返工轮次）, `created_at`, `gate`。
索引：PK、`idx_reviews_task(task_id, loop_seq)`。

### `tickets` —— 工单（10 列，**没有主键，只有 UNIQUE 索引**）
`task_id` NOT NULL, `backend` NOT NULL, `external_key`, `url`, `ticket_status`, `duplicate_of`, `ticket_priority`, `assignee_team`, `payload` jsonb, `created_at`。
约束：`uniq_tickets_task_backend(task_id, backend)` UNIQUE（旧名 `uniq_tickets_subtask_backend`，007 里改名）。
别写 `tickets_pkey` 相关的假设——这张表没有主键。

### `remediations`（9 列）/ `verifications`（7 列）/ `regressions`（8 列）
- `remediations`：`task_id` **PK**, `change_type`, `target`, `fixed` bool NOT NULL default false, `work_item_key`, `risk`, `diff_summary`, `payload` jsonb, `created_at` → 一条任务最多一行修复。
- `verifications`：PK(`task_id`,`mode`), `reproducible` **text**（不是 bool）, `fix_verified` bool, `attempts` int NOT NULL default 0, `payload` jsonb, `created_at`。`mode` 实见 `evidence` / `verify`。
- `regressions`：PK(`task_id`,`mode`), `is_regression` bool, `guilty_commit`, `guilty_pr`, `confidence` **numeric**（别 `::int`）, `payload` jsonb, `created_at`。`mode` 实见 `check` / `bisect`。

### `kb_entries` —— 知识沉淀（7 列）
`id` PK, `kind` NOT NULL, `component` NOT NULL, `signature`, `summary` NOT NULL, `task_id`, `created_at`。索引：PK、`idx_kb_entries_lookup(component, signature)`。
`kind` 无 CHECK；代码里出现 `failure`（`common/kb.py` 的默认值）`fix` `guilty_patch` `best_practice` `noise`（检索时对 `noise` 降权）。

### `plans` —— 钉住的计划（13 列）
`plan_id` PK, `task_id`, `source` NOT NULL, `workflow_key`, **`degraded` bool NOT NULL default false**（true = LLM 两次校验失败、降级到内置计划）, `file_path`（`PLANS_DIR/<task_id>/<plan_id>.yaml`）, `yaml_sha256`, `validator`, `steps` jsonb（每项 `{id, mode, stage, timeout_s, max_attempts}`）, `rationale`, `model`, `created_at`, `workflow_version`。索引：PK。
注意 `GET /api/tasks/{id}/plan` 的取法是 `plans join tasks on p.task_id = c.task_id` 取最新一条 —— **不是靠 `tasks.plan_id`**，所以 `tasks.plan_id` 为空也可能有计划行。

### `workflows` —— workflow 身份 + 当前生效版本的投影（12 列）
`key` PK, `title`, `enabled` bool NOT NULL, `priority` int NOT NULL, `match` jsonb, `steps` jsonb, `source`（实见 `file`）, `version` int NOT NULL default 1, `updated_at`, **`active_version` int NOT NULL default 1**, **`canvas` jsonb**, **`step_count` integer**（后三列来自 006）。索引：PK。
⚠️ 这张表是**台账/投影**，不是"插一行就能跑"。当前可跑的仍来自包内注册表（`common/data/workflows/*.yaml`：`s1_observe_only` / `s2_full` / `s3_test_no_repro`）。往 `workflows` 插一行不会让 workflow 生效。

### `workflow_revisions` —— 版本链（006 新增，19 列）
`id` bigserial PK, `key`, `version` int, `status` default `'draft'`（draft|published|retired）, `active` bool default false, `title`, `canvas` jsonb（画布原文）, `steps` jsonb（编译产物）, `branch_map` jsonb, `contract_pins` jsonb（`{mode_key:{version,digest}}`）, `sha256` NOT NULL, `validator`, `step_count` int, `violations` jsonb default `'[]'`（不可发布时留档）, `note`, `actor`, `created_at`, `published_at`, **UNIQUE(key, version)**。
索引：`idx_workflow_revisions_live(key, status, published_at desc)`、**`uniq_workflow_revisions_active` UNIQUE 部分索引 `on key where active`**（"同一 key 只允许一个生效版本"的硬约束）。
注意：**接口目录里没有读它的端点**（没有 `/api/workflows/revisions` 之类）。要问"有几版、当前生效哪一版"只能问库：
`SELECT key, version, status, active, step_count, published_at FROM workflow_revisions ORDER BY key, version DESC LIMIT 20;`

### `config_revisions` —— 配置版本历史（10 列，002）
`id` PK, `kind` NOT NULL, `version` text NOT NULL, `sha256` NOT NULL, `doc` jsonb NOT NULL（**整份文档，很大**）, `status` NOT NULL, `note`, `actor`, `created_at`, `published_at`, UNIQUE(`kind`,`version`)。索引：PK、`idx_config_revisions_live(kind, status, published_at desc)`。
`kind` 的实际取值来自调用方字面量：`nodes`（`hotreload.py:26`）、`agent_contracts`（`agents_catalog.py:28`）、`workflow_drafts`（`agents_catalog.py:29`）。
**key 不在列里，在 `doc->>'key'`**（草稿按 key 存）。别 `select *`：`doc` 是整份节点/契约文档。

### `bus_config_changes` —— 总线改动审计（10 列，003）
`id` PK, `stage` NOT NULL, `changed` jsonb（改动的字段名数组）, `before` jsonb, `after` jsonb, `note`, `actor` default `'web'`, `applied` default `'config'`（`config|rebinding|recreated|dry_run|broker_error`）, `detail`, `created_at`。索引：PK、`idx_bus_config_changes_stage(stage, created_at desc)`。

### `jenkins_envs` —— Jenkins 环境（7 列，005）
`env_id` PK, `name` UNIQUE NOT NULL, `base_url` NOT NULL, `username` NOT NULL default `''`, **`token` text NOT NULL default `''`（明文凭据列）**, `created_at`, `updated_at`。
🔐 只 `SELECT env_id, name, base_url`。**永远不要 `SELECT *`、不要把 `token` 选出来、不要把它复述给用户**。

### `inspection_plans`（15 列）/ `inspection_execs`（10 列）
- `inspection_plans`：`plan_id` PK, `name` NOT NULL, `pipelines` jsonb（字符串数组或新形状 `[{env_id,name,url}]`）, `strategy` NOT NULL, `params` jsonb（`{at, interval_s, daily_at, cron, tz}`）, `lookback` NOT NULL default `'24h'`, `scenario`, `enabled` bool NOT NULL, `next_run_at`, `last_run_at`, `last_scan_id`, `last_error` jsonb, `run_count` int NOT NULL default 0, `created_at`, `updated_at`。索引：PK、`idx_inspection_plans_due(enabled, next_run_at)`。
- `inspection_execs`：`exec_id` PK, `plan_id` NOT NULL, `scan_id`, `fire_reason` NOT NULL（`schedule|manual`）, `pipelines` jsonb, `status` NOT NULL default `'running'`, `counts` jsonb, `error` jsonb, `started_at`, `finished_at`。索引：PK、`idx_inspection_execs_plan(plan_id, started_at desc)`。
  `counts` 的键与 `scans.counts` 同源：`dispatches observed promoted suppressed tasks_created errors_promoted observed_only plan_id`。

### `msg_dedup`（4 列）/ `dlq`（9 列）
- `msg_dedup`：`dedup_key` PK, `stage` NOT NULL, `consumed_by`, `created_at`。索引：PK、`idx_msg_dedup_created`。（幂等窗口，会随时间单调增长。）
- `dlq`：`id` PK, `stage`, `idempotency_key`, `task_id`, `reason`, `original_routing_key`, `redelivered` bool NOT NULL, `body` text, `created_at`。
  `reason` 语义不同：`contract_violation` = agent 契约拒收，消息**真的**进了 `q.dlq`；`unroutable_command` = 只在表里补一行，**没进** `q.dlq`（L1 层）。

### `daily_reports`（5 列）
`day` date PK, `report_md` text NOT NULL（落库截到 20000 字）, `metrics` jsonb, **`tasks` jsonb**（旧名 `cases`→`subtasks`→`tasks`）, `published_at`。索引：PK。按天 upsert。

### `checkpoint*` —— LangGraph 状态存储（4 张，别当业务表问数）
由 `AsyncPostgresSaver.setup()` 自动建（`app.py:242-243`）：`checkpoints`(thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, **checkpoint jsonb**, metadata jsonb)、`checkpoint_blobs`(… **blob bytea**)、`checkpoint_writes`(**里面的 `task_id` 是图内部 id，与 `tasks.task_id` 无关**, idx, channel, type, blob bytea, task_path)、`checkpoint_migrations`(v int PK)。
唯一可能想问的：`SELECT count(DISTINCT thread_id) FROM checkpoints;`（≈ 跑过的 thread 数）。这四张会随时间长大，属于运维关注点；如果宿主配了 `tableDeny`，它们可能直接被挡掉（`checkpoint_blobs`/`checkpoint_writes` 的 `bytea` 最危险）。

## 4. 大列名单（`SELECT *` 的红线）

**别 `SELECT *`**，尤其这几列：

| 列 | 为什么危险 |
|---|---|
| `config_revisions.doc` | 整份节点/契约文档（几十 KB 一份，历史多行） |
| `workflow_revisions.canvas` / `.steps` / `.contract_pins` | 画布原文 + 编译产物 + 契约钉版 |
| `tasks.payload` | 分诊输入原文（日志片段） |
| `tasks.progress` | 每步状态、游标、attempt、循环计数（随步骤数增长） |
| `tasks.task_report` | `report_md` 最长 4000 字 |
| `stage_runs.output` | 每个 mode 的完整产出（report/kb_writes/matrix…） |
| `evidence.body` | 落库截到 20000 字 |
| `remediations.payload` / `verifications.payload` / `regressions.payload` | 含 evidence 列表、steps_summary、log_excerpt |
| `plans.steps` | 11 步计划全文（`s2_full`） |
| `checkpoints.checkpoint` / `checkpoint_blobs.blob` | 图状态二进制，最大 |
| `jenkins_envs.token` | 不是体量问题，是**凭据**问题 |

替代写法：只列你要的列；要判断 jsonb 里有没有某个键用 `output ? 'kb_writes'`，要取一个标量用 `progress->>'cursor'`；要数组长度用 `jsonb_array_length(x::jsonb)`。

## 5. 枚举与权威出处（照这个过滤，别猜）

| 东西 | 取值 | 权威在哪 |
|---|---|---|
| `tasks.status` | 词表：`created triaged routed_internal routed_external remediated fix_verified fix_approved reproduced regression_checked bisected ticketed ticket_approved reported closed closed_rejected blocked`；**终态只有 `closed` `closed_rejected` `blocked`** | `orchestrator/src/iqe_orchestrator/plan.py` 的 `STATUS_ENUM`；终态收敛见 `graph.py`（`TERMINAL_STATUSES`）与 `graph.py` 的 `_finalize`。库里**没有 CHECK** |
| `tasks.signal` | `none` `error` | `001_init.sql` 的 CHECK（库里硬约束）+ `plan.py` |
| `tasks.source` | `mock` `mock-jenkins` `jenkins` `manual` | `common/db.py` 的 `create_task` 默认、`scan.py`、`app.py` 手动触发 |
| `tasks.plan_source` / `plans.source` | `workflow` `llm`（另有 NULL 的异常行） | 计划层 `plan.py` / `common/db.py` |
| `stage_runs.status` | `dispatched`（初始）`done` `blocked` `timeout` `failed` `expired` | `001_init.sql` 默认值 + `dispatch.py` 的 `RESULT_STATUS_TO_RUN`（`ok→done`、`retryable→failed`、`expired→expired`）与 `timeout` 分支 |
| `stage_runs.stage` | `monitor triage reviewer remediation reproduction regression ticketing reporting` | `common/contracts.py` 的 `STAGES`（8 个部署单元） |
| `stage_runs.mode` | **短名**：`scan classify gate1 gate2 gate3 fix verify evidence check bisect create subtask` | 权威映射 `x-mode-authority`（`common/data/schemas/stage-contracts.json`）：monitor:[scan] triage:[classify] reviewer:[gate1,gate2,gate3] remediation:[fix] reproduction:[evidence,verify] regression:[check,bisect] ticketing:[create] reporting:[subtask]。**库里存短名，配合 `stage` 列才是完整 mode** |
| `reviews.verdict` | `approve` `rework` `reject`（路由动词表里还有 `needs_info`） | `plan.py` 的 `ROUTE_VERBS`；`reject → set_status='closed_rejected'` |
| `reviews.gate` | `gate1` `gate2` `gate3` | 门禁 stage 的 mode |
| `scans.status` / `inspection_execs.status` | `running` `done` `blocked` | 建表默认 + `scan.py` / `inspection.py` 的收口 |
| `inspection_plans.strategy` | `once` `at` `interval` `daily` `cron` | `inspection.py:40` `STRATEGIES` |
| `inspection_execs.fire_reason` | `schedule` `manual` | `inspection.py` `run_plan` |
| `config_revisions.kind` | `nodes` `agent_contracts` `workflow_drafts` | `hotreload.py:26`、`agents_catalog.py:28-29` |
| `config_revisions.status` | `draft` `published` `retired` | 002 注释 + `common/db.py` 的 `status='published'` 读取 |
| `workflow_revisions.status` / `active` | draft/published/retired；`active` 同 key 只允许一条 true | 006 部分唯一索引 `uniq_workflow_revisions_active` |
| `evidence.kind` / `kb_entries.kind` | 见 §3（无 CHECK，以实查 `distinct` 为准） | 写入侧：agent playbooks、`reporting.py`、`common/kb.py` |

`MAX_PLAN_STEPS` 是服务端环境变量（默认 24）；它不够时计划会被整体判非法 → `tasks.status='blocked'`、`blocked_reason` 里带校验编号（如 `V4`）。

## 6. jsonb 列里到底存什么（键名来自写入代码）

| 列 | 内部键 | 出处 |
|---|---|---|
| `tasks.progress` | `cursor, plan_steps[{id,stage,mode}], step_status{}, attempts{}, completed[], loops{}, review_loop_seq, jump_count, requested_focus, gen, plan_id, plan_source, workflow_key, degraded, updated_at`（收尾时再补 `finished_at`、`nodes_version`；重放补 `replayed_at`） | `graph.py` 的 `_persist`（约 803-825）与 `graph.py:318-319` |
| `tasks.payload` | `{observation: {…}}` 分诊输入原文 | `common/db.py` `create_task` |
| `tasks.task_report` | `{report_md, written_at}` | `graph.py:908-918` |
| `scans.counts` | `dispatches, observed, promoted, suppressed, tasks_created, errors_promoted, observed_only`（+ `plan_id`） | `scan.py:237-243, 268-290, 307-309` |
| `scans.dispatch_task_ids` | 下发 id 字符串数组 `task_<ts32>_<rand16>` | `common/db.py` `scan_close`、`007` |
| `plans.steps` | `[{id, mode, stage, timeout_s, max_attempts}]` | `plan.py` / `001` |
| `reviews.checks` | `[{id, name, pass, detail, reason_code}]` | 门禁产物 |
| `reviews.quality` | `{path, overall, evidence, consistency, checks_total, checks_passed}` | 门禁产物 |
| `stage_runs.output` | 按 mode 不同；例：reporting 的 `{day, metrics{}, kb_writes[], report_md}` | 契约 `x-mode-authority` 的出参 + 各 playbook |
| `verifications.payload` | `{mode, matrix[], attempts, log_excerpt, fix_verified, new_evidence[], reproducible, failing_tests[], passing_tests[], steps_summary[], blocked_reason}` | 复现 playbook 产物 |
| `remediations.payload` | `{risk, fixed, notes[], target, evidence[], change_type, diff_summary, work_item_key, work_item_url, adopted_from_kb}`（**历史键 `case_id` 可能还在**：那是 agent 侧产物键，别按列名规则推断） | 修复 playbook 产物 |
| `regressions.payload` | `{mode, notes[], baseline, bisected, evidence[], candidates[], guilty_patch{}, change_window, is_regression}` | `agents/src/iqe_agents/regression/playbook.py` |
| `inspection_execs.counts` | 与 `scans.counts` 同源 + `plan_id` | `inspection.py` 的 `run_plan` 尾部（`counts["plan_id"]=…` 后交给 `db.inspection_exec_close`） |
| `daily_reports.metrics` | 日报指标 + `metrics.tasks`（当天 task_id 列表） | `reporting.py:157-169` |

## 7. 关系与 join 路径（007 之后）

```
scans.scan_id ──┬── tasks.scan_id            （一轮批次派生出的任务）
                └── stage_runs.scan_id / evidence.scan_id / inspection_execs.scan_id

scans.dispatch_task_ids[] ──(值)── tasks.dispatch_task_id   ← 下发对账（没有外键，靠值）

tasks.task_id ─┬─ stage_runs.task_id      (1:N，一步一行，attempt=重试) [FK stage_runs_task_id_fkey, ON DELETE CASCADE]
               ├─ evidence.task_id        (1:N，无 FK)
               ├─ reviews.task_id         (1:N，loop_seq=返工轮次)
               ├─ tickets.task_id         (1:N，UNIQUE(task_id,backend))
               ├─ remediations.task_id    (1:1，PK)
               ├─ verifications.task_id   (1:N，按 mode)
               ├─ regressions.task_id     (1:N，按 mode)
               ├─ kb_entries.task_id      (1:N，无 FK)
               └─ plans.task_id           (N:1，API 取最新一版)
   tasks.plan_id ── plans.plan_id         （台账指针，可能为 NULL）

inspection_plans.plan_id ── inspection_execs.plan_id ── scan_id ── 上面那棵树
config_revisions / workflow_revisions / bus_config_changes / jenkins_envs  ← 独立台账，不参与任务 join
```

`task_id` 形态（`common/ids.py` + `007` 注释）：
- `task_<32位时间戳>_<16位随机>`：**下发给 monitor 的触发 id**，不占 `tasks` 行；归档在 `scans.dispatch_task_ids`，并写进每条派生任务的 `dispatch_task_id`。
- `task_<ts32>_<rand16>_0`：这次下发只回了一个 Jenkins job。
- `task_<ts32>_<rand16>_<新 16 位随机>`：回了多个 job，每条各带新随机段。
- 反查"最后 16 位 → 当时触发的 taskid"：`split_part(task_id,'_',3)`（`task_` 前缀占第 1 段），走 `idx_tasks_trigger`。
  SQL 版：`SELECT task_id, dispatch_task_id, job, status FROM tasks WHERE split_part(task_id,'_',3) = '<16位随机>' ORDER BY created_at LIMIT 20;`

**API 里有、表里没有的字段**（别去库里找）：`GET /api/tasks` 项的 `stage_count` `last_at`（现算）、`GET /api/tasks/{id}` 的 `trigger_rand`、`/api/tasks/{id}/evidence` 的 `excerpt`、`/api/dispatches` 的全部列（聚合出来）。

## 8. 问数纪律（硬性，违反就是错答）

1. **只允许一条只读 `SELECT`**（或 `WITH … SELECT`）。不写、不建、不 `EXPLAIN ANALYZE`、不 `;` 串第二条。
2. **必须带 `LIMIT`，默认 50**；并且要小于宿主 `maxRows`，否则结果被截断而你不知道。
3. **不许 `SELECT *` 拿大 jsonb 列**（见 §4 名单）。要状态列就点名列。
4. **跨表 join 前先确认表存在**：先 `GET http://db/<alias>/tables`，或 `SELECT table_name FROM information_schema.tables WHERE table_schema='public' LIMIT 40`。表不在就直说。
5. **查不到就说查不到**：空结果、404、被只读护栏拒绝、别名不存在——都如实说明。**绝不编造数字**，不用"通常""大概"补一个看起来合理的值，也不把上一次会话的数字搬过来。
6. **每个数字标来源**：哪张表、哪个过滤条件、哪个时间窗。例："`blocked` 12 条（`tasks`，`created_at ≥ now()-7d`）"。
7. **同名列必须带表别名**：`plan_source`/`workflow_key` 在 `tasks` 和 `plans` 里都有，`task_id` 在多张表里都有 → 不写别名会 `42702 ambiguous`。
8. **说清是哪一层**："跑了多少" 可以是 `scans`（批次）/ `dispatch`（一次下发）/ `tasks`（job 级任务，默认用它）/ `stage_runs`（步骤）。
9. **时区**：列是 `timestamptz`，但报表口径由服务端 `REPORT_TZ`（默认 **UTC**）决定；按天分组要把时区写进结论（"按 UTC 日界"）。
10. **单调增长的表要加时间窗**：`msg_dedup`、`evidence`、`stage_runs`、`dlq`。不加窗的全表聚合既慢又误导。

## 9. 现成 SQL 模板（单行化后即可直接喂 `?sql=`；日期窗改 `interval`）

```sql
-- 1) 今天吞吐与结局分布
select status, count(*) n from tasks where created_at >= date_trunc('day', now()) group by 1 order by 2 desc limit 20;

-- 2) 端到端耗时（官方口径：updated_at - created_at，只算 closed/closed_rejected）
select round(avg(extract(epoch from (updated_at - created_at))) * 1000) as e2e_avg_ms, count(*) as n
  from tasks where status in ('closed','closed_rejected') and created_at >= now() - interval '7 days';

-- 3) 卡点 top：哪一步最常 blocked / timeout
select stage, mode, status, count(*) n, round(avg(latency_ms)) avg_ms from stage_runs
 where status in ('blocked','timeout') and started_at >= now() - interval '7 days'
 group by 1,2,3 order by n desc limit 15;

-- 4) 卡住的任务及原因（归因看 blocked_reason）
select task_id, job, signal, workflow_key, blocked_reason, updated_at
  from tasks where status = 'blocked' order by updated_at desc limit 20;

-- 5) 计划来源与降级比例（必须带别名，否则列名冲突）
select t.plan_source, t.workflow_key, count(*) n, sum(p.degraded::int) degraded_n
  from tasks t join plans p using (plan_id) group by 1,2 order by n desc limit 20;

-- 6) 门禁通过率（按 gate × verdict）
select gate, verdict, count(*) n from reviews group by 1,2 order by 1, 3 desc limit 20;

-- 7) 返工轮次分布
select loop_seq, count(*) n from reviews group by 1 order by 1 limit 20;

-- 8) 回归判定与置信度（confidence 是 numeric，别 ::int）
select mode, is_regression, count(*) n, round(avg(confidence), 2) avg_conf
  from regressions group by 1,2 order by 3 desc limit 20;

-- 9) 复现结论（reproducible 是 text，fix_verified 是 bool）
select reproducible, fix_verified, count(*) n, sum(attempts) attempts from verifications group by 1,2 limit 20;

-- 10) 工单去重效果
select backend, count(*) total, count(*) filter (where duplicate_of is not null) dup,
       count(*) filter (where ticket_status is not null) with_status
  from tickets group by 1 order by 2 desc limit 10;

-- 11) DLQ 原因归类（contract_violation 真进 q.dlq；unroutable_command 只补行）
select reason, stage, count(*) n from dlq where created_at >= now() - interval '7 days' group by 1,2 order by 3 desc limit 20;

-- 12) 重复投递（同一 idempotency_key 多行 = 幂等被触发过）
select idempotency_key, count(*) times from stage_runs group by 1 having count(*) > 1 order by 2 desc limit 10;

-- 13) 证据覆盖：closed 任务留了几条证据、都是什么 kind
select e.kind, count(*) n from evidence e join tasks t using (task_id)
 where t.status = 'closed' group by 1 order by 2 desc limit 20;

-- 14) 按 pipeline 看任务量与完成量（换代后 pipeline 就在 tasks 行上，不用再 join）
select pipeline, count(*) tasks, count(*) filter (where status in ('closed','closed_rejected')) closed
  from tasks group by 1 order by 2 desc limit 15;

-- 15) 按下发对账（一次 monitor 触发派生了几条）
select split_part(task_id, '_', 3) as trigger_rand, min(dispatch_task_id) as dispatch_task_id,
       count(*) as tasks, count(*) filter (where status in ('closed','closed_rejected')) as closed
  from tasks group by 1 order by min(created_at) desc limit 10;

-- 16) 巡检计划健康度：下次该跑的时间与上次是否报错
select plan_id, name, strategy, enabled, next_run_at, run_count, last_error is not null as had_err
  from inspection_plans order by enabled desc, next_run_at nulls last limit 20;

-- 17) 巡检执行结果（counts 的键是 tasks_created，不是 subtasks_created）
select plan_id, status, count(*) n, sum((counts->>'tasks_created')::int) created
  from inspection_execs where started_at >= now() - interval '7 days' group by 1,2 order by 3 desc limit 20;

-- 18) 知识沉淀按组件与类型
select component, kind, count(*) n from kb_entries group by 1,2 order by 3 desc limit 20;

-- 19) 日报可用性（列名是 tasks）
select day, published_at, jsonb_typeof(metrics) has_metrics, jsonb_array_length(tasks) n_tasks
  from daily_reports order by day desc limit 14;

-- 20) 配置新旧自证（degraded_config 从哪来；key 在 doc 里，别 select doc）
select id, kind, version, status, actor, created_at, published_at
  from config_revisions order by id desc limit 5;

-- 21) workflow 版本链与当前生效版本（接口没有，只能问库）
select key, version, status, active, step_count, validator, published_at
  from workflow_revisions order by key, version desc limit 20;

-- 22) 谁改过总线配置
select stage, jsonb_array_elements_text(changed) as field, actor, applied, created_at
  from bus_config_changes order by id desc limit 20;

-- 23) jsonb 数组长度（用 jsonb_array_length，array_length 对 jsonb 报错）
select plan_id, jsonb_array_length(steps) steps_n from plans order by created_at desc limit 10;

-- 24) 库形态自证（有没有残留旧表）
select table_name from information_schema.tables where table_schema = 'public' order by 1 limit 40;
```

## 10. 问数陷阱（都是踩过的）

1. **`array_length(jsonb,1)` 不存在** → `jsonb_array_length(x::jsonb)`。
2. `progress->>'cursor'`、`progress->>'finished_at'` 取出来是 **text**，要 `::int` / `::timestamptz` 才能算。
3. **端到端时延的官方口径已经改成 `updated_at - created_at`**（`GET /api/totals` 就这么算）。老写法 `progress->>'finished_at'` 只在收尾写过，中途崩的任务没有。
4. `checkpoint_writes.task_id` ≠ `tasks.task_id`（前者是 LangGraph 内部 id）。
5. `remediations.payload` 里可能仍有旧键 `case_id`（agent 侧产物键名，不是列名）。
6. `tickets` 没有主键，只有 `uniq_tickets_task_backend` UNIQUE 索引 —— 别假设能按 id 更新。
7. `verifications.reproducible` 是 **text**、`regressions.confidence` 是 **numeric**：类型不像名字。
8. `stage_runs.output`、`evidence.body` 很大；聚合时用存在性判断（`output ? 'kb_writes'`），别 `select *`。
9. `workflows` 表 ≠ 运行时能跑的 workflow（见 §3）；`workflow_revisions` 有版本链但没有读它的接口。
10. 老库里可能还叫 `subtasks` / `cases` / `subtask_id` / `case_id` / `subtask_report` / `daily_reports.subtasks`：先探测（§9 第 24 条），按实际名字查，并在回答里说明"这套库是旧形态"。
11. **能用 API 就别写 SQL**：`GET /api/totals`、`/api/stats`、`/api/dispatches` 已经把常用聚合做好（还带 `e2e_avg_ms`）。要自定义切片、要时间窗、要按版本统计时才下库。
12. SQL 里的字符串常量会让 URL 里出现引号：单引号写 `%27`；写不下去就换一条更简单的查询。

配套技能：**`iqe-orchestrator-api`**（接口全目录 + 体量纪律 + G0/G1/G2 分档）、**`iqe-ops-actions`**（写操作纪律与回答纪律）。
