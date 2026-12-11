# IQE Agent Orchestrator

**A runnable CI-failure triage pipeline**: one orchestrator (Python + LangGraph) plus **12 mode-scoped agents**
(one process and one queue pair per mode; the reference implementation is fixture-driven mocks, and a real
implementation drops in unchanged under the same contracts), a bilingual (zh/en) Vue 3 single-page app, a 3D
live big-screen, and an optional DSH chat assistant — all shipped as **one all-in-one image** that runs three
isolated environments (`dev` / `dev_red` / `dev_blue`).

> **First visit**: read [docs/用户手册.md](docs/用户手册.md) first (install, click through, troubleshoot).
> **About to change code**: read [AGENTS.md](AGENTS.md) first (six architectural invariants + contract-change
> flow + hard red lines).
> **Only interested in the UI**: [docs/功能说明.md](docs/功能说明.md) (13 real screenshots).

> 中文版：[README.zh.md](README.zh.md)

<p align="center">
  <img src="docs/images/01-dashboard.png" width="880" alt="Dashboard">
</p>

---

## 1. What problem it solves

When a Jenkins build fails, manual triage is a loop of repeated work: decide who owns it, reproduce it, find the
suspicious change, decide whether to fix or file a ticket, review, archive. This project freezes that loop into a
pipeline that is **runnable, observable and replayable**:

- **Deterministic first**: the route comes from the plan, and there are **zero model calls at execution time** —
  the model is only a fallback for the "draft a plan" step;
- **Contract as acceptance**: an agent receipt that violates JSON Schema becomes `contract_violation`
  immediately — no lenient parsing;
- **Auditable end to end**: every dispatch / receipt / retry / DLQ entry carries an idempotency key and a ledger
  row, so runs can be replayed and reconciled;
- **Failures carry semantics**: timeout retry, gate rework (≤2 rounds) and dead-letter fallback — every state is
  explicit instead of "stuck".

## 2. Feature tour

| Page | Route | In one line |
|---|---|---|
| **Assistant** | `/ui/` | DSH chat page: ask about tasks, edit plans, look up leads; **the model is selectable from published configuration** (follow the default / name a specific one) |
| **Dashboard** | `/ui/dashboard` | Sticky-note wall: latest task progress, pending items (DLQ / blocked / degraded), 12 agent lights, ledger totals |
| **Task ledger** | `/ui/tasks` | First-level ledger + stage rail; status `running / done / blocked / closed` |
| **Task detail** | `/ui/tasks/:id` | Stage rail, evidence, plan and `plan.yaml`, trace, replay |
| **Inspection plans** | `/ui/scans` | Five scheduling strategies; **the triager watches builds**: `building=false` stops the plan, FAILURE also files a task |
| **Workflow canvas** | `/ui/workflows` | Canvas drafts **take over execution**: publishing activates them, in-flight tasks are pinned to a version, `branch_map` routing |
| **Agent settings** | `/ui/agents` | Inspect / validate contracts; publish LLM configuration → gateway → MQ push, **DSH swaps models without a restart** |
| **Event Bus** | `/ui/bus` | Topology, binding keys, concurrency read/write and peek for 5 exchanges / 39 queues |
| **Reports** | `/ui/reports` | Daily / weekly / monthly: throughput, success rate, bottlenecks, DLQ reasons |
| **Ops** | `/ui/ops` | Component liveness, failure aggregation, live DLQ evidence and replay |
| **Try it** | `/ui/debug` | Inject a simulated command into a single mode to check whether it can "receive / reply" |
| **3D big screen** | `/bigscreen3d/` | 12 buildings = 12 modes, message dots delivered in real time; inject cases and poison messages for drills |

UI details and step-by-step instructions: [User manual §4](docs/用户手册.md#4-逐页操作手册);
screenshot walkthrough: [Feature tour](docs/功能说明.md).

## 3. Core pipeline: 8 stages / 12 modes / 2 branches / 3 gates

A stage is carried by a **mode** — one process and one queue pair per mode
(`q.agent.<stage>.<mode>` + `q.reply.<stage>.<mode>`):

```text
        ┌─ internal ─► r1 fix ─► v1 verify ─► g2 gate2 ─┐
t1 classify ─► g1 gate1                                 ├─► p1 subtask (close-out + KB write-back)
        └─ external ─► e1 evidence ─► c1 check ─┬─ regression ─► b1 bisect ─► k1 create ─► g3 gate3 ─┘
                                                 └─ not_regression ──────────► k1 ─► g3
```

- **12 modes**: `monitor.scan`, `triage.classify`, `reviewer.gate1|gate2|gate3`, `remediation.fix`,
  `reproduction.evidence|verify`, `regression.check|bisect`, `ticketing.create`, `reporting.subtask`;
- **Three built-in routes**: `s1_observe_only` (observe only), `s2_full` (the full chain),
  `s3_test_no_repro` (test-class failures skip controlled reproduction);
- **Gate verbs**: `approve / needs_info / rework / reject`; rework uses `jump` with `max_loops=2`
  (`MAX_REVIEW_LOOPS`);
- **Knowledge-base touch points**: triage (similar history), remediation (fix recipes),
  regression.bisect (suspicious patch); reporting writes back.

## 4. Architecture at a glance (4+1)

| View | In one line | Document |
|---|---|---|
| **+1 Scenarios** | S0, the full journey of one failed build, plus nine secondary scenarios S1–S9 (watch / branching / rework / failures / configuration / canvas / observability / red-blue / assistant) | [01 · Scenarios](docs/architecture/views/01-场景视图.md) |
| **Logical** | Five layers of responsibility, 21 tables, 39 queues, the 8×12 contract matrix | [02 · Logical](docs/architecture/views/02-逻辑视图.md) |
| **Process** | Three shapes (13 processes / single container / k8s); Dispatch-Await; the watch state machine; the four failure semantics | [03 · Process](docs/architecture/views/03-进程视图.md) |
| **Development** | Two self-contained Python subprojects; the duplicated `common/` locked by a sha256 gate; 647 tests | [04 · Development](docs/architecture/views/04-开发视图.md) |
| **Physical** | One image, three environments, one host; release chain / rollback anchor / the inotify incident | [05 · Physical](docs/architecture/views/05-物理视图.md) |

One-page architecture summary: [docs/架构说明.md](docs/架构说明.md); index of the five views:
[views/README.md](docs/architecture/views/README.md).

## 5. Repository layout

| Directory | What it is | Size |
|---|---|---|
| [`orchestrator/`](orchestrator/README.md) | `iqe-orchestrator`: LangGraph engine, plan layer, inspection/watch, HTTP API (75 routes), SPA hosting, migrations 001–008 | ~21.5k lines |
| [`agents/`](agents/README.md) | `iqe-agents`: consume loop, contract validation, four-layer idempotency, 8 stage packages × 12 mode scripts | ~11.2k lines |
| [`web-ui/`](web-ui/README.md) | Vue 3 + Naive UI + Vite (base `/ui/`), 14 pages, zh/en dictionaries | — |
| [`openHarness/`](openHarness/README.md) | DSH assistant bundle (profiles / skills / runtime / vendored offline dependencies) | — |
| `bigscreen3d/` | 3D big screen (Three.js, static assets served by the orchestrator) | — |
| `demos/` | 8 self-contained single-file agent demos (for external teams to copy) | — |
| `docs/` · `deploy/` | Documentation tree · three-environment deployment and Jenkins | — |

## 6. Quick start (local, full stack)

```bash
make install-dev                        # editable install of both Python subprojects
cd web-ui && npm install && npm run build && cd ..

bash scripts/dev_infra.sh up            # docker: PG :5432 + RabbitMQ :5672 (management :15673)
LOCAL_INFRA=1 bash scripts/run_local.sh # 13 processes: orchestrator :8080 + agents :8101–8112

open http://127.0.0.1:8080/ui/          # UI and API on one port (no auth locally)
# frontend dev mode: cd web-ui && npm run dev → :5173/ui/ (/api proxied to 8080)
```

**Assistant (optional)**: run DSH separately (default `127.0.0.1:3401`) and start the orchestrator with
`DSH_BASE=http://127.0.0.1:3401` and `DSH_TOKEN=<token>`; without `DSH_BASE` the chat page degrades to a local
dry run and nothing else is affected. See [openHarness/QUICKSTART.md](openHarness/QUICKSTART.md) and
[User manual §4.1](docs/用户手册.md#41-助手uidsh-对话页).

## 7. Quality gates (minimum set after touching code)

```bash
make test           # unit + contract (incl. common sha256 parity, plan schema, watch branches)
make lint           # ruff (both subprojects)
make gen-check      # generated artifacts do not drift (stamp / bus derivation / contract versions)
make selfcheck      # 8 stage / 12 mode behavioural assertions + fixtures
make api-audit      # unannotated HTTP / frontend client changes → exit 1
make ui-check       # /api contract assertions (live DB + empty DB)
make test-integration   # against the real stack (ORCH_BASE_URL + PG_DSN)
```

Current baseline: **647 test functions / 60 test files**; on the `web-ui` side, zero `vue-tsc` errors plus a
green i18n audit.

## 8. Deployment

```text
git push ─► Jenkins …allinone-image (deploy/build_allinone.sh, tag=YYYYmmdd-HHMM-<sha>)
        ─► Harbor 172.31.0.3:7777/library
        ─► Jenkins …allinone-deploy (deploy/allinone_env.sh deploy <env> <TAG>)
        ─► ns ci-triage(-red/-blue) rollout → Ready self-check
```

- Three-environment NodePorts: **30680 / 30681 / 30684** (all on `dell-r7625 = 172.31.0.3`);
- Rollback: deploy the previous TAG again; the anchor is `~/.iqe-allinone/allinone_prev` (**outside the SCM
  tree**, overridable via `ALLINONE_PREV_FILE`);
- Since 2026-12-08 **mock agents are no longer baked into the image**: consumers are external services, and until
  one is connected tasks park in `blocked` (waiting for material);
- Authoritative matrix and drill history: [deploy/THREE_ENVS.md](deploy/THREE_ENVS.md),
  [11 · Delivery chain](docs/architecture/11-前后端部署与交付链路.md).

## 9. Documentation map

| What you want to do | Read this |
|---|---|
| Install it, click through it, troubleshoot it | [docs/用户手册.md](docs/用户手册.md) (7 scripted walkthroughs R1–R7 + 20 FAQ entries) |
| See what the UI looks like | [docs/功能说明.md](docs/功能说明.md) (13 screenshots) |
| Understand the architecture on one page | [docs/架构说明.md](docs/架构说明.md) |
| Dig into 4+1 | [views/](docs/architecture/views/README.md): [Scenarios](docs/architecture/views/01-场景视图.md) · [Logical](docs/architecture/views/02-逻辑视图.md) · [Process](docs/architecture/views/03-进程视图.md) · [Development](docs/architecture/views/04-开发视图.md) · [Physical](docs/architecture/views/05-物理视图.md) |
| Topic designs 00–15 | [docs/architecture/README.md](docs/architecture/README.md) (bus contracts / LangGraph / data model / mode isolation / big screen / inspection / delivery…) |
| Integrate over HTTP | [docs/api/README.md](docs/api/README.md) + [CHANGELOG](docs/api/CHANGELOG.md) |
| Operations and incident history | [docs/operations.md](docs/operations.md) |
| Collaboration red lines | [AGENTS.md](AGENTS.md) |
| Write an agent and plug it in | [demos/README.md](demos/README.md) (single-file demo) → [04 · Mock Agent design](docs/architecture/04-Mock-Agent设计.md) |

---

## Chinese version

The Chinese original of this file is [README.zh.md](README.zh.md). The design corpus (user manual, 4+1 views,
API reference, operations runbook, topic documents 00–15, `AGENTS.md`) is written in Chinese; this English file
is a translation of the same content and carries the same numbers.

## References and provenance

1. Version: `VERSION` = `0.8.0`; the image tag and build number are produced by `tools/build_stamp.py`.
2. Contract truth: `orchestrator/src/iqe_orchestrator/common/data/schemas/stage-contracts.json` (isomorphic copy on the agents side).
3. Queue truth: `.../common/data/bus-queues.json` (`setup_broker` and `run_local.sh` both derive from it — there is no second list).
4. Migration chain: `orchestrator/src/iqe_orchestrator/migrations/001–008.sql` (idempotent replay).
5. Numbers quoted here (75 routes / 21 active tables / 39 queues / 12 modes / 647 tests) are measured on the
   `develop` branch code.
