# L2 逐个 agent 触发（单独直发）+ 四步输出 + Web UI 可观测

> 本文档由 `agents/src/iqe_agents/tools/l2_direct_send_demo.py` 生成，**每次运行都新**（11 个 agent 随机 `DEMO-*` case_id，`reporting.case` 用最新真实 case `01M8TCSEMJ…`）。下方命令与输出是**一次运行的快照**；重跑生成器即刷新。

约定：每个 agent **单独** L2 直发（`mock-inject-triage`），走真实链路 收 `q.agent.<stage>.<mode>` → 处理 → 发 `q.orch.<stage>.<mode>` → 编排层接收；四步 = ①触发 ②队列 ③agent 日志 ④编排层日志。

## 第 1 个：`monitor.scan`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage monitor --action scan
```
```
sent #1/1  case_id=DEMO-96be4a24  routing_key=ci.cmd.monitor.scan

共发 1 条 → q.agent.monitor.scan
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.monitor.scan|q.orch.monitor.scan'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-96be4a24' /var/log/ci-triage/agent-monitor-scan.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:15.575Z", "level": "INFO", "svc": "agent-monitor-scan", "event": "result_published", "stage": "monitor", "mode": "scan", "case_id": "DEMO-96be4a24", "key": "DEMO-96be4a24:mscan:1", "status": "ok", "dur_ms": 287}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-96be4a24' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:15.582Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "monitor", "case_id": "DEMO-96be4a24", "key": "DEMO-96be4a24:mscan:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="monitor",status="ok"}` +1（按 stage 聚合，`monitor` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `monitor.scan` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 2 个：`triage.classify`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify
```
```
sent #1/1  case_id=DEMO-ad6a9f75  routing_key=ci.cmd.triage.classify

共发 1 条 → q.agent.triage.classify
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.triage.classify|q.orch.triage.classify'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-ad6a9f75' /var/log/ci-triage/agent-triage-classify.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:18.467Z", "level": "INFO", "svc": "agent-triage-classify", "event": "result_published", "stage": "triage", "mode": "classify", "case_id": "DEMO-ad6a9f75", "key": "DEMO-ad6a9f75:mclassify:1", "status": "ok", "dur_ms": 428}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-ad6a9f75' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:18.474Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "triage", "case_id": "DEMO-ad6a9f75", "key": "DEMO-ad6a9f75:mclassify:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="triage",status="ok"}` +1（按 stage 聚合，`triage` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `triage.classify` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 3 个：`reviewer.gate1`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reviewer --action gate1
```
```
sent #1/1  case_id=DEMO-78eebe0c  routing_key=ci.cmd.reviewer.gate1

共发 1 条 → q.agent.reviewer.gate1
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reviewer.gate1|q.orch.reviewer.gate1'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-78eebe0c' /var/log/ci-triage/agent-reviewer-gate1.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:21.222Z", "level": "INFO", "svc": "agent-reviewer-gate1", "event": "result_published", "stage": "reviewer", "mode": "gate1", "case_id": "DEMO-78eebe0c", "key": "DEMO-78eebe0c:mgate1:1", "status": "ok", "dur_ms": 431}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-78eebe0c' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:21.229Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reviewer", "case_id": "DEMO-78eebe0c", "key": "DEMO-78eebe0c:mgate1:1", "status": "ok", "age_ms": 14, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reviewer",status="ok"}` +1（按 stage 聚合，`reviewer` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reviewer.gate1` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 4 个：`remediation.fix`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage remediation --action fix
```
```
sent #1/1  case_id=DEMO-b7fd91ce  routing_key=ci.cmd.remediation.fix

共发 1 条 → q.agent.remediation.fix
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.remediation.fix|q.orch.remediation.fix'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-b7fd91ce' /var/log/ci-triage/agent-remediation-fix.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:23.849Z", "level": "INFO", "svc": "agent-remediation-fix", "event": "result_published", "stage": "remediation", "mode": "fix", "case_id": "DEMO-b7fd91ce", "key": "DEMO-b7fd91ce:mfix:1", "status": "ok", "dur_ms": 283}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-b7fd91ce' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:23.856Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "remediation", "case_id": "DEMO-b7fd91ce", "key": "DEMO-b7fd91ce:mfix:1", "status": "ok", "age_ms": 14, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="remediation",status="ok"}` +1（按 stage 聚合，`remediation` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `remediation.fix` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 5 个：`reproduction.verify`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reproduction --action verify
```
```
sent #1/1  case_id=DEMO-fb797f15  routing_key=ci.cmd.reproduction.verify

共发 1 条 → q.agent.reproduction.verify
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reproduction.verify|q.orch.reproduction.verify'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-fb797f15' /var/log/ci-triage/agent-reproduction-verify.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:27.090Z", "level": "INFO", "svc": "agent-reproduction-verify", "event": "result_published", "stage": "reproduction", "mode": "verify", "case_id": "DEMO-fb797f15", "key": "DEMO-fb797f15:mverify:1", "status": "ok", "dur_ms": 775}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-fb797f15' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:27.097Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reproduction", "case_id": "DEMO-fb797f15", "key": "DEMO-fb797f15:mverify:1", "status": "ok", "age_ms": 16, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reproduction",status="ok"}` +1（按 stage 聚合，`reproduction` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reproduction.verify` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 6 个：`reviewer.gate2`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reviewer --action gate2
```
```
sent #1/1  case_id=DEMO-c3f125a0  routing_key=ci.cmd.reviewer.gate2

共发 1 条 → q.agent.reviewer.gate2
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reviewer.gate2|q.orch.reviewer.gate2'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-c3f125a0' /var/log/ci-triage/agent-reviewer-gate2.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:29.429Z", "level": "INFO", "svc": "agent-reviewer-gate2", "event": "result_published", "stage": "reviewer", "mode": "gate2", "case_id": "DEMO-c3f125a0", "key": "DEMO-c3f125a0:mgate2:1", "status": "ok", "dur_ms": 343}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-c3f125a0' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:29.436Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reviewer", "case_id": "DEMO-c3f125a0", "key": "DEMO-c3f125a0:mgate2:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reviewer",status="ok"}` +1（按 stage 聚合，`reviewer` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reviewer.gate2` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 7 个：`reproduction.evidence`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reproduction --action evidence
```
```
sent #1/1  case_id=DEMO-acff2703  routing_key=ci.cmd.reproduction.evidence

共发 1 条 → q.agent.reproduction.evidence
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reproduction.evidence|q.orch.reproduction.evidence'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-acff2703' /var/log/ci-triage/agent-reproduction-evidence.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:32.395Z", "level": "INFO", "svc": "agent-reproduction-evidence", "event": "result_published", "stage": "reproduction", "mode": "evidence", "case_id": "DEMO-acff2703", "key": "DEMO-acff2703:mevidence:1", "status": "ok", "dur_ms": 541}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-acff2703' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:32.402Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reproduction", "case_id": "DEMO-acff2703", "key": "DEMO-acff2703:mevidence:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reproduction",status="ok"}` +1（按 stage 聚合，`reproduction` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reproduction.evidence` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 8 个：`regression.check`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage regression --action check
```
```
sent #1/1  case_id=DEMO-b1b58a8d  routing_key=ci.cmd.regression.check

共发 1 条 → q.agent.regression.check
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.regression.check|q.orch.regression.check'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-b1b58a8d' /var/log/ci-triage/agent-regression-check.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:34.982Z", "level": "INFO", "svc": "agent-regression-check", "event": "result_published", "stage": "regression", "mode": "check", "case_id": "DEMO-b1b58a8d", "key": "DEMO-b1b58a8d:mcheck:1", "status": "ok", "dur_ms": 367}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-b1b58a8d' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:34.989Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "regression", "case_id": "DEMO-b1b58a8d", "key": "DEMO-b1b58a8d:mcheck:1", "status": "ok", "age_ms": 15, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="regression",status="ok"}` +1（按 stage 聚合，`regression` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `regression.check` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 9 个：`regression.bisect`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage regression --action bisect
```
```
sent #1/1  case_id=DEMO-77e55503  routing_key=ci.cmd.regression.bisect

共发 1 条 → q.agent.regression.bisect
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.regression.bisect|q.orch.regression.bisect'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-77e55503' /var/log/ci-triage/agent-regression-bisect.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:37.762Z", "level": "INFO", "svc": "agent-regression-bisect", "event": "result_published", "stage": "regression", "mode": "bisect", "case_id": "DEMO-77e55503", "key": "DEMO-77e55503:mbisect:1", "status": "ok", "dur_ms": 376}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-77e55503' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:37.769Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "regression", "case_id": "DEMO-77e55503", "key": "DEMO-77e55503:mbisect:1", "status": "ok", "age_ms": 14, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="regression",status="ok"}` +1（按 stage 聚合，`regression` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `regression.bisect` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 10 个：`ticketing.create`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage ticketing --action create
```
```
sent #1/1  case_id=DEMO-2842803e  routing_key=ci.cmd.ticketing.create

共发 1 条 → q.agent.ticketing.create
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.ticketing.create|q.orch.ticketing.create'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-2842803e' /var/log/ci-triage/agent-ticketing-create.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:40.502Z", "level": "INFO", "svc": "agent-ticketing-create", "event": "result_published", "stage": "ticketing", "mode": "create", "case_id": "DEMO-2842803e", "key": "DEMO-2842803e:mcreate:1", "status": "ok", "dur_ms": 369}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-2842803e' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:40.510Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "ticketing", "case_id": "DEMO-2842803e", "key": "DEMO-2842803e:mcreate:1", "status": "ok", "age_ms": 16, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="ticketing",status="ok"}` +1（按 stage 聚合，`ticketing` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `ticketing.create` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 11 个：`reviewer.gate3`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reviewer --action gate3
```
```
sent #1/1  case_id=DEMO-643b6298  routing_key=ci.cmd.reviewer.gate3

共发 1 条 → q.agent.reviewer.gate3
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reviewer.gate3|q.orch.reviewer.gate3'
```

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
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-643b6298' /var/log/ci-triage/agent-reviewer-gate3.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:38:43.393Z", "level": "INFO", "svc": "agent-reviewer-gate3", "event": "result_published", "stage": "reviewer", "mode": "gate3", "case_id": "DEMO-643b6298", "key": "DEMO-643b6298:mgate3:1", "status": "ok", "dur_ms": 513}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a 'DEMO-643b6298' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:38:43.400Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "reviewer", "case_id": "DEMO-643b6298", "key": "DEMO-643b6298:mgate3:1", "status": "ok", "age_ms": 14, "redelivered": false}
```

**Web UI 可观测**
- `/ui/ops` → counters：`ci_results_inbound_total{stage="reviewer",status="ok"}` +1（按 stage 聚合，`reviewer` 各 mode 共享一个计数）
- `/ui/agents` → 条目 `reviewer.gate3` 的 input/output 契约形状（这个 agent 收/发哪些字段）
- `/ui/ops` → DLQ：若该 agent 发出的 output 违反契约 → 进死信（这里能看到 poison 消息）

## 第 12 个：`reporting.case`

**① 触发命令 + 输出**
```bash
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage reporting --action case --case-id 01M8TCSEMJSYA5R264EXRXM4WX
```
```
sent #1/1  case_id=01M8TCSEMJSYA5R264EXRXM4WX  routing_key=ci.cmd.reporting.case

共发 1 条 → q.agent.reporting.case
观察：rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged | grep -E 'q.agent.reporting.case|q.orch.reporting.case'
```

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
sudo docker exec ci-allinone sh -c "grep -a '01M8TCSEMJSYA5R264EXRXM4WX' /var/log/ci-triage/agent-reporting-case.log | grep -a result_published | head -1"
```
```
{"ts": "2026-12-02T03:29:23.613Z", "level": "INFO", "svc": "agent-reporting-case", "event": "result_published", "stage": "reporting", "mode": "case", "case_id": "01M8TCSEMJSYA5R264EXRXM4WX", "key": "01M8TCSEMJSYA5R264EXRXM4WX:p1:1", "status": "ok", "dur_ms": 213}
```

**④ 编排层日志 `result_consumed`**
```bash
sudo docker exec ci-allinone sh -c "grep -a '01M8TCSEMJSYA5R264EXRXM4WX' /var/log/ci-triage/orchestrator.log | grep -a result_consumed | head -1"
```
```
{"ts": "2026-12-02T03:29:23.369Z", "level": "INFO", "svc": "orchestrator", "event": "result_consumed", "stage": "triage", "case_id": "01M8TCSEMJSYA5R264EXRXM4WX", "key": "01M8TCSEMJSYA5R264EXRXM4WX:t1:1", "status": "ok", "age_ms": 15, "redelivered": false}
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
ci_results_inbound_total{stage="monitor",status="ok"}26.0
ci_results_inbound_total{stage="regression",status="ok"}46.0
ci_results_inbound_total{stage="remediation",status="ok"}14.0
ci_results_inbound_total{stage="reporting",status="blocked"}1.0
ci_results_inbound_total{stage="reporting",status="ok"}37.0
ci_results_inbound_total{stage="reproduction",status="ok"}37.0
ci_results_inbound_total{stage="reviewer",status="ok"}62.0
ci_results_inbound_total{stage="ticketing",status="ok"}23.0
ci_results_inbound_total{stage="triage",status="ok"}47.0
```

> 注意：单独 L2 直发的 `DEMO-*` case 不在 `cases` 表（没走 `start_case`），所以 `/ui/cases/:id` 与 `/ui/ops` stats（stage_runs）看不到它；UI 痕迹只有 `/ui/ops` counters + `/ui/agents` 契约 + `/ui/ops` DLQ。要看「case 走完整张 DAG」的阶段链，用 `/api/scan`（全链路）+ `/ui/cases/:id`。
