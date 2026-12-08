# reporting · ⑨ 结案报告 / 日报

> **一句话职责**：**不做推理，只做汇总**——把库里已有的 stages / evidence / 结论拼成一份人愿意读的 Markdown，并交出"哪些结论值得写进知识库"的清单。
>
> 它是唯一"零业务判断"的 Agent：所有数字都来自 Postgres，所有结论都是上游写的。**报告不好看，说明上游的数据不全**，不说明这个 Agent 有问题。

## 1. 位置与路由

| 项 | 值 |
|---|---|
| modes | `case`（阶段 9，单个 Case 结案）/ `daily`（日报） |
| 命令 subject | `ci.cmd.reporting.case` / `.daily` |
| 队列 / 绑定 | `q.agent.reporting` ← `ci.cmd.reporting.#` |
| 结果 subject | `ci.result.reporting` |
| step id | `p1`（计划末尾）/ `daily1`（`POST /api/report/daily` 触发，不在计划里） |
| Agent 账号 | `ci_agent_reporting`：configure/read 只有 `q.agent.reporting`，write 只有 `ci.result` |
| demo 队列 | `q.demo.reporting`（auto_delete，DLX=`ci.dlx`）← `ci.cmd.reporting.#` |
| 生产入口 | `agents/src/iqe_agents/reporting/main.py` |
| 剧本 | `agents/src/iqe_agents/reporting/playbook.py` 的 `handler(ctx)` |

两个 mode 的触发方式不同：

- `case` 是**计划的一步**（`external_ok.yaml` 末尾的 `p1`），跑完就结案；
- `daily` 是**旁路任务**，由 `orchestrator/reporting.py:trigger_daily()` 直接发命令，走同一条 `ci.cmd` 通道。

## 2. 输入契约（`payload.input`）

| mode | 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|---|
| `case` | `case_id` | string | 是 | 缺了 `Blocked(schema_invalid)`；库里没有这个 Case 也 `Blocked` |
| `daily` | `day` | string | | `YYYY-MM-DD`，缺省取 `today_str()` |

契约里 `case` 的 `required` 是空数组，但 handler 强制要求 `case_id`——**以 handler 为准**。

## 3. 输出契约（`payload.output`）

两个 mode 同形，5 个字段全必填（`daily` 的 `case_id` 为 `null`）：

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string \| null | `case` 模式回显；`daily` 为 `null` |
| `day` | string | 报告归属日（`case` 取 Case 创建日） |
| `report_md` | string | 完整 Markdown（截断到 20000 字） |
| `metrics` | object | 机器可读的指标快照，UI 图表与日报表格都吃这个 |
| `kb_writes` | object[] | 待写入知识库的条目（`daily` 为空数组） |

`kb_writes` 的每一项是 `{kind, component, signature, summary, case_id}`，`kind` 四类：

| kind | 触发条件 | 内容 |
|---|---|---|
| `failure` | triage 给了非 `unknown` 的 rca | rca / path / 置信度 / 首条分诊要点 |
| `fix` | `remediation.fixed=true` | change_type → target：diff 摘要 |
| `guilty_patch` | bisect 出了 commit | commit（pr / author）：rationale |
| `best_practice` | gate2 或 gate3 `approve` | 该路径通过了闸门复核 |

**写权分工**：Agent 只把条目放进结果的 `kb_writes`，**由编排层落到 `kb_entries` 表**。Agent 不直写知识库，也不决定去重。

## 4. 判定规则（Mock 口径，确定性）

### 4.1 `case`：读四张表，拼六段

1. **取数**（全部来自 DB，无外部调用）：
   `get_case` → `trace(case_id)`（阶段执行记录）→ `evidence(case_id)` → `stage_outputs(case_id)`（按 stage→mode 归并，同 mode 取最新一次）。
2. **定 `path`**：优先取 gate1 的 `decision`（必须是 `internal`/`external`），否则回落 triage 的 `path`，再否则 `unknown`。
3. **拼正文**：
   `## 结论摘要`（状态/签名/根因/分流/修复/复现/回归/工单，一行一条）→
   `## 阶段执行`（表格：阶段 / 状态 / 用时 / 尝试）→
   `## 证据链`（最多 20 条，正文压成一行）→
   `## 未解决项`（自动推导，见下）→ `## 分诊要点` → `## 知识库回写`。
4. **`未解决项` 是自动推导的**，五条规则：
   - Case 终态还在 `OPEN_STATUSES` → "需要人工收尾"；
   - `verify.fix_verified is false` → "修复无效，闸门 2 已打回或需人工介入"；
   - 判定回归但 `guilty_patch` 空 → "需人工继续定位"；
   - `ticket_status=linked_duplicate` → "已关联重复工单，未另建单"；
   - 任一闸门 `needs_info`/`rework`/`reject` → 带上该闸门的 `requested_info` 前两条。
5. 落一条 `kind=report_md` 证据（结案报告本身也是证据）。

### 4.2 `daily`：模板渲染 + 自动补块

1. `daily_metrics(day)` 拿当日聚合（`cases_total` / `errors` / `observed_only` / `suppressed` / `scans` / `tat_ms_avg` / `rca_distribution` / `status_distribution` / `plan_source_distribution`）。
2. `list_cases(limit=200)` 后按 `created_at` 过滤当日；**当日没有案例时退回全部案例**（让日报不至于空白）。
3. 用 `fixtures/reporting/template.md` 渲染，可用占位符：
   `{{day}}` `{{metrics}}` `{{rca_table}}` `{{open_cases}}` `{{status_table}}` `{{top_signatures}}` `{{generated_at}}`。
4. **模板没引用的表格会自动追加到末尾**（`终态分布` / `高频签名`）——模板改了不会丢块。
5. 落一条 `kind=report_md`、`meta.day` 的证据。

## 5. 接入自己的实现

这个 Agent 的"真实实现"和 Mock 差别最小：**真实实现就是把 `FakeDB` 换成真 PG**。

```python
# playbook.py 里的替换点
case = await db.get_case(case_id)  # 已经是真 DB 接口，无需改
trace = await db.trace(case_id)
evidence = await db.evidence(case_id)
outputs = await db.stage_outputs(case_id)
```

需要自己动手的地方：

```python
# 1. 报告模板（现在是硬编码的 md，可以把排版移交模板）
template = ctx.fixtures.text("reporting", "case_template.md")
report_md = _render(template, {...})

# 2. 日报模板必须保留 4 个基础块
#    metrics / rca_table / open_cases / day —— 少了 UI 上会缺半边
```

替换边界：

- `report_md` / `metrics` / `kb_writes` 三件套不能少：**正文给人看，metrics 给图表看，kb_writes 给知识库看**；
- `metrics` 必须 JSON 可序列化（剧本里用 `_metrics_jsonable` 兜底把不可序列化的值转成字符串）；
- **不要在 reporting 里补算业务结论**（比如"我猜 rca 是 driver"）——报告只准复述；
- `open_cases` 与 `status_distribution` 的口径要一致（都用 `OPEN_STATUSES`），否则日报的"未闭环数"和图表的"进行中"对不上。

## 6. 跑起来

**先配 MQ（本 demo 不内置地址，没配会打印指引并 rc=2）**

```sh
export AMQP_URL='amqp://<user>:<pass>@<host>:5672/<vhost>'
python demo.py --check     # 只验配置 / 连通 / 权限，不消费不发消息
python demo.py --list      # 只看契约与 mock 步骤，不需要 MQ
```

可换的剧本（`--scenario`）：

| mode | 剧本 | 看什么 |
|---|---|---|
| daily | `default` | 12 个 case 的日报 + metrics |
| daily | `empty_day` | 零案件，kb_writes 为空 |
| daily | `with_regression` | 回归变多，通过率下降 |
| case | `default` | 单案七步链路串成报告 |
| case | `partial_chain` | 链路没走完 → complete=false |


```bash
# 全链路：两个 mode
.venv/bin/python demos/08-reporting/demo.py                    # 默认 case
.venv/bin/python demos/08-reporting/demo.py --mode daily --json

# 指定 case（demo 会在 FakeDB 里按这个 case_id 造一行）
.venv/bin/python demos/08-reporting/demo.py --case-id demo-case-external

# 拆成两个终端
.venv/bin/python demos/08-reporting/demo.py --serve
.venv/bin/python demos/08-reporting/demo.py --send --mode daily
```

实测输出（daily，消费端视角节选）：

```
[15:40:24.083] ① 收消息     rk=ci.cmd.reporting.daily tag=1 redelivered=False 491B
[15:40:24.091] ⑥ 入参       mode=daily 契约通过（case_id=demo-case-reporting）
[15:40:24.091] ⑦ mock       剧本 reporting/daily（scenario=default，3 步）
[15:40:24.095]                 产出：{"report_md": "# Staging-CI 日报 2026-11-30 …", "metrics": {"cases_total": 1, …}, "kb_writes": []}
[15:40:24.097] ⑧ 出参       stage 契约通过（5 个字段，1 条 evidence）
[15:40:24.109] ⑨ 回消息     → ci.result.reporting status=ok 1636B（publisher confirm）
[15:40:24.110] ⑩ ack        tag=1，处理耗时 11ms
[15:40:24.112] 往返         38ms（publish → 消费 → mock → 回消息 → 编排层收到）
    结果: status=ok produced_by=reporting dur=23ms evidence=1 条
```

两种 mode 的产物形态：

```
case : report_md 以 "# Case 结案报告 demo-case-external" 开头，六段齐全；
       但阶段表/证据链为空——demo 只用 FakeDB 造了一行空 Case
 daily: "# Staging-CI 日报 2026-11-30"，概览/根因分布/终态分布表格，“无未闭环案例。”
```

**demo 只验证骨架，不验证内容**：要看真实报告，把 `handler` 换成读写真实 DB 的实现（demo 的 FakeDB
里没有历史 stage_runs / evidence），或直接对线上 Agent 发同一条命令（`q.agent.reporting`）。

## 7. 坑

1. **`case` 模式要求 Case 已经在库里**。离线模式会自动造一条**空** Case，所以报告里全是"未分诊 / 未成单"——这是数据少，不是模板坏。
2. **库里没有这个 Case → `blocked: schema_invalid`**（正文写着 `cases 表里没有 X`）。在线演练请用真实 `case_id`，别用 `demo-case-*`。
3. **日报按 `created_at` 的日期过滤**，跨时区的 Case 可能落到前一天；`day` 只影响聚合口径，不影响 Case 归属。
4. **`list_cases(limit=200)` 是硬上限**。案例量大时日报的"未闭环案例"会被截断，真实实现应改成按 `day + status` 查询，而不是拉全量再过滤。
