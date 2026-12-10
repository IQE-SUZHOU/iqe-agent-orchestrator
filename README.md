# IQE Agent Orchestrator

A runnable **CI-failure triage pipeline**: one orchestrator (Python + LangGraph), twelve
mode-scoped agents behind strict message contracts (mock reference implementations included,
real consumers plug in interchangeably), a Vue 3 SPA, a 3D operations big-screen, and an
optional in-container DSH assistant — all shipped as a single **all-in-one image** deployed
to three isolated environments.

> **Before you hack, read [AGENTS.md](AGENTS.md)** (zh): six architectural invariants,
> contract-change procedure, the坑 list, and hard collaboration rules.
> 中文用户可直接看[中文说明](#中文说明)与[功能说明](docs/功能说明.md)。

---

## Feature tour

The fastest way in: **Workbench → Tasks → Inspections**. Full screenshot tour (zh):
[docs/功能说明.md](docs/功能说明.md).

![Workbench](docs/images/01-dashboard.png)

### Workbench (`/ui/dashboard`)
Sticky-note wall of live system state — latest task progress with its stage track,
"needs attention" notes (DLQ backlog, blocked tasks, degraded plans) each linking to the
exact filtered page, per-mode agent lamps with queue backlogs, and durable ledger totals.

### Task ledger & detail (`/ui/tasks`, `/ui/tasks/:id`)
One-level ledger (legacy two-level sub-tasks were retired; migration `007`) keyed by a
**three-segment task id** (timestamp + dispatch random + sequence). Every task shows its
stage track, per-step attempts, evidence (log slices, reproduction bundles, verdicts), and
can be linked to multiple Harness sessions for follow-up work.

![Task detail](docs/images/03-task-detail.png)

### Inspection plans (`/ui/scans`) — scheduled scans & build watching
Five schedule strategies (`once / at / interval / daily / cron`) over plan entries with a
unified shape `{url, build?}`:

* **classic** — list of Jenkins job URLs, window scan over the last N hours;
* **triager (watch)** — a single job URL + build number. The build-number field is a
  combobox: hit *Refresh builds* to pull the recent builds (newest first, status-colored),
  or type any number / `auto` when nothing is fetchable.

![Triager modal with build picker](docs/images/06-scan-modal-triager-builds.png)

Watch semantics: each round the orchestrator just asks for the `building` flag of
`{url}{build}/api/json`. `building=false` **auto-stops the plan**; a `FAILURE` also files a
triage task straight into the pipeline. The contract is the acceptance gate — a receipt
without `building` blocks as `watch_bad_output` and retries until `max_watch_s`.
Details: [scenario S1](docs/architecture/views/01-场景视图.md#s1-盯构建watch--triager-类型),
[topic doc 15](docs/architecture/15-巡检统一下发条目与盯构建自动停止.md).

### Orchestration canvas (`/ui/workflows`)
Canvas drafts truly drive execution: publish → effective immediately; in-flight tasks stay
**pinned to their plan version**; the engine routes via `branch_map`. Same schema and same
V0–V9 validators as hand-written `workflows/*.yaml`.

### Agent settings & LLM config push (`/ui/agents`)
Per-mode agent configuration. Publishing an LLM config generation goes HTTP → model gateway
(authoritative, always-latest) → `ci.cfg.llm.<mode>` MQ push to a single agent → DSH follows
**without a restart**.

### Event Bus (`/ui/bus`)
Read/write console for 12 mode queue pairs (`q.agent.*` / `q.reply.*`), binding keys and
concurrency. Star-shaped broker accounts make other teams' queues unroutable at the broker
level ([topic doc 12](docs/architecture/12-队列按mode拆分与跨团队强制边界.md)).

### Reports & ops (`/ui/reports`, `/ui/ops`)
Daily/weekly/monthly rollups; component health, failure aggregation and the dead-letter
scene (drills available from the big-screen's poison-message control).

### DSH assistant (`/ui/`)
Chat-style session page for asking about tasks and mutating plans. In the all-in-one image
the assistant runs **in the same container** (loopback :3401, see
[openHarness/README.md](openHarness/README.md)); without `DSH_BASE` the page gracefully
degrades to a local rehearsal mode.

### 3D big screen (`:8080/bigscreen3d/`)
"Interstellar station" view of message flow: 12 buildings = 12 modes, messages as light
packets over a road network via WebSocket. Controls: pause, **inject cases**, **poison
messages**, speed/injection-rate/quality, camera, layer toggles.

![Big screen](docs/images/13-bigscreen3d.png)

### Bilingual UI
Every string lives in `web-ui/src/i18n/dicts/` (zh + en); one toggle switches the whole app.

---

## Core pipeline: 12 stages, 2 branches, 3 gates

Stages are carried by **12 modes** — one mode, one process, one dedicated queue pair
(`q.agent.<stage>.<mode>` + `q.reply.<stage>.<mode>`); local full stack = 13 processes.

```text
1 Monitor(scan) ─► 2 Triage(classify) ─► 3 Reviewer(gate1) ─┬─ internal ─► 4a Remediation(fix)
                                                            │              ─► 5a Reproduction(verify)
                                                            │              ─► 6a Reviewer(gate2) ─┐
                                                            └─ external ─► 4b Reproduction(evidence)
                                                                           ─► 5b Regression(check)
                                                                           ─► 6c Regression(bisect)
                                                                           ─► 7b Ticketing(create)
                                                                           ─► 8b Reviewer(gate3) ─┤
                                                                                                  ▼
                                                                             9 Reporting(case)
```

* Any gate may `needs_info` / `rework` (jump back, capped by `MAX_REVIEW_LOOPS=2`) or `reject`.
* Test-class failures (`test:*` signatures) skip controlled reproduction; evidence merges into 5b.
* Knowledge base is consulted at 2 / 4a / 6c and written back at 9.
* Agent business logic is fixture-driven mock, but **topology, plan validation, routing,
  idempotency, timeout-retry, gate rework, DLQ and accounting are all real**.

## Architecture at a glance (4+1)

| View | One-liner | Doc |
|---|---|---|
| **+1 Scenarios** | a failed build's full journey; watch, canvas, red/blue, drills | [01 · 场景视图](docs/architecture/views/01-场景视图.md) |
| **Logical** | layers, domain objects, contract-as-acceptance | [02 · 逻辑视图](docs/architecture/views/02-逻辑视图.md) |
| **Process** | 13 processes or one container; Dispatch-Await; watch state machine; failure semantics | [03 · 进程视图](docs/architecture/views/03-进程视图.md) |
| **Development** | self-contained sub-projects, dual common copies locked by gates | [04 · 开发视图](docs/architecture/views/04-开发视图.md) |
| **Physical** | 3 envs from one image on one host; release chain; rollback anchor | [05 · 物理视图](docs/architecture/views/05-物理视图.md) |

Index & reading paths: [views/README](docs/architecture/views/README.md) ·
one-page summary (zh): [docs/架构说明.md](docs/架构说明.md).

## Repository layout

| Module | What it is |
|---|---|
| [`orchestrator/`](orchestrator/README.md) | `iqe-orchestrator`: LangGraph engine, plan layer, inspections/watch, HTTP API, SPA hosting, migrations |
| [`agents/`](agents/README.md) | `iqe-agents`: consumer loop, contract validation, 4-layer idempotency, 8 stage packs × 12 modes |
| [`web-ui/`](web-ui/README.md) | Vue 3 + Naive UI SPA; `dist` hosted by the orchestrator at `/ui/*` |
| [`openHarness/`](openHarness/README.md) | DSH assistant package (profiles / skills / offline vendor) |
| `bigscreen3d/` · `demos/` | 3D big-screen assets · 8 self-contained single-file agent demos |
| `docs/` · `deploy/` | documentation tree · images & three-env deployment |

## Quick start (local, full stack)

```bash
make install-dev                     # editable-install both Python sub-projects
make web-ui                          # build SPA (served by the orchestrator at /ui/*)

# Middleware — pick one:
#   a) local docker (recommended): scripts/dev_infra.sh  → container "ci-dev-infra"
#   b) reuse the cluster: deploy/secrets.env already points at it
LOCAL_INFRA=1 bash scripts/run_local.sh   # 13 processes: orchestrator :8080 + agents :8101-8112

open http://127.0.0.1:8080/ui/       # UI + API on :8080 (no auth locally)
cd web-ui && npm run dev             # dev mode :5173/ui/ (proxies /api to 8080)
```

## Quality gates (minimum set after any code change)

```bash
make test              # unit + contract (incl. common-parity sha256, plan schema, watch branch)
make lint              # ruff across both sub-projects
make gen-check         # generated artifacts don't drift (stamp, bus-queues derivations)
make selfcheck         # behavior assertions for 8 stages / 12 modes + fixtures
make api-audit         # undocumented HTTP/client changes fail the build (pointer-checked)
make ui-check          # /api contract assertions against live data + empty DB
make test-integration  # against a running stack (ORCH_BASE_URL + PG_DSN)
```

## Deployment

One image (`deploy/build_allinone.sh`, tag `YYYYmmdd-HHMM-<sha>`) → Harbor →
`deploy/allinone_env.sh deploy dev|dev_red|dev_blue <TAG>` (or the two Jenkins jobs).
Environments dev/red/blue = NodePort **30680/30681/30684** on node `dell-r7625`
(172.31.0.3), fully isolated namespaces/PVCs/credentials. Rollback anchor lives outside the
SCM tree: `~/.iqe-allinone/allinone_prev` (override via `ALLINONE_PREV_FILE`).
Since 2026-12-08 mock agents are **out of the image** — consumers are external services.
Authoritative matrix & drill history: [deploy/THREE_ENVS.md](deploy/THREE_ENVS.md),
[11 · delivery chain](docs/architecture/11-前后端部署与交付链路.md).

## References

1. [docs/功能说明.md](docs/功能说明.md) — feature tour with 13 real screenshots (zh)
2. [docs/架构说明.md](docs/架构说明.md) — one-page 4+1 summary (zh)
3. [docs/architecture/views/](docs/architecture/views/README.md) — the five detailed views
   ([scenarios](docs/architecture/views/01-场景视图.md) ·
   [logical](docs/architecture/views/02-逻辑视图.md) ·
   [process](docs/architecture/views/03-进程视图.md) ·
   [development](docs/architecture/views/04-开发视图.md) ·
   [physical](docs/architecture/views/05-物理视图.md))
4. [docs/architecture/](docs/architecture/README.md) — topic docs 00–15 (bus contracts,
   LangGraph, data model, mode isolation, big-screen, inspection/watch, delivery…)
5. [docs/api/README.md](docs/api/README.md) + [CHANGELOG](docs/api/CHANGELOG.md) — northbound
   HTTP API, pointer-audited
6. [docs/operations.md](docs/operations.md) — operations manual & war stories
7. [AGENTS.md](AGENTS.md) — invariants and collaboration hard rules (zh)
8. [deploy/THREE_ENVS.md](deploy/THREE_ENVS.md) — three-environment deployment authority
9. [demos/README.md](demos/README.md) — single-file agent demos for integrators
10. [openHarness/README.md](openHarness/README.md) · [QUICKSTART](openHarness/QUICKSTART.md) — DSH assistant

---

## 中文说明

本项目是 CI Staging 失败分诊的可运行实现：**1 个编排层**（Python + LangGraph）+
**12 个按 mode 拆分的 Agent**（参考实现为夹具驱动 mock，真实消费者按同一契约即插即用）+
**Vue 3 中英文界面** + **3D 实时大屏** + 可选 **DSH 助手**（同镜像同容器）。
业务口径为「12 阶段、两条分支、三道闸门」；契约即验收，幂等/超时/回炉/DLQ/记账全真。

中文读者建议路径：[功能说明（截图版）](docs/功能说明.md) →
[架构说明（4+1 综述）](docs/架构说明.md) →
[五视图详解](docs/architecture/views/README.md) →
[AGENTS.md](AGENTS.md)（动手前必读）→ [运行手册](docs/operations.md)。
部署与环境矩阵见 [deploy/THREE_ENVS.md](deploy/THREE_ENVS.md)；
接口对接看 [docs/api/README.md](docs/api/README.md)。
