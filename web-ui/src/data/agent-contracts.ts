/**
 * 12 个 agent 阶段模式的输入 / 输出 JSON 契约 —— **离线兜底样例**。
 *
 * 页面启动即拉 ``GET /api/agents/contracts``：字段表（类型/必填/来源）与包内 mode_samples 样例都由
 * 后端从 ``stage-contracts.json`` + ``nodes.json`` 合出来，本文件的 12 条只在 orchestrator
 * 没起来时顶上，保证断网也能看结构（此时保存降级为本机存档）。
 * 接口见 docs/agent-contracts-api.md。
 */
import type { IconName } from "../components/icons";

export interface AgentContractField {
  name: string;
  type: string;
  required: boolean;
  nullable?: boolean;
  source: string;
  source_label: string;
  source_key?: string;
  enum?: unknown[];
}

export interface AgentContract {
  /** 阶段模式键（与 stage-contracts.json 的 stage.mode 对齐） */
  key: string;
  /** 中文名（导航与标题） */
  label: string;
  /** 所属 agent 进程 */
  agent: string;
  /** 模式名 */
  mode: string;
  /** 图标名（components/icons.ts） */
  icon: IconName;
  /** 一句话职责 */
  summary: string;
  /** 样例来源目录（包内 iqe_orchestrator/mode_samples/） */
  source: string;
  /** 当前生效的下发内容（后端：已定制优先，否则包内样例；均为完整 MQ 报文两段式 {orchestrator, agent}） */
  input: Record<string, unknown>;
  output: Record<string, unknown>;
  /** 后端包内样例原文（「恢复默认」回到这里；两段式口径见 docs/agent-contracts-api.md §2.1） */
  sampleInput?: Record<string, unknown>;
  sampleOutput?: Record<string, unknown>;
  /** 输入必填字段（缺失时校验给出告警） */
  requiredInput: string[];
  /** 输出必填字段 */
  requiredOutput: string[];
  /* ---- 以下字段由后端 GET /api/agents/contracts 补齐；本地兜底样例没有 ---- */
  /** 图上编号（1、2、3、4a…9） */
  order?: string;
  /** 英文职能名，如 "Monitor Agent" */
  name?: string;
  /** 图下方的职能标签，如 "Quality Gate 1 Approve Path" */
  role?: string;
  /** 泳道：entry / shared / internal / external / output */
  lane?: string;
  /** 图上三条职责 */
  duties?: string[];
  /** 默认字段表（类型/必填/是否可空/从哪来） */
  fields?: { input: AgentContractField[]; output: AgentContractField[] };
  /** 契约版本（账本） */
  contract?: { version: string | null; digest: string | null };
  /** default = 未定制；custom = 面板存过 */
  sourceKind?: "default" | "custom";
  updatedAt?: string | null;
}

export type ContractDirection = "input" | "output";

export const AGENT_CONTRACTS: AgentContract[] = [
  {
    key: "monitor.scan",
    label: "扫描监视",
    agent: "monitor",
    mode: "scan",
    icon: "gauge",
    summary: "定周期拉取 Jenkins 任务结果，产出观察项与计数，作为整条流水线的入口。",
    source: "01-monitor",
    input: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, "agent": {"scan_id": "01J8ZQ4V7K2M9XN3TPEYB6RD0F", "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78", "lookback": "15m", "url": "http://jenkins.local/job/os-staging/job/os-staging-test/", "build": null}},
    output: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "produced_by": "monitor", "duration_ms": 500}, "agent": {"scan_id": "01J8ZQ4V7K2M9XN3TPEYB6RD0F", "observations": [{"obs_id": "obs-01J8ZQ4V7K2M9XN3TPEYB6RD0F-1221", "source": "mock-jenkins", "job": "os-staging-image", "build": 1221, "result": "SUCCESS", "signal": "none", "signature": null, "noise_score": 0.0, "known_issue_ref": null, "promoted_reason": null, "suppressed": false, "log_excerpt": "Started by timer (nightly-warming)\nRunning on builder-07 in /tmp/jenkins-ws-77e1/os-staging-image\n[checkout] Cloning branch master (sha 8f3c1de) … done in 12s\n[stage: warming-构建] 产出 os-staging-image 2…", "evidence_refs": [], "context": {"mock_scenario": "new_failure"}}, {"obs_id": "obs-01J8ZQ4V7K2M9XN3TPEYB6RD0F-1222", "source": "mock-jenkins", "job": "os-staging-boot", "build": 1222, "result": "SUCCESS", "signal": "none", "signature": null, "noise_score": 0.0, "known_issue_ref": null, "promoted_reason": null, "suppressed": false, "log_excerpt": "Started by timer (warming-boot)\nRunning on sut-boot-02 (locked)\n[stage: boot-check] UEFI 引导成功，systemd 默认 target 就绪\n[stage: boot-check] journald 抓取 812 行，无告警\n耗时 6m44s\nFinished: SUCCESS", "evidence_refs": [], "context": {"mock_scenario": "new_failure"}}, {"obs_id": "obs-01J8ZQ4V7K2M9XN3TPEYB6RD0F-1223", "source": "mock-jenkins", "job": "os-staging-test", "build": 1223, "result": "FAILURE", "signal": "error", "signature": "driver:crash:877804487963", "noise_score": 0.0, "known_issue_ref": null, "promoted_reason": "new_failure_signature", "suppressed": false, "log_excerpt": "Started by upstream project os-staging-test #1221\nRunning on sut-gfx1151-01 (locked) in /tmp/ws-9f2c/os-staging-test\n[checkout] Cloning branch master (sha 5b91a02)\n[stage: kmod-load] 加载 amdgpu-dkms 24…", "evidence_refs": [{"kind": "log_excerpt", "uri": "db://evidence/1", "note": "build 1223 失败段"}], "context": {"mock_scenario": "new_failure", "failed_stage": "kernel-mode-suite", "locked_resource": "sut-gfx1151-01", "family": "driver:crash", "component": "driver", "scan_id": "01J8ZQ4V7K2M9XN3TPEYB6RD0F", "branch": "master", "duration_s": 1012, "started_at": "2026-11-25T04:20:00Z"}}], "counts": {"observed": 3, "promoted": 1, "suppressed": 0}, "scan_window": "15m", "source_status": [{"name": "mock-jenkins", "ok": true, "feed": "ci_feed/new_failure.json", "job_default": "os-staging-test"}]}},
    requiredInput: ["scan_id", "lookback", "url"],
    requiredOutput: ["scan_id", "observations", "counts"]
  },
  {
    key: "triage.classify",
    label: "分诊归因",
    agent: "triage",
    mode: "classify",
    icon: "filter",
    summary: "对失败做根因归类，判定 internal / external 走向，并给出置信度与关键帧。",
    source: "02-triage",
    input: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "build": 1223, "source": "mock-jenkins", "job": "os-staging-test", "signal": "error", "signature": "driver:crash:877804487963", "log_excerpt": "Started by upstream project os-staging-test #1221\nRunning on sut-gfx1151-01 (locked) in /tmp/ws-9f2c/os-staging-test\n[checkout] Cloning branch master (sha 5b91a02)\n[stage: kmod-load] 加载 amdgpu-dkms 24…", "context": {"mock_scenario": "new_failure", "failed_stage": "kernel-mode-suite", "locked_resource": "sut-gfx1151-01", "family": "driver:crash", "component": "driver", "scan_id": "01J8ZQ4V7K2M9XN3TPEYB6RD0F", "branch": "master", "duration_s": 1012, "started_at": "2026-11-25T04:20:00Z"}, "evidence_refs": [{"kind": "log_excerpt", "uri": "db://evidence/1", "note": "build 1223 失败段"}], "requested_focus": null}},
    output: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "produced_by": "triage", "duration_ms": 500}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "rca": "driver", "path": "external", "component": "driver", "os_stage": "staging-test", "signature": "driver:crash:877804487963", "duplicate_of": null, "confidence": 0.82, "key_frames": ["amdgpu: failed to process VM fault on ring gfx_0 (retry 1/3)", "[  412.881203] Kernel panic - not syncing: Fatal exception in interrupt", "dmesg 尾部：Oops 发生在 resume 之后 3s，模块版本 24.04.1", "Finished: FAILURE"], "routed_reason": "组件 driver 归属 产品/环境侧，预判走 external 路径（最终由闸门 1 决策）", "kb_refs": ["KB-ISSUE-001", "KB-PATCH-001"], "triage_notes": ["签名族 driver:crash（签名 driver:crash:877804487963）：错误簇集中在 driver 侧，根因判定 driver，置信度 0.82。", "排除 test / environment 类：蒸馏段内未见对应特征行（参考 SKILL 卡片 driver-failure-triage）。", "归属 OS 阶段 staging-test（job os-staging-test），影响 staging 流水线该环节。", "路径预判：external —— 组件 driver 归属 产品/环境侧，预判走 external 路径（最终由闸门 1 决策）。"], "evidence": [{"kind": "distilled_log", "uri": "db://evidence/2", "note": "LogDistiller logdistiller-mock/v1：779B → 549B（保留 9 行）"}, {"kind": "kb_lookup", "uri": "db://evidence/3", "note": "知识库命中 2 条（KB-ISSUE-001, KB-PATCH-001）"}, {"kind": "skill_card", "uri": "db://evidence/4", "note": "SKILL 卡片 driver-failure-triage（前 800 字）"}, {"kind": "triage_note", "uri": "db://evidence/5", "note": "分诊结论要点（供闸门 1、工单与报告引用）"}], "skill_refs": ["driver-failure-triage"], "llm_calls": 0}},
    requiredInput: ["task_id", "build", "source", "job", "signal", "signature", "log_excerpt", "context"],
    requiredOutput: ["task_id", "rca", "path", "component", "os_stage", "signature", "duplicate_of", "confidence"]
  },
  {
    key: "reviewer.gate1",
    label: "闸门一 · 分诊复核",
    agent: "reviewer",
    mode: "gate1",
    icon: "check",
    summary: "复核分诊结论是否成立（证据、置信度、路径可判定），决定放行或打回。",
    source: "03-gate1",
    input: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "build": 1223, "source": "mock-jenkins", "job": "os-staging-test", "rca": "driver", "component": "driver", "signature": "driver:crash:877804487963", "key_frames": ["amdgpu: failed to process VM fault on ring gfx_0 (retry 1/3)", "[  412.881203] Kernel panic - not syncing: Fatal exception in interrupt", "dmesg 尾部：Oops 发生在 resume 之后 3s，模块版本 24.04.1", "Finished: FAILURE"], "signal": "error", "path": "external", "confidence": 0.82, "evidence_count": 5, "loop_seq": 1, "requested_focus": null}},
    output: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "produced_by": "reviewer", "duration_ms": 500}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "gate": "gate1", "verdict": "approve", "decision": "external", "reason_code": "ok", "requested_info": [], "checks": [{"id": "evidence_present", "name": "任务已有证据引用", "pass": true, "detail": "证据 5 条，关键帧 5 条", "reason_code": null}, {"id": "triage_confident", "name": "分诊结论明确且置信度 >= 0.70", "pass": true, "detail": "rca=driver，置信度 0.82", "reason_code": null}, {"id": "path_known", "name": "失败归属可判定（internal / external）", "pass": true, "detail": "triage 预判路径=external，知识库 0 条依据", "reason_code": null}, {"id": "loop_not_exhausted", "name": "回炉轮次 <= 2", "pass": true, "detail": "当前第 1 轮（上限 2 轮）", "reason_code": null}], "quality_scores": {"evidence": 1.0, "consistency": 1.0, "path": 1.0, "checks_passed": 4, "checks_total": 4, "overall": 1.0}, "notes": "gate1 Mock 复核说明；第 1 轮机械预检 4/4 通过；结论 approve（ok）"}},
    requiredInput: ["task_id", "build", "source", "job", "rca", "component", "signature", "key_frames"],
    requiredOutput: ["task_id", "gate", "verdict", "decision", "reason_code", "requested_info", "checks", "quality_scores"]
  },
  {
    key: "remediation.fix",
    label: "内部修复",
    agent: "remediation",
    mode: "fix",
    icon: "bolt",
    summary: "内部路径的修复动作：最小改动、work item 跟踪、变更与证据留痕。",
    source: "04a-remediation",
    input: {"orchestrator": {"task_id": "demo-task-internal"}, "agent": {"task_id": "demo-task-internal", "build": 1243, "source": "mock-jenkins", "job": "os-staging-image", "rca": "environment", "component": "toolchain", "signature": "toolchain:compile-error:26e973278578", "key_frames": ["src/copy_engine.c:212:7: error: undefined reference to 'gfx_copy_engine_flush'", "src/copy_engine.c:219:11: error: 'copy_ctx' undeclared (first use in this function)", "Finished: FAILURE", "[stage: compile-userspace-lib] make -C userspace all"], "kb_fix_refs": ["KB-FIX-002"], "requested_focus": null}},
    output: {"orchestrator": {"task_id": "demo-task-internal", "produced_by": "remediation", "duration_ms": 500}, "agent": {"task_id": "demo-task-internal", "fixed": true, "change_type": "script", "target": "ci/scripts/staging_install.sh", "diff_summary": "在安装步骤前清理残留 workspace 并重装依赖；失败时回退到上一版脚本", "work_item_key": "ADO-4821", "work_item_url": "http://ado.mock/_workitems/edit/4821", "risk": "low", "adopted_from_kb": "KB-FIX-002", "notes": ["修复来源：知识库 KB-FIX-001（同类问题曾以相同方式修复）", "采纳知识库修复方案 KB-FIX-002（cc1plus 编译失败：补 -march 兼容参数或固定 toolchain 版本），改动落到 ci/scripts/staging_install.sh"], "evidence": [{"kind": "remediation_plan", "uri": "db://evidence/8", "note": "4a 修复已生成：ci/scripts/staging_install.sh（script/low）"}]}},
    requiredInput: ["task_id", "build", "source", "job", "rca", "component", "signature", "key_frames"],
    requiredOutput: ["task_id", "fixed", "change_type", "target", "diff_summary", "work_item_key", "work_item_url", "risk"]
  },
  {
    key: "reproduction.evidence",
    label: "复现取证",
    agent: "reproduction",
    mode: "evidence",
    icon: "inbox",
    summary: "面向 external 路径，在测试机上复跑并回收日志、矩阵与失败用例。",
    source: "04b-evidence",
    input: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "build": 1223, "source": "mock-jenkins", "job": "os-staging-test", "rca": "driver", "component": "driver", "signature": "driver:crash:877804487963", "key_frames": ["amdgpu: failed to process VM fault on ring gfx_0 (retry 1/3)", "[  412.881203] Kernel panic - not syncing: Fatal exception in interrupt", "dmesg 尾部：Oops 发生在 resume 之后 3s，模块版本 24.04.1", "Finished: FAILURE"], "requested_focus": null}},
    output: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "produced_by": "reproduction", "duration_ms": 500}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "mode": "evidence", "reproducible": "yes", "attempts": 2, "matrix": [{"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"}, {"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"}], "steps_summary": ["锁定 sut-gfx1151-01 机位", "以原参数重建 os-staging-test 同参任务", "执行 kernel-mode 用例集（12 例）", "抓取 dmesg 与 console 并做指纹比对"], "failing_tests": ["kernel-mode/queue_reinit", "kernel-mode/smu_ops"], "passing_tests": [], "fix_verified": null, "new_evidence": [{"kind": "repro_log", "uri": "db://evidence/7", "note": "[evidence] attempt 1 → fail"}, {"kind": "repro_log", "uri": "db://evidence/8", "note": "[evidence] attempt 2 → fail"}], "blocked_reason": null, "log_excerpt": "repro attempt 1: amdgpu GPU page fault at 0x7f10c0000000 vmid 1\nKernel panic - not syncing: Fatal exception in interrupt\nrepro attempt 2: 同一错误簇复现，dmesg 尾部 Oops 一致"}},
    requiredInput: ["task_id", "build", "source", "job", "rca", "component", "signature", "key_frames"],
    requiredOutput: ["task_id", "mode", "reproducible", "attempts", "matrix", "steps_summary", "failing_tests", "passing_tests"]
  },
  {
    key: "reproduction.verify",
    label: "修复验证",
    agent: "reproduction",
    mode: "verify",
    icon: "flask",
    summary: "验证补丁后是否真正修好，输出通过/失败用例与结论。",
    source: "05a-verify",
    input: {"orchestrator": {"task_id": "demo-task-internal"}, "agent": {"task_id": "demo-task-internal", "build": 1243, "source": "mock-jenkins", "job": "os-staging-image", "rca": "environment", "component": "toolchain", "signature": "toolchain:compile-error:26e973278578", "key_frames": ["src/copy_engine.c:212:7: error: undefined reference to 'gfx_copy_engine_flush'", "src/copy_engine.c:219:11: error: 'copy_ctx' undeclared (first use in this function)", "Finished: FAILURE", "[stage: compile-userspace-lib] make -C userspace all"], "requested_focus": null, "remediation": {"task_id": "demo-task-internal", "fixed": true, "change_type": "script", "target": "ci/scripts/staging_install.sh", "diff_summary": "在安装步骤前清理残留 workspace 并重装依赖；失败时回退到上一版脚本", "work_item_key": "ADO-4821", "work_item_url": "http://ado.mock/_workitems/edit/4821", "risk": "low", "adopted_from_kb": "KB-FIX-002", "notes": ["修复来源：知识库 KB-FIX-001（同类问题曾以相同方式修复）", "采纳知识库修复方案 KB-FIX-002（cc1plus 编译失败：补 -march 兼容参数或固定 toolchain 版本），改动落到 ci/scripts/staging_install.sh"], "evidence": [{"kind": "remediation_plan", "uri": "db://evidence/8", "note": "4a 修复已生成：ci/scripts/staging_install.sh（script/low）"}]}}},
    output: {"orchestrator": {"task_id": "demo-task-internal", "produced_by": "reproduction", "duration_ms": 500}, "agent": {"task_id": "demo-task-internal", "mode": "verify", "reproducible": "yes", "attempts": 3, "matrix": [{"os": "sut-target-os 24.04", "config": "patched", "outcome": "pass"}, {"os": "sut-target-os 24.04", "config": "patched", "outcome": "pass"}, {"os": "sut-target-os 24.04", "config": "patched", "outcome": "pass"}], "steps_summary": ["应用 4a 的脚本/配置修复", "原参数重跑同一用例集三次", "比对失败签名：原错误簇未再出现", "登记修复前后证据"], "failing_tests": [], "passing_tests": ["kernel-mode/queue_reinit", "kernel-mode/smu_ops"], "fix_verified": true, "new_evidence": [{"kind": "repro_log", "uri": "db://evidence/9", "note": "[verify] attempt 1 → pass"}, {"kind": "repro_log", "uri": "db://evidence/10", "note": "[verify] attempt 2 → pass"}, {"kind": "repro_log", "uri": "db://evidence/11", "note": "[verify] attempt 3 → pass"}], "blocked_reason": null, "log_excerpt": "verify attempt 1: 12/12 通过\nverify attempt 2: 12/12 通过\nverify attempt 3: 12/12 通过，无 amdgpu page fault"}},
    requiredInput: ["task_id", "build", "source", "job", "rca", "component", "signature", "key_frames"],
    requiredOutput: ["task_id", "mode", "reproducible", "attempts", "matrix", "steps_summary", "failing_tests", "passing_tests"]
  },
  {
    key: "regression.check",
    label: "回归判定",
    agent: "regression",
    mode: "check",
    icon: "replay",
    summary: "判断失败是否属于回归，定位变更窗口与候选补丁。",
    source: "05b-regression-check",
    input: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "build": 1223, "source": "mock-jenkins", "job": "os-staging-test", "rca": "driver", "component": "driver", "signature": "driver:crash:877804487963", "key_frames": ["amdgpu: failed to process VM fault on ring gfx_0 (retry 1/3)", "[  412.881203] Kernel panic - not syncing: Fatal exception in interrupt", "dmesg 尾部：Oops 发生在 resume 之后 3s，模块版本 24.04.1", "Finished: FAILURE"], "reproduction": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "mode": "evidence", "reproducible": "yes", "attempts": 2, "matrix": [{"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"}, {"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"}], "steps_summary": ["锁定 sut-gfx1151-01 机位", "以原参数重建 os-staging-test 同参任务", "执行 kernel-mode 用例集（12 例）", "抓取 dmesg 与 console 并做指纹比对"], "failing_tests": ["kernel-mode/queue_reinit", "kernel-mode/smu_ops"], "passing_tests": [], "fix_verified": null, "new_evidence": [{"kind": "repro_log", "uri": "db://evidence/7", "note": "[evidence] attempt 1 → fail"}, {"kind": "repro_log", "uri": "db://evidence/8", "note": "[evidence] attempt 2 → fail"}], "blocked_reason": null, "log_excerpt": "repro attempt 1: amdgpu GPU page fault at 0x7f10c0000000 vmid 1\nKernel panic - not syncing: Fatal exception in interrupt\nrepro attempt 2: 同一错误簇复现，dmesg 尾部 Oops 一致"}, "requested_focus": null}},
    output: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "produced_by": "regression", "duration_ms": 500}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "mode": "check", "is_regression": true, "baseline": "staging-pass-2026-11-24", "change_window": "a1b2c3d..f4e5d6a", "bisected": false, "guilty_patch": null, "candidates": [{"commit": "a1b2c3d", "title": "kmod: 初始化 smu_ops"}, {"commit": "b2c3d4e", "title": "ci: 调整 staging 安装顺序"}, {"commit": "f4e5d6a", "title": "docs: 更新 README"}], "evidence": [{"kind": "regression_check", "uri": "db://evidence/10", "note": "5b 回归判定：是回归（基线 staging-pass-2026-11-24）"}], "notes": ["基线运行通过，最近 3 个提交进入候选区间"]}},
    requiredInput: ["task_id", "build", "source", "job", "rca", "component", "signature", "key_frames"],
    requiredOutput: ["task_id", "mode", "is_regression", "baseline", "change_window", "bisected", "guilty_patch", "candidates"]
  },
  {
    key: "reviewer.gate2",
    label: "闸门二 · 复现复核",
    agent: "reviewer",
    mode: "gate2",
    icon: "check",
    summary: "复核复现/修复证据是否足以支撑下一步（建单或继续循环）。",
    source: "06a-gate2",
    input: {"orchestrator": {"task_id": "demo-task-internal"}, "agent": {"task_id": "demo-task-internal", "build": 1243, "source": "mock-jenkins", "job": "os-staging-image", "rca": "environment", "component": "toolchain", "signature": "toolchain:compile-error:26e973278578", "key_frames": ["src/copy_engine.c:212:7: error: undefined reference to 'gfx_copy_engine_flush'", "src/copy_engine.c:219:11: error: 'copy_ctx' undeclared (first use in this function)", "Finished: FAILURE", "[stage: compile-userspace-lib] make -C userspace all"], "signal": "error", "path": "internal", "confidence": 0.72, "evidence_count": 12, "loop_seq": 1, "requested_focus": null, "remediation": {"task_id": "demo-task-internal", "fixed": true, "change_type": "script", "target": "ci/scripts/staging_install.sh", "diff_summary": "在安装步骤前清理残留 workspace 并重装依赖；失败时回退到上一版脚本", "work_item_key": "ADO-4821", "work_item_url": "http://ado.mock/_workitems/edit/4821", "risk": "low", "adopted_from_kb": "KB-FIX-002", "notes": ["修复来源：知识库 KB-FIX-001（同类问题曾以相同方式修复）", "采纳知识库修复方案 KB-FIX-002（cc1plus 编译失败：补 -march 兼容参数或固定 toolchain 版本），改动落到 ci/scripts/staging_install.sh"], "evidence": [{"kind": "remediation_plan", "uri": "db://evidence/8", "note": "4a 修复已生成：ci/scripts/staging_install.sh（script/low）"}]}, "reproduction": {"task_id": "demo-task-internal", "mode": "verify", "reproducible": "yes", "attempts": 3, "matrix": [{"os": "sut-target-os 24.04", "config": "patched", "outcome": "pass"}, {"os": "sut-target-os 24.04", "config": "patched", "outcome": "pass"}, {"os": "sut-target-os 24.04", "config": "patched", "outcome": "pass"}], "steps_summary": ["应用 4a 的脚本/配置修复", "原参数重跑同一用例集三次", "比对失败签名：原错误簇未再出现", "登记修复前后证据"], "failing_tests": [], "passing_tests": ["kernel-mode/queue_reinit", "kernel-mode/smu_ops"], "fix_verified": true, "new_evidence": [{"kind": "repro_log", "uri": "db://evidence/9", "note": "[verify] attempt 1 → pass"}, {"kind": "repro_log", "uri": "db://evidence/10", "note": "[verify] attempt 2 → pass"}, {"kind": "repro_log", "uri": "db://evidence/11", "note": "[verify] attempt 3 → pass"}], "blocked_reason": null, "log_excerpt": "verify attempt 1: 12/12 通过\nverify attempt 2: 12/12 通过\nverify attempt 3: 12/12 通过，无 amdgpu page fault"}}},
    output: {"orchestrator": {"task_id": "demo-task-internal", "produced_by": "reviewer", "duration_ms": 500}, "agent": {"task_id": "demo-task-internal", "gate": "gate2", "verdict": "approve", "decision": "none", "reason_code": "ok", "requested_info": [], "checks": [{"id": "fix_applied", "name": "4a 已给出可用的修复改动", "pass": true, "detail": "fixed=True，change_type=script", "reason_code": null}, {"id": "change_target", "name": "修复目标明确", "pass": true, "detail": "target=ci/scripts/staging_install.sh，risk=low", "reason_code": null}, {"id": "verification_present", "name": "5a 验证阶段已执行", "pass": true, "detail": "reproduction.mode=verify，attempts=3", "reason_code": null}, {"id": "fix_verified", "name": "验证结论为「修复有效」", "pass": true, "detail": "fix_verified=True，reproducible=yes", "reason_code": null}], "quality_scores": {"evidence": 1.0, "consistency": 1.0, "path": 1.0, "checks_passed": 6, "checks_total": 6, "overall": 1.0}, "notes": "修复与验证证据一致，风险低；第 1 轮机械预检 6/6 通过；结论 approve（ok）"}},
    requiredInput: ["task_id", "build", "source", "job", "rca", "component", "signature", "key_frames"],
    requiredOutput: ["task_id", "gate", "verdict", "decision", "reason_code", "requested_info", "checks", "quality_scores"]
  },
  {
    key: "regression.bisect",
    label: "二分定位",
    agent: "regression",
    mode: "bisect",
    icon: "search",
    summary: "在候选补丁区间内二分，收敛到具体可疑提交。",
    source: "06c-bisect",
    input: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "build": 1223, "source": "mock-jenkins", "job": "os-staging-test", "rca": "driver", "component": "driver", "signature": "driver:crash:877804487963", "key_frames": ["amdgpu: failed to process VM fault on ring gfx_0 (retry 1/3)", "[  412.881203] Kernel panic - not syncing: Fatal exception in interrupt", "dmesg 尾部：Oops 发生在 resume 之后 3s，模块版本 24.04.1", "Finished: FAILURE"], "reproduction": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "mode": "evidence", "reproducible": "yes", "attempts": 2, "matrix": [{"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"}, {"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"}], "steps_summary": ["锁定 sut-gfx1151-01 机位", "以原参数重建 os-staging-test 同参任务", "执行 kernel-mode 用例集（12 例）", "抓取 dmesg 与 console 并做指纹比对"], "failing_tests": ["kernel-mode/queue_reinit", "kernel-mode/smu_ops"], "passing_tests": [], "fix_verified": null, "new_evidence": [{"kind": "repro_log", "uri": "db://evidence/7", "note": "[evidence] attempt 1 → fail"}, {"kind": "repro_log", "uri": "db://evidence/8", "note": "[evidence] attempt 2 → fail"}], "blocked_reason": null, "log_excerpt": "repro attempt 1: amdgpu GPU page fault at 0x7f10c0000000 vmid 1\nKernel panic - not syncing: Fatal exception in interrupt\nrepro attempt 2: 同一错误簇复现，dmesg 尾部 Oops 一致"}, "requested_focus": null, "baseline": "staging-pass-2026-11-24", "change_window": "a1b2c3d..f4e5d6a"}},
    output: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "produced_by": "regression", "duration_ms": 500}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "mode": "bisect", "is_regression": true, "baseline": "staging-pass-2026-11-24", "change_window": "a1b2c3d..f4e5d6a", "bisected": true, "guilty_patch": {"commit": "a1b2c3d", "pr": "PR-1187", "author": "wang.lei", "confidence": 0.86, "rationale": "在 a1b2c3d 上复现、在其父提交上通过；改动引入 smu_ops 未初始化"}, "candidates": [], "evidence": [{"kind": "regression_bisect", "uri": "db://evidence/11", "note": "6c 二分定位到 a1b2c3d"}], "notes": ["二分 3 轮定位到单提交"]}},
    requiredInput: ["task_id", "build", "source", "job", "rca", "component", "signature", "key_frames"],
    requiredOutput: ["task_id", "mode", "is_regression", "baseline", "change_window", "bisected", "guilty_patch", "candidates"]
  },
  {
    key: "ticketing.create",
    label: "工单建单",
    agent: "ticketing",
    mode: "create",
    icon: "file",
    summary: "把已确认的缺陷落到外部工单系统，回填单号、链接与优先级。",
    source: "07b-ticketing",
    input: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "build": 1223, "source": "mock-jenkins", "job": "os-staging-test", "rca": "driver", "component": "driver", "signature": "driver:crash:877804487963", "key_frames": ["amdgpu: failed to process VM fault on ring gfx_0 (retry 1/3)", "[  412.881203] Kernel panic - not syncing: Fatal exception in interrupt", "dmesg 尾部：Oops 发生在 resume 之后 3s，模块版本 24.04.1", "Finished: FAILURE"], "signal": "error", "path": "external", "reproduction": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "mode": "evidence", "reproducible": "yes", "attempts": 2, "matrix": [{"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"}, {"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"}], "steps_summary": ["锁定 sut-gfx1151-01 机位", "以原参数重建 os-staging-test 同参任务", "执行 kernel-mode 用例集（12 例）", "抓取 dmesg 与 console 并做指纹比对"], "failing_tests": ["kernel-mode/queue_reinit", "kernel-mode/smu_ops"], "passing_tests": [], "fix_verified": null, "new_evidence": [{"kind": "repro_log", "uri": "db://evidence/7", "note": "[evidence] attempt 1 → fail"}, {"kind": "repro_log", "uri": "db://evidence/8", "note": "[evidence] attempt 2 → fail"}], "blocked_reason": null, "log_excerpt": "repro attempt 1: amdgpu GPU page fault at 0x7f10c0000000 vmid 1\nKernel panic - not syncing: Fatal exception in interrupt\nrepro attempt 2: 同一错误簇复现，dmesg 尾部 Oops 一致"}, "regression": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "mode": "bisect", "is_regression": true, "baseline": "staging-pass-2026-11-24", "change_window": "a1b2c3d..f4e5d6a", "bisected": true, "guilty_patch": {"commit": "a1b2c3d", "pr": "PR-1187", "author": "wang.lei", "confidence": 0.86, "rationale": "在 a1b2c3d 上复现、在其父提交上通过；改动引入 smu_ops 未初始化"}, "candidates": [], "evidence": [{"kind": "regression_bisect", "uri": "db://evidence/11", "note": "6c 二分定位到 a1b2c3d"}], "notes": ["二分 3 轮定位到单提交"]}, "duplicate_of": null, "requested_focus": null}},
    output: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "produced_by": "ticketing", "duration_ms": 500}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "backend": "jira-mock", "external_key": "OST-1654", "url": "http://jira.mock/browse/OST-1654", "ticket_status": "created", "duplicate_of": null, "priority": "P1", "assignee_team": "OS-Driver", "linked_patches": ["a1b2c3d"], "sections": [{"key": "rca", "title": "根因结论", "content": "根因判定：driver（组件 driver，签名 driver:crash:877804487963）。"}, {"key": "repro", "title": "复现结论与矩阵", "content": "复现结论：yes（2 次）\n- sut-target-os 24.04 / default → fail\n- sut-target-os 24.04 / default → fail"}, {"key": "regression", "title": "回归判定与 guilty patch", "content": "判定为回归，guilty patch：a1b2c3d（PR-1187 / wang.lei，置信度 0.86）\n在 a1b2c3d 上复现、在其父提交上通过；改动引入 smu_ops 未初始化"}, {"key": "evidence", "title": "证据清单", "content": "- repro_log db://evidence/7 [evidence] attempt 1 → fail\n- repro_log db://evidence/8 [evidence] attempt 2 → fail"}], "audit": {"backend": "jira-mock", "autocreate": true, "project_key": "OST", "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "signature": "driver:crash:877804487963", "scenario": "new_failure", "dedup_source": "none", "routing_rule": "rca×reproducible×regression", "priority": "P1", "assignee_team": "OS-Driver"}}},
    requiredInput: ["task_id", "build", "source", "job", "rca", "component", "signature", "key_frames"],
    requiredOutput: ["task_id", "backend", "external_key", "url", "ticket_status", "duplicate_of", "priority", "assignee_team"]
  },
  {
    key: "reviewer.gate3",
    label: "闸门三 · 建单复核",
    agent: "reviewer",
    mode: "gate3",
    icon: "check",
    summary: "建单前最后一道复核：字段完整性、去重、影响面描述。",
    source: "08b-gate3",
    input: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "build": 1223, "source": "mock-jenkins", "job": "os-staging-test", "rca": "driver", "component": "driver", "signature": "driver:crash:877804487963", "key_frames": ["amdgpu: failed to process VM fault on ring gfx_0 (retry 1/3)", "[  412.881203] Kernel panic - not syncing: Fatal exception in interrupt", "dmesg 尾部：Oops 发生在 resume 之后 3s，模块版本 24.04.1", "Finished: FAILURE"], "signal": "error", "path": "external", "confidence": 0.82, "evidence_count": 12, "loop_seq": 1, "requested_focus": null, "reproduction": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "mode": "evidence", "reproducible": "yes", "attempts": 2, "matrix": [{"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"}, {"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"}], "steps_summary": ["锁定 sut-gfx1151-01 机位", "以原参数重建 os-staging-test 同参任务", "执行 kernel-mode 用例集（12 例）", "抓取 dmesg 与 console 并做指纹比对"], "failing_tests": ["kernel-mode/queue_reinit", "kernel-mode/smu_ops"], "passing_tests": [], "fix_verified": null, "new_evidence": [{"kind": "repro_log", "uri": "db://evidence/7", "note": "[evidence] attempt 1 → fail"}, {"kind": "repro_log", "uri": "db://evidence/8", "note": "[evidence] attempt 2 → fail"}], "blocked_reason": null, "log_excerpt": "repro attempt 1: amdgpu GPU page fault at 0x7f10c0000000 vmid 1\nKernel panic - not syncing: Fatal exception in interrupt\nrepro attempt 2: 同一错误簇复现，dmesg 尾部 Oops 一致"}, "regression": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "mode": "bisect", "is_regression": true, "baseline": "staging-pass-2026-11-24", "change_window": "a1b2c3d..f4e5d6a", "bisected": true, "guilty_patch": {"commit": "a1b2c3d", "pr": "PR-1187", "author": "wang.lei", "confidence": 0.86, "rationale": "在 a1b2c3d 上复现、在其父提交上通过；改动引入 smu_ops 未初始化"}, "candidates": [], "evidence": [{"kind": "regression_bisect", "uri": "db://evidence/11", "note": "6c 二分定位到 a1b2c3d"}], "notes": ["二分 3 轮定位到单提交"]}, "ticketing": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "backend": "jira-mock", "external_key": "OST-1654", "url": "http://jira.mock/browse/OST-1654", "ticket_status": "created", "duplicate_of": null, "priority": "P1", "assignee_team": "OS-Driver", "linked_patches": ["a1b2c3d"], "sections": [{"key": "rca", "title": "根因结论", "content": "根因判定：driver（组件 driver，签名 driver:crash:877804487963）。"}, {"key": "repro", "title": "复现结论与矩阵", "content": "复现结论：yes（2 次）\n- sut-target-os 24.04 / default → fail\n- sut-target-os 24.04 / default → fail"}, {"key": "regression", "title": "回归判定与 guilty patch", "content": "判定为回归，guilty patch：a1b2c3d（PR-1187 / wang.lei，置信度 0.86）\n在 a1b2c3d 上复现、在其父提交上通过；改动引入 smu_ops 未初始化"}, {"key": "evidence", "title": "证据清单", "content": "- repro_log db://evidence/7 [evidence] attempt 1 → fail\n- repro_log db://evidence/8 [evidence] attempt 2 → fail"}], "audit": {"backend": "jira-mock", "autocreate": true, "project_key": "OST", "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "signature": "driver:crash:877804487963", "scenario": "new_failure", "dedup_source": "none", "routing_rule": "rca×reproducible×regression", "priority": "P1", "assignee_team": "OS-Driver"}}}},
    output: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "produced_by": "reviewer", "duration_ms": 500}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "gate": "gate3", "verdict": "approve", "decision": "none", "reason_code": "ok", "requested_info": [], "checks": [{"id": "ticket_status", "name": "工单已创建或已关联", "pass": true, "detail": "ticket_status=created，external_key=OST-1654", "reason_code": null}, {"id": "ticket_sections", "name": "工单包含 rca / repro / evidence 且非空", "pass": true, "detail": "缺失或为空的段落：无", "reason_code": null}, {"id": "owner_assigned", "name": "责任团队已指派", "pass": true, "detail": "assignee_team=OS-Driver，priority=P1", "reason_code": null}, {"id": "duplicate_consistent", "name": "重复工单关系自洽", "pass": true, "detail": "ticket_status=created，duplicate_of=None", "reason_code": null}], "quality_scores": {"evidence": 1.0, "consistency": 1.0, "path": 1.0, "checks_passed": 5, "checks_total": 5, "overall": 1.0}, "notes": "根因、复现、补丁、责任人齐备；第 1 轮机械预检 5/5 通过；结论 approve（ok）"}},
    requiredInput: ["task_id", "build", "source", "job", "rca", "component", "signature", "key_frames"],
    requiredOutput: ["task_id", "gate", "verdict", "decision", "reason_code", "requested_info", "checks", "quality_scores"]
  },
  {
    key: "reporting.task",
    label: "报告收口",
    agent: "reporting",
    mode: "case",
    icon: "report",
    summary: "收口：把一条 case 的结论、指标与未决风险写进日报与知识库。",
    source: "09-reporting",
    input: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "day": null}},
    output: {"orchestrator": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "produced_by": "reporting", "duration_ms": 500}, "agent": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "day": "2026-11-27", "report_md": "# 任务结案报告 task_20261125091203181234567890123456_ab12cd34ef56ab78_0\n\n## 结论摘要\n- 状态：**reported**（signal=error，job=os-staging-test#1223）\n- 签名：`driver:crash:877804487963`\n- 根因：**driver**（置信度 0.82，组件 driver，OS 阶段 staging-test）\n- 分流：**external…", "metrics": {"task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0", "status": "reported", "signal": "error", "job": "os-staging-test", "build": 1223, "signature": "driver:crash:877804487963", "plan_source": "workflow", "workflow_key": "s2_full_external", "path": "external", "rca": "driver", "confidence": 0.82, "verdicts": {"gate1": "approve", "gate2": "None", "gate3": "approve"}, "fix_verified": null, "reproducible": "yes", "is_regression": true, "guilty_patch": "a1b2c3d", "ticket_status": "created", "ticket_key": "OST-1654", "ticket_priority": "P1", "stages": [{"stage": "monitor", "mode": "scan", "status": "done", "ms": 120, "attempt": 1}, {"stage": "triage", "mode": "classify", "status": "done", "ms": 120, "attempt": 1}, {"stage": "reviewer", "mode": "gate1", "status": "done", "ms": 120, "attempt": 1}, {"stage": "reproduction", "mode": "evidence", "status": "done", "ms": 120, "attempt": 1}], "tat_ms": 960, "evidence_count": 13, "unresolved_count": 1}, "kb_writes": [{"kind": "failure", "component": "driver", "signature": "driver:crash:877804487963", "summary": "rca=driver，路径=external，置信度=0.82；签名族 driver:crash（签名 driver:crash:877804487963）：错误簇集中在 driver 侧，根因判定 driver，置信度 0.82。", "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, {"kind": "guilty_patch", "component": "driver", "signature": "driver:crash:877804487963", "summary": "a1b2c3d（PR-1187 / wang.lei）：在 a1b2c3d 上复现、在其父提交上通过；改动引入 smu_ops 未初始化", "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}, {"kind": "best_practice", "component": "driver", "signature": "driver:crash:877804487963", "summary": "该路径（external）通过闸门复核：gate2=None，gate3=approve", "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0"}]}},
    requiredInput: ["task_id", "day"],
    requiredOutput: ["task_id", "day", "report_md", "metrics", "kb_writes"]
  }
];
