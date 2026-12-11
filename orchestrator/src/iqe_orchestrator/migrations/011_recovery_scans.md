# 011_recovery_scans — 启动恢复扫描审计表

## 背景

恢复成功率（doc 16 §5.3 第 3 指标）原先取进程内计数器
`tasks_resume_scanned_total` / `tasks_resume_resumed_total`：`resume_incomplete`
每进程只在启动时跑一次，重启即归零，且**历史每次启动扫描的记录全部丢失**——
恰好重启最频繁（崩溃恢复、部署）的时候这指标最该留痕。

## 表结构（recovery_scans）

| 列 | 语义 |
|---|---|
| `id` | 行号，按插入序即扫描时间序 |
| `scanned` | 本次启动扫描遍历的任务数（排除 `_SCAN_EXCLUDE` 终态） |
| `resumed` | 成功从 checkpoint 续跑的任务数 |
| `recovery_failed` | 续跑前置校验失败（no_checkpoint / nodes_version_mismatch）转 `recovery_failed` 态的任务数 |
| `skipped_busy` | 内存里已有在飞 worker 跳过的任务数（重启后通常 0） |
| `created_at` | 扫描完成落库时间 |

一行 = 一次进程启动扫描。成功率的分母/分子是全表 SUM，不是单行。

## 读方

- `db.recovery_scan_totals()`：SUM 聚合，`GET /api/review-pauses/stats` 的
  `recovery` 段数据源（取代进程内计数器，响应形状不变）。
- Prometheus 计数器保留，仅作运行时观测，不再参与该指标。

## 写方

- `graph.resume_incomplete()` 扫描结束时落一行（`db.record_recovery_scan`）。
  编排层单实例 + 每进程一次，无并发写路径。
