# 15 - Branch Status Sync Table (for Team B)

> **Snapshot date**: 2026-12-04
> **Baseline**: `develop = 0472fe4` (remote is the source of truth; no local-only commits/changes)
> **Purpose**: Interface baseline overview for Team B. Where older docs (07/12, etc.) conflict, the `develop` row in this document wins.

---

## 1. Must-Read for Team B (TL;DR)

1. **Top-priority breaking change: every envelope must carry a task identifier** (163e919)
   Every command sent to an Agent must have **at least one of `task_id` / `subtask_id` non-empty** (monitor scans carry only `task_id`; Case-style chains carry both); results are echoed back verbatim by `make_result`.
   Both consumption sides validate (`has_task_ref` is checked when Agents receive commands and when the orchestrator receives results). **A missing identifier is rejected with `basic.nack(requeue=False)` straight to the DLQ, classified as `missing_task_ref` — it never joins pairing, is never retried, and never lands in late.**
   Team B must self-check before publishing. Troubleshooting keys: log keyword `missing_task_ref`, counters `ci_results_missing_task_ref_total` and `ci_stage_results_total{status=rejected}`.
2. **All interface baselines follow develop=0472fe4**: 12 modes / 12+12 queues / per-mode accounts / the `subtask_id` field name. Any older spec document that conflicts is overridden by develop.
3. **The timeout/retry three-layer policy is unchanged this round** (plan step explicit value > nodes.json dispatch > global default). Team B's contract obligations are unchanged.

---

## 2. Branch Status Table (branches with independent increments only)

| Branch | Latest commit | Status | What it delivers |
|---|---|---|---|
| **develop** (0472fe4) | Dec 03 | **Mainline** | Queue-per-mode split (12 command + 12 reply queues, per-mode accounts `ci_agent_<stage>_<mode>`, 12 processes on ports 8101-8112); Case→task/subtask refactor (`case_id→subtask_id`); **envelope first-class `task_id`/`subtask_id` validation (missing → straight to DLQ)**; Jenkins inspection environment-tiering backend (environment CRUD / connectivity test + three-tier plans); manual workflow trigger (`POST /api/workflows/{key}/run` with optional start node); Event Bus page wired to real APIs (settings merged into the Agent page); legacy-DB migration compatibility (001 DO-ification + 004 rename hardening); bigscreen subtask display + queue ledger self-verification |
| **feature/jsd_webenglish** (efbf9f0) | Dec 04 | **Active, 4 commits ahead of develop** | Frontend experience line (60 files, +6207/-1099): site-wide i18n (Settings → General → Language); ledger sorted by taskid descending + a workflow stage rail per task; dashboard top half converted to a system-status sticky-note wall; "Plans" feature temporarily hidden (entry + route removed, code kept) |
| **dev_red_yzh** (5049e09) | Dec 02 | **Active, 26 commits ahead of develop** | Plan A: 12 standalone agent topology (stage.mode granularity, one dedicated command/reply queue + account per agent, 12 Deployments); **two new agent packages `regression_bisect` / `reproduction_evidence` (not in develop)**; mock_inject_triage with precise default payloads per (stage, action) for all 12 modes (12/12 direct-fire OK); ci-selfcheck 145 gate added to allinone build; three ops docs (onboarding / agent integration guide / verification hands-on) consolidated into a bilingual (EN/CN) handbook + triage agent reference skeleton (connects to the real MQ) |

> The remaining 9 branches have no independent increments and are omitted: `feature/jsd_orchestrator` (envelope first-class identifiers + manual workflow trigger, merged into develop via 0472fe4 this round); `feature/jsd_web_ui_3d` (only commit object 787b949 remains unmerged, but the same functionality was re-implemented in develop's 6dc475c with real APIs — **safe to discard**); `dev_blue`, `dev_red` (frozen snapshots, all blue/red-team work already in mainline); `feature/jsd_bigscreen_3d`, `feature/jsd_bigscreen_3d_bg` (3D bigscreen); `feature/jsd_orchestrator_backend` (queue parameters moved to config + Bus config page backend); `feature/jsd_web_ui` (Event Bus page frontend); `main` (release baseline, 97 commits behind develop).

---

## 3. develop Increment Details (1f68101 → 0472fe4, 8 commits, 58 files, +4402/-1801)

| Commit | Topic | Team B takeaway |
|---|---|---|
| 163e919 | feat(envelope): task identifiers become first-class envelope fields | **Breaking**. Schema adds `task_id`; command construction rejects missing identifiers at publish time; consumers `nack(requeue=False)` missing ones to DLQ; DLQ reason `missing_task_ref`; logs `cmd_published` / `result_consumed` / `step_result` print both `subtask_id` + `task_id`; field tables back-filled into docs 02/07 |
| 5066399 + af36aeb | feat(jenkins): full inspection environment-tiering backend | Environment CRUD / connectivity tests / three-tier plans (orchestrator side; no direct Team B action yet) |
| 075527b | feat(api): manually trigger one workflow | `POST /api/workflows/{key}/run`, optional start node |
| 6dc475c | feat(web-ui): Event Bus page wired to real APIs | Settings merged into Agent page + three-tier inspection frontend |
| 5b5d2a4 + 22195b3 | chore(common): back-fill the agents-side shared-layer copy | Removes the `bus_config` vs `config` drift; fixes the parity red light on develop |
| 0472fe4 | merge: feature/jsd_orchestrator into develop | Merge action for the above |

**Earlier rounds already merged** (the baseline Team B builds on): queue-per-mode split, Case→task/subtask refactor (contract stamp `level=breaking`), reporting.daily retirement (13→12 modes), legacy-DB migration compatibility, bigscreen_hub sweep fixing the `POST /api/scan` 500.

---

## 4. Active Unmerged Branch Details

### 4.1 feature/jsd_webenglish (frontend experience line, Dec 04)

- Fork point is close to develop HEAD (only 5 commits behind) — low risk, expected to merge soon
- Site-wide i18n: Settings → General → Language
- Ledger page: taskid-descending order + a workflow stage rail per task
- Dashboard: top half converted to a system-status sticky-note wall
- "Plans" temporarily hidden (entry + route removed, code kept)

### 4.2 dev_red_yzh (Plan A + agent increments, Dec 02)

- **Overlap risk with mainline**: its "12 standalone agent topology (Plan A)" and develop's merged queue-per-mode split are two implementations of the same goal — coordinate conflicts before merging
- **Pure increments (absent from develop)**: the `regression_bisect` and `reproduction_evidence` agent packages
- Ops value: precise 12-mode mock payloads (12/12 direct-fire OK), ci-selfcheck 145 gate, three ops docs + bilingual handbook (directly useful for Team B onboarding)
- Code size: 52 files, +1947/-1146 (plus a large volume of docs)

---

## 5. Team B Action Items

- [ ] Self-check before publishing: every command must carry `task_id` or `subtask_id` (at least one non-empty); results echoed back verbatim via `make_result`
- [ ] Consumer error path: confirm that messages missing a task identifier are handled with `basic.nack(requeue=False)` (to DLQ, no retry)
- [ ] Update troubleshooting playbook: DLQ reason `missing_task_ref`; log keyword `missing_task_ref`; counters `ci_results_missing_task_ref_total`, `ci_stage_results_total{status=rejected}`
- [ ] Refresh interface baselines: 12 modes / `q.agent.<stage>.<mode>` + `q.reply.<stage>.<mode>` / accounts `ci_agent_<stage>_<mode>` / `case_id→subtask_id`
- [ ] If bisect / evidence-retention capabilities are needed, track the merge progress of `regression_bisect` and `reproduction_evidence` on dev_red_yzh
- [ ] Timeout/retry obligations unchanged: publish the result before acking; self-check TTL expiry and reply `expired`; raise exceptions as Blocked (retryable) vs the other class; never set your own timeout/retry

---

## 6. Appendix: Status Definitions & Verification Commands

- "N ahead" = commits on the branch but not on develop (`git log --oneline origin/develop..origin/<b> | wc -l`)
- "N behind" = commits on develop but not on the branch (`git log --oneline origin/<b>..origin/develop | wc -l`)
- Refresh all branches: `git fetch origin '+refs/heads/*:refs/remotes/origin/*' --prune` (this repo has no refspec configured; the explicit spec is mandatory)
- Whether a patch already landed on mainline: `git cherry origin/develop origin/<b>` (`-` = present, `+` = absent)
