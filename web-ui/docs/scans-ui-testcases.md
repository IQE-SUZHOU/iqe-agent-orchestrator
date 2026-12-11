# scans-ui-testcases.md — 巡检页 / 手动 run 手工验收用例

> 背景：2026-12-11 根因排查——「点了 Run manually，Checkpoints 页不弹新任务链路」。
> 根因：固定失败构建滑出 24h lookback 窗口 → Monitor observed=0 → 不建 task，
> 前端却静默报成功。修复：空观测告警 + 7d 档位 + monitor 坏时间戳保留
> （自动化回归见 `agents/tests/test_monitor_watch.py` lookback 节）。

## TC-S1：空观测必须告警（根因回归，核心）

前置：目标 pipeline 在所选 Lookback 窗口内**没有**构建（如 demo job 只有一条
2 天前的失败构建，Lookback 选 24h）。

步骤：巡检页 → One-off inspection → 选 pipeline（如 iqe_failbuild_demo_internal）→
Lookback 保持 24h → Run manually。

预期：
- 按钮转圈结束（扫描 POST 返回）后弹出 **warning**（黄色），文案含
  「窗口内没有观测到任何构建，本轮不会建新任务」与两个动作提示（调大 7d / 确认新失败构建）；
- **不得**出现绿色成功提示；
- 巡检台账该轮行为 done · Observed 0。

## TC-S2：调大窗口后能观测并建任务（恢复路径）

前置：同 TC-S1 的 pipeline（唯一失败构建在窗口外）。

步骤：Lookback 切到 **7d**（新档位，24h 右侧）→ Run manually。

预期：
- 提示为绿色成功（Observed ≥ 1）；
- 新 task 建立；切到 Checkpoints & pauses 页，任务下拉出现新 task（链路 id 为
  task_<今天时间戳>_…），自动选中最新的它（auto 开着且无更老的非终态任务时）；
- 若该任务命中声明式岗哨（reporting:subtask），「Awaiting review」出现待裁决卡片。

## TC-S3：正常路径不回归

前置：窗口内有失败构建（刚触发的 demo 构建）。

步骤：Lookback 24h → Run manually。

预期：绿色成功提示（Observed 1 · Tasks created 1），无 warning。

## TC-S4：计划表单共用 7d 档位

步骤：新建/编辑巡检计划，Lookback 行。

预期：档位 chips 为 15m / 1h / 6h / 24h / 7d，选 7d 可保存并在执行台账可见。

## TC-S5：坏时间戳不蒸发（后端配合，接口层）

前置：job api/json 里某 build 的 timestamp 非数值（或缺失）。

预期：Monitor 观测不因该行报错中断；该 build 仍出现在 observations
（自动化用例：`test_lookback_unparseable_started_at_kept`）。

## 根因复现剧本（修复前操作序列，留档）

1. demo job 只有一条 2026-12-10 07:31 UTC 的 FAILURE 构建。
2. 12-11 15:03（北京）前：手动 run → Observed 1 → task 建立 → Checkpoints 页有链路。
3. 12-11 15:31（北京）后：24h 窗口滑过构建时间 → 手动 run → Observed 0 ·
   Tasks created 0 · **绿色成功提示** → Checkpoints 页永远等不到新任务
   （下拉里最新仍是 07:03 的旧 task）——即用户每日复现的现象。
