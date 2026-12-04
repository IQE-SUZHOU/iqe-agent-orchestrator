# 工作台上半页（便签墙）：缺失的后端能力（前端已绕过）

> 记录日期：2026-12-03。背景：`/ui/` 上半页改成便签墙，一张便签讲一处系统状态——
> 最新任务进展、需要注意、Agent 状态、台账总量、Agent 处理速度、巡检调度，
> 涉及别的工作页面的整张可点跳过去。
>
> 本轮**只改前端**，后端一行没动。所有数字都是 2026-12-03 在本机 `:8080`
> （经 vite `:5199` 代理）实测，不是推测。

## 0. 前端现在的取数与绕法

| 便签 | 数据源 | 绕法 / 代价 |
| --- | --- | --- |
| 最新任务进展 | `GET /api/tasks?limit=4` + `GET /api/tasks/{id}` | 台账列表里没有阶段信息，画一条阶段轨要再打一次 detail（实测单条 20 子任务 = 65,524 B）；只在「最新一条」上做，且按 `task_id + updated_at + subtask_closed` 做键，数据没变不重复打。同 [backend-gaps-tasks.md](backend-gaps-tasks.md) §1 |
| Agent 状态 | `GET /api/bigscreen/snapshot` 的 `agents[]` | `consumers` / `queue_depth` / `reply_depth` 是 RabbitMQ 现值；`broker_reachable=false` 时这些是 `null`，前端显示 `-` 并明确写「读不到 ≠ 0」 |
| Agent 处理速度 | 同上：`avg_ms` / `done_n` / `late_n` / `blocked_n` + 顶层 `e2e_avg_ms` | 见 §2（`avg_ms` 只有 stage 维度）与 §3（`rate_per_min` 是内存近 60s 计数） |
| 台账总量 | `GET /api/totals`（权威），兜底 `snapshot.totals` | `/api/totals` 实测 9 键、snapshot 只带 7 键；前端 `Totals` 类型原先只声明 5 键，本轮补齐为可选键，见 §5 |
| 巡检调度 | `GET /api/inspections` | 「下次触发」由前端在 `enabled && next_run_at` 里取最早的一条，见 §6 |
| 需要注意 | `totals.dlq` + `stats.subtasks(status=blocked)` + `stats.plans(degraded)` + `snapshot` 的 broker / 队列积压 + 巡检 `last_error` | 队列积压设了阈值（指令 10 条 / 回程 5 条）才升级为「需要注意」，个位数积压只在 Agent 便签上画徽标，见 §4 |

---

## 1. 编排层没有「agent 运行态」的一等接口 — **P1**

**现状**：能一次性说清「12 个 agent 谁在跑、积压多少、平均多慢」的只有
`GET /api/bigscreen/snapshot`。它是 **3D 大屏的 wire 契约**（`bigscreen_hub.agent_rows()`），
键集为画面服务：`totals` 里 `cases` 与 `subtasks` 同值双出（老前端遗留），
`agents[]` 里带着 `lane` / `label` / `last_decision` 这些画面字段。`client.ts` 里
原本也没有它的封装，本轮前端自己补了 `api.bigscreenSnapshot()` + `BigscreenSnapshot` 类型。

**为什么算缺口**：工作台是长期页面，把 UI 绑在大屏 wire 契约上，等于把「大屏改版」
和「工作台坏掉」耦合在一起。`/api/agents/contracts` 补不上这个洞——实测它是**纯 schema 契约**，
没有任何 status / rate / latency / consumers 字段。

**建议**：给编排层一个稳定的 `GET /api/agent-status`（或把同一份聚合挂到 `/api/stats` 里），
字段就用 `agents[]` 那几项运行态：`mode_key / status / consumers / queue_depth / unacked /
reply_depth / avg_ms / done_n / late_n / blocked_n / rate_per_min`，
并写清每个字段的口径与「null 表示读不到」。

---

## 2. 耗时统计只有 stage 维度，说不清「哪个 mode 慢」 — **P1**

**现状**：`snapshot.agents[].avg_ms` / `done_n` / `late_n` / `blocked_n` 来自
`select stage, status, count(*), avg(latency_ms) from stage_runs group by 1,2`——
**group by 里没有 `mode`**。同一个 stage 下的多个 mode 只能共用一份数字。

**实测**（本机 2026-12-03）：12 个 mode 的 `avg_ms` 只有 **8 个不同取值**，正好等于 8 个 stage：
`reviewer.gate1 / gate2 / gate3` 都是 `751.92 / done 583`，`regression.check / bisect`
都是 `621.14 / done 298`，`reproduction.verify / evidence` 都是 `1078.69 / done 229`。
界面上就是 3 组重复行，用户会以为「三个闸门一样快」。

**建议**：`/api/stats.stages` 与 snapshot 的聚合都补上 `mode` 维度
（`group by stage, mode, status`）。`stage_runs` 表本来就有 `mode` 列，改一句 SQL 的事。
补上之前，前端只能按 mode 逐行显示同一份数字，并在脚注里写明「同 stage 的多个 mode 共用一份」。

---

## 3. `rate_per_min` 是进程内存里的近 60 秒计数 — **P2（口径）**

**现状**：`_rate_per_min()` 数的是 `RATE_WINDOW_S = 60` 秒窗口内该 mode 的**派发**次数，
既不是吞吐（不含完成），也不跨进程：编排层重启即清零，页面刷新时也可能正好跨过窗口边界，
看到 4 → 0 的跳变。`/metrics` 侧只有 `ci_dispatch_wait_seconds_avg|max|count`
（排队等待，非处理耗时），**没有标准 histogram**，前端没法自己算分位数。

**前端做法**：便签上不在主视觉放 `rate_per_min`，只放进每行的 tooltip 并写「近 60 秒派发 N」；
主数用 `avg_ms`（PG 聚合，持久口径）与 `done_n`。

**建议**：要么给 `stage_runs` 一个 `p50 / p95` 的按 stage(+mode) 聚合，
要么在 snapshot 里把速率改成「近 5 分钟完成数 / 分钟」这类可解释的窗口，并标注数据源是内存还是库。

---

## 4. 两个 DLQ 数字口径不同，同页并排会误导 — **P2（口径）**

**实测**（本机 2026-12-03）：

- `snapshot.agents[].dlq_total` **全部是 0**；它读的是进程内计数器 `ci_dlq_total`
  （`_counter()` 取不到就是 0），而 `dispatch.py:724` 只在当前进程真的把消息打进死信时才 +1；
- 同一时刻 `GET /api/totals` 的 `dlq` = **3141**（`select count(*) from dlq`，PG 台账累计）；
- broker 侧 `q.dlq` 的 `peek` 又是 `total=0`（消息早被消费/清理，与台账不是一回事）。

于是同一页可能出现「agent DLQ 0」「DLQ 待处理 3141」两个数，谁都没说错，但放在一起就是坑。

**前端做法**：「需要注意」便签只用台账口径（`totals.dlq`），agent 状态便签**不显示**
`dlq_total`。

**建议**：snapshot 里把它改名或拆成 `dlq_since_start` / `dlq_ledger`，
或者直接按 stage 从 `dlq` 表聚合一份（这才是「哪个阶段在往死信里扔」的答案）。

---

## 5. `/api/totals` 的键集没写进契约文档 — **P3**

**实测**（本机 2026-12-03）：`GET /api/totals` 实际返回 **9 个键**：
`cases 1347 / subtasks 1347 / tasks 733 / stage_runs 4809 / plans 1322 / evidence 10508 /
dlq 3142 / e2e_avg_ms 22051 / e2e_n 775`；而 `docs/bigscreen-api.md` 只列了
`subtasks(以 cases 之名) / stage_runs / plans / evidence / dlq` 5 个。
前端 `Totals` 类型原先也只声明那 5 个，于是 `tasks` 与 `e2e_*` 明明一直在发，类型上却读不到——
本轮已把这四个补成可选键（`cases? / tasks? / e2e_avg_ms? / e2e_n?`），
台账总量便签因此可以直接用 `/api/totals`（权威、键最全），snapshot 只当兜底。

**还差的**：把这些键写进契约文档，并说明 `cases ≡ subtasks` 是大屏遗留、新代码勿用；
`e2e_avg_ms` 的口径（`status in ('closed','closed_rejected')` 的 `updated_at - created_at`）
也该写下来——它包含排队等待，不是「agent 处理耗时」，界面上必须叫「全链路平均」。

---

## 6. 巡检缺「最近一次将触发的是哪条」的全局视图 — **P3**

**现状**：`GET /api/inspections` 每条计划带 `next_run_at`，但没有排序字段或聚合口；
`once` / `at` 类计划跑完 `next_run_at` 为 `null`，和「没排上」混在一起。
前端只能在 `enabled && next_run_at` 的集合里自己取最早的一条。

**建议**：`GET /api/inspections` 顶层加 `next_fire: { plan_id, at }`（以及
`scheduler_enabled` 已有，够用），顺带把「上次失败」的 `last_error` 汇总一条，
省得前端为了一张便签把整个列表扫一遍——这个成本不高，属于顺手。

---

## 补上之后前端会怎么改

| 补什么 | 前端立刻能做的 |
| --- | --- |
| task 级阶段摘要（tasks 文档 §1） | 进展便签不再打 `taskDetail`，台账行与便签共用同一份阶段数据 |
| `group by stage, mode` | 处理速度便签按 mode 出真实差异，脚注那句「同 stage 共用一份」删掉 |
| `GET /api/agent-status` | 换掉 `api.bigscreenSnapshot()` 的调用点，工作台不再跟大屏 wire 契约耦合 |
| DLQ 拆口径 | agent 便签可以恢复显示 per-stage DLQ，且和「需要注意」的数一致 |
| `snapshot.progress` 给真值 | Agent 状态行能显示「在处理第几步 / 共几步」，而不是只有 `processing` |
