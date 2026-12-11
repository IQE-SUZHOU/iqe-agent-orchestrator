# test_l3_negative_e2e.py — L3 端到端负向五场景（doc 16 §5.2 L3 层）

真 PG（本机 dev infra 容器）+ 真 RabbitMQ + 真 agent 进程 + 可杀可重启的编排层进程。
全部结论为 2026-12-11 在 `feature/zx_review-pauses`（wire v4）上的**实测行为**，不是理想化断言。

## 运行方式

```bash
../.venv/bin/python -m pytest tests/integration/test_l3_negative_e2e.py -m integration -v
```

前置：本机 dev infra 容器（`scripts/dev_infra.sh start`，端口映射由 fixture 自动探测）。
fixture 细节见 `_l3l4_helpers.md`。

## 五场景实测结论

| 场景 | 注入手法 | 实测结论 |
|---|---|---|
| L3-1 kill -9 在飞 | e1（reproduction:evidence）dispatched 后立刻 SIGKILL 编排层，重启 RESUME_ON_START=true | **通过**：A3 启动扫描续跑；同幂等键重发被 A1 缓存吸收（e1 attempt 仍 1、终态 done）；t1/g1 崩溃前完成的步不重跑；g1 输出（路由 decision）原样保留；幂等键无重行、无卡 dispatched 死账。任务 closed |
| L3-2 多副本单飞 | 起第二个编排层（:8081），同 PG/MQ | **确认「多副本会坏」**：13 条回程/死信队列挂双消费者；回执被错误一方消费 → 原副本超时重试（新幂等键）；`ci_late_or_duplicate_results_total` 增量 ≥1 或账面出现 late/timeout 行。重试最终把任务收敛到终态（故障被掩盖但留下账面痕迹）。守卫底线成立：幂等键无重行。多副本本身仍靠 `replicas: 1 + Recreate` 声明性守卫，代码不修 |
| L3-3 真 MQ 迟到结果 | evidence agent 换 timeout 夹具（睡 75s > e1 的 60s 超时），STAGE_MAX_ATTEMPTS=1 | **通过**：超时判 blocked 后，迟到回执被 `dispatch._handle_result` 记 late 台账（stage_runs 行 status=late，output 留档）、计数器 +1、不进 DLQ、不复活 attempt；任务保持 blocked。现行语义 =「台账留痕 + 丢弃」，无 DLQ |
| L3-4 暂停期间 replay 误点 | g1 waiting_review 时 POST replay | **通过**：from_checkpoint 模式对暂停中任务 409（须先裁决）；new_gen 200 换代，旧 gen 暂停落 done + `abandoned_by_replay`（actor=system）；新 gen 跑到终态（default 观察行无 mock_scenario → needs_info 回炉 2 轮后 closed_rejected）；作废暂停再裁决 409 |
| L3-5 长 waiting 后关开关 | waiting 中重启，`REVIEW_PAUSES_ENABLED=false` + `RESUME_ON_START=true` | **通过（R1 语义）**：waiting_review 被 `_SCAN_EXCLUDE` 排除，启动扫描不自动续跑；存量 waiting 暂停原样保留；人工放行照常生效（重入守卫不受开关影响，decision 不被静默丢弃） |

## 已知边界（非缺陷但要知道）

- v1.5 扫描走 Jenkins REST 后，观察行不再携带 `mock_scenario`（REST 路径没有注入口），
  scan 派生任务的下游夹具一律走 agent 进程的 `MOCK_SCENARIO` env（fixture 把 evidence
  agent 钉在 default；L3-3 用 `Stack.restart_agent` 临时换 timeout）。工作流手动触发
  （`/api/workflows/{key}/run`）同理——default 场景下 triage 置信不足，gate1 走
  needs_info 回炉 2 轮后 closed_rejected；只有 scan 路径（log_excerpt 进 triage 上下文）
  才能让 gate1 approve 走 external 分支。
- 旧 `test_e2e_monitor_scenarios.py` 的 trigger_scan 未适配 v1.5 的 pipelines 必填
  （与本任务无关，属 develop 合并后的存量漂移）。
