# 巡检（Inspection）接口契约 —— 计划驱动的 pipeline 巡检

> **状态（2026-12-01）：本分支已实现并接线。**
> 实现位置：编排层 `orchestrator/src/iqe_orchestrator/inspection.py`（计划与排期）、
> `scheduler.py`（到期循环）、`scan.py`（一轮扫描的下发）、`common/jenkins.py`（Jenkins 只读客户端，共享层）、
> Agent 侧 `agents/src/iqe_agents/monitor/jenkins_feed.py` + `monitor/playbook.py`（真取数与来源标注）；
> HTTP 面在 `app.py`；页面在 `web-ui/src/pages/ScansPage.vue`（路由 `/ui/scans`）。
> 契约真源两份同步：`orchestrator/.../common/data/schemas/stage-contracts.json` 与
> `agents/.../common/data/schemas/stage-contracts.json`（`make sync-common` 复制，`tests/contract/test_common_parity.py` 要求字节一致）。

## 0. 巡检是什么（以及它不是什么）

**一条巡检计划 = 选中的 Jenkins pipeline 列表 + 一个时间策略。**
到了时刻，编排层把一段 JSON 任务**推到 Monitor 订阅的队列**；Monitor 收到后去 Jenkins 读这段
时间窗内的构建结果与失败日志，按既有签名/降噪算法产出观测，编排层据此立案。

它**不是**触发 Jenkins 构建。全链路没有任何 `POST /job/.../build`：巡检 = 读 Jenkins
（`/api/json`、`consoleText`），不改 Jenkins 任何东西。要"跑构建"请去 Jenkins 自己。

```
计划到点 (scheduler._inspection_loop)
  └─ InspectionRunner.run_plan(plan)
       ├─ 开台账 inspection_execs(status=running)
       └─ ScanRunner.run_scan(jobs_filter=计划里的 pipeline, inspection={计划元数据})
            └─ BusGateway.dispatch(stage="monitor", mode="scan", payload={...})
                  → 交换机 ci.cmd，绑定键 ci.cmd.monitor.scan → 队列 q.agent.monitor.scan
                        ← monitor.scan 进程（:8101）订阅的就是这条：一 mode 一队列一账号
                      Monitor 用 Jenkins REST 取真数据 → 产出 observations（source: "jenkins"）
                        → 交换机 ci.result，绑定键 ci.result.monitor.scan → q.reply.monitor.scan
                          → 编排层立案
```

## 1. 计划模型（`inspection_plans` 表）

| 字段 | 含义 |
| --- | --- |
| `plan_id` | ULID |
| `name` | 计划名（≤80 字，UI 卡片标题） |
| `pipelines` | **要巡检的 pipeline 名数组**（1–20 条，名称就是 Jenkins 上的路径，文件夹用 `/`，如 `CI_Infra/deploy-linux-os`） |
| `strategy` | `once` / `at` / `interval` / `daily` / `cron` |
| `params` | 策略参数（见 §2），时刻类策略里含 `tz` |
| `lookback` | 每轮回看窗口，`^\d{1,4}[smhd]$`，上限 168h |
| `scenario` | 可空；巡检路径不用夹具场景，这个值只作为扫描行的标记 |
| `enabled` | 停用 = 不再自动下发，计划与台账都留着 |
| `next_run_at` | 下次时刻（带时区）。**`once` / `at` 跑完是 `null`** —— 不然每 15 秒的 tick 会把它反复触发 |
| `last_run_at` / `last_scan_id` / `last_error` / `run_count` | 计划级最近状态 |

## 2. 五种策略与它们的参数（`params` 不接受多余键）

| 策略 | params | 语义 | 例 |
| --- | --- | --- | --- |
| `once` | 无 | 只跑一轮（配合「立即跑一轮」用），跑完 `next_run_at=null` | — |
| `at` | `at`（ISO 时刻）、`tz` | 到某个时刻跑一轮，之后不再自动跑 | `2026-12-05T07:30` |
| `interval` | `interval_s` | 固定间隔，30 秒 ≤ 间隔 ≤ 30 天 | `3600` |
| `daily` | `daily_at`、`tz` | 每天同一时刻 | `09:30` |
| `cron` | `cron`、`tz` | 标准 5 段（分 时 日 月 周）；周日写 `0` 或 `7`；日与周都限定时按"满足其一"（标准 cron 语义） | `30 9 * * 1-5` |

* 策略与参数不匹配会被**拒绝**（422），不会"存下来但不生效"：`once` 带 `cron`、`interval` 带 `tz` 都直接报错。
* 时刻已经过去（`at`）会被拒绝，提示改用 `once`。
* cron 不依赖 `croniter`：`inspection.py` 自带 5 段匹配（`*`、`a-b`、`*/n`、列表、`n/step`），向前最多找 400 天。

## 3. 时区规则（这一条最容易做错，单独写）

* **策略里的时刻按 `params.tz` 判定**。UI 建/改计划时把**浏览器时区**写进 `params.tz`；
  后端 API 直接建计划而没写 `tz` 时，编排层补 `REPORT_TZ`（默认 `UTC`）。
* 补进去的值会**显示回来**：`strategy_text` 里写着「每天 09:30（Asia/Shanghai）」或「cron 30 9 \* \* 1-5（UTC）」，
  不会让用户猜。
* **是否到点由数据库判**（SQL `next_run_at <= now()`，绝对时刻比较），`INSPECTION_TICK_S`（默认 15s）
  只决定"到点后最多晚多久下发"，不改变计划自己的时刻语义。
* 循环类跑完的下一次以**实际跑掉的那一刻**为基准（不是计划上写的时刻）：编排层停机 5 小时，
  回来只补一轮，不会把欠下的轮次一次性堆给 Monitor。

## 4. 到点下发的 JSON 命令（Monitor 消费的形状）

`BusGateway.dispatch()` 把 payload 包成信封 `{"mode": "scan", "input": {...}}`，先按
`stage-contracts.json` 的 `stages.monitor.input`（合并 `modes_detail.monitor.scan.input`）校验，
再发布到 topic 交换机 `ci.cmd`，**绑定键 `ci.cmd.monitor.scan`**，落到队列 `q.agent.monitor.scan`
（只有 monitor.scan 那个进程消费它；账号 `ci_agent_monitor_scan`）。校验不过 → 直接进 `q.dlq`，
绑定键换成 `ci.dlq.monitor.scan`。

```json
{
  "mode": "scan",
  "input": {
    "scan_id": "01M8RK08JCEKZDKQASH150J3K5",
    "lookback": "6h",
    "jobs_filter": ["CI_Infra/deploy-linux-os", "CI_Infra/os-to-pe"],
    "inspection": {
      "plan_id": "01M8RJW6VVHPFPANDDR1W5V1NT",
      "plan_name": "CI_Infra 工作日巡检",
      "strategy": "cron",
      "params": { "cron": "30 9 * * 1-5", "tz": "Asia/Shanghai" },
      "exec_id": "01M8RJXBMHQZ43DCDQ7YKQF8JD",
      "fire_reason": "schedule"
    }
  }
}
```

* `jobs_filter` 就是计划选中的 pipeline 列表（**不另开一个 `pipelines` 键**：一个真源）。
* `fire_reason`：`schedule`（按策略到点）/ `manual`（点了「立即跑一轮」）。
* **校验不过的命令不会报错**：`dispatch()` 的 `_dlq_reason` 会把命令丢进 `q.dlq`，页面上只表现为
  这一轮 `blocked`。所以新增字段必须同步改两份 `stage-contracts.json`，并用
  `tests/unit/test_inspection_plans.py` 里"同一份契约验一遍下发形状"的测试守住。

## 5. Monitor 侧怎么选数据源（诚实约定）

| 命令内容 | Monitor 读什么 | 观测行的 `source` | 读不到时 |
| --- | --- | --- | --- |
| 有 `inspection` **且** 有 `jobs_filter` | Jenkins REST（真取数） | `jenkins` | **`Blocked`**：`jenkins_not_configured` / `jenkins_unreachable` / `jenkins_auth` / `jenkins_no_pipeline_readable`（点名的 pipeline 一条都不存在） |
| 没有 `inspection`（`POST /api/scan`、旧的整轮扫描、演示场景） | 仓库夹具 | `mock-jenkins` | 夹具缺文件 → `Blocked(source_unavailable)` |

* 巡检路径**绝不回落到夹具**：宁可这一轮 blocked，也不交一份"看起来 CI 很干净"的假观测。
* 单条 pipeline 在 Jenkins 上不存在 → 不整轮失败，在 `source_status` 里如实标
  `{"name": "...", "ok": false, "code": "not_found", "detail": "Jenkins 上没有这个地址：..."}`。
* `RUNNING` 的构建不进观测（日志还没写完，签名会漂），但计数如实报 `running_skipped`。
* 只有 `FAILURE / UNSTABLE / ABORTED` 才去取 console 尾部（最多 4000 字）；取不到就是空串 + 警告，不编日志。
* Jenkins 地址出到前端一律走 `jenkins.redacted_url()`，不带凭据。

## 6. HTTP 面（前端消费）

| 端点 | 作用 | 约定 |
| --- | --- | --- |
| `GET /api/inspections?limit=` | 计划列表 | 返回 `items` + `strategies` + `inspection_tick_s` + `scheduler_enabled`；每行带后端算好的 `strategy_text` |
| `POST /api/inspections` | 新建计划 | 201；参数/策略不合法 → **422，detail 是人话** |
| `PUT /api/inspections/{plan_id}` | 改计划 | 只改传上来的字段；策略/参数/启停变了才重排 `next_run_at`；不存在 → 404 |
| `DELETE /api/inspections/{plan_id}` | 删计划 | 台账保留 |
| `POST /api/inspections/{plan_id}/run?wait=` | 立即跑一轮 | **不挪计划自己的下次时刻**；`wait=true` 会等案件跑完（慢） |
| `GET /api/inspections/{plan_id}/execs?limit=` | 这条计划的执行台账 | 倒序 |
| `GET /api/inspection-executions?limit=` | 跨计划台账 | 页面「最近执行」 |
| `GET /api/jenkins/status` | Jenkins 配了没 / 连得上没 | `{configured, reachable, jobs, jenkins_version, server, detail, error}`；读不到就说读不到 |
| `GET /api/jenkins/pipelines?limit=` | 建计划时的 pipeline 列表 | 失败也回 **200**，带 `ok:false + code + detail + items:[]`（前端要能原样显示原因；非 JSON 的 detail 会被 SPA 的 `request()` 序列化成一大坨） |

旧的 `POST /api/scan` + `GET /api/scans` 保留，但它在契约上就是"没有 `inspection` 块"→ 走夹具，
页面把它单独放在「一次性巡检（不建计划）」里并写明 `mock-jenkins`。

## 7. 台账表

`inspection_execs`：一行 = 一轮巡检。`exec_id / plan_id / scan_id / fire_reason / pipelines / status /
counts / error / started_at / finished_at`。`pipelines` 存**这一轮当时**的列表，计划之后被改不影响历史；
`scan_id` 指向 `scans` 表那一轮。status：`running → done | blocked`。

## 8. 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `JENKINS_URL` | 空 | 空 = 巡检到点直接 blocked（不冒充）。凭据只从环境变量来，不进仓库 |
| `JENKINS_USER` / `JENKINS_TOKEN` | 空 | HTTP Basic。该 Jenkins 的 crumb 已禁用，读接口不需要 crumb |
| `JENKINS_TIMEOUT_S` | 8 | 单次 REST 超时 |
| `JENKINS_BUILDS_LIMIT` | 20 | 每条 pipeline 每轮最多取多少构建（1–100） |
| `INSPECTION_TICK_S` | 15 | 到期检查间隔 |
| `INSPECTION_MAX_PER_TICK` | 5 | 单轮最多触发几条计划（避免同时下发一堆） |
| `MONITOR_SCAN_INTERVAL_S` | **0** | 旧的"全局定时扫描"，默认**停用**；>0 才开，而且那条走夹具 |

## 9. 已知边界

* **不触发 Jenkins 构建**（见 §0）。
* `jobs_filter` 里的 `*` 通配只对夹具路径有意义；Jenkins 路径要**具体 job 名**（`*` 会被当成一个叫 `*` 的 job → `not_found`）。
* 案件的 `progress` 恒为 `null`（既有裁定 D6）：页面上任何"进度"都是标注过的估算，不是真进度。
* 一轮 blocked 不会让循环停摆：计划照排下一次，但失败原因留在 `last_error` 与台账里。
* 同一条计划上一轮没跑完时，tick 会跳过它并往后推 120 秒宽限，不会往队列堆重复命令。

## 10. 怎么验（不碰别人在用的 RabbitMQ / Postgres）

* 排期与校验：`tests/unit/test_inspection_plans.py`（16 条策略用例 + 10 条拒绝用例 + 下发形状用
  `validate_stage_contract("monitor","input")` 现场验 + 台账/排期推进 + tick 去重）。
* 数据源选择：`tests/unit/test_monitor_feed_choice.py`（没配 Jenkins 必须 blocked、点名的 pipeline 不存在必须 blocked、
  夹具路径必须标 `mock-jenkins`、同一份失败在两种源上签名一致）。
* HTTP 形状：`make ui-check`（`tools/api_contract_check.py` 里新增 9 条断言，含"非法策略 422""不存在 404"
  "Jenkins 失败也回 200 + 原因""地址出前端不带凭据"）。
* Jenkins 真读：脚本级实测 `list_pipelines()` 读到 45 条、失败构建取到 console 尾部、
  签名分别是 `driver:compile-error:…` 与 `ci-infra:compile-error:…`（同一 job 的同一失败签成同一个签名）。
* 页面：临时探针（`lifespan=off` + 假总线 + 内存库 + 真 Jenkins 只读）跑 `/ui/scans` 截图；
  **探针里的 counts 是假件的数，不是产品真值**。
