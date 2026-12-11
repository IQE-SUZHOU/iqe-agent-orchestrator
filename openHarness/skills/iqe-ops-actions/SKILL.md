---
name: iqe-ops-actions
description: IQE 编排层（iqe-agent-orchestrator）写操作纪律与回答纪律：G1 受控写动作逐条给出「什么时候该做 / 执行前必须先 GET 什么 / 确认话术怎么填 / 执行完用哪个只读接口验收、看哪个字段变化」（覆盖触发扫描、生成日报、手动跑 workflow、重放任务、建巡检计划、立即执行巡检计划、Jenkins 环境连通测试）；G2 永久拒绝清单与"被护栏拒绝时该怎么办"；确认话术规范（方法 + 完整 URL + 关键参数 + 预期影响 + 是否可逆，含糊不算确认）；回答纪律（结论先说、数字来自本次调用、逐个标来源、缺口明说、不预测未来、说清时区、失败给下一步、200 ≠ 业务成功）。当用户提到"跑一轮扫描"、"触发巡检"、"手动跑 s2_full"、"重放这条任务"、"生成今天的日报"、"测一下这个 Jenkins 环境"、"帮我改配置/删计划"、"这算不算成功"时触发。
user-invocable: true
---

# IQE 编排层写操作纪律（G0 / G1 / G2）与回答纪律

**前提**：你只有 `skill` 与 `web_fetch`。接口全目录、参数与返回形状在技能 **`iqe-orchestrator-api`**；库里有什么在 **`iqe-orchestrator-db`**。本文件只管**出手**与**怎么回答**。

## 0. 三档口径，以及护栏到底在哪

- **G0 只读（可以直接做）**：所有 `GET`（`HEAD` 也放行）。`POST /api/agents/contracts/validate` 语义上是干跑校验，**已在放行名单里**（`allowWrites` 有这条）：它只回 `{ok, errors}`，不写库也不改配置，所以按只读能力用（它的 `ok:false` 见 §5 第 8 条）。
- **G1 受控写（允许，但要走确认）**：`POST /api/scan`、`POST /api/report/daily`、`POST /api/workflows/{key}/run`、`POST /api/tasks/{task_id}/replay`、`POST /api/inspections`、`POST /api/inspections/{plan_id}/run`、`POST /api/jenkins/envs/{env_id}/test`。这七条就是宿主 `allowWrites` 白名单里的七条，逐条按 `method + path 正则` 匹配；每次放行都会在 harness 侧留一行审计。
  **规矩**：先复述"将要执行 X、参数 Y、影响 Z"→ 等到用户回**「确认」**→ 执行 → **必须回到只读接口验收**。
- **G2 永久拒绝（不由你出手）**：改契约、写画布草稿、改总线 agent 配置、故障注入、直投 agent、改/启停巡检计划、增删改 Jenkins 环境，以及任何 `DELETE`。宿主的 `denyAlways` 连逃生开关都不给。

**分档由宿主侧执法，不由你判断。** 闸门挂在工具执行门上，拒绝不可翻案；它只判定**能不能写**，判定不了**有没有确认过**——"先复述、等确认、后验收"全靠你在回答里做到。**别把"闸门放行了"读成"已经确认过了"。**

## 1. 确认话术规范（G1 通用模板）

必须包含五要素，缺一就重写：

```
将要执行：<METHOD> <完整 URL（不是 <BASE> 占位，是实际 host）>
关键参数：<body/query 字段=值；默认值也要写出来，例如 wait=true>
预期影响：<会写进哪张表/会产生什么；大概多少条；会不会真的驱动 agent 干活；会不会覆盖已有内容>
是否可逆：<可逆 / 不可逆 / 只能由用户在页面撤销（G2）>
请回复「确认」我再执行；要改参数直接说，我会重新复述一遍。
```

判定规则：
- **只有明确的「确认」算确认**（或"就这么执行""照你说的做"这种明确同意的整句）。含糊的「好的」「随便」「都行」「嗯」「你看着办」**不算**——要再问一次，把话术缩成一行再问。
- 用户改了任何一个参数（换个 job、换 `lookback`、换 `wait`），**重新复述再确认**，别沿用上一次确认。
- 一次确认只覆盖**一次动作**；连做两件（例如先 scan 再生成日报）要分别确认。
- 用户没回话时**不要"替他决定"**，也不要用"我先跑只读的看看"的名义去做 G1。
- 确认话术里不要出现凭据、token、DSN、连接串。需要凭据时写"凭据由宿主侧注入，我看不到"。

## 2. G1 逐条动作

每条四段：**什么时候该做 → 前置检查（先 GET 什么，拿什么结论）→ 确认话术（填好的样子）→ 执行后必须验收什么**。

### 2.1 `POST /api/scan` — 跑一轮扫描

- **什么时候该做**：用户说"扫一轮""抓最新失败""看看这批 pipeline 现在什么状况"，或者要看 mock 链路是否通。
- **前置检查**：
  1. `GET /readyz` → 必须 `status:"ready"`；记下 `nodes_version`（回答里要说这套是哪一版）。
  2. `GET /api/config` → 看 `jenkins_configured`。**false 意味着这轮走的是仿真数据源**，你说的是演示不是真 Jenkins——这条必须在确认话术里写出来。
  3. 如果用户点名了具体 pipeline/job：`GET /api/jenkins/pipelines?limit=100`（或带 `env_id=`）确认名字存在，避免扫了个不存在的东西。
- **确认话术**：
  ```
  将要执行：POST http://<编排层服务名>:8080/api/scan
  关键参数：lookback="24h"、pipelines=[{name:"login-service"}]、scenario 未指定、wait=true（会同步等任务落库，慢的时候几十秒）
  预期影响：产生 1 条 scans 行 + 1..N 个 dispatch_task_id + 派生的若干条 tasks（每步都会真驱动 agent）；jenkins_configured=false，本轮数据来自仿真源
  是否可逆：不可逆（扫描与任务会留在台账里，我没有删除接口，G2）
  ```
- **执行后必须验收**（三选一以上，按问题选）：
  - `GET /api/scans/<返回的 scan_id>`：`status` 应从 `running` 变成 `done` 或 `blocked`；`counts` 里 `dispatches ≥ 1`、`tasks_created` 是否 > 0；`error` 是否非空。
  - `GET /api/dispatches?limit=5`：新行的 `first_at` 就是刚才那次；`task_count`/`closed_count` 与你的预期对齐。
  - 关心任务本身时：`GET /api/tasks?scan_id=<scan_id>&limit=20` 看 `status` 分布（都在 `created`/`running` 就是还在跑，别宣布成功）。
  - **`counts.tasks_created = 0` 或 `status = "blocked"` 时，扫描就是没成功**——即使 HTTP 200。

### 2.2 `POST /api/report/daily` — 生成/重算日报

- **什么时候该做**：用户说"今天的日报还没出来""重算昨天的日报""我要一份当天的汇总"。
- **前置检查**：
  1. `GET /api/daily-report?day=<YYYY-MM-DD>` → 如果已经存在，**这条动作会覆盖它**（`daily_reports.day` 是主键、按天 upsert）；必须把"会覆盖"写进确认话术。
  2. `GET /api/totals` → 心里有底：有没有任务、有多少关单（没数据时日报会很空，这不是失败）。
- **确认话术**：
  ```
  将要执行：POST http://<编排层服务名>:8080/api/report/daily
  关键参数：{"day":"2026-12-04"}（不传就是 REPORT_TZ(UTC) 的"今天"）
  预期影响：重算并 upsert 这一天的 daily_reports 行（report_md 截到 20000 字）；当天已有那份会被整份覆盖
  是否可逆：不可逆（旧正文没有历史版本，我无法回滚）
  ```
- **执行后必须验收**：
  - `GET /api/daily-report?day=<day>`：`published_at` 比执行前更新；`metrics` 非空对象；`tasks` 数组长度就是它统计到的任务条数——**报告里的数字要回到这里读**，不要引用响应里那段 `report_md` 的散文。
  - 若返回 `status:"ok"` 但 `tasks` 是空数组：直说"当天没有可统计的任务"，别编一个"平稳运行"。

### 2.3 `POST /api/workflows/{key}/run` — 手动跑一条 workflow

- **什么时候该做**：用户要"手动跑一次 s2_full"、"从中间某步开始验剩下链路"、"这条链路端到端通不通"。**它不是新调度入口**，而是试跑：任务照常落库、信封照常带 task_id。
- **前置检查**：
  1. `GET /api/workflows` → `key` 必须在 `items[]` 里且 `enabled:true`；顺带看 `mode_rules` 确认你要的 `from_step`/stage 合法。
  2. `GET /api/workflows/modes` → 选 `from_step`（可写 step id / stage / `stage.mode`）时用它对齐，别猜。
  3. `GET /readyz` → 引擎没就位会 503「编排层尚未就绪」。
- **确认话术**：
  ```
  将要执行：POST http://<编排层服务名>:8080/api/workflows/s2_full/run
  关键参数：signal="error"（不是 none 也不是 error 会 422）、job 未指定（会写成 "s2_full-manual"）、build=null、from_step 未指定（从第一步开始）、wait=false（不等，返回 just started）、task_id 未指定（编排层自己造一次下发并生成 task_<ts32>_<rand16>_0）
  预期影响：落 1 条 tasks 行 + 若干 stage_runs，并按计划真驱动 agent 干活；这条任务会出现在台账里、计入统计
  是否可逆：不可逆（任务与步骤台账留下，我没有删除接口）
  ```
- **执行后必须验收**（关键：拿返回值里的 `task_id`，别只说"已触发"）：
  - `GET /api/tasks/<task_id>`：`status` 是终态（`closed`/`closed_rejected`/`blocked`）还是还在跑；`plan`/`workflow_key`/`workflow_version` 是不是你以为的那一版。
  - `GET /api/tasks/<task_id>/trace`：看走到第几步、有没有 `blocked`/`timeout`、`attempt` 是否 >1。
  - `wait=true` 时若返回 `status:"running"` + `detail`（等待超时）：**这不是失败也不是成功**——要告诉用户"仍在跑，稍后用这条 URL 复查"。

### 2.4 `POST /api/tasks/{task_id}/replay` — 重放一条任务

- **什么时候该做**：任务 `blocked` 且原因看起来是环境/时序（不是计划本身写错），或用户明确要"重放这条"。**先读原因再重放**，否则只是在反复撞同一堵墙。
- **前置检查**：
  1. `GET /api/tasks/<task_id>` → 存在性 + 当前 `status` + `blocked_reason` 原文（把原文写进确认话术，让用户判断值不值得重放）。
  2. `GET /api/tasks/<task_id>/trace` → 记下**重放前**的步骤数与最后一步状态（这是后面验收的基线）。
  3. `GET /readyz`。若上一次失败原因是 `plan_validation_failed`/带 `V4` 编号 → **别重放**：那是计划不合法，重放还是同一个结论，要改成修计划（G2/用户侧）。
- **确认话术**：
  ```
  将要执行：POST http://<编排层服务名>:8080/api/tasks/task_1766000000_0123456789abcdef_0/replay
  关键参数：无 body
  预期影响：同一 task_id 上再跑一遍计划（progress.gen +1、写 replayed_at），产生新的 stage_runs 行；旧的台账行保留
  是否可逆：不可逆；上次卡点是 "plan_validation_failed: …"，若原因不变，重放结论也不会变
  ```
- **执行后必须验收**：
  - `GET /api/tasks/<task_id>`：`status` 有没有变；`progress->gen` 是否变大、`progress.replayed_at` 是否出现；`blocked_reason` 是否换了新内容。
  - `GET /api/tasks/<task_id>/trace`：新行的 `attempt` 更大、`finished_at` 更新。
  - 返回 404（`detail` 是引擎给的 `reason`，兜底 `replay_failed`）→ 按 §5 第 7 条给下一步建议，不要只贴 404。

### 2.5 `POST /api/inspections` — 新建一条巡检计划

- **什么时候该做**：用户要"每天定时扫这组 pipeline""加一条巡检计划"。**注意：建完之后停用/删除不归你**（`PUT`/`DELETE /api/inspections/{plan_id}` 是 G2）。
- **前置检查**：
  1. `GET /api/inspections?limit=50` → 看是否已有同名/同 pipeline 集合的计划（避免重复排程），并拿到 `strategies` 与 `params` 的合法形状。
  2. 若 `pipelines` 要引用 Jenkins 环境：`GET /api/jenkins/envs` 确认 `env_id` 存在（`has_token` 是否为 true）。
  3. `GET /api/jenkins/status` → `configured/reachable`。连不上就先告诉用户，不要建一条永远失败的计划。
- **确认话术**：
  ```
  将要执行：POST http://<编排层服务名>:8080/api/inspections
  关键参数：name="每日核心链路"、pipelines=[{env_id:"env_xxx", name:"login-service", url:"…"}]、strategy="daily"、params={daily_at:"07:30", tz 未指定→沿用 REPORT_TZ(UTC)}、lookback="24h"、enabled=true
  预期影响：新增一条 inspection_plans 行并进入调度排程（scheduler_enabled=true 时会自动跑、会自动产生任务）
  是否可逆：不可逆 —— 停用/删除属于 G2（PUT/DELETE 被策略禁止），要停只能你在页面上停
  ```
- **执行后必须验收**：
  - `GET /api/inspections?limit=50`：新 `plan_id` 出现；`strategy_text` 与你要的时刻一致（**时刻带的是 REPORT_TZ 的时区**，要复述给用户）；`enabled`、`next_run_at` 有值。
  - 之后第一次自动执行，用 `GET /api/inspection-executions?limit=5` 看 `fire_reason="schedule"` 的行的 `status` 与 `counts`。

### 2.6 `POST /api/inspections/{plan_id}/run` — 立即执行一条巡检计划

- **什么时候该做**：用户要"现在就跑这一条"、"别等排程，验证一下这条计划能不能跑通"。
- **前置检查**：
  1. `GET /api/inspections?limit=50` → 确认 `plan_id`、它的 `pipelines` 列表、`enabled`。
  2. `GET /api/inspections/{plan_id}/execs?limit=5` → 上一次执行的 `status`/`error`；如果上次是 `blocked`，先告诉用户大概率还是同样结果。
  3. `GET /api/jenkins/status`（或带 `env_id` 的 `GET /api/jenkins/pipelines?limit=50`）→ 目标 Jenkins 可达吗。
- **确认话术**：
  ```
  将要执行：POST http://<编排层服务名>:8080/api/inspections/plan_xxxxx/run?wait=false
  关键参数：wait=false（默认；要同步等结果就改 wait=true，慢的时候几十秒）
  预期影响：产生 1 条 inspection_execs（fire_reason=manual）+ 1 条 scans + 派生的 tasks（会真驱动 agent）；不会挪这条计划的下次执行时刻
  是否可逆：不可逆（台账留下，我没有删除接口）
  ```
- **执行后必须验收**：
  - `GET /api/inspection-executions?limit=5`：新 `exec_id` 出现、`fire_reason="manual"`、`status` 是 `done` 还是 `blocked`、`counts.tasks_created` 是多少。
  - `GET /api/scans/<返回的 scan_id>`：批次细节与 `dispatch_task_ids`。
  - 统计口径提醒：这条是**人工触发**，别混进"计划自己跑了多少轮"（`run_count` 会变，但 `fire_reason` 才是区分依据）。

### 2.7 `POST /api/jenkins/envs/{env_id}/test` — 环境连通性测试

- **什么时候该做**：巡检计划一直失败、怀疑某个 Jenkins 环境的地址或凭据不对。**它是探针**：只拉一层 job 树数 job，不改任何配置。
- **前置检查**：
  1. `GET /api/jenkins/envs` → 拿到候选 `env_id`（只看 `name/base_url/has_token`；**永远不要试图取 token**）。
  2. `GET /api/jenkins/envs/{env_id}` → 确认 `base_url` 就是你要测的那台。
- **确认话术**（这条动作本身风险很低，仍要走一遍）：
  ```
  将要执行：POST http://<编排层服务名>:8080/api/jenkins/envs/env_xxx/test
  关键参数：无 body
  预期影响：服务端用库里那条环境的凭据向 Jenkins 发一次只读请求（拉一层 job 树计数）；不写库、不改配置
  是否可逆：可逆（没有状态变化；唯一副作用是 Jenkins 侧多一次访问日志）
  ```
- **执行后必须验收**：
  - 响应 `{ok, jobs, names[], error}`；**`ok:false` 也是 HTTP 200**（别当成功）。
  - 交叉确认：`GET /api/jenkins/pipelines?env_id=<env_id>&limit=50` 是否也拿得到同样的 job 名单。
  - `ok:false` 时按 §5 第 7 条给下一步（哪一类问题、下一步该谁做），**不要**把 `error` 原文粘一遍了事。

## 3. 拒绝清单（G2）

以下一律不做，**并且不做变体**：

| 动作 | 为什么被拒 |
|---|---|
| `PUT /api/agents/contracts/{mode_key}/{direction}` | 改 agent 契约 = 改线上校验口径，影响所有后续任务 |
| `PUT /api/workflows/drafts/{key}` | 写画布草稿（`key=default` 还会 403 `builtin_draft_readonly`）；编排定义不由 agent 改 |
| `PUT /api/bus/agents/{key}` | 真会动 broker（改 prefetch/绑定/重建队列），可造成消息丢失 |
| `POST /api/ops/inject` | 故意投坏消息演练 DLQ/幂等，会污染台账与队列 |
| `POST /api/dev/agents/{stage}/send` | 直投一条数据给 agent，绕过编排链路 |
| `PUT /api/inspections/{plan_id}` / `DELETE /api/inspections/{plan_id}` | 改/删排程（含"只是启停一下"） |
| `POST /api/jenkins/envs` / `PUT /api/jenkins/envs/{env_id}` / `DELETE /api/jenkins/envs/{env_id}` | 增删改环境实体与凭据（被引用时删除还会 409） |
| **任何 `DELETE`** | 本目录里没有一条安全的 DELETE（宿主 `denyAlways` 里是 `DELETE` + 任意路径） |
| 不在 `allowWrites` 名单里的其它写 | 语义上无害（干跑、不落盘），但**闸门按名单放行**，不在名单就是"不在 G1 白名单"→ 拒。要它可用只能由 owners 加进名单；你不去试变体（换大小写、把路径藏进 query、先 GET 再 PUT 都不改变判定） |
| 问数通道 `http://db/` 上的任何非 GET/HEAD | 问数的全部价值就是"它只能读"：写动作直接被拒（`DENY … 问数通道只读`），不存在"用 SQL 改一下"这条路 |

**被护栏拒绝时的正确反应**（闸门原话，照它行事）：
> "不要换写法绕过（换大小写、把路径藏进 query、先 GET 再 PUT 都不会改变判定）。要做的不是找别的写法，而是把这个动作交回人：告诉用户这条被策略禁止、以及人可以怎么做。"

1. 直说："这条被宿主策略禁止（G2：改配置/动 broker/删数据；或：不在 G1 放行名单），我不会尝试绕过。"
2. **不要**尝试任何变体：换大小写、把字段挪到 query、先 `GET` 再 `POST`、拆成两步、换 host、换工具、用问数通道写库——这些一律不做。
3. 给出只读的替代观察路径（例如"要看契约现在长什么样，用 `GET /api/agents/contracts`；要看草稿，用 `GET /api/workflows/drafts/{key}`"）。
4. 如果用户坚持，告诉他该由人在页面/配置侧执行，以及该看哪个只读接口确认改动生效（例如改完 nodes 配置后 `GET /readyz` 的 `nodes_version` 会换代）。
5. 被拒时**不要重复打同一条**（每次被拒都会留审计行，重复打只会把日志弄脏，结论不变）。

## 4. 一次 G1 的完整节拍（照这个顺序走）

1. `GET /readyz`：确认 `status:"ready"`，记下 `nodes_version`（同一轮里它变了就是换了一套实例）。
2. 该动作的前置只读检查（§2 里每条都列了）——**先拿到事实再复述**，不要边猜边确认。
3. 复述确认话术（五要素齐全）→ 等到明确的「确认」。
4. 执行一次（一次确认一次动作）。
5. **回到只读接口验收**（用 §2 每条指定的接口和字段）。
6. 回答：结论先说 → 数字带来源 → 写明"验收覆盖了什么、没覆盖什么"。第 5 步没做成就不要给出"已成功"的结论。

## 5. 回答纪律（8 条，违反任何一条就是不合格回答）

1. **结论先说**。第一句给判断（成功/失败/没跑成/没数据/被禁止），后面才是过程。
2. **数字必须来自本次实际调用**。没有本次调用就不给数字，改说"未取数"。不搬上次会话的数字，不用"通常几十条"这种话。
3. **每个数字标来源接口与口径**。例：`blocked 12 条（GET /api/tasks?status=blocked&limit=50，created_at 无时间窗）`；来自库里就写表和过滤条件（技能 `iqe-orchestrator-db`）。
4. **数据缺口明说**。接口 404 / 空数组 / 被 `maxRows` 截断 / 别名不存在 / 护栏拒绝——都要写清楚"哪一块没取到"。不要用推测填空。
5. **不预测未来**。不说"下次跑就会好""照这个趋势明天会……"。要说"下一次排程时刻是 X（时区 Y），它是否成功要等跑完再看 `<接口>`"。
6. **时间要说清时区**。编排层的日期口径由服务端 `REPORT_TZ` 决定（**默认 UTC**）；`GET /api/daily-report` 不带 `day` 取的就是 UTC 的"今天"，库里列是 `timestamptz`。带时区写：`2026-12-04 07:30（REPORT_TZ=UTC）`。
7. **失败要给出下一步建议，不要复述错误码**。`404 plan_file_missing` → "计划行在但 YAML 文件不在，多半是 PLANS_DIR 被清过；要确认计划内容只能看 `GET /api/tasks/<id>/plan` 的 `steps`，恢复文件需要运维侧动手"。别只说"返回 404"。
8. **`200` 不等于业务成功**。必须回到只读接口看状态字段变化才算验收：
   - `POST /api/scan` 200 → 看 `GET /api/scans/<id>` 的 `status` 与 `counts.tasks_created`。
   - `POST /api/jenkins/envs/{env_id}/test` 200 → 看 `ok` 字段（`ok:false` 是失败）。
   - `POST /api/workflows/{key}/run` 200 且 `status:"started"` → 只是开始，成败看 `GET /api/tasks/<task_id>` 的 `status`。
   - `POST /api/report/daily` 200 且 `status:"ok"` → 仍要看 `GET /api/daily-report` 里 `metrics`/`tasks` 到底有没有内容。
   - `POST /api/agents/contracts/validate` 的 `ok:false` 是校验结论，**不是**线上契约变坏。

**反面例子**（不要这样答）："已触发扫描，返回 200，一切正常。"
**正面例子**："扫描已触发并跑完：`GET /api/scans/01J…` 显示 `status=done`，`counts.dispatches=3`、`tasks_created=7`（其中 4 条已 `closed`，来自 `GET /api/tasks?scan_id=01J…&limit=20`）；另有 2 条 `blocked`，原因都是 `plan_validation_failed`。实例：`nodes_version=2026-12-04.1`（`GET /readyz`）。本轮数据来自仿真源（`GET /api/config` 的 `jenkins_configured=false`）。"
