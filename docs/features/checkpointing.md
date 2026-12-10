# Checkpointing 崩溃续跑 · 分支交付文档

分支 `feature/zx_checkpointing` · 2026-12-07 交付 · 状态：最小闭环完成，全部环节有真库实证

## 功能一句话

任务干到一半崩溃，已完成的工序一道不重跑；服务重启后自动把积压任务从 checkpoint
断点捡起来续跑；没有可用 checkpoint 的任务标 `recovery_failed` 留给人工，绝不从头瞎跑。
Agent 侧对重复投递的命令只执行一次、结果缓存重发。开关 `RESUME_ON_START` 默认 false
（R0，不开行为零变化）。

## 组成（三块拼图）

1. **A1 Agent 结果缓存**：`msg_dedup` 加 `result jsonb` 列（迁移 002_result_cache.sql）+
   `remember_result` / `cached_result`；"见重复命令只 ack"的两条路径改为先重发缓存结果
   再 ack；死账（有记录、无结果、无在飞执行）允许同键重执行，重复业务写入由业务幂等
   键吸收。崩溃窗口（Agent 已发结果、编排层落库前崩）的恢复语义由它兜底。
2. **原生续跑**：`AsyncPostgresSaver` + thread=`task_id#gen`；`ainvoke(None, 同 thread)`
   从 checkpoint 断点继续，已完成节点零重跑（节点内部副作用靠幂等键吸收）。
3. **A3 启动恢复扫描 `resume_incomplete()`**：扫非终态 task → 有 checkpoint 的续跑
   （复用 `_run(resume=True)`，终态落库不绕过）/ 无 checkpoint 或版本不匹配标
   `recovery_failed` / 在跑跳过；workers 字典保证同一 `task#gen` 单飞；
   `waiting_external` 排除在扫描外（设计内等待，重启不重发外部工单）。

## 测试结果

| 层 | 结果 |
|---|---|
| A1 单测（`agents/tests/test_runtime_dedup_replay.py`，7 条） | RED 5 failed → GREEN 7/7；全量 560 passed |
| A3 单测（`orchestrator/tests/test_resume_on_start.py`，C1/C3/R0，4 条） | RED 4 failed → GREEN 4/4；全量 564 passed |
| D1 真 MQ+PG 演示（命令行五场景） | 7/7 PASS rc=0（缓存重发、死账重执行；U9 时序冲突真库实锤） |
| D1-UI 全栈演示（/ops 页同键两遍注入） | 第二遍 dedup_replay 不重执行；落库 4 行不翻倍；U10 实锤 |
| D2 真 PG 崩溃续跑演示 | RED 5/11 → GREEN 11/11（手工救一条，续跑恰补剩余工序、台账不翻倍） |
| D3 真 PG 批量恢复演示（A3 全链路） | RED 8/14 → GREEN 14/14（扫 3 救 2 标 1，断点不同各救各的） |

证据归档 `.run/demo-d1-dump/`、`.run/demo-d1-ui-dump/`、`.run/demo-d2-dump/`、
`.run/demo-d3-dump/`（本地工作区）。

## API / 使用说明

- 本特性**不新增 HTTP 端点**；唯一新旋钮 `RESUME_ON_START`（默认 false，
  config 在 import 时读一次，改后需重启进程生效）。
- 开启自动恢复：编排层部署时设 `RESUME_ON_START=true` → 进程启动时自动扫描非终态
  task 并按上述三分流处理。
- Agent 侧：迁移 `002_result_cache.sql`（`msg_dedup` 增 `result` 列）；缓存重发对调用方
  透明，无需开关。
- `recovery_failed` 的处理：人工检查后用现有 replay 以新 gen 重跑；终态 task 不参与
  启动恢复。
- 上线顺序建议（设计稿 §11）：先验证 Agent 缓存 result 与业务 writer 幂等，再开自动恢复。

## 设计要点

- checkpoint 位于图节点边界，不能保存在 Agent 内部某个 LLM/工具调用之间；崩溃发生在
  命令已投递、step checkpoint 未落时，恢复按原 attempt 原幂等键重入，Agent 重发缓存结果。
- at-least-once 语义：命令与事件都可能重复；业务写入按
  `(task_id, gen, step_id, attempt)` 或等价确定性键幂等防重；不承诺外部副作用
  exactly-once。
- 版本钉版：恢复前检查 nodes_version / 契约兼容性，不匹配 → `recovery_failed`，
  不自动回退到另一套语义继续执行。
- `recovery_failed` 是恢复失败，不是业务 blocked；只标一次，不自动反复恢复。

## 边界与待办（合入 develop 前必读）

- U9（编排层重投把台账 done 行重置回 dispatched，Agent 兜底只查 done → 迁移前旧数据
  重执行）与 U10（编排层 pending 纯内存重启清空 → 重发结果标 late 丢弃）均已真库实锤，
  待与 develop 对齐后修。
- 通用业务幂等 A2 未做（replay 新 attempt 路径会重复业务记录）。
- C3 的版本不兼容分支已实现未单测；启动扫描 limit=500 无分页；
  `waiting_external` 排除属规格偏差待对齐。
- 演示为模拟崩溃 ≠ 真 kill -9；未演 app 真重启（扫描由脚本直调，lifespan 钩子靠
  R0 单测与代码审查覆盖）。
- 合入前按设计稿 §16 对齐清单（U1–U10）与 develop 团队逐条确认。

## 相关文件

代码：`agents/src/iqe_agents/common/{db.py, config.py}`（A1）、Agent 侧
`migrations/002_result_cache.sql`、`orchestrator/src/iqe_orchestrator/{graph.py,
common/db.py, common/config.py}`（A3）、`orchestrator/tests/test_resume_on_start.py`、
`agents/tests/test_runtime_dedup_replay.py`、
`scripts/demo_d1_dedup_replay.py / demo_d2_checkpoint_resume.py / demo_d3_batch_recovery.py`。

模块级详细语义见各文件旁路 `.md`（当前交付口径为本地工作区维护、未随分支入库）。
