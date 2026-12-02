# L2 逐个 agent 触发（单独直发）+ 四步输出 + Web UI 可观测

> 本文档由 `agents/src/iqe_agents/tools/l2_direct_send_demo.py` 生成，**每次运行都新**（11 个 agent 随机 `DEMO-*` case_id，`reporting.case` 用最新真实 case `01M8TKTBPZ…`）。下方命令与输出是**一次运行的快照**；重跑生成器即刷新。

约定：每个 agent **单独** L2 直发（`mock-inject-triage`），走真实链路 收 `q.agent.<stage>.<mode>` → 处理 → 发 `q.orch.<stage>.<mode>` → 编排层接收；四步 = ①触发 ②队列 ③agent 日志 ④编排层日志。

## 第 1 个：`monitor.scan`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage monitor --action scan
```
```
sent #1/1  case_id=DEMO-a1c0cf16  routing_key=ci.cmd.monitor.scan

共发 1 条 → q.agent.monitor.scan
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.monitor.scan|q.orch.monitor.scan'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.monitor.scan` + 发 `q.orch.monitor.scan`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).monitor.scan'"
```
```
q.agent.monitor.scan	0	0	1
q.orch.monitor.scan	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-monitor-scan.log | tail -1"
```
```
{"ts": "2026-12-02T05:35:48.661Z", "level": "INFO", "svc": "agent-monitor-scan", "event": "result_published", "stage": "monitor", "mode": "scan", "case_id": "DEMO-a1c0cf16", "key": "DEMO-a1c0cf16:mscan:1", "status": "ok", "dur_ms": 449}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'monitor' | tail -1"
```
```
{"ts": "2026-12-02T05:35:48.668Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "monitor", "case_id": "DEMO-a1c0cf16", "key": "DEMO-a1c0cf16:mscan:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="monitor",status="ok"}` +1（按 stage 聚合，`monitor` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `monitor.scan` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 2 个：`triage.classify`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify
```
```
sent #1/1  case_id=DEMO-67380994  routing_key=ci.cmd.triage.classify

共发 1 条 → q.agent.triage.classify
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.triage.classify|q.orch.triage.classify'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.triage.classify` + 发 `q.orch.triage.classify`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).triage.classify'"
```
```
q.orch.triage.classify	0	0	1
q.agent.triage.classify	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-triage-classify.log | tail -1"
```
```
{"ts": "2026-12-02T05:35:50.436Z", "level": "INFO", "svc": "agent-triage-classify", "event": "result_published", "stage": "triage", "mode": "classify", "case_id": "DEMO-67380994", "key": "DEMO-67380994:mclassify:1", "status": "ok", "dur_ms": 441}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'triage' | tail -1"
```
```
{"ts": "2026-12-02T05:35:50.443Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "triage", "case_id": "DEMO-67380994", "key": "DEMO-67380994:mclassify:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="triage",status="ok"}` +1（按 stage 聚合，`triage` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `triage.classify` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 3 个：`reviewer.gate1`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reviewer --action gate1
```
```
sent #1/1  case_id=DEMO-e99a1eb0  routing_key=ci.cmd.reviewer.gate1

共发 1 条 → q.agent.reviewer.gate1
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reviewer.gate1|q.orch.reviewer.gate1'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.reviewer.gate1` + 发 `q.orch.reviewer.gate1`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).reviewer.gate1'"
```
```
q.agent.reviewer.gate1	0	0	1
q.orch.reviewer.gate1	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-reviewer-gate1.log | tail -1"
```
```
{"ts": "2026-12-02T05:35:52.131Z", "level": "INFO", "svc": "agent-reviewer-gate1", "event": "result_published", "stage": "reviewer", "mode": "gate1", "case_id": "DEMO-e99a1eb0", "key": "DEMO-e99a1eb0:mgate1:1", "status": "ok", "dur_ms": 382}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'reviewer' | tail -1"
```
```
{"ts": "2026-12-02T05:35:52.138Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reviewer", "case_id": "DEMO-e99a1eb0", "key": "DEMO-e99a1eb0:mgate1:1", "status": "ok", "age_ms": 14, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reviewer",status="ok"}` +1（按 stage 聚合，`reviewer` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reviewer.gate1` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 4 个：`remediation.fix`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage remediation --action fix
```
```
sent #1/1  case_id=DEMO-7f99b974  routing_key=ci.cmd.remediation.fix

共发 1 条 → q.agent.remediation.fix
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.remediation.fix|q.orch.remediation.fix'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.remediation.fix` + 发 `q.orch.remediation.fix`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).remediation.fix'"
```
```
q.orch.remediation.fix	0	0	1
q.agent.remediation.fix	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-remediation-fix.log | tail -1"
```
```
{"ts": "2026-12-02T05:35:53.999Z", "level": "INFO", "svc": "agent-remediation-fix", "event": "result_published", "stage": "remediation", "mode": "fix", "case_id": "DEMO-7f99b974", "key": "DEMO-7f99b974:mfix:1", "status": "ok", "dur_ms": 501}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'remediation' | tail -1"
```
```
{"ts": "2026-12-02T05:35:54.006Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "remediation", "case_id": "DEMO-7f99b974", "key": "DEMO-7f99b974:mfix:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="remediation",status="ok"}` +1（按 stage 聚合，`remediation` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `remediation.fix` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 5 个：`reproduction.verify`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reproduction --action verify
```
```
sent #1/1  case_id=DEMO-619900b3  routing_key=ci.cmd.reproduction.verify

共发 1 条 → q.agent.reproduction.verify
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reproduction.verify|q.orch.reproduction.verify'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.reproduction.verify` + 发 `q.orch.reproduction.verify`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).reproduction.verify'"
```
```
q.orch.reproduction.verify	0	0	1
q.agent.reproduction.verify	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-reproduction-verify.log | tail -1"
```
```
{"ts": "2026-12-02T05:35:55.929Z", "level": "INFO", "svc": "agent-reproduction-verify", "event": "result_published", "stage": "reproduction", "mode": "verify", "case_id": "DEMO-619900b3", "key": "DEMO-619900b3:mverify:1", "status": "ok", "dur_ms": 662}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'reproduction' | tail -1"
```
```
{"ts": "2026-12-02T05:35:55.936Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reproduction", "case_id": "DEMO-619900b3", "key": "DEMO-619900b3:mverify:1", "status": "ok", "age_ms": 14, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reproduction",status="ok"}` +1（按 stage 聚合，`reproduction` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reproduction.verify` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 6 个：`reviewer.gate2`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reviewer --action gate2
```
```
sent #1/1  case_id=DEMO-43d4122a  routing_key=ci.cmd.reviewer.gate2

共发 1 条 → q.agent.reviewer.gate2
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reviewer.gate2|q.orch.reviewer.gate2'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.reviewer.gate2` + 发 `q.orch.reviewer.gate2`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).reviewer.gate2'"
```
```
q.orch.reviewer.gate2	0	0	1
q.agent.reviewer.gate2	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-reviewer-gate2.log | tail -1"
```
```
{"ts": "2026-12-02T05:35:57.543Z", "level": "INFO", "svc": "agent-reviewer-gate2", "event": "result_published", "stage": "reviewer", "mode": "gate2", "case_id": "DEMO-43d4122a", "key": "DEMO-43d4122a:mgate2:1", "status": "ok", "dur_ms": 519}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'reviewer' | tail -1"
```
```
{"ts": "2026-12-02T05:35:57.551Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reviewer", "case_id": "DEMO-43d4122a", "key": "DEMO-43d4122a:mgate2:1", "status": "ok", "age_ms": 16, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reviewer",status="ok"}` +1（按 stage 聚合，`reviewer` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reviewer.gate2` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 7 个：`reproduction.evidence`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reproduction --action evidence
```
```
sent #1/1  case_id=DEMO-21c70b7a  routing_key=ci.cmd.reproduction.evidence

共发 1 条 → q.agent.reproduction.evidence
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reproduction.evidence|q.orch.reproduction.evidence'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.reproduction.evidence` + 发 `q.orch.reproduction.evidence`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).reproduction.evidence'"
```
```
q.agent.reproduction.evidence	0	0	1
q.orch.reproduction.evidence	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-reproduction-evidence.log | tail -1"
```
```
{"ts": "2026-12-02T05:35:59.272Z", "level": "INFO", "svc": "agent-reproduction-evidence", "event": "result_published", "stage": "reproduction", "mode": "evidence", "case_id": "DEMO-21c70b7a", "key": "DEMO-21c70b7a:mevidence:1", "status": "ok", "dur_ms": 487}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'reproduction' | tail -1"
```
```
{"ts": "2026-12-02T05:35:59.280Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reproduction", "case_id": "DEMO-21c70b7a", "key": "DEMO-21c70b7a:mevidence:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reproduction",status="ok"}` +1（按 stage 聚合，`reproduction` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reproduction.evidence` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 8 个：`regression.check`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage regression --action check
```
```
sent #1/1  case_id=DEMO-41c2f996  routing_key=ci.cmd.regression.check

共发 1 条 → q.agent.regression.check
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.regression.check|q.orch.regression.check'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.regression.check` + 发 `q.orch.regression.check`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).regression.check'"
```
```
q.orch.regression.check	0	0	1
q.agent.regression.check	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-regression-check.log | tail -1"
```
```
{"ts": "2026-12-02T05:36:00.974Z", "level": "INFO", "svc": "agent-regression-check", "event": "result_published", "stage": "regression", "mode": "check", "case_id": "DEMO-41c2f996", "key": "DEMO-41c2f996:mcheck:1", "status": "ok", "dur_ms": 427}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'regression' | tail -1"
```
```
{"ts": "2026-12-02T05:36:00.981Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "regression", "case_id": "DEMO-41c2f996", "key": "DEMO-41c2f996:mcheck:1", "status": "ok", "age_ms": 14, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="regression",status="ok"}` +1（按 stage 聚合，`regression` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `regression.check` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 9 个：`regression.bisect`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage regression --action bisect
```
```
sent #1/1  case_id=DEMO-48f4063c  routing_key=ci.cmd.regression.bisect

共发 1 条 → q.agent.regression.bisect
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.regression.bisect|q.orch.regression.bisect'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.regression.bisect` + 发 `q.orch.regression.bisect`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).regression.bisect'"
```
```
q.orch.regression.bisect	0	0	1
q.agent.regression.bisect	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-regression-bisect.log | tail -1"
```
```
{"ts": "2026-12-02T05:36:02.585Z", "level": "INFO", "svc": "agent-regression-bisect", "event": "result_published", "stage": "regression", "mode": "bisect", "case_id": "DEMO-48f4063c", "key": "DEMO-48f4063c:mbisect:1", "status": "ok", "dur_ms": 295}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'regression' | tail -1"
```
```
{"ts": "2026-12-02T05:36:02.592Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "regression", "case_id": "DEMO-48f4063c", "key": "DEMO-48f4063c:mbisect:1", "status": "ok", "age_ms": 14, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="regression",status="ok"}` +1（按 stage 聚合，`regression` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `regression.bisect` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 10 个：`ticketing.create`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage ticketing --action create
```
```
sent #1/1  case_id=DEMO-4fcfa82c  routing_key=ci.cmd.ticketing.create

共发 1 条 → q.agent.ticketing.create
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.ticketing.create|q.orch.ticketing.create'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.ticketing.create` + 发 `q.orch.ticketing.create`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).ticketing.create'"
```
```
q.orch.ticketing.create	0	0	1
q.agent.ticketing.create	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-ticketing-create.log | tail -1"
```
```
{"ts": "2026-12-02T05:36:04.464Z", "level": "INFO", "svc": "agent-ticketing-create", "event": "result_published", "stage": "ticketing", "mode": "create", "case_id": "DEMO-4fcfa82c", "key": "DEMO-4fcfa82c:mcreate:1", "status": "ok", "dur_ms": 425}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'ticketing' | tail -1"
```
```
{"ts": "2026-12-02T05:36:04.471Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "ticketing", "case_id": "DEMO-4fcfa82c", "key": "DEMO-4fcfa82c:mcreate:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="ticketing",status="ok"}` +1（按 stage 聚合，`ticketing` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `ticketing.create` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 11 个：`reviewer.gate3`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reviewer --action gate3
```
```
sent #1/1  case_id=DEMO-bd278fcb  routing_key=ci.cmd.reviewer.gate3

共发 1 条 → q.agent.reviewer.gate3
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reviewer.gate3|q.orch.reviewer.gate3'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.reviewer.gate3` + 发 `q.orch.reviewer.gate3`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).reviewer.gate3'"
```
```
q.orch.reviewer.gate3	0	0	1
q.agent.reviewer.gate3	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-reviewer-gate3.log | tail -1"
```
```
{"ts": "2026-12-02T05:36:06.085Z", "level": "INFO", "svc": "agent-reviewer-gate3", "event": "result_published", "stage": "reviewer", "mode": "gate3", "case_id": "DEMO-bd278fcb", "key": "DEMO-bd278fcb:mgate3:1", "status": "ok", "dur_ms": 312}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'reviewer' | tail -1"
```
```
{"ts": "2026-12-02T05:36:06.092Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reviewer", "case_id": "DEMO-bd278fcb", "key": "DEMO-bd278fcb:mgate3:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reviewer",status="ok"}` +1（按 stage 聚合，`reviewer` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reviewer.gate3` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 12 个：`reporting.case`

**① 触发命令 + 输出（case_id 每次随机）**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reporting --action case --case-id 01M8TKTBPZHAFTQB9R5M76PJDP
```
```
sent #1/1  case_id=01M8TKTBPZHAFTQB9R5M76PJDP  routing_key=ci.cmd.reporting.case

共发 1 条 → q.agent.reporting.case
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reporting.case|q.orch.reporting.case'
```
> 上面 `case_id=DEMO-xxxx` 是**本次随机**的（每次运行都不同）。③④ 不写死它，用 `tail -1` 取该 agent 最新一条（= 刚发的这条），跨次复制也通。

**② 队列（收 `q.agent.reporting.case` + 发 `q.orch.reporting.case`，agent 在线时都 drain）**
```bash
sudo docker exec ci-allinone sh -c "rabbitmqctl -p ci list_queues name messages_ready messages_unacknowledged consumers | grep -E 'q.(agent|orch).reporting.case'"
```
```
q.orch.reporting.case	0	0	1
q.agent.reporting.case	0	0	1
```

**③ agent 日志 `result_published`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-reporting-case.log | tail -1"
```
```
{"ts": "2026-12-02T05:36:07.989Z", "level": "INFO", "svc": "agent-reporting-case", "event": "result_published", "stage": "reporting", "mode": "case", "case_id": "01M8TKTBPZHAFTQB9R5M76PJDP", "key": "01M8TKTBPZHAFTQB9R5M76PJDP:mcase:1", "status": "ok", "dur_ms": 475}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a 'reporting' | tail -1"
```
```
{"ts": "2026-12-02T05:36:07.996Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reporting", "case_id": "01M8TKTBPZHAFTQB9R5M76PJDP", "key": "01M8TKTBPZHAFTQB9R5M76PJDP:mcase:1", "status": "ok", "age_ms": 14, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reporting",status="ok"}` +1（按 stage 聚合，`reporting` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reporting.case` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 12 个 agent 触发参数速查

| # | agent | 触发参数 `--stage/--action` | 备注 |
|---|---|---|---|
| 1 | `monitor.scan` | `--stage monitor --action scan` | 缺省随机 DEMO-* |
| 2 | `triage.classify` | `--stage triage --action classify` | 缺省随机 DEMO-* |
| 3 | `reviewer.gate1` | `--stage reviewer --action gate1` | 缺省随机 DEMO-* |
| 4 | `remediation.fix` | `--stage remediation --action fix` | 缺省随机 DEMO-* |
| 5 | `reproduction.verify` | `--stage reproduction --action verify` | 缺省随机 DEMO-* |
| 6 | `reviewer.gate2` | `--stage reviewer --action gate2` | 缺省随机 DEMO-* |
| 7 | `reproduction.evidence` | `--stage reproduction --action evidence` | 缺省随机 DEMO-* |
| 8 | `regression.check` | `--stage regression --action check` | 缺省随机 DEMO-* |
| 9 | `regression.bisect` | `--stage regression --action bisect` | 缺省随机 DEMO-* |
| 10 | `ticketing.create` | `--stage ticketing --action create` | 缺省随机 DEMO-* |
| 11 | `reviewer.gate3` | `--stage reviewer --action gate3` | 缺省随机 DEMO-* |
| 12 | `reporting.case` | `--stage reporting --action case` | 需 `--case-id <真实case>` |

## Web UI counters 总览（`/ui/ops`，按 stage）
```bash
sudo docker exec ci-allinone curl -s localhost:8080/api/counters | grep ci_results_inbound_total
```
```
ci_results_inbound_total{stage="monitor",status="ok"}3.0
ci_results_inbound_total{stage="regression",status="ok"}4.0
ci_results_inbound_total{stage="remediation",status="ok"}1.0
ci_results_inbound_total{stage="reporting",status="ok"}4.0
ci_results_inbound_total{stage="reproduction",status="ok"}3.0
ci_results_inbound_total{stage="reviewer",status="ok"}5.0
ci_results_inbound_total{stage="ticketing",status="ok"}2.0
ci_results_inbound_total{stage="triage",status="ok"}8.0
```

> 注意：单独 L2 直发的 `DEMO-*` case 不在 `cases` 表（没走 `start_case`），所以 `/ui/cases/:id` 与 `/ui/ops` stats（stage_runs）看不到它；UI 痕迹只有 `/ui/ops` counters + `/ui/agents` 契约 + `/ui/ops` DLQ。要看「case 走完整张 DAG」的阶段链，用 `/api/scan`（全链路）+ `/ui/cases/:id`。
