# Review Pauses 定点评审暂停 · 分支交付文档

分支 `feature/zx_review-pauses` · 2026-12-08 · 状态：原型完成，用户亲自验收通过

## 功能一句话

给流水线任意任务的任意工序下"检查岗"：Agent 干完该步、业务落账前任务暂停
（`waiting_review`），人工查看 Agent 原输出后 confirm 放行或 override 改判
（人工只换 output，路由仍由系统计算），放行后同 gen 断点续跑、已完成步骤零重跑。
暂停现场在 LangGraph 原生 checkpoint，服务重启不丢，启动恢复扫描绝不把等人审的任务
当崩溃任务续跑。开关 `REVIEW_PAUSES_ENABLED` 默认 false（R0，不开行为零变化）。

## 测试结果（用户亲自执行验收）

| 层 | 结果 |
|---|---|
| 新增单测 | 16 条全部先 RED 后 GREEN（R0×2 + RP×6 + API×5 + 终审修复×3） |
| 全量回归 | `make test` 652 passed / 49 deselected（636 基线 + 16）零回归 |
| D4 真 PG 演示（暂停 → confirm/override → 放行） | GREEN 15/15 rc=0；RED 对照（--no-pause）4/15 rc=1 |
| D5 真 PG 演示（暂停期间服务重启） | GREEN 10/10 rc=0；RED 对照（--no-resume）5/9 rc=1 |
| 终审（fresh-context 评审） | Important×2 修复：resuming 死局幂等重投、关开关不丢存量 decision |

证据：单测 `orchestrator/tests/test_review_pauses.py`；演示
`scripts/demo_d4_review_pause.py`、`scripts/demo_d5_pause_restart.py`
（专用库 ci_triage_d4 / ci_triage_d5 + DSN 护栏，共享台账零接触）。

## API（5 端点）

| 端点 | 成功 | 失败 |
|---|---|---|
| `POST /api/review-breakpoints` `{task_id, step_id}` | 201 | task 不存在 404；终态（含 blocked）/暂停中等状态（NON_ADVANCING_STATUSES 词表）409；step 不在 `progress.plan_steps` 422；step 已 completed 409 |
| `GET /api/review-breakpoints?task_id=` | 200 `{items}` | — |
| `DELETE /api/review-breakpoints/{task_id}/{step_id}` | 200 | 不存在 404 |
| `GET /api/review-pauses?status=&limit=` | 200 `{items}`（含 agent_output 原输出；limit 夹取 [1,500]） | — |
| `POST /api/review-pauses/{pause_id}/resume` `{action, output?, actor, reason?}` | 202 `{status:"resuming"}`；resuming 残留且任务已终态/已换代 → 202 `{status:"done"}`（F4 收敛） | pause 不存在 404；action/actor 非法、reject 带 output、override 过不了 mode 契约 422；非 waiting / task 非 waiting_review（同 gen 推进中）/ claim 竞态 / worker busy 409 |

`action` 三态：`confirm` 按原输出续跑；`override` 用 output 覆盖并重算路由；**`reject`（12-09 增补）**
人工废弃任务——不写业务产物、不推进路由，任务转终态 `blocked`
（`blocked_reason=human rejected: <reason>`），pause 落 done、decision 完整审计；
reject 后不可再 resume（409），可人工 replay 重开新 gen。

- `pause_id` 形如 `{task_id}#{gen}:{step_id}:{attempt}`，URL 路径里 `#` 必须 percent-encode 为 `%23`。
- resume 顺序：校验 → `claim_pause` 原子抢锁（waiting→resuming，decision 落库不可变）
  → `engine.resume_review` → 202。202 只表示决定已持久化，执行进度走现有 task API。
- resuming 残留态：同 decision 重复 resume 幂等重投（202）；不同 decision 或 worker busy 409。
  **残留收敛（2026-12-11 F4）**：claim 后任务已换代（pause.gen ≠ 任务当前 gen）或已终态时，
  同 decision 重试直接收尾回 202 `{status:"done"}`（decision 原样保留可审计），不再 409 卡死；
  任务同 gen 且推进中仍 409。replay 作废链路（abandoned_by_replay）claim→finish 间崩溃的
  残留行由下次 replay(new_gen) 补收尾，不改 decision。
- override output 直接 `jsonschema.validate` + `validate_stage_contract` 硬校验
  （`TaskEngine._check_output` 是软校验，不当门口）；422 的校验错误是唯一纠错线索。

## UI 回看（2026-12-10 增补）

断点一次性命中即拆后，链上不再有虚线、终态任务停在「待复核」tab 又永远为空——
用户回看时看不出哪里停过。对策（数据源都是持久化的暂停台账，前端零后端改动）：

- 链上历史章：入边上深灰「×N」章标记曾在此暂停（台账 `done` 行按 step 聚合），
  悬停看最近一次的暂停时间与复核动作；断点蓝虚线 / 等待橙章优先。
- 台账历史可达：「全部」tab 只显示当前任务的记录（数据源 = A5 by-task 端点全量
  回放，台账再大也不丢行——2026-12-10 修复，此前走全局最新 200 行客户端过滤，
  台账超 200 行时老任务记录整段跌出窗口）；任务进终态
  （`blocked` / `closed` / `closed_rejected`）自动切「全部」；「待复核」保持全局收件箱口径。
- 任务下拉「暂停×N」徽标：`GET /api/review-pauses/counts`（编号 66）按 task 聚合，
  有台账的任务一眼可辨；自动跟随改粘性——正看着的任务不进终态不换选
  （waiting_review 任务出现时优先切换；手动选择仍关闭自动）。
- 用例：`web-ui/docs/checkpoints-ui-testcases.md` TC7 / TC8；
  台账留存守卫 `orchestrator/tests/test_pause_record_retention.py`（R1–R10 + C1/C2）。

## 使用说明（curl 三步）

前提：`REVIEW_PAUSES_ENABLED=true`（config 在 import 时读一次，改后需重启进程）；
迁移 008 由编排层启动时自动应用（`db.init_schema` 按文件名顺序幂等执行 migrations/*.sql）。

```bash
# 1. 给运行中任务的某一步下断点（step 须在 progress.plan_steps 且未 completed；
#    任务已暂停/终态时 409——需要预设或多断点）
curl -s -X POST http://127.0.0.1:8080/api/review-breakpoints \
  -H 'Content-Type: application/json' \
  -d '{"task_id":"<task_id>","step_id":"g1"}'

# 2. 任务跑到该步停成 waiting_review；查暂停列表拿原输出与 pause_id
curl -s "http://127.0.0.1:8080/api/review-pauses?status=waiting"

# 3a. confirm 放行（pause_id 的 # 必须 %23 编码）
curl -s -X POST "http://127.0.0.1:8080/api/review-pauses/<task_id>%231:g1:1/resume" \
  -H 'Content-Type: application/json' \
  -d '{"action":"confirm","actor":"reviewer-a","reason":"evidence checked"}'

# 3b. 或 override 改判（output 必须通过该 mode 的 output schema，否则 422）
curl -s -X POST "http://127.0.0.1:8080/api/review-pauses/<task_id>%231:g1:1/resume" \
  -H 'Content-Type: application/json' \
  -d '{"action":"override","output":{"verdict":"rework"},"actor":"reviewer-a","reason":"insufficient evidence"}'
```

注意：

- replay ≠ resume：`waiting_review` 下误点 replay 会放弃已保存的 Agent 输出，
  且 replay 以新 attempt 重执行全部步骤（新幂等键），业务记录会重复。
- 前端零改动：`waiting_review` 是新业务状态，现有前端对未知状态原样展示不报错。
- demo 脚本每步打印等价 curl（引擎级演示，HTTP 层语义由 API 单测覆盖）。

## 设计要点

- LangGraph 原生 `interrupt()` / `Command(resume)`（langgraph 1.2.24）：暂停点在
  `_step` ok 之后、`_store_artifacts` 业务写入之前；`ainvoke` 遇 interrupt 立即返回
  （带 `__interrupt__` 键），并发信号量自然释放（"存进度下班"）。
- 暂停现场全在原生 checkpoint（thread = `task_id#gen`）；两张表只做断点配置
  （幂等 upsert）、业务索引/审计（agent_output 原输出 + decision 不可变）、并发仲裁
  （claim 条件更新）。
- 重入守卫：断点存在 OR 暂停记录 waiting/resuming → 中断节点重执行时仍接收 decision
  （断点已删也不丢，LangGraph 会丢弃无人接收的 resume 值）；done 重入复用已落库
  decision（业务落库后、checkpoint 前崩溃也安全）。
- 开关只门控新断点命中；存量 waiting/resuming 重入与 done 复用不受开关影响（终审修复）。
- A3 启动恢复扫描 `_SCAN_EXCLUDE` 增加 `waiting_review`：等人审 ≠ 崩溃，扫描后不自动续跑。
  **blocked 细分（2026-12-11 F1）**：`blocked_reason` 以 `graph_crash` 开头的崩溃现场可续跑；
  human rejected 等业务终态跳过且不计 scanned（重放会把人工裁决再执行一遍）。
- worker 单飞：`resume_review` 复用 workers 注册入口，busy → RuntimeError → API 409。
- override 只替换 output，verb/route 仍由 `resolve_verb` + `_route_for` 计算（路由语义不变）。

## 边界与待办（合入 develop 前必读）

- P7 窗口的通用业务幂等 A2 未做：回炉不翻倍目前靠现有 per-task upsert 吸收
  （D4 实证）；replay 新 attempt 路径仍会重复业务记录（U7/U8 对齐项）。
- actor 只是调用方提交的审计标签，无认证（MVP 已接受风险）。
- 演示用 FakeGateway 无真 MQ：真 MQ 下续跑重发由 A1 缓存吸收（D1 已实证），
  D1 + D4/D5 叠加才是完整生产语义。
- Monitor scan 移出 MVP（纯内存无图无 task 行，per-task 断点天然只覆盖图路径）。
- 单测缺口：P1 十二 mode 参数化遍历、P4 非 reviewer mode override 进下游、
  P7 done 重入独立单测。
- 延期 Minor：旧 gen pause 可 claim、断点表缺 created_by、等待数/最老等待时长指标未落地。
- 合入前按设计稿 §16 对齐清单与 develop 团队确认（U8：B2 已由本特性消解，A2 未做）。

## 相关文件

代码：`orchestrator/src/iqe_orchestrator/{graph.py, app.py, common/db.py, common/config.py}`、
`orchestrator/src/iqe_orchestrator/migrations/008_review_pauses.sql`、
`orchestrator/tests/test_review_pauses.py`、`scripts/demo_d4_review_pause.py`、
`scripts/demo_d5_pause_restart.py`、`agents/src/iqe_agents/common/{db.py, config.py}`
（make sync-common 副本，两侧字节一致）。

模块级详细语义（API 完整语义、图内核机制、表结构、测试设计、演示剧本）见各文件旁路
`.md`（app.md / graph.md / 008_review_pauses.md / test_review_pauses.md / demo md），
当前交付口径为本地工作区维护、未随分支入库。
