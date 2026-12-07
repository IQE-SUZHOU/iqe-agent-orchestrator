#!/usr/bin/env python3
"""
③⑥⑧ reviewer —— 三道闸门（gate1 定路径 / gate2 验收修复 / gate3 验收工单）。

这是「单文件版」：不 import 仓库里的任何模块（没有 _mq_kit、没有 iqe_agents），
也不读仓库里的样本文件 —— 字段契约、夹具与 mock 算法全在这个文件里。
唯一的外部依赖是 aio_pika（其余都是标准库）。

路由
    ci.cmd.reviewer.<mode>  →  q.demo.reviewer  →  mock 处理  →  ci.result.reviewer

跑法（复制到哪里都能跑，不依赖当前目录）
    python demo.py                          # 全链路（默认 mode=gate1）
    python demo.py --mode gate2             # 换闸门
    python demo.py --serve                  # 只起消费端（真 Agent 视角），另开窗口跑 --send
    python demo.py --send                   # 只发一条命令并等结果
    python demo.py --send --poison envelope # 发毒消息，看它 nack 进 q.dlq
    python demo.py --scenario gate1_reject  # 换剧本（--list 能看到全部）
    python demo.py --list                   # 列 mode / step_id / mock 步骤
    python demo.py --as-agent               # 用生产队列 q.agent.reviewer + Agent 账号口径

MQ 地址必须先配置（本文件不内置兜底地址）
    export AMQP_URL='amqp://<user>:<pass>@<host>:5672/<vhost>'
    python demo.py --check                  # 只验配置 / 连通 / 权限，不消费不发消息
没配置时任何会连 broker 的路径都会打印配置指引并 rc=2；--list 照样能看契约。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import random
import re
import time
import unicodedata
import uuid

import aio_pika
from aio_pika import DeliveryMode, ExchangeType, Message

# ============================================================ 0. 这个 Agent 的常量
STAGE = "reviewer"
TITLE = "③⑥⑧ 三道闸门"
SVC = "ci-agent-reviewer"
PREFETCH = 4

MODES = ["gate1", "gate2", "gate3"]
STEPS = {"gate1": "g1", "gate2": "g2", "gate3": "g3"}
DEFAULT_MODE = "gate1"
DEFAULT_SCENARIO = {"gate1": "default", "gate2": "default", "gate3": "default"}

# ⑦ mock 的三步（每道闸门都是「取上游结论 → 跑机械 check → 出 verdict」）
FLOWS = {
    "gate1": [
        "读 monitor/triage 产出与编排层回填的 evidence_count",
        "跑 4 项机械 check（证据量、置信度≥0.70、path 与 rca 一致、必备字段齐）",
        "出 verdict=approve|needs_info|rework|reject，approve 时 decision=path",
    ],
    "gate2": [
        "读 remediation 与 reproduction 的结论（fixed / fix_verified / risk）",
        "跑 6 项 check（修复已应用、已验证、证据够、没被阻断、复现留痕、风险可控）",
        "出 verdict：不过就 rework 并写清 requested_info 要上游补什么",
    ],
    "gate3": [
        "读 ticketing + regression + reproduction",
        "跑 4 项 check（工单已建、正文 rca/repro/evidence 齐、责任团队已定、去重结论一致）",
        "出 verdict：缺料给 needs_info + requested_info，重复单直接 reject",
    ],
}

# ⑥⑧ 两步的必填清单，抄的是 stage-contracts.json 的 required
REQUIRED_INPUT = {
    "gate1": [
        "task_id",
        "component",
        "confidence",
        "evidence_count",
        "job",
        "key_frames",
        "path",
        "rca",
        "signal",
        "signature",
        "source",
    ],
    "gate2": [
        "task_id",
        "component",
        "confidence",
        "evidence_count",
        "job",
        "key_frames",
        "path",
        "rca",
        "remediation",
        "reproduction",
        "signal",
        "signature",
        "source",
    ],
    "gate3": [
        "task_id",
        "component",
        "confidence",
        "evidence_count",
        "job",
        "key_frames",
        "path",
        "rca",
        "regression",
        "reproduction",
        "signal",
        "signature",
        "source",
        "ticketing",
    ],
}
REQUIRED_OUTPUT = {
    "gate1": [
        "task_id",
        "checks",
        "decision",
        "gate",
        "notes",
        "quality_scores",
        "reason_code",
        "requested_info",
        "verdict",
    ],
    "gate2": [
        "task_id",
        "checks",
        "decision",
        "gate",
        "notes",
        "quality_scores",
        "reason_code",
        "requested_info",
        "verdict",
    ],
    "gate3": [
        "task_id",
        "checks",
        "decision",
        "gate",
        "notes",
        "quality_scores",
        "reason_code",
        "requested_info",
        "verdict",
    ],
}
SUMMARY = {
    "gate1": ["gate", "verdict", "reason_code"],
    "gate2": ["gate", "verdict", "reason_code"],
    "gate3": ["gate", "verdict", "reason_code"],
}

SAMPLE = {
    "gate1": {
        "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0",
        "build": 1223,
        "source": "mock-jenkins",
        "job": "os-staging-test",
        "rca": "driver",
        "component": "driver",
        "signature": "driver:crash:877804487963",
        "key_frames": [
            "amdgpu: failed to process VM fault on ring gfx_0 (retry 1/3)",
            "[  412.881203] Kernel panic - not syncing: Fatal exception in interrupt",
            "dmesg 尾部：Oops 发生在 resume 之后 3s，模块版本 24.04.1",
            "Finished: FAILURE",
            "[stage: kernel-mode-suite] 运行 gfx1151 kernel-mode 用例集（12 例）",
        ],
        "signal": "error",
        "path": "external",
        "confidence": 0.82,
        "evidence_count": 5,
        "loop_seq": 1,
        "requested_focus": None,
    },
    "gate2": {
        "task_id": "demo-task-internal",
        "build": 1243,
        "source": "mock-jenkins",
        "job": "os-staging-image",
        "rca": "environment",
        "component": "toolchain",
        "signature": "toolchain:compile-error:26e973278578",
        "key_frames": [
            "src/copy_engine.c:212:7: error: undefined reference to " "'gfx_copy_engine_flush'",
            "src/copy_engine.c:219:11: error: 'copy_ctx' undeclared (first use in "
            "this function)",
            "Finished: FAILURE",
            "[stage: compile-userspace-lib] make -C userspace all",
            "gcc -O2 -fno-strict-aliasing -Iinclude -c src/copy_engine.c -o " "obj/copy_engine.o",
        ],
        "signal": "error",
        "path": "internal",
        "confidence": 0.72,
        "evidence_count": 12,
        "loop_seq": 1,
        "requested_focus": None,
        "remediation": {
            "task_id": "demo-task-internal",
            "fixed": True,
            "change_type": "script",
            "target": "ci/scripts/staging_install.sh",
            "diff_summary": "在安装步骤前清理残留 workspace 并重装依赖；失败时回退到上一版脚本",
            "work_item_key": "ADO-4821",
            "work_item_url": "http://ado.mock/_workitems/edit/4821",
            "risk": "low",
            "adopted_from_kb": "KB-FIX-002",
            "notes": [
                "修复来源：知识库 KB-FIX-001（同类问题曾以相同方式修复）",
                "采纳知识库修复方案 KB-FIX-002（cc1plus 编译失败：补 -march 兼容参数或固定 toolchain "
                "版本），改动落到 ci/scripts/staging_install.sh",
            ],
            "evidence": [
                {
                    "kind": "remediation_plan",
                    "uri": "db://evidence/8",
                    "note": "4a " "修复已生成：ci/scripts/staging_install.sh（script/low）",
                }
            ],
        },
        "reproduction": {
            "task_id": "demo-task-internal",
            "mode": "verify",
            "reproducible": "yes",
            "attempts": 3,
            "matrix": [
                {"os": "sut-target-os 24.04", "config": "patched", "outcome": "pass"},
                {"os": "sut-target-os 24.04", "config": "patched", "outcome": "pass"},
                {"os": "sut-target-os 24.04", "config": "patched", "outcome": "pass"},
            ],
            "steps_summary": [
                "应用 4a 的脚本/配置修复",
                "原参数重跑同一用例集三次",
                "比对失败签名：原错误簇未再出现",
                "登记修复前后证据",
            ],
            "failing_tests": [],
            "passing_tests": ["kernel-mode/queue_reinit", "kernel-mode/smu_ops"],
            "fix_verified": True,
            "new_evidence": [
                {
                    "kind": "repro_log",
                    "uri": "db://evidence/9",
                    "note": "[verify] attempt 1 → pass",
                },
                {
                    "kind": "repro_log",
                    "uri": "db://evidence/10",
                    "note": "[verify] attempt 2 → pass",
                },
                {
                    "kind": "repro_log",
                    "uri": "db://evidence/11",
                    "note": "[verify] attempt 3 → pass",
                },
            ],
            "blocked_reason": None,
            "log_excerpt": "verify attempt 1: 12/12 通过\n"
            "verify attempt 2: 12/12 通过\n"
            "verify attempt 3: 12/12 通过，无 amdgpu page fault",
        },
    },
    "gate3": {
        "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0",
        "build": 1223,
        "source": "mock-jenkins",
        "job": "os-staging-test",
        "rca": "driver",
        "component": "driver",
        "signature": "driver:crash:877804487963",
        "key_frames": [
            "amdgpu: failed to process VM fault on ring gfx_0 (retry 1/3)",
            "[  412.881203] Kernel panic - not syncing: Fatal exception in interrupt",
            "dmesg 尾部：Oops 发生在 resume 之后 3s，模块版本 24.04.1",
            "Finished: FAILURE",
            "[stage: kernel-mode-suite] 运行 gfx1151 kernel-mode 用例集（12 例）",
        ],
        "signal": "error",
        "path": "external",
        "confidence": 0.82,
        "evidence_count": 12,
        "loop_seq": 1,
        "requested_focus": None,
        "reproduction": {
            "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0",
            "mode": "evidence",
            "reproducible": "yes",
            "attempts": 2,
            "matrix": [
                {"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"},
                {"os": "sut-target-os 24.04", "config": "default", "outcome": "fail"},
            ],
            "steps_summary": [
                "锁定 sut-gfx1151-01 机位",
                "以原参数重建 os-staging-test 同参任务",
                "执行 kernel-mode 用例集（12 例）",
                "抓取 dmesg 与 console 并做指纹比对",
                "释放机位并登记制品",
            ],
            "failing_tests": ["kernel-mode/queue_reinit", "kernel-mode/smu_ops"],
            "passing_tests": [],
            "fix_verified": None,
            "new_evidence": [
                {
                    "kind": "repro_log",
                    "uri": "db://evidence/7",
                    "note": "[evidence] attempt 1 → fail",
                },
                {
                    "kind": "repro_log",
                    "uri": "db://evidence/8",
                    "note": "[evidence] attempt 2 → fail",
                },
            ],
            "blocked_reason": None,
            "log_excerpt": "repro attempt 1: amdgpu GPU page fault at "
            "0x7f10c0000000 vmid 1\n"
            "Kernel panic - not syncing: Fatal exception in "
            "interrupt\n"
            "repro attempt 2: 同一错误簇复现，dmesg 尾部 Oops 一致",
        },
        "regression": {
            "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0",
            "mode": "bisect",
            "is_regression": True,
            "baseline": "staging-pass-2026-11-24",
            "change_window": "a1b2c3d..f4e5d6a",
            "bisected": True,
            "guilty_patch": {
                "commit": "a1b2c3d",
                "pr": "PR-1187",
                "author": "wang.lei",
                "confidence": 0.86,
                "rationale": "在 a1b2c3d 上复现、在其父提交上通过；改动引入 smu_ops 未初始化",
            },
            "candidates": [],
            "evidence": [
                {
                    "kind": "regression_bisect",
                    "uri": "db://evidence/11",
                    "note": "6c 二分定位到 a1b2c3d",
                }
            ],
            "notes": ["二分 3 轮定位到单提交"],
        },
        "ticketing": {
            "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0",
            "backend": "jira-mock",
            "external_key": "OST-1654",
            "url": "http://jira.mock/browse/OST-1654",
            "ticket_status": "created",
            "duplicate_of": None,
            "priority": "P1",
            "assignee_team": "OS-Driver",
            "linked_patches": ["a1b2c3d"],
            "sections": [
                {
                    "key": "rca",
                    "title": "根因结论",
                    "content": "根因判定：driver（组件 driver，签名 "
                    "driver:crash:877804487963）。",
                },
                {
                    "key": "repro",
                    "title": "复现结论与矩阵",
                    "content": "复现结论：yes（2 次）\n"
                    "- sut-target-os 24.04 / default → fail\n"
                    "- sut-target-os 24.04 / default → fail",
                },
                {
                    "key": "regression",
                    "title": "回归判定与 guilty patch",
                    "content": "判定为回归，guilty patch：a1b2c3d（PR-1187 / "
                    "wang.lei，置信度 0.86）\n"
                    "在 a1b2c3d 上复现、在其父提交上通过；改动引入 smu_ops 未初始化",
                },
                {
                    "key": "evidence",
                    "title": "证据清单",
                    "content": "- repro_log db://evidence/7 [evidence] attempt "
                    "1 → fail\n"
                    "- repro_log db://evidence/8 [evidence] attempt "
                    "2 → fail",
                },
                {
                    "key": "impact",
                    "title": "影响面",
                    "content": "影响 job：os-staging-test#1223（OST "
                    "流水线）。同签名族在本次扫描内已合并处理。",
                },
                {
                    "key": "next_steps",
                    "title": "建议下一步",
                    "content": "建议：OS-Driver 复核 a1b2c3d 并决定回滚或补丁修复。",
                },
            ],
            "audit": {
                "backend": "jira-mock",
                "autocreate": True,
                "project_key": "OST",
                "task_id": "task_20261125091203181234567890123456_ab12cd34ef56ab78_0",
                "signature": "driver:crash:877804487963",
                "scenario": "new_failure",
                "dedup_source": "none",
                "routing_rule": "rca×reproducible×regression",
                "priority": "P1",
                "assignee_team": "OS-Driver",
            },
        },
    },
}

CONF_FLOOR = 0.70  # 闸门 1 的机械门槛：低于它一律要证据
EVIDENCE_FLOOR = 3  # 少于 3 条证据不给过
PATH_BY_RCA = {
    "driver": "external",
    "toolchain": "external",
    "test_script": "internal",
    "test_data": "internal",
    "environment": "internal",
    "infrastructure": "internal",
    "unknown": "internal",
}
TICKET_SECTIONS = ("rca", "repro", "evidence")  # 与 reviewer/playbook.REQUIRED_TICKET_SECTIONS 同源
TICKET_STATUS_OK = ("created", "drafted", "linked_duplicate")
REASON_BY_CHECK = {
    "ticket_status": "insufficient_evidence",
    "ticket_sections": "missing_ticket_sections",
    "owner_assigned": "wrong_owner",
    "duplicate_consistent": "duplicate_ticket",
}


def _checks(items: list[tuple[str, bool, str]]) -> list[dict]:
    return [{"name": name, "ok": ok, "detail": detail} for name, ok, detail in items]


def _verdict(
    checks: list[dict],
    *,
    approve: str,
    decision: str,
    fail_verdict: str,
    fail_code: str,
    requested: list[str] | None = None,
    notes: list[str] | None = None,
) -> tuple[str, str, list[str], str]:
    bad = [c for c in checks if not c["ok"]]
    if not bad:
        return "approve", "ok", [], decision
    code = bad[0]["name"] if fail_code == "auto" else fail_code
    req = requested or [f"{c['name']}: {c['detail']}" for c in bad]
    return fail_verdict, code, req, "none"


async def mock_process(
    mode: str, inp: dict, scenario: str, env: dict
) -> tuple[str, dict, list, dict | None]:
    """三道闸门共用一套壳：跑 check → 出 verdict/reason_code/requested_info。"""
    task_id = inp.get("task_id") or env.get("task_id") or "demo-task"
    evidence_count = int(inp.get("evidence_count") or 0)
    confidence = float(inp.get("confidence") or 0.0)
    rca = str(inp.get("rca") or "unknown")
    path = str(inp.get("path") or "none")
    notes: list[str] = [f"闸门 {mode}：rca={rca} path={path} conf={confidence} ev={evidence_count}"]

    if mode == "gate1":
        want_path = PATH_BY_RCA.get(rca, "internal")
        checks = _checks(
            [
                (
                    "evidence_sufficient",
                    evidence_count >= EVIDENCE_FLOOR,
                    f"evidence_count={evidence_count}（门槛 {EVIDENCE_FLOOR}）",
                ),
                (
                    "confidence_ok",
                    confidence >= CONF_FLOOR,
                    f"confidence={confidence}（门槛 {CONF_FLOOR}）",
                ),
                (
                    "path_consistent",
                    path == want_path,
                    f"path={path} 与 rca={rca} 期望的 {want_path} 不一致",
                ),
                (
                    "fields_ready",
                    all(inp.get(k) for k in ("job", "signature", "source", "component")),
                    "job/signature/source/component 有缺失",
                ),
            ]
        )
        if scenario == "mock_reject":
            verdict, code, req, decision = "reject", "mock_reject", [], "none"
            checks.append({"name": "manual_reject", "ok": False, "detail": "剧本 mock_reject"})
        elif scenario == "wrong_path":
            checks = [c if c["name"] != "path_consistent" else {**c, "ok": False} for c in checks]
            verdict, code, req, decision = "rework", "wrong_path", ["重新分诊 path"], "none"
        else:
            verdict, code, req, decision = _verdict(
                checks,
                approve="approve",
                decision=path,
                fail_verdict="needs_info",
                fail_code="insufficient_evidence",
                requested=[f"补证据：{c['detail']}" for c in checks if not c["ok"]],
            )
        out = {
            "task_id": task_id,
            "gate": "gate1",
            "verdict": verdict,
            "decision": decision,
            "reason_code": code,
            "requested_info": req,
            "checks": checks,
            "quality_scores": {
                "evidence": min(1.0, evidence_count / 6),
                "confidence": round(confidence, 2),
                "consistency": 1.0 if path == want_path else 0.4,
            },
            "notes": notes,
        }
        return "ok", out, [], None

    if mode == "gate2":
        remediation = inp.get("remediation") or {}
        reproduction = inp.get("reproduction") or {}
        fixed = bool(remediation.get("fixed"))
        verified = bool(reproduction.get("fix_verified"))
        blocked = reproduction.get("reproducible") == "blocked"
        checks = _checks(
            [
                ("fix_applied", fixed, f"remediation.fixed={fixed}"),
                ("fix_verified", verified, f"reproduction.fix_verified={verified}"),
                ("evidence_sufficient", evidence_count >= EVIDENCE_FLOOR, f"ev={evidence_count}"),
                ("not_blocked", not blocked, "复现被阻断，没有验证依据"),
                (
                    "repro_traceable",
                    int(reproduction.get("attempts") or 0) >= 1,
                    "复现日志缺 attempts",
                ),
                (
                    "risk_acceptable",
                    remediation.get("risk") != "high",
                    "risk=high 需要人工复核",
                ),
            ]
        )
        if scenario == "gate2_blocked":
            checks = [c if c["name"] != "not_blocked" else {**c, "ok": False} for c in checks]
        verdict, code, req, decision = _verdict(
            checks,
            approve="approve",
            decision="none",
            fail_verdict="needs_info" if blocked else "rework",
            fail_code="fix_not_verified",
        )
        if scenario == "gate2_reject":
            verdict, code, req = "reject", "mock_reject", []
            checks.append({"name": "manual_reject", "ok": False, "detail": "剧本 gate2_reject"})
        out = {
            "task_id": task_id,
            "gate": "gate2",
            "verdict": verdict,
            "decision": decision,
            "reason_code": code,
            "requested_info": req,
            "checks": checks,
            "quality_scores": {
                "fix": 1.0 if fixed else 0.0,
                "verification": 1.0 if verified else 0.0,
                "consistency": 1.0 if fixed == verified else 0.5,
            },
            "notes": [*notes, f"remediation.target={remediation.get('target')}"],
        }
        return "ok", out, [], None

    # gate3：验收工单能不能交出去（口径 = reviewer/playbook._gate3）
    ticketing = inp.get("ticketing") or {}
    sections = list(ticketing.get("sections") or [])
    filled = {str(s.get("key")) for s in sections if str(s.get("content") or "").strip()}
    missing = [k for k in TICKET_SECTIONS if k not in filled]
    if scenario == "gate3_needs_info":
        # 剧本：上游工单少写 repro 段 → 正文不齐 → needs_info / missing_ticket_sections
        sections = [s for s in sections if str(s.get("key")) != "repro"]
        filled = {str(s.get("key")) for s in sections if str(s.get("content") or "").strip()}
        missing = [k for k in TICKET_SECTIONS if k not in filled]
    status = ticketing.get("ticket_status")
    dup = status == "linked_duplicate" and bool(ticketing.get("duplicate_of"))
    checks = _checks(
        [
            (
                "ticket_status",
                status in TICKET_STATUS_OK,
                f"ticket_status={status or '未创建'}，external_key={ticketing.get('external_key')}",
            ),
            (
                "ticket_sections",
                not missing,
                f"缺失或为空的段落：{missing or '无'}",
            ),
            (
                "owner_assigned",
                bool(str(ticketing.get("assignee_team") or "").strip()),
                f"assignee_team={ticketing.get('assignee_team') or '未指派'}，"
                f"priority={ticketing.get('priority')}",
            ),
            (
                "duplicate_consistent",
                (not dup) or status == "linked_duplicate",
                f"ticket_status={status}，duplicate_of={ticketing.get('duplicate_of')}",
            ),
        ]
    )
    bad = [c for c in checks if not c["ok"]]
    if bad:
        verdict, code, req = (
            "needs_info",
            REASON_BY_CHECK.get(bad[0]["name"], "missing_ticket_sections"),
            [f"{c['name']}: {c['detail']}" for c in bad],
        )
    else:
        verdict, code, req = "approve", "ok", []
    if scenario == "gate3_duplicate":
        verdict, code, req = "reject", "duplicate_ticket", ["并入已有单，不再新建"]
    elif scenario == "gate3_mock_reject":
        verdict, code, req = "reject", "mock_reject", []
    out = {
        "task_id": task_id,
        "gate": "gate3",
        "verdict": verdict,
        "decision": "none",
        "reason_code": code,
        "requested_info": req,
        "checks": checks,
        "quality_scores": {
            "sections": round(1 - len(missing) / len(TICKET_SECTIONS), 2),
            "routing": 1.0 if ticketing.get("assignee_team") else 0.0,
            "regression": (
                1.0 if (inp.get("regression") or {}).get("is_regression") is not None else 0.3
            ),
        },
        "notes": [*notes, f"工单 {ticketing.get('external_key')} / {status}"],
    }
    return "ok", out, [], None


# ============================================================ 1. 信封（最小实现）
# 生产用 iqe_agents.common.envelope；这里只保留 demo 需要的那点校验，
# 目的是让「缺字段 / schema 不对 / idempotency_key 拼错」能在 ② 步被拦下。
CMD_EXCHANGE = "ci.cmd"
RESULT_EXCHANGE = "ci.result"
DLX_EXCHANGE = "ci.dlx"
DLQ_QUEUE = "q.dlq"
# MQ 地址只从环境读（--amqp > AMQP_URL），没配置就直接提示，不静默兜底。
# 下面是「k8s 里现成的 broker」样例，只出现在提示文案里：它连独立 ci-demo vhost，
# demo 的命令/毒消息不会投给生产 q.agent.*；口令是公开演示口令，不是生产凭据。
DEMO_USER = "ci_demo"
DEMO_PASS = "ci-demo-2026"
SUGGESTED_AMQP = f"amqp://{DEMO_USER}:{DEMO_PASS}@10.100.200.12:5672/ci-demo"
SCHEMA = "v1"
ENVELOPE_FIELDS = (
    "msg_id",
    "msg_type",
    "schema",
    "produced_at",
    "produced_by",
    "correlation_id",
    "run_id",
    "stage",
    "payload",
    "step_id",
    "attempt",
    "idempotency_key",
)


class BadEnvelope(ValueError):
    """信封不合法 → nack(requeue=False) 交给 DLX，绝不重投。"""


class Blocked(Exception):
    """业务上做不了（机位被占 / 依赖不可用）→ 回 status=blocked，不是 nack。"""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class MockRetry(Exception):
    """临时故障，值得重试 → 回 status=retryable，让编排层重新投递。"""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def now_iso() -> str:
    t = _now()
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def age_ms(env: dict) -> int:
    raw = str(env.get("produced_at") or "")
    try:
        produced = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return 0
    return max(0, int((_now() - produced).total_seconds() * 1000))


def dump(obj: dict) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def load(body: bytes) -> dict:
    try:
        env = json.loads(body)
    except ValueError as exc:
        raise BadEnvelope(f"不是合法 JSON：{exc}") from exc
    if not isinstance(env, dict):
        raise BadEnvelope("信封必须是 JSON 对象")
    missing = [k for k in ENVELOPE_FIELDS if k not in env]
    if missing:
        raise BadEnvelope(f"缺必填字段 {missing}")
    if env["schema"] != SCHEMA:
        raise BadEnvelope(f"schema={env['schema']!r} 不支持（只认 {SCHEMA}）")
    if env["msg_type"] not in ("command", "result", "event"):
        raise BadEnvelope(f"msg_type={env['msg_type']!r} 不认识")
    if not isinstance(env["payload"], dict):
        raise BadEnvelope("payload 必须是对象")
    want = f"{env['run_id']}:{env['step_id']}:{env['attempt']}"
    if env["idempotency_key"] != want:
        raise BadEnvelope(f"idempotency_key 应为 {want!r}")
    return env


def make_command(*, mode: str, input_obj: dict, task_id: str | None, scenario: str) -> dict:
    """编排层视角：一条命令 = stage + mode + input + 幂等键。"""
    step_id = f"{STEPS[mode]}_d{uuid.uuid4().hex[:4]}"
    run_id = f"R-demo-{task_id or STAGE}"
    return {
        "msg_id": uuid.uuid4().hex.upper()[:26],
        "msg_type": "command",
        "schema": SCHEMA,
        "produced_at": now_iso(),
        "produced_by": "orchestrator",
        "correlation_id": run_id,
        "run_id": run_id,
        "task_id": task_id,
        "stage": STAGE,
        "scenario_hint": scenario,
        "payload": {"mode": mode, "input": input_obj},
        "step_id": step_id,
        "attempt": 1,
        "idempotency_key": f"{run_id}:{step_id}:1",
        "ttl_ms": 900_000,
        "priority": 5,
    }


def make_result(
    *,
    command: dict,
    status: str,
    duration_ms: int,
    output: dict | None = None,
    error: dict | None = None,
    refs: list | None = None,
) -> dict:
    refs = refs or []
    payload: dict = {
        "stage": STAGE,
        "attempt": command["attempt"],
        "status": status,
        "duration_ms": duration_ms,
        "output": output if status == "ok" else None,
        "evidence_refs": refs,
    }
    if error:
        payload["error"] = error
    return {
        "msg_id": uuid.uuid4().hex.upper()[:26],
        "msg_type": "result",
        "schema": SCHEMA,
        "produced_at": now_iso(),
        "produced_by": STAGE,
        "correlation_id": command["correlation_id"],
        "run_id": command["run_id"],
        "task_id": command.get("task_id"),
        "stage": STAGE,
        "scenario_hint": command.get("scenario_hint"),
        "payload": payload,
        "evidence_refs": refs,
        "step_id": command["step_id"],
        "attempt": command["attempt"],
        "idempotency_key": command["idempotency_key"],
    }


# ============================================================ 2. 打印与校验小工具
def _pad(text: str, width: int) -> str:
    """按终端显示宽度补空格：中文是双宽，直接用 f-string 对齐会歪。"""
    shown = sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)
    return text + " " * max(1, width - shown)


def say(step: str, text: str, *, indent: int = 0) -> None:
    ts = dt.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    print(f"[{ts}] {' ' * indent}{_pad(step, 13)}{text}", flush=True)


def redact(url: str) -> str:
    return re.sub(r"(//[^:/@]+:)[^@]*(@)", r"\1***\2", url)


def whoami(url: str) -> str:
    m = re.match(r"[a-z+]+://([^:/@]+)(?::[^@]*)?@", url)
    return m.group(1) if m else "?"


def evidence(kind: str, note: str, uri: str | None = None) -> dict:
    return {"kind": kind, "uri": uri or f"db://demo/{uuid.uuid4().hex[:8]}", "note": note}


def summarize(mode: str, out: dict) -> dict:
    return {k: out.get(k) for k in SUMMARY[mode] if k in out}


def check_input(mode: str, inp: dict) -> None:
    """⑥ 入参契约：mode 归属 + required 清单（这里内联了契约文件里的 required）。"""
    if mode not in MODES:
        raise ValueError(f"stage={STAGE} 不接受 mode={mode!r}（允许 {MODES}）")
    if not isinstance(inp, dict):
        raise ValueError("payload.input 必须是对象")
    missing = [k for k in REQUIRED_INPUT[mode] if k not in inp]
    if missing:
        raise ValueError(f"payload.input 缺必填字段 {missing}")


def check_output(mode: str, out: dict) -> tuple[bool, str]:
    """⑧ 出参契约：生产是软校验只告警，demo 把它打出来好发现夹具写错。"""
    missing = [k for k in REQUIRED_OUTPUT[mode] if k not in out]
    return (not missing), ("" if not missing else f"缺字段 {missing}")


def _mock_delay() -> float:
    raw = os.environ.get("MOCK_DELAY_MS", "150:500")
    lo, _, hi = raw.partition(":")
    try:
        a, b = float(lo), float(hi or lo)
    except ValueError:
        a, b = 150.0, 500.0
    return random.uniform(min(a, b), max(a, b)) / 1000.0


class Idem:
    """生产是 Postgres stage_runs 的 claim + has_result；这里是内存版，语义不变。"""

    def __init__(self) -> None:
        self._state: dict[str, str] = {}

    def has_result(self, key: str) -> bool:
        return self._state.get(key, "").startswith("done")

    def claim(self, key: str) -> bool:
        if key in self._state:
            return False
        self._state[key] = "running"
        return True

    def finish(self, key: str, status: str) -> None:
        self._state[key] = f"done:{status}"


# ============================================================ 3. 消费端（Agent 视角）
def queue_args() -> dict:
    """与生产 bus._queue_args 同口径：必须带 DLX，否则 nack 的毒消息直接丢。"""
    return {
        "x-message-ttl": 3_600_000,
        "x-dead-letter-exchange": DLX_EXCHANGE,
        "x-dead-letter-routing-key": f"ci.dlq.{STAGE}",
    }


class AgentWorker:
    """订阅队列 → 十步处理 → 回 result → ack。"""

    def __init__(
        self, *, amqp_url: str, queue: str, as_agent: bool = False, count: int = 0
    ) -> None:
        self.amqp_url = amqp_url
        self.queue_name = queue
        self.as_agent = as_agent
        self.count_limit = count
        self.idem = Idem()
        self.ready = asyncio.Event()
        self.stopped = asyncio.Event()
        self.handled = 0
        self.last: dict = {}
        self._conn: aio_pika.abc.AbstractRobustConnection | None = None
        self._channel: aio_pika.abc.AbstractChannel | None = None
        self._queue: aio_pika.abc.AbstractQueue | None = None
        self._consumer = None
        self.result_ex = None
        self.cmd_ex = None

    async def start(self) -> None:
        self._conn = await aio_pika.connect_robust(
            self.amqp_url, heartbeat=60, connection_name=f"demo-agent-{STAGE}"
        )
        self._channel = await self._conn.channel(publisher_confirms=True)
        await self._channel.set_qos(prefetch_count=PREFETCH)
        self.result_ex = await self._channel.declare_exchange(
            RESULT_EXCHANGE, ExchangeType.TOPIC, durable=True
        )

        if self.as_agent:
            # Agent 账号只有 ci.result 的 configure 权限（见 deploy/setup_broker.py），
            # 队列只能 passive 声明，绑定由编排层统一建。
            self._queue = await self._channel.declare_queue(self.queue_name, passive=True)
            say("拓扑", f"{self.queue_name} 已存在（passive，绑 = ci.cmd.{STAGE}.#）")
        else:
            self.cmd_ex = await self._channel.declare_exchange(
                CMD_EXCHANGE, ExchangeType.TOPIC, durable=True
            )
            await self._channel.declare_exchange(DLX_EXCHANGE, ExchangeType.TOPIC, durable=True)
            # RabbitMQ 4.3+ 默认禁止 transient 非独占队列（transient_nonexcl_queues），
            # 所以 durable=True 是硬要求；auto_delete 保证 demo 退出后不残留。
            self._queue = await self._channel.declare_queue(
                self.queue_name, durable=True, auto_delete=True, arguments=queue_args()
            )
            await self._queue.bind(self.cmd_ex, routing_key=f"ci.cmd.{STAGE}.#")
            await self._ensure_dlq()
            say(
                "拓扑",
                f"声明 {self.queue_name}（durable+auto_delete，DLX=ci.dlx） ← ci.cmd.{STAGE}.#",
            )

        self._consumer = await self._queue.consume(self._on_message, no_ack=False)
        self.ready.set()

    async def _ensure_dlq(self) -> None:
        """lab 便利：nack 掉的消息能在 q.dlq 里看见（生产由编排层统一声明）。"""
        try:
            dlq = await self._channel.declare_queue(
                DLQ_QUEUE, durable=True, arguments={"x-message-ttl": 3_600_000}
            )
            dlx = await self._channel.declare_exchange(
                DLX_EXCHANGE, ExchangeType.TOPIC, durable=True
            )
            await dlq.bind(dlx, routing_key="ci.dlq.#")
        except Exception as exc:  # 没权限就用现成的，这条只是观察点
            say("拓扑", f"q.dlq 声明跳过（{str(exc)[:60]}）")

    async def stop(self) -> None:
        self.stopped.set()
        try:
            if self._consumer is not None:
                await self._consumer.cancel()
        except Exception:
            pass
        for closer in (self._channel, self._conn):
            try:
                if closer is not None:
                    await closer.close()
            except Exception:
                pass

    async def run_forever(self) -> None:
        await self.stopped.wait()

    async def _on_message(self, message: aio_pika.abc.AbstractIncomingMessage) -> None:
        t0 = time.perf_counter()
        say(
            "① 收消息",
            f"rk={message.routing_key} tag={message.delivery_tag} "
            f"redelivered={message.redelivered} {len(message.body)}B",
        )

        # ② 解信封：不合格就进 DLX，重投只会再失败一次
        try:
            env = load(message.body)
        except BadEnvelope as exc:
            say("② 解信封", f"失败：{str(exc)[:120]}")
            say("✗ 拒收", "nack(requeue=False) → ci.dlx → ci.dlq.* → q.dlq")
            await message.nack(requeue=False)
            await self._after()
            return

        key = env["idempotency_key"]
        mode = str((env.get("payload") or {}).get("mode") or "")
        say("② 解信封", f"msg_id={env['msg_id'][:8]}… key={key} age={age_ms(env)}ms")

        # ③ 过滤：不是命令、或不是发给本 stage 的，ack 丢掉（别占着队列）
        if env["msg_type"] != "command" or env["stage"] != STAGE:
            say("③ 过滤", f"msg_type={env['msg_type']} stage={env['stage']} → 不是给我的，ack")
            await message.ack()
            await self._after()
            return
        say("③ 过滤", f"msg_type=command stage={env['stage']} mode={mode} → 归我处理")

        # ④ TTL：过期不重跑，回 expired 让编排层决定
        ttl = int(env.get("ttl_ms") or 900_000)
        if age_ms(env) > ttl:
            say("④ TTL", f"age={age_ms(env)}ms > ttl={ttl}ms → 回 expired，不重跑")
            await self._respond(
                env,
                status="expired",
                duration_ms=0,
                error={"code": "timeout", "detail": "ttl expired"},
            )
            await message.ack()
            await self._after()
            return
        say("④ TTL", f"age={age_ms(env)}ms ≤ ttl={ttl}ms")

        # ⑤ 幂等：has_result 挡重投，claim 挡并发
        if self.idem.has_result(key):
            say("⑤ 幂等", f"{key} 已有结果 → 重复投递，ack 丢掉")
            await message.ack()
            await self._after()
            return
        if not self.idem.claim(key):
            say("⑤ 幂等", f"{key} 正在处理中 → 并发重复，ack 丢掉")
            await message.ack()
            await self._after()
            return
        say("⑤ 幂等", f"claim({key}) 成功，首次处理")

        # ⑥ 入参契约
        inp = (env.get("payload") or {}).get("input") or {}
        try:
            check_input(mode, inp)
        except ValueError as exc:
            say("⑥ 入参", f"违约：{exc}")
            say("✗ 拒收", "nack(requeue=False) → ci.dlx → q.dlq（毒消息，不重投）")
            await message.nack(requeue=False)
            await self._after()
            return
        say("⑥ 入参", f"mode={mode} 契约通过（task_id={env.get('task_id')}）")

        # ⑦ mock 处理
        status, output, refs, error = await self._run_mock(env, mode, inp)
        dur_ms = int((time.perf_counter() - t0) * 1000)

        # ⑧ 出参契约
        if status == "ok":
            ok, detail = check_output(mode, output)
            say(
                "⑧ 出参",
                f"契约{'通过' if ok else '失败：' + detail}"
                f"（{len(output)} 个字段，{len(refs)} 条 evidence）",
            )
        else:
            say("⑧ 出参", f"status={status} 无 output，跳过出参契约（生产也放行）")

        # ⑨ 回消息：confirm 之后才 ack；发布失败就不 ack，等 broker 重投
        published = await self._respond(
            env, status=status, duration_ms=dur_ms, output=output, error=error, refs=refs
        )
        if not published:
            say("✗ 未回消息", "publish 失败 → 不 ack，等 broker 重投（幂等层吸收重复）")
            await self._after()
            return

        # ⑩ ack
        await message.ack()
        say("⑩ ack", f"tag={message.delivery_tag}，处理耗时 {dur_ms}ms")
        self.idem.finish(key, status)
        self.last = {
            "mode": mode,
            "key": key,
            "status": status,
            "dur_ms": dur_ms,
            "evidence": len(refs),
        }
        await self._after()

    async def _run_mock(
        self, env: dict, mode: str, inp: dict
    ) -> tuple[str, dict, list, dict | None]:
        """⑦ 业务处理：本文件自带的夹具与算法（换实现就换这里的 mock_process）。"""
        scenario = env.get("scenario_hint") or DEFAULT_SCENARIO.get(mode, "default")
        flow = FLOWS[mode]
        say("⑦ mock", f"剧本 {STAGE}/{mode}（scenario={scenario}，{len(flow)} 步）")
        for i, step in enumerate(flow, 1):
            say("", f"{i}/{len(flow)} {step}", indent=2)

        await asyncio.sleep(_mock_delay())  # 模拟真实耗时（MOCK_DELAY_MS 可调）
        try:
            status, out, refs, err = await mock_process(mode, inp, scenario, env)
        except Blocked as exc:
            say("", f"   剧本主动阻断：{exc.code} — {exc.detail}")
            return "blocked", {}, [], {"code": exc.code, "detail": exc.detail}
        except MockRetry as exc:
            say("", f"   剧本要求重试：{exc.code} — {exc.detail}")
            return "retryable", {}, [], {"code": exc.code, "detail": exc.detail}
        except Exception as exc:
            say("", f"   剧本异常：{exc!r}")
            return "retryable", {}, [], {"code": "mock_fault", "detail": repr(exc)[:300]}

        if status == "ok":
            say("", f"   产出：{json.dumps(summarize(mode, out), ensure_ascii=False)}")
        return status, out, refs, err

    async def _respond(
        self,
        env: dict,
        *,
        status: str,
        duration_ms: int,
        output: dict | None = None,
        error: dict | None = None,
        refs: list | None = None,
    ) -> bool:
        result = make_result(
            command=env,
            status=status,
            duration_ms=duration_ms,
            output=output,
            error=error,
            refs=refs,
        )
        body = dump(result)
        msg = Message(
            body,
            delivery_mode=DeliveryMode.PERSISTENT,
            message_id=result["msg_id"],
            correlation_id=result["correlation_id"],
            headers={
                "idempotency_key": result["idempotency_key"],
                "task_id": result.get("task_id") or "",
                "attempt": result.get("attempt", 1),
            },
            content_type="application/json",
        )
        try:
            await self.result_ex.publish(msg, routing_key=f"ci.result.{STAGE}")
        except Exception as exc:
            say("⑨ 回消息", f"publish 失败：{exc!r}")
            return False
        say("⑨ 回消息", f"→ ci.result.{STAGE} status={status} {len(body)}B（publisher confirm）")
        return True

    async def _after(self) -> None:
        self.handled += 1
        if self.count_limit and self.handled >= self.count_limit:
            await asyncio.sleep(0.05)  # 让 ack 真正落地再退
            self.stopped.set()


# ============================================================ 4. 编排层（发送端视角）
async def _queue_exists(conn: aio_pika.abc.AbstractRobustConnection, name: str) -> bool:
    try:
        ch = await conn.channel()
        await ch.declare_queue(name, passive=True)
        await ch.close()
        return True
    except Exception:
        return False


async def send_command(
    mode: str,
    input_obj: dict,
    *,
    amqp_url: str,
    queue_hint: str,
    task_id: str | None,
    scenario: str,
    timeout: float,
    poison: str | None,
    probe_queue: bool,
) -> tuple[dict, dict | None]:
    env = make_command(mode=mode, input_obj=input_obj, task_id=task_id, scenario=scenario)
    body = dump(env)
    rk = f"ci.cmd.{STAGE}.{mode}"
    if poison == "envelope":
        body = b'{"msg_type": "command"}'  # 缺 stage/correlation_id/idempotency_key
        say("① 发命令", f"{rk} 毒消息（信封非法）{len(body)}B")
    elif poison == "mode":
        env["payload"]["mode"] = "not_my_mode"
        body = dump(env)
        say("① 发命令", f"{rk} 毒消息（mode 不属于本 stage）{len(body)}B")
    else:
        say("① 发命令", f"{rk} key={env['idempotency_key']} {len(body)}B")

    conn = await aio_pika.connect_robust(
        amqp_url, heartbeat=60, connection_name=f"demo-orch-{STAGE}"
    )
    try:
        if probe_queue and not await _queue_exists(conn, queue_hint):
            say("", f"   注意：{queue_hint} 不存在，消息可能没人消费（先跑 --serve）")
        ch = await conn.channel(publisher_confirms=True)
        cmd_ex = await ch.declare_exchange(CMD_EXCHANGE, ExchangeType.TOPIC, durable=True)
        result_ex = await ch.declare_exchange(RESULT_EXCHANGE, ExchangeType.TOPIC, durable=True)
        # 先建临时收件队列再发命令，避免结果比队列先到（生产里编排层常驻）
        inbox = await ch.declare_queue("", exclusive=True, auto_delete=True)
        await inbox.bind(result_ex, routing_key=f"ci.result.{STAGE}")

        await cmd_ex.publish(
            Message(
                body,
                delivery_mode=DeliveryMode.PERSISTENT,
                message_id=env["msg_id"],
                correlation_id=env["correlation_id"],
                headers={"idempotency_key": env["idempotency_key"]},
                content_type="application/json",
            ),
            routing_key=rk,
        )
        say("", "   publish confirm ok → 等 ci.result." + STAGE)

        if poison:
            say("", "   毒消息不会有结果（预期）：nack 后已进 ci.dlx")
            return env, None

        try:
            async with asyncio.timeout(timeout):
                async with inbox.iterator() as it:
                    async for message in it:
                        async with message.process():
                            result = load(message.body)
                            if result.get("idempotency_key") == env["idempotency_key"]:
                                return env, result
        except TimeoutError:
            return env, None
        return env, None
    finally:
        await conn.close()


# ============================================================ 5. CLI
def _print_header(mode: str, amqp_url: str, queue: str, action: str, source: str) -> None:
    print(f"=== {STAGE}/{mode}  {TITLE}（{SVC}）")
    print(f"    {action}")
    print(f"    队列: {queue}  ←  ci.cmd.{STAGE}.#    结果: ci.result.{STAGE}")
    print(
        f"    总线: {redact(amqp_url)}（来自 {source}）  身份: {whoami(amqp_url)}  prefetch={PREFETCH}"
    )


def _print_result(mode: str, result: dict | None, *, show_json: bool) -> int:
    if result is None:
        print("    结果: 超时未收到（确认 Agent 在跑、队列有消费者）")
        return 1
    payload = result.get("payload") or {}
    status = payload.get("status")
    print(
        f"    结果: status={status} produced_by={result.get('produced_by')} "
        f"dur={payload.get('duration_ms')}ms"
        f" evidence={len(payload.get('evidence_refs') or [])} 条"
    )
    if payload.get("error"):
        print(f"    错误: {json.dumps(payload['error'], ensure_ascii=False)}")
    if status != "ok":
        return 1
    out = payload.get("output") or {}
    ok, detail = check_output(mode, out)
    print(f"    输出: 契约{'通过' if ok else '失败 → ' + detail}")
    print(f"    摘要: {json.dumps(summarize(mode, out), ensure_ascii=False)}")
    if show_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def resolve_amqp(args: argparse.Namespace) -> tuple[str, str] | None:
    """MQ 地址只有两个来源：--amqp > AMQP_URL；都没有返回 None（不猜、不兜底）。"""
    if args.amqp:
        return args.amqp, "--amqp"
    env = os.environ.get("AMQP_URL", "").strip()
    return (env, "AMQP_URL") if env else None


def _mq_missing_hint() -> int:
    print("✗ 没有配置 MQ 连接地址，现在还不能测试（本 demo 每条路径都要连 broker）。")
    print()
    print("  任选一种方式配置（推荐 export，本终端一次配置一直有效）：")
    print(f"    export AMQP_URL='{SUGGESTED_AMQP}'")
    print(f"    python demo.py --amqp '{SUGGESTED_AMQP}'")
    print()
    print("  k8s 里现成的 broker：10.100.200.12:5672，vhost ci-demo，演示账号 ci_demo")
    print("  换自己的 broker：把 AMQP_URL 指过去（vhost 要能建 q.demo.<stage> 并绑 ci.cmd）")
    print("  配置好后先自检：python demo.py --check")
    print("  只看契约与 mock 步骤（不需要 MQ）：python demo.py --list")
    return 2


async def check_mq(args: argparse.Namespace) -> int:
    """只验证「配置 / 连通 / 权限」，不消费也不发消息。"""
    url, source = args.amqp_resolved, args.amqp_source
    print(f"MQ 配置：{source} → {redact(url)}")
    try:
        conn = await aio_pika.connect_robust(
            url, heartbeat=60, connection_name=f"demo-check-{STAGE}"
        )
    except Exception as exc:  # 这里就是要人话翻译各种连不上
        msg = str(exc)
        print(f"✗ 连不上 broker：{type(exc).__name__}: {msg[:140]}")
        if "ACCESS_REFUSED" in msg:
            print("  服务端拒绝登录：账号或口令错（远程登录还需该账号被允许 from 任意来源）")
        elif "Connection.Close" in msg:
            print("  服务端直接 Connection.Close：多半是 vhost 不存在，或该账号无权访问这个 vhost")
        elif "AMQPConnectionError" in type(exc).__name__ or "Connect call failed" in msg:
            print("  地址不通：检查 host:port，或有没有 port-forward / 网络策略")
        else:
            print("  常见原因：账号/口令错、vhost 不存在、地址不可达")
        return 2

    try:
        async with conn:
            ch = await conn.channel()
            cmd_ex = await ch.declare_exchange(CMD_EXCHANGE, ExchangeType.TOPIC, durable=True)
            await ch.declare_exchange(RESULT_EXCHANGE, ExchangeType.TOPIC, durable=True)
            await ch.declare_exchange(DLX_EXCHANGE, ExchangeType.TOPIC, durable=True)
            queue = await ch.declare_queue(
                f"q.demo.{STAGE}", durable=True, auto_delete=True, arguments=queue_args()
            )
            await queue.bind(cmd_ex, routing_key=f"ci.cmd.{STAGE}.#")
            try:
                await queue.delete(if_unused=True)  # 有人正在 --serve 就删不掉，留着即可
            except Exception:  # 清不掉不是失败
                pass
    except Exception as exc:  # 权限不足时同样要人话
        print(f"✗ 连上了但建不了拓扑（权限不够）：{type(exc).__name__}: {str(exc)[:140]}")
        print(f"  该账号至少需要：configure q.demo.{STAGE} / write ci.cmd / read ci.result")
        return 2

    print("✓ MQ 可用（vhost / 权限 / 交换机 / 队列 / 绑定 都正常），可以开始测试")
    return 0


async def _run(args: argparse.Namespace) -> int:
    amqp_url, source = args.amqp_resolved, args.amqp_source
    queue = args.queue or (f"q.agent.{STAGE}" if args.as_agent else f"q.demo.{STAGE}")
    mode = args.mode

    if args.serve:
        _print_header(mode, amqp_url, queue, "动作: 只起消费端（Agent 视角）", source)
        worker = AgentWorker(
            amqp_url=amqp_url, queue=queue, as_agent=args.as_agent, count=args.count
        )
        try:
            await worker.start()
        except Exception:
            await worker.stop()
            raise
        say("就绪", f"{SVC} 已订阅 {queue}，Ctrl-C 退出")
        try:
            await worker.run_forever()
        finally:
            await worker.stop()
        say("退出", f"共处理 {worker.handled} 条消息")
        return 0

    input_obj = dict(SAMPLE[mode])
    if args.task_id:
        input_obj["task_id"] = args.task_id
    task_id = args.task_id or input_obj.get("task_id")
    _print_header(
        mode,
        amqp_url,
        queue,
        "动作: 只当编排层（发命令 + 等结果）" if args.send else "动作: 全链路（消费端 + 编排层）",
        source,
    )
    print(f"    输入: {json.dumps(input_obj, ensure_ascii=False)[:220]}")

    worker: AgentWorker | None = None
    if not args.send:
        worker = AgentWorker(amqp_url=amqp_url, queue=queue, as_agent=args.as_agent, count=1)
        try:
            await worker.start()
        except Exception:
            await worker.stop()
            raise

    try:
        t0 = time.perf_counter()
        _env, result = await send_command(
            mode,
            input_obj,
            amqp_url=amqp_url,
            queue_hint=queue,
            task_id=task_id,
            scenario=args.scenario or DEFAULT_SCENARIO.get(mode, "default"),
            timeout=args.timeout,
            poison=args.poison,
            probe_queue=args.send,
        )
        rtt = int((time.perf_counter() - t0) * 1000)
        if args.poison:
            say("往返", f"{rtt}ms：毒消息已被拒收（看 q.dlq 或管理台 :15673）")
            return 0
        say("往返", f"{rtt}ms（publish → 消费 → mock → 回消息 → 编排层收到）")
        return _print_result(mode, result, show_json=args.json)
    finally:
        if worker is not None:
            await asyncio.sleep(0.05)
            await worker.stop()


def main(default_mode: str) -> int:
    ap = argparse.ArgumentParser(description=f"{STAGE} agent 单文件 MQ demo（零仓库内依赖）")
    ap.add_argument("--mode", default=default_mode, choices=MODES)
    role = ap.add_mutually_exclusive_group()
    role.add_argument("--serve", action="store_true", help="只起消费端（Agent 视角）")
    role.add_argument("--send", action="store_true", help="只发命令并等结果（编排层视角）")
    ap.add_argument("--count", type=int, default=0, help="--serve 处理 N 条后退出（0=一直跑）")
    ap.add_argument("--poison", choices=["envelope", "mode"], help="发毒消息，演示进 DLX")
    ap.add_argument(
        "--queue", default=None, help="默认 q.demo.<stage>；--as-agent 时 q.agent.<stage>"
    )
    ap.add_argument("--as-agent", action="store_true", help="用生产队列 + Agent 账号口径")
    ap.add_argument("--amqp", default=None, help="MQ 地址；不给则读 AMQP_URL（都没有会提示怎么配）")
    ap.add_argument("--task-id", default=None)
    ap.add_argument(
        "--scenario", default=None, help="剧本场景，如 gate1_reject / blocked_no_machine"
    )
    ap.add_argument("--timeout", type=float, default=30.0, help="等结果的秒数")
    ap.add_argument("--json", action="store_true", help="打印完整 result 信封")
    ap.add_argument("--list", action="store_true", help="列出 modes / step / mock 步骤")
    ap.add_argument("--check", action="store_true", help="只验配置/连通/权限，不消费不发消息")
    args = ap.parse_args()

    if args.list:
        print(f"{STAGE}  {TITLE}  （{SVC}，prefetch={PREFETCH}，队列 q.demo.{STAGE}）")
        for m in MODES:
            print(f"  mode={m:<8} step={STEPS[m]:<6} 默认场景={DEFAULT_SCENARIO.get(m, 'default')}")
            for i, step in enumerate(FLOWS[m], 1):
                print(f"      mock {i}: {step}")
        cfg = resolve_amqp(args)
        if cfg is None:
            print("  MQ:  未配置（--serve/--send 前先 export AMQP_URL，详见 --help）")
        else:
            print(f"  MQ:  已配置（{cfg[1]} → {redact(cfg[0])}）")
        return 0

    if args.send and args.as_agent:
        print("--as-agent 用的是 Agent 账号：它对 ci.cmd 没有 write 权限，发不了命令")
        print("要验证 Agent 账号口径请用 --serve；要发命令用默认账号（AMQP_URL 里的那个）")
        return 2

    resolved = resolve_amqp(args)
    if resolved is None:
        return _mq_missing_hint()
    args.amqp_resolved, args.amqp_source = resolved

    try:
        return asyncio.run(check_mq(args) if args.check else _run(args))
    except KeyboardInterrupt:
        print("\n中断退出")
        return 130
    except aio_pika.exceptions.AMQPError as exc:
        print(f"总线不可用：{exc!r}")
        print(f"  地址来源 {args.amqp_source}：{redact(args.amqp_resolved)}")
        if args.as_agent and "no queue" in str(exc).lower():
            print(f"  --as-agent 走 passive 声明 q.agent.{STAGE}，当前 vhost 里没这个队列")
            print("  演示用的 ci-demo vhost 只有 q.demo.*：去掉 --as-agent 就能跑")
            print("  要盯生产队列：--amqp 指到 vhost ci + 真实 Agent 账号（见 deploy/secrets.env）")
            return 2
        print("  常见原因：口令错、vhost 不存在、地址不可达")
        print("  自检：python demo.py --check（只验配置 / 连通 / 权限）")
        print("  集群 broker 是否可达：kubectl -n infra-database get svc rabbitmq")
        return 2


if __name__ == "__main__":
    raise SystemExit(main(DEFAULT_MODE))
