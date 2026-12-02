# IQE CI Triage System · Operations Manual (EN)

> This is the **English version**; the Chinese version lives in `operations-guide.md` (same folder).
>
> One page covers 4 things: **① how to run it → ② the message queue & credentials → ③ using one mock agent (triage) as an example, "receive / process / send" from the agent's perspective → ④ what you can observe in the Web UI**.
> Every command in this manual has been verified inside the `local/iqe-allinone:demo` container (12/12 agent healthz = 200, `/api/scan` yields 3 cases, the reference agent runs live end-to-end).

**Meet this system in 30 seconds**: it is a **mock (fake-data) CI-failure triage pipeline** — "Jenkins patrol finds a failure → locate the root cause → three-gate verdict → fix / gather evidence → regression → create a ticket → daily report". One **orchestrator** (a state machine that decides "which stage comes next") drives **12 agent processes**; nobody connects directly — everything goes through **RabbitMQ** (a message queue: an agent puts a task/result into a queue and another picks it up; they never know each other's location); state is stored in **Postgres** (the database); on top sits a **Vue single-page Web UI** (`/ui/`).

> ⚠️ This is a demo system: the agents' "intelligence" comes from preset playbooks (`fixtures/`), not real root-cause analysis (RCA).
> The value is in the **correctness of the orchestration and the message contract**. When a business team later plugs in its own implementation, it only replaces the playbook logic inside the handler; the architecture stays put.

> Terminology used throughout:
> - **stage / mode**: a pipeline stage / a sub-task within a stage. The 12 agents are 12 `stage.mode` pairs (e.g. `triage.classify` = the "classify" sub-task of the triage stage).
> - **envelope**: the JSON message an agent sends; there are two kinds, `command` and `result`.
> - **L2 direct-send**: how an agent developer manually triggers their own "receive → process → send" path (Part 2 §4).

---

## 1. How to run it (from zero to green)

### 1.1 Get the code (clone / branch)

```bash
# The repo is on GitHub: IQE-SUZHOU/iqe-agent-orchestrator, branch dev_red_yzh
git clone -b dev_red_yzh git@github.com:IQE-SUZHOU/iqe-agent-orchestrator.git
cd iqe-agent-orchestrator
# Not cloned yet, or want to update to the latest:
#   git -C <repo-dir> pull origin dev_red_yzh
```

> The example path in this manual is `/home/zhyuan/Desktop/LAIC/iqe-agent-orchestrator`; swap in wherever you cloned it.

### 1.2 Convention: local docker needs sudo

A regular user has no permission on `docker.sock`; a bare `docker …` gives `permission denied`.
**Every docker command in this manual already carries `sudo` — just copy-paste** (if a doc shows a bare `docker` without sudo, add it yourself).

### 1.3 The six steps (do them linearly, ~10 min cold build; ~1–2 min on a warm cache)

```bash
cd /home/zhyuan/Desktop/LAIC/iqe-agent-orchestrator   # use your own repo location

# ① Build the allinone image (orchestrator + 12 agents + PG + RabbitMQ, all in one image)
#    Note: this is build_allinone.sh (the all-in-one demo image), NOT build_image.sh (the prod main image)
sudo PUSH=0 ALLINONE_REPO=local/iqe-allinone TAG=demo bash deploy/build_allinone.sh
#    PUSH=0 = build locally, don't push to the registry; TAG=demo is a self-chosen tag
#    Artifact: local/iqe-allinone:demo

# ② Start the container (inside: PG:5432 / RabbitMQ:5672 + mgmt 15672 / orchestrator:8080 / agents:8101-8112)
sudo docker run -d --name ci-allinone -p 18080:8080 -p 15672:15672 \
  local/iqe-allinone:demo
#    -p 18080:8080: host 18080 → container orchestrator 8080 (both the Web UI and the HTTP API go through it)
#    -p 15672:15672: RabbitMQ management UI, only for troubleshooting (log in as ci_integration / ci-demo-pass, see Part 2)

# ③ Wait ~20s, verify the orchestrator is alive
sudo docker exec ci-allinone curl -s http://127.0.0.1:8080/readyz; echo
#    Expected (single-line JSON):
#    {"status":"ready","svc":"orchestrator","workflows":3,"plan_mode":"auto","nodes_version":"...","degraded_config":false}
#    Note: /readyz only reflects the orchestrator, not agent status — verify agents one by one in the next step

# ④ Verify all 12 agents one by one (ports 8101–8112, expect 12 lines of 200)
sudo docker exec ci-allinone sh -c 'for p in $(seq 8101 8112); do echo -n "$p "; curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:$p/healthz; done'

# ⑤ Check the Web UI
sudo docker exec ci-allinone curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/ui/
#    Expect 200; in the host browser open http://127.0.0.1:18080/ui/ (Part 4 explains what each page shows)

# ⑥ Trigger one full-pipeline scan (the orchestrator drives the 12 agents; the mock playbook creates 3 cases and runs them to completion)
curl -s -X POST http://127.0.0.1:18080/api/scan \
  -H 'Content-Type: application/json' -d '{"scenario":"new_failure"}' | head -c 300; echo
#    Expected: {"scan_id":"...","status":"done","counts":{"observed":3,...,"cases_created":3,...},"cases":[...],...}
#    Note: cases_created is nested inside the top-level counts, not a top-level key; the case count is decided by the new_failure playbook (=3); the request body has no cases field
```

### 1.4 Built-in helper tools inside the container (run after entering the container)

```bash
sudo docker exec -it ci-allinone sh    # enter the container
```

| Command | What it does |
|---|---|
| `demo-pipeline` | Run the default 5-step pipeline demo directly |
| `mock-inject-triage` | L2 direct-send: send 1 command to any agent (usage: `mock-inject-triage -h`) |
| `ci-selfcheck` | Offline self-check, expect all 145 assertions to pass |
| `ci-db-migrate` | Idempotent DB/table creation; already auto-run at startup; to re-run manually, pass the `PG_DSN` env var |
| `ci-broker-setup` | Idempotent RabbitMQ account/queue creation; already auto-run at startup; `--dry-run` / `--verify` are read-only checks |

---

## 2. Message queue details + credentials

### 2.1 Topology: who receives, who publishes, and what queues exist

At container startup (the `setup_broker` section of `deploy/allinone/entrypoint.sh` — created on first run, skipped if already present), these are built under the `ci` vhost:

- **4 topic exchanges**: `ci.cmd` (command side), `ci.result` (result side), `ci.event` (event side), `ci.dlx` (dead-letter)
- **28 queues**: `q.agent.<stage>.<mode>` ×12 (agents receive commands) + `q.orch.<stage>.<mode>` ×12 (the orchestrator receives results) + `q.dlq` + `q.orch.events` + `q.audit.events` + `q.audit.results`

```
orchestrator(ci_orch) ──ci.cmd: ci.cmd.<stage>.<mode>──► q.agent.<stage>.<mode> ──► your agent consumes
      ▲                                                              │
      └────────────ci.result: ci.result.<stage>.<mode>◄──────────────┘ your agent publish_result
```

One rule: **only the orchestrator can send commands (the whole `ci.cmd` namespace); each agent can only receive its own `q.agent.*` and only publish its own `q.orch.*` (least privilege, isolated at the account level)**.

### 2.2 The 12 agents, quick reference (look up the row you own)

| # | agent (stage.mode) | receive-command queue | publish-result queue | account | rk (result) | in-container port |
|---|---|---|---|---|---|---|
| 1 | monitor.scan | q.agent.monitor.scan | q.orch.monitor.scan | ci_agent_monitor_scan | ci.result.monitor.scan | 8101 |
| 2 | triage.classify | q.agent.triage.classify | q.orch.triage.classify | ci_agent_triage_classify | ci.result.triage.classify | 8102 |
| 3 | reviewer.gate1 | q.agent.reviewer.gate1 | q.orch.reviewer.gate1 | ci_agent_reviewer_gate1 | ci.result.reviewer.gate1 | 8103 |
| 4 | reviewer.gate2 | q.agent.reviewer.gate2 | q.orch.reviewer.gate2 | ci_agent_reviewer_gate2 | ci.result.reviewer.gate2 | 8104 |
| 5 | reviewer.gate3 | q.agent.reviewer.gate3 | q.orch.reviewer.gate3 | ci_agent_reviewer_gate3 | ci.result.reviewer.gate3 | 8105 |
| 6 | remediation.fix | q.agent.remediation.fix | q.orch.remediation.fix | ci_agent_remediation_fix | ci.result.remediation.fix | 8106 |
| 7 | reproduction.verify | q.agent.reproduction.verify | q.orch.reproduction.verify | ci_agent_reproduction_verify | ci.result.reproduction.verify | 8107 |
| 8 | reproduction.evidence | q.agent.reproduction.evidence | q.orch.reproduction.evidence | ci_agent_reproduction_evidence | ci.result.reproduction.evidence | 8108 |
| 9 | regression.check | q.agent.regression.check | q.orch.regression.check | ci_agent_regression_check | ci.result.regression.check | 8109 |
| 10 | regression.bisect | q.agent.regression.bisect | q.orch.regression.bisect | ci_agent_regression_bisect | ci.result.regression.bisect | 8110 |
| 11 | ticketing.create | q.agent.ticketing.create | q.orch.ticketing.create | ci_agent_ticketing_create | ci.result.ticketing.create | 8111 |
| 12 | reporting.case | q.agent.reporting.case | q.orch.reporting.case | ci_agent_reporting_case | ci.result.reporting.case | 8112 |

> The daily report (`reporting` with `kind=daily`) reuses the reporting.case channel (`input.kind=daily`); it is **not** a 13th agent.

### 2.3 The account matrix (all measured: `list_users` = 15 users total — 14 `ci_*` accounts + `guest`)

| account | count | use | password | privileges |
|---|---|---|---|---|
| `ci_orch` | 1 | orchestrator: publishes the whole `ci.cmd.*` namespace + receives `q.orch.*` / `q.dlq` / audit queues | `ci-demo-pass` | policy wildcards + read/write on the result/dlq/audit segments |
| `ci_agent_<stage>_<mode>` | 12 | each agent: only receives its own `q.agent.*`, only publishes its own `ci.result.*` | `ci-demo-pass` | configure/write/read on its own 3 segments only (least privilege) |
| `ci_integration` | 1 | integration tests + **RabbitMQ management UI login** (management tag) | `ci-demo-pass` | can view the whole topology in the mgmt UI, but is **not** an administrator (cannot create users / change privileges / touch other vhosts) |
| `guest` | 1 | RabbitMQ's built-in default account | (random password) | **disabled, unusable** (see below) |

- **Where the demo password `ci-demo-pass` comes from**: the container env var `CI_DEMO_PASS` (`deploy/allinone/entrypoint.sh:11`, default `ci-demo-pass`). From that one password is derived: the PG `postgres` password, and the passwords of the 14 `ci_*` MQ accounts (`ci_orch` + 12 agents + `ci_integration`; `guest` is a random password, excluded). On k8s/prod the equivalent secret is `CI_APP_PASS` — don't worry about it in the demo.
- **`guest` is "disabled", not "removed"**: at startup the entrypoint does three things to it — sets a random password, clears its privileges (both the `/` and `ci` vhosts), and removes the administrator tag. So `guest` still shows up in `rabbitmqctl list_users`, but it **can't log in and can't do anything**. Use `ci_integration / ci-demo-pass` for the mgmt UI, always.
- **`ci_orch` is only a RabbitMQ account, not a PG role** (re-emphasized — this is the #1 gotcha).
- **Neither accounts nor queues live in Postgres** — don't look for `users` / `rabbitmq` tables in PG; there are none. They're created by the broker's init at container startup.
- Connection string template (vhost `ci`, unencoded in the URL): `amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci`. ⚠️ This `127.0.0.1:5672` is only reachable **inside the container** (use it inside `docker exec`); to run your own agent process on the host and connect, add `-p 5672:5672` to the `docker run` in step ②.

### 2.4 Verification method: L2 direct-send (how an agent developer verifies their own path)

| dimension | L2 direct-send |
|---|---|
| who sends the command | you, manually (`mock-inject-triage` / the reference agent script), straight into `q.agent.<stage>.<mode>` |
| creates a case? | **No**: it produces no `cases` / `stage_runs` rows (the orchestrator has no in-flight case waiting for this result) |
| orchestrator logs | the same key yields **two lines**: `result_consumed` (INFO) + `result_without_pending` (WARNING) — "a result arrived but no in-flight case is waiting for it" — **this is expected, not an error** |
| written to PG | the built-in agent writes an `evidence` row when it consumes; the reference script (no PG connection) writes nothing; neither creates `cases`/`stage_runs` |
| Web UI | only the `/ui/ops` counters increment +N (Part 4) |
| who uses it | an agent developer verifying "does my receive→process→send path work" (**a business team verifying its integration uses exactly this**) |

**The minimal 4 L2 commands** (using `triage.classify` as the example; swap in your own stage.mode):

```bash
# 1. direct-send 1 message (case_id is random each time)
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify
# 2. watch the queue (if an agent is online it takes the message instantly: ready/unacked ≈ 0; unacked=1 briefly only during that instant of processing)
sudo docker exec ci-allinone rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged consumers \
  | grep 'q\.\(agent\|orch\)\.triage\.classify'
# 3. confirm from the agent log that the result was published
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-triage-classify.log | tail -1"
# 4. confirm from the orchestrator log that it was received (take the line matching your case prefix DEMO-…)
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a triage | tail -1"
# special case reporting.case: needs --case-id <an existing case>, otherwise no data is found → returns blocked (legal contract behavior)
```

> Note: the `triage.classify` in the step-2 grep must be swapped for your own stage.mode; pasting the angle-bracket placeholder verbatim searches nothing.
> A queue reading 0 is **not** "didn't run" — with an agent online (prefetch=1) a message is picked up the instant it arrives, and the mgmt UI's 15s refresh won't catch it; to see "processing", watch `messages_unacknowledged`.

---

## 3. Using one mock agent (triage) as an example: "receive / process / send"

We use `triage.classify` (triage · classify) as the example. It's the most representative link: after receiving a "some job build failed" command, it decides the **root cause (rca) / internal-vs-external routing / confidence**, which the three gates then use for their verdict.

### 3.1 Receive: subscribe to the orchestrator's command queue

The agent subscribes to **`q.agent.triage.classify`** — every command the orchestrator sends to triage lands in this queue.

### 3.2 Process: your handler

When a command arrives, call your `handler(ctx)`: the input is at `ctx.env["payload"]["input"]`, and the output is triage.classify's 15 required fields (the list is defined in `stage-contracts.json`'s `modes_detail`; it's a soft check — a missing field only warns, it doesn't block). Whatever logic goes in the middle (the mock decision rules, or your real reasoning / evidence-gathering) is yours to swap; the agent just has to run it to completion and hand out the result.

### 3.3 Send: push the result to the result queue

The agent pushes the result to **`q.orch.triage.classify`** — the orchestrator collects the result back from here.

### 3.4 The self-contained reference script + real output

**Where the script lives** (built into the image's site-packages):
- In the repo: `agents/src/iqe_agents/tools/triage_agent_reference.py` (277 lines)
- In the container: `/usr/local/lib/python3.12/site-packages/iqe_agents/tools/triage_agent_reference.py`

**What it does**: it writes out "receive → process → send" end to end — it connects to the broker itself, doesn't depend on in-package modules, and its comments mark the four key sections; the result envelope's shape matches `stage-contracts.json`'s triage.classify output (**15 required fields**; the script itself does not validate — validation is done by `ci-selfcheck` / the contract tests).

**Key design**: two roles, two accounts (`ci_orch` sends commands / `ci_agent_triage_classify` receives + publishes the result), prefetch=1, publish the result before ack, and every trigger is a brand-new case (`NEW-<ULID>`, no replay).

How to run it (the long path in the commands below = the "in the container" path above):

```bash
# Method 1: exec directly from the host (no need to enter the container)
sudo docker exec ci-allinone python3 /usr/local/lib/python3.12/site-packages/iqe_agents/tools/triage_agent_reference.py --count 3   # live connect
sudo docker exec ci-allinone python3 /usr/local/lib/python3.12/site-packages/iqe_agents/tools/triage_agent_reference.py --dry       # offline, envelopes only

# Method 2: enter the container and run by .py path (the script is self-contained)
sudo docker exec -it ci-allinone bash
python3 /usr/local/lib/python3.12/site-packages/iqe_agents/tools/triage_agent_reference.py --count 3
```

Below is the **real output**, matching the receive→process→send core code in the reference script (excerpted from `on_command` + the trigger loop; the `【】` markers point to the action that matches each output line one-to-one):

```python
# receive: the agent subscribes to q.agent.triage.classify (prefetch=1, one at a time)
recv_q = await ach.declare_queue("q.agent.triage.classify", durable=True, passive=True)

async def on_command(msg):                          # 【收】 one command comes in
    cmd = json.loads(msg.body.decode())
    case_id = cmd["case_id"]
    print(f"[收] q.agent.triage.classify：case={case_id} input={cmd['payload']['input']}")
    output = process(cmd["payload"]["input"])       # 【处理】 mock decision (the swap point = your real reasoning/evidence)
    print(f"[处理] case={case_id} component={output['component']} → rca={output['rca']} 路由 {output['path']} 置信 {output['confidence']}")
    res = result_envelope(cmd, output)
    await res_ex.publish(res 的 JSON, routing_key="ci.result.triage.classify")   # 【发】 push the result back to q.orch
    await msg.ack()
    print(f"[发] q.orch.triage.classify：case={case_id} status=ok")

await recv_q.consume(on_command, no_ack=False)

# trigger (orchestrator side): each time create a brand-new case_id first, then push its command onto ci.cmd
for i in range(count):
    cid = new_case_id()
    await cmd_ex.publish(command_envelope(cid), routing_key="ci.cmd.triage.classify")         # 【触发新】
    print(f"[触发新] 推送 command：case={cid}（第 {i + 1}/{count}）")
```

A **real capture** (2026-12-02, container `ci-allinone`; `case_id` is random each run, shown here as `NEW-…QMPQ`; the line order of `[收]`/`[发]` interleaving with `[触发新]` also shifts slightly with concurrency timing, that's normal). The reference script prints these labels in Chinese, so the block below is verbatim (not translated):

```text
$ sudo docker exec ci-allinone python3 /usr/local/lib/python3.12/site-packages/iqe_agents/tools/triage_agent_reference.py --count 3
[触发新] 推送 command 到 q.agent.triage.classify（ci.cmd.triage.classify）：case=NEW-01M8TT3PWWZG7J596JY4ED5JWW（第 1/3，新 case_id）
[触发新] 推送 command 到 q.agent.triage.classify（ci.cmd.triage.classify）：case=NEW-01M8TT3RBTX49S9ARTJG1HBF9D（第 2/3，新 case_id）
[收] q.agent.triage.classify：case=NEW-01M8TT3STTPKY1HPSW9S9QKMPQ（新）input={"case_id": "NEW-01M8TT3STTPKY1HPSW9S9QKMPQ", "source": "jenkins", "job": "ci/gfx1151/llama.cpp/build", "build": 1234, "signal": "error", "signature": "sig-driver-timeout-001", "context": {"component": "driver"}, "log_excerpt": "ERROR driver init: timeout after 30s\nassert failed: ctx.handle != null"}
[处理] case=NEW-01M8TT3STTPKY1HPSW9S9QKMPQ  读 input(component=driver) → 判别 rca=driver、路由 external、置信 0.95（agent 内部，可换成真实推理/取证）
[触发新] 推送 command 到 q.agent.triage.classify（ci.cmd.triage.classify）：case=NEW-01M8TT3STTPKY1HPSW9S9QKMPQ（第 3/3，新 case_id）
[发] q.orch.triage.classify（ci.result.triage.classify）：case=NEW-01M8TT3STTPKY1HPSW9S9QKMPQ status=ok
     output={"case_id": "NEW-01M8TT3STTPKY1HPSW9S9QKMPQ", "component": "driver", "rca": "driver", "confidence": 0.95, "path": "external", "signature": "sig-driver-timeout-001", "os_stage": "build", "routed_reason": "按 component=driver 路由到 external（mock 规则）", "evidence": [], "duplicate_of": null, "kb_refs": [], "key_frames": [], "skill_refs": [], "triage_notes": ["mock 判别：component=driver → rca=driver, path=external"], "llm_calls": 0}
完成：触发 3 个新 case，本脚本 agent 消费处理并推送结果 1 条
（processed < count = 有别的在线消费者如 mock triage 抢走了部分命令；结果仍会落到 q.orch）
[Web UI] 本次 L2 直发（本脚本消费 1 条）在 Web UI 上的反映：
  · /ui/ops counters → ci_results_inbound_total{stage="triage",status="ok"} +N（编排层收到并消费的 triage 结果；Prometheus /metrics 同值，累计）
  · /ui/agents → triage.classify 契约（输入/输出形状），静态参考，一直可见
  · /ui/tasks、/ui/ops stats、/ui/reports → 这些是「case 级」视图，看不到本次 L2：
      因为 L2 直发走 result_without_pending（不建 case、不建 stage_run，NEW-* case 数=0）
      → 要看 case 台账 / 各 stage 计数 / 日报，走 /api/scan（编排层驱动建 case，见第一部分⑥），12 agent 全跑后全亮
[stderr]
INFO agent 侧已连 amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci 并订阅 q.agent.triage.classify
```

> Note (for `--count N` live mode): the reference script and the container's built-in agent-triage-classify **share the same `q.agent.triage.classify` queue**; the two consumers compete, so `processed < N` (some commands are taken by the built-in agent) is normal and does **not** mean the reference failed. Seeing `consumers=2` on that queue via `rabbitmqctl -p ci list_consumers` confirms it (2 while the script is running: the built-in agent + this script; back to 1 after the script exits, i.e. the normal state).
> To close the loop with your own implementation: walk your stage through the minimal 4 L2 commands in Part 2; when step 4 shows a `result_consumed status=ok` matching your case prefix, it's working.

---

## 4. What you can observe in the Web UI

Open `http://127.0.0.1:18080/ui/` in the host browser (the SPA is mounted under `/ui/`; `GET /` gives a 302 → `/ui/`). Routes (`web-ui/src/router.ts:11-21`):

| page | URL | what to look at | interpretation |
|---|---|---|---|
| running state (counters) | `/ui/ops` | stage / DLQ / **counters** / injection drill | data comes from `/api/stats`, `/api/dlq`, `/api/counters`, `/healthz`, `/readyz`; the counters are Prometheus text |
| agent contracts | `/ui/agents` | the input/output contract for the 12 stage.modes (field table + samples + front-end validation) | a **static reference page** (`GET /api/agents/contracts`, 12 entries), not live queues — for live queues go to the RabbitMQ mgmt UI `:15672` (`ci_integration / ci-demo-pass`) |
| tasks (case ledger) | `/ui/tasks` | case list + per-stage counts | a **case-level view**: only cases created by a full-pipeline scan (Part 1 ⑥) appear; an L2 direct-send is not visible here |
| daily report | `/ui/reports` | today's / a given day's triage daily report (`GET /api/daily-report`) | same as above, case-level |
| scans | `/ui/scans` | trigger a scan + scan ledger | the `POST /api/scan` entry in the UI (same command as Part 1 ⑥) |
| the rest | `/ui/` (assistant · chat placeholder), `/ui/dashboard`, `/ui/cases/:id`, `/ui/plans`, `/ui/workflows`, `/ui/settings` | conversation / workbench / single-case detail / frozen plans / DAG orchestration / settings | troubleshooting mainly uses the first three rows |

### 4.1 Reading the `/ui/ops` counters (`GET /api/counters`, same values in `/metrics`)

Grouped by "the seam between the agent and the orchestrator" into 6 groups:

| group | metric | meaning (for the agent developer) |
|---|---|---|
| ① command dispatch | `ci_dispatch_total{mode,stage}` / `ci_scans_total` | how many times the full pipeline drove your agent (**an L2 direct-send does NOT write this**) |
| ② result receive | `ci_results_inbound_total{stage,status}` / `ci_late_or_duplicate_results_total{stage,status}` | your agent's results that the orchestrator **received and acked** (also increments on an L2 direct-send); if it didn't match up → late/dup |
| ③ anomalies | `ci_dlq_total{stage}` | a bad result your agent published (malformed → dead-letter queue); an increment means a bad message |
| ④ contract | `ci_contract_unpinned_total` | node generation (P4 config hot-swap) not fully pinned (**a P4 plan; not implemented in `/metrics` yet**) |
| ⑤ latency | `ci_dispatch_wait_seconds_{count,max,avg}` | how long the orchestrator waits for the receipt |
| ⑥ completion | `ci_cases_finished_total` | the number of cases that finished the full pipeline |

**Identity**: `inbound(stage) ≈ dispatch(matched on the full pipeline) + late_dup(direct-send/retry)`. Example (a long-running container, triage.classify): `inbound=74 ≈ dispatch 35 + late_dup 39`; run one more L2 direct-send and it goes +N.
(On a fresh container, when `dispatch=0` that metric line isn't emitted — the Prometheus zero-value convention; grep shows only inbound+late_dup, which is normal.)

### 4.2 How an L2 direct-send shows up in the Web UI (cf. Part 2 §4)

- **L2 direct-send** (`mock-inject-triage` / the reference agent script): the built-in agent, when it consumes, writes only an `evidence` row; the reference script (no PG connection) writes nothing; and **neither creates a case or a stage_run** → `/ui/tasks`, `/ui/reports`, `ci_cases_finished_total` **don't show** this; only `/ui/ops`'s `ci_results_inbound_total` increments +N.
- To see directly "did a message hit the dead-letter": the DLQ panel on `/ui/ops` (`GET /api/dlq`), or watch `q.dlq` in the mgmt UI.
