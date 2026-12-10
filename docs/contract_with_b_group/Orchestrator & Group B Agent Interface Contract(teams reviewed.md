IQE Agent Pipeline Interface Contract: Envelope and Routing
Applicable nodes: 1 Monitor, 2 Triage, 3 Gate 1 (Triage Validation), 4a Remediation, 5a Reproduction & Verification, 6a Review (Fix Validation), 4b Repro & Verification, 5b Regression Check, 6c Regression, 7b Ticketing, 8b Gate 3 (Ticket Quality), 9 Reporting. Transport is RabbitMQ asynchronous messaging; no HTTP URLs exist. Below, POST + routing key is used as the equivalent "method + path"; request and response bodies are JSON. Contract boundary: the message top level comprises two sections, orchestrator and agent; the orchestrator section carries the envelope fields, populated and validated by the orchestration layer; the agent section is an opaque business body whose fields are agreed between agents, forwarded as a whole by the orchestration layer, neither defined nor validated (except for the branch fields listed in §1.6). This contract specifies the orchestrator section fields, the routing topology, and the inputs to the orchestration-layer state machine.
Common Layer (Shared by All 12 Interfaces)
Item
Value
Method
POST (publish-and-return; results are asynchronous)
Request channel
Command routing key ci.cmd.<stage>.<mode> → queue q.agent.<stage>.<mode> (bound to that exact key, no # wildcard). The routing key is populated by the orchestration layer with the target stage and mode (mode carried in the agent section) according to the execution plan; if no queue can be resolved it raises UnroutableCommand on the spot and records it in the DLQ ledger, never silently swallowing the message
Response channel
Result routing key ci.result.<stage>.<mode> → reply queue q.reply.<stage>.<mode> (one per mode, bound to that exact key, consumed directly by the orchestration layer). The mode is taken from the command's agent section (the result agent section carries no mode); status is not in the routing key but inside the result agent section. An audit mirror q.audit.results (bound to ci.result.#, retained 7 days, unconsumed) also exists. There is no single result queue such as q.orch.results
Authentication
vhost ci; orchestration-layer account ci_orch, Agent accounts named per mode ci_agent_<stage>_<mode>. Agent permissions: configure and read restricted to their own command queue ^q.agent.<stage>.<mode>$, write restricted to ^ci.result$; Agents are physically incapable of publishing commands to other Agents. External system credentials (Jira, ADO, code repositories) exist only within the agent process holding them; the orchestration layer never touches them
Message format
JSON, two top-level sections: orchestrator + agent. The orchestration layer validates the orchestrator section only. The section key is orchestrator in both the Chinese and English versions
Idempotency
idempotency_key={sub_task_id or task_id}:{step_id}:{attempt}; before execution the Agent writes to the msg_dedup deduplication table and replays the previous execution result on a hit; stages with external side effects must query the idempotency key before any redelivery
Timeout
Commands carry ttl_ms (1000–3600000, default 900000, overridable per plan step); on timeout without response the orchestration layer records timeout/expired and archives to the DLQ, then re-dispatches with attempt+1; schema ceiling 5 attempts, orchestration-layer retry ceiling governed by the stage_max_attempts configuration (default 2)
1.1 Message Sections and orchestrator Section Fields (Identical Across All Interfaces)
Section
Ownership
Content
orchestrator
Orchestration layer
Envelope fields, see table below
agent
Agreed between agents
Opaque business body; empty in contract examples solely to indicate that the contract does not define its content; at runtime populated by agents and forwarded as a whole by the orchestration layer
Field
Type
Required
Purpose
msg_id
string
Yes
Unique identifier of a single message, 26 uppercase alphanumeric characters (ULID, time-ordered). Used for message-level deduplication, locating the original message in the DLQ, and pairing commands with results in audits; redelivery produces a new msg_id
msg_type
enum
Yes
command / result (also event / control). The orchestration layer dispatches by type: command enters the Agent queue, result enters q.orch.results to advance the execution plan. The command publisher is always the orchestration layer; the result publisher is data_source
schema
string
Yes
Fixed "v1". Version gate: sender and receiver compare schema first; a mismatch returns schema_mismatch
produced_at
string
Yes
ISO8601 send timestamp. Used for wait-duration and TTL-expiry computation, audit timeline ordering, and MTTR/MTTT reporting
task_id
string
Yes
Generated when the task is dispatched to the Monitor Agent; unique across the entire run lifecycle and shared by all fan-out sub_tasks. Used for whole-chain grouping by task and daily-report aggregation; the sole tracking key for unsplit stages (monitor/daily)
sub_task_id
string
No
Assigned by the orchestration layer when splitting Monitor observations; currently one per failed pipeline, distributed with commands to all subsequent stages and unchanged throughout. Used for intra-sub_task tracking and as the idempotency-key subject; empty in monitor/daily messages
data_source
string
Required in results, nullable in commands
Data source; the single data-provenance field in the whole message. Population and forwarding rules in §1.2; cross-checked against <stage> in the result routing key to verify stage attribution
step_id
string
No
Execution-plan step name (scan/t1/g1/v1/r1/c1/b1/k1/f1/p1/daily1 etc., ^[a-z][a-z0-9_]{0,15}$). Populated by the orchestration layer from the current plan step when publishing a command; returned unchanged by the agent in results. Used by the idempotency key to distinguish different steps within the same stage (regression check/bisect) and re-execution after send-back (t1 send-back), for send-back step targeting, step-level timeout_s overrides, and audit step attribution
attempt
int
Yes
Delivery ordinal of the step, 1–5, reset per step. Used for retry counting and ceiling enforcement and as an idempotency-key component, ensuring redelivery is not treated as a new execution
idempotency_key
string
Yes
{sub_task_id or task_id}:{step_id}:{attempt}. The key queried against msg_dedup before execution; for stages with external write side effects, the control gate preventing duplicate ticket creation and duplicate PR submission
ttl_ms
int
Required in commands
Command validity period in milliseconds; not carried in results. Unconsumed expiry is recorded as expired and archived to the DLQ, preventing delayed execution of backlogged commands
1.2 data_source Population and Forwarding Rules
Scenario
data_source value
Populated by
Initial dispatch by the orchestration layer (no upstream agent output, e.g. scan/daily)
Empty
Orchestration layer sets empty
Agent result reported to the orchestration layer
Name of the reporting stage
The reporting agent, at report time
Orchestration-layer forwarding (previous agent result → next agent command)
Preserves the value populated by the previous agent, forwarded unchanged
The previous agent
Apart from setting empty on initial dispatch, the orchestration layer never writes this field.
1.3 Complete Command Message (Triage Forwarding Hop Example)
{
  "orchestrator": {
    "msg_id": "01JBQ8ZK4M2N7P3R5S6T8V9W0X",
    "msg_type": "command",
    "schema": "v1",
    "produced_at": "2026-11-27T09:12:03Z",
    "task_id": "01JBQ8ZJ0R6T2V4W6X8Y0Z2A4B",
    "sub_task_id": "sub-01J8Z6K2Q1",
    "data_source": "monitor",
    "step_id": "t1",
    "attempt": 1,
    "idempotency_key": "sub-01J8Z6K2Q1:t1:1",
    "ttl_ms": 900000
  },
  "agent": {}
}
Published routing key: ci.cmd.triage.classify. The agent section content is agreed between agents; data_source="monitor" was populated by Monitor and preserved unchanged by the orchestration layer. This field is empty in initial-dispatch commands.
1.4 Complete Result Message
{
  "orchestrator": {
    "msg_id": "01JBQ8ZM6Q4R2T8V0W3X5Y7Z9A",
    "msg_type": "result",
    "schema": "v1",
    "produced_at": "2026-11-27T09:13:41Z",
    "task_id": "01JBQ8ZJ0R6T2V4W6X8Y0Z2A4B",
    "sub_task_id": "sub-01J8Z6K2Q1",
    "data_source": "triage",
    "step_id": "t1",
    "attempt": 1,
    "idempotency_key": "sub-01J8Z6K2Q1:t1:1"
  },
  "agent": {}
}
Published routing key: ci.result.triage.ok. <stage> matches data_source; <status>=ok is consumed by the orchestration-layer state machine; the agent section is forwarded as a whole to the next hop. Results do not carry ttl_ms.
1.5 State Machine (status and stage parsed from the result routing key; routing key assembled by the publisher, see §1)
status
Meaning
Orchestration-layer action
ok
Execution succeeded
Read the §1.6 branch fields to advance the execution plan; forward the agent section as a whole downstream
retryable
Retryable
Redeliver with attempt+1; set blocked once stage_max_attempts is exceeded; ticketing-class stages query the idempotency key first
blocked
Cannot advance automatically
Suspend the sub_task; transfer to the manual handling queue or await upstream supplementation
timeout
Wait timed out
Generated by the orchestration layer; re-dispatch with attempt+1 or terminate
expired
Command expired
TTL expired unconsumed; record expiry and archive to the DLQ
blocked denotes unmet execution conditions requiring manual intervention; reject is a business adjudication outcome (status=ok with verdict=reject inside the agent section). The two semantics are independent and must not be conflated. The error-code enumeration inside the agent section (timeout, mock_fault, schema_invalid, schema_mismatch, no_evidence, disabled, source_unavailable, quota_exceeded) is agreed between agents; the orchestration layer does not parse it and archives/forwards it with the agent section.
1.6 Fields Read by the Orchestration Layer from the agent Section (Limited to the Following; All Others Forwarded as a Whole)
Source stage
Field
Orchestration-layer use
monitor
observations
Basis for sub_task splitting: assign a sub_task_id per observation according to the task situation and publish subsequent commands; the splitting decision belongs to the orchestration layer, not the Agent
gate1 / review / gate3
verdict
approve / needs_info / reject; the sole branch switch: advance / send back to the upstream step carrying the agent section / terminate
gate1
path
Routing selection on approve: repro→4b, remediate→4a, ticket→7b
regression
is_regression
check branch: true→bisect step; false→skip bisect and enter the ticket step directly
On send-back the orchestration layer does not parse the missing-item content; it loads the result agent section unchanged into the command agent section of the upstream step. Supplementation content is agreed between agents.
Routing Topology
Exchanges (all topic): ci.cmd (commands), ci.result (results), ci.event (events), ci.dlx (dead-letter). The delivery unit is the mode: one mode = one set of queues + one broker account; the command queue is bound to the exact key ci.cmd.<stage>.<mode> (no # wildcard).
Diagram No.
Agent
stage
mode
Routing key
Queue
Trigger condition
1
Monitor Agent
monitor
scan
ci.cmd.monitor.scan
q.agent.monitor.scan
Scheduled inspection or POST /api/scan
2
Triage Agent
triage
classify
ci.cmd.triage.classify
q.agent.triage.classify
After task derivation (plan first step t1)
3
Reviewer Agent (Triage Validation)
reviewer
gate1
ci.cmd.reviewer.gate1
q.agent.reviewer.gate1
t1 completed (signal=error plan, g1)
4a
Remediation Agent
remediation
fix
ci.cmd.remediation.fix
q.agent.remediation.fix
gate1 decision=internal (r1)
5a
Reproduction & Verification Agent
reproduction
verify
ci.cmd.reproduction.verify
q.agent.reproduction.verify
4a result ok (v1)
6a
Reviewer Agent (Fix Validation)
reviewer
gate2
ci.cmd.reviewer.gate2
q.agent.reviewer.gate2
After 5a passes (g2)
4b
Repro & Verification
reproduction
evidence
ci.cmd.reproduction.evidence
q.agent.reproduction.evidence
gate1 decision=external (e1)
5b
Regression Check Agent
regression
check
ci.cmd.regression.check
q.agent.regression.check
4b result ok (c1)
6c
Regression Agent
regression
bisect
ci.cmd.regression.bisect
q.agent.regression.bisect
is_regression=true (b1)
7b
Ticketing Agent
ticketing
create
ci.cmd.ticketing.create
q.agent.ticketing.create
6c completed / non-regression skips 6c (k1)
8b
Reviewer Agent (Ticket Quality)
reviewer
gate3
ci.cmd.reviewer.gate3
q.agent.reviewer.gate3
7b result ok (g3)
9
Reporting Agent
reporting
subtask
ci.cmd.reporting.subtask
q.agent.reporting.subtask
Task terminal state (p1)
Each mode also has a reply queue q.reply.<stage>.<mode> (bound to the exact key ci.result.<stage>.<mode>) and a dead-letter binding ci.dlq.<stage>.<mode> → ci.dlx (feeding the shared queue q.dlq). regression's check and bisect are two independent queues with two accounts, not shared. reporting has only the subtask mode on the bus; the daily summary report goes through the orchestration layer's HTTP interface (/api/report/daily), not ci.cmd.reporting.daily.
Identifier and Idempotency Rules
Scenario
task_id
sub_task_id
idempotency_key
Dispatch Monitor scan
Generated by the orchestration layer; unique across the run lifecycle
Empty
{task_id}:scan:1
Split monitoring results
Inherits the scan's task_id
Assigned per observation, then subsequent commands published
—
Each stage within a sub_task
Unchanged throughout
Unchanged throughout
{sub_task_id}:{step_id}:{attempt}
Daily report (reporting.daily)
Present
Empty; no sub_task created
{task_id}:daily1:{attempt}
Agents neither generate identifiers themselves nor trigger downstream stages themselves; during relay, task_id / sub_task_id are forwarded unchanged by the orchestration layer.
Constraints and Acceptance
4.1 Behavioral Constraints
- Inter-stage scheduling authority belongs exclusively to the orchestration layer; Agents must not autonomously trigger downstream stages.
- Gate stages output adjudication results only; stage send-back is expressed solely via needs_info with the accompanying agent section.
- The orchestration layer's read scope over the agent section is limited to the fields listed in §1.6; all other content is forwarded as a whole.
- data_source is populated by the result publisher; the orchestration layer performs forwarding and initial-dispatch emptying only, and must not rewrite it.
4.2 Contract Consistency
- The two stage-contracts.json copies (orchestrator/common and agents/common) must remain byte-identical, verified by tests/contract/test_common_parity.py; common changes must be synchronized via make sync-common.
4.3 Scenario Coverage
- Each stage provides no fewer than 2 test scenarios (normal and abnormal); abnormal scenarios must cover retryable and blocked.
- Gate stages provide no fewer than 3 scenarios: approve / needs_info / reject; reject scenarios must carry a non-ok reason code.
- The ticketing stage must cover the failed and linked_duplicate scenarios.
4.4 Change Synchronization
- Adding a new stage requires synchronized updates in 5 places: the contracts.STAGES and bus.AGENT_QUEUES enumerations, the data_source enumeration, setup_broker accounts and permissions, the k8s manifest, and the HANDLERS in selfcheck.py.