# playbook.py — 旁路文档（Monitor scan/watch 的观测与窗口语义）

## lookback 窗口过滤契约（2026-12-11 手动 run 空观测回归后钉死）

`_fetch_jenkins_builds` 拉到 builds 后按 lookback 过滤，三条行为契约
（回归用例见 `agents/tests/test_monitor_watch.py` 的 lookback 节）：

1. **窗口内构建保留**（升级建 task 的前提）。
2. **滑出窗口的构建丢弃** —— 这是刻意语义不是 bug：固定的一次性失败构建
   （如 demo job 只有一条 FAILURE）必然在 24h 后老化出窗，之后每次手动 run
   都是 `observed=0 / tasks_created=0`。预防不在 monitor 改窗口语义，而在
   ScansPage 的空观测告警 + 7d 档位（2026-12-11 加）。
3. **无时间戳 / 时间戳解析失败的行保留**：`_row_epoch` 解析失败回 None
   （不再回 0.0——0.0 < cutoff 会把行当 1970 年老构建静默蒸发）；
   `_iso_ms` 对非数值 timestamp 回 None 而不是抛 TypeError（此前一行坏数据
   会毒死整轮拉取）。

## 根因现场存档（2026-12-11 生产实测）

`iqe_failbuild_demo_internal` 只有 build #1（FAILURE，2026-12-10 07:31 UTC）。
24h 窗口在 2026-12-11 07:31 UTC 滑过它：07:03 的 scan observed=1（建 task），
08:08 起 4 次手动 run 全部 observed=0（不建 task）——用户视角「点了 Run manually，
Checkpoints 页不弹新任务链路」。观测窗口语义没问题，问题在空结果被静默成功。
