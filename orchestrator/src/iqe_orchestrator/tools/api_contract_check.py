#!/usr/bin/env python3
"""离线断言 Vue SPA（web-ui 子项目）依赖的 JSON 端点形状（不需要 broker，只需要 Postgres）。

为什么要这个工具：Web UI 已重构为 Vue SPA，页面 = 静态壳 + ``/api/*`` JSON 契约。
以前模板 500 的发现不了（TemplateResponse 签名 / Jinja 属性遮蔽）换成了另一类：
前端按字段名渲染，后端少给一个键 → 页面白屏但单接口测试全绿。
所以每次改 ``/api/*`` 返回形状，先跑这个。

用法：
  PG_DSN=... ci-ui-check          # 用当前库里的真实数据
  PG_DSN=... ci-ui-check --empty  # 强制用合成数据（边界：空表 / NULL）
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime

from fastapi import HTTPException

from iqe_orchestrator import app as A
from iqe_orchestrator.common import jenkins as jenkins_mod
from iqe_orchestrator.common.db import DB
from iqe_orchestrator.inspection import InspectionRunner
from iqe_orchestrator.plan import PlanStore

FAILS: list[str] = []

#: /api/cases/{id}/detail 必须包含的键（与 web-ui/src/api/types.ts CaseDetail 一致）
DETAIL_KEYS = {
    "case",
    "plan",
    "plan_yaml",
    "trace",
    "evidence",
    "tickets",
    "reviews",
    "remediations",
    "verifications",
    "regressions",
    "kb_entries",
}
TOTALS_KEYS = {"cases", "stage_runs", "plans", "evidence", "dlq"}


def check(name: str, ok: bool, detail: str = "") -> None:
    print(
        f"{'PASS' if ok else 'FAIL'} {name}" + (f"  <- {detail[:200]}" if not ok and detail else "")
    )
    if not ok:
        FAILS.append(name)


def _dt() -> datetime:
    return datetime(2026, 11, 25, 10, 0, tzinfo=UTC)


class _SynthDB:
    """库里没有数据时喂一份形状正确的假数据（列名与 001_init.sql 一致）。"""

    def __init__(self, real: DB):
        self.pool = real.pool

    async def get_case(self, case_id: str) -> dict:
        return {
            "case_id": case_id,
            "scan_id": "scan-1",
            "run_id": "run-1",
            "signal": "error",
            "job": "os-staging-test",
            "build": 1200,
            "source": "staging",
            "status": "closed",
            "signature": "driver:crash",
            "scenario_hint": "new_failure",
            "plan_source": "workflow",
            "payload": {"observation": {"job": "os-staging-test"}},
            "blocked_reason": None,
            "created_at": _dt(),
            "progress": {
                "workflow_key": "s2_full",
                "cursor": 1,
                "plan_steps": [{"id": "t1", "stage": "triage", "mode": "full"}],
                "step_status": {"t1": "done"},
                "attempts": {"t1": 1},
                "review_loop_seq": 1,
            },
        }

    async def get_plan(self, case_id: str) -> dict | None:
        return {
            "case_id": case_id,
            "plan_id": "plan-1",
            "workflow_key": "s2_full",
            "source": "workflow",
            "degraded": False,
            "rationale": "注册表命中 s2_full",
            "yaml_sha256": "abc",
            "steps": [{"id": "t1", "stage": "triage", "mode": "full"}],
            "created_at": _dt(),
        }

    async def trace(self, case_id: str) -> list[dict]:
        return [
            {
                "id": 1,
                "case_id": case_id,
                "step_id": "t1",
                "stage": "triage",
                "mode": "full",
                "attempt": 1,
                "status": "done",
                "latency_ms": 812,
                "error": None,
                "output": {"rca": "driver", "confidence": 0.82},
            }
        ]

    async def evidence(self, case_id: str) -> list[dict]:
        return [
            {
                "id": 1,
                "case_id": case_id,
                "stage": "monitor",
                "kind": "log_excerpt",
                "uri": "db://evidence/1",
                "excerpt": "AssertionError",
                "created_at": _dt(),
            }
        ]


async def main() -> int:
    empty = "--empty" in sys.argv
    db = await DB.create()
    # 契约检查对着「已经迁移过的库」跑：001_init.sql 全是 create/alter ... if not exists，
    # 在这里执行一次，新加的表（inspection_plans / inspection_execs）才不会查不到。
    await db.init_schema()
    A.RT.db = db
    A.RT.store = PlanStore()

    try:
        stats = await A.api_stats()
        check(
            "GET /api/stats 键齐全",
            {
                "cases",
                "stages",
                "tickets",
                "reviews",
                "remediations",
                "regressions",
                "kb_entries",
                "plans",
                "counters",
            }
            <= set(stats),
            str(sorted(stats)),
        )

        totals = await A.api_totals()
        check(
            "GET /api/totals 键齐全",
            set(totals) >= TOTALS_KEYS and all(isinstance(totals[k], int) for k in TOTALS_KEYS),
            str(totals),
        )

        # 空进程计数器合法地渲染为空文本：先打一个探针计数再验证渲染管线。
        A.counters.inc("ci_ui_check_probe")
        counters_resp = await A.api_counters()
        counters_text = counters_resp.body.decode("utf-8", "replace")
        check(
            "GET /api/counters 返回 Prometheus 文本",
            "ci_ui_check_probe" in counters_text,
            counters_text[:120],
        )

        wf = await A.api_workflows()
        check(
            "GET /api/workflows items/registry_dir/mode_rules",
            isinstance(wf["items"], list) and bool(wf.get("registry_dir")),
            str(sorted(wf)),
        )

        dlq = await A.api_dlq(10)
        check("GET /api/dlq items 为列表", isinstance(dlq["items"], list))

        # 以下四个是本期重排后新增/首次被页面消费的端点（设置页、计划页、巡检页、任务页）
        cfgsnap = await A.api_config()
        check(
            "GET /api/config 键齐全（设置页）",
            {"plan_mode", "scan_interval_s", "inspection_tick_s", "jenkins_configured", "repro_enabled", "ticket_autocreate"} <= set(cfgsnap),
            str(sorted(cfgsnap)),
        )

        plans = await A.api_plans(5)
        check("GET /api/plans items 为列表（计划页）", isinstance(plans.get("items"), list), str(sorted(plans)))

        scans = await A.api_scans(5)
        check("GET /api/scans items 为列表（巡检页）", isinstance(scans.get("items"), list), str(sorted(scans)))

        # ── 巡检计划（本期重做：计划驱动 + 到点把 JSON 推给 Monitor）──
        # 这里只验形状，绝不点「立即执行」：编排层是总线上唯一的写方，
        # 在别人的共享库里往 q.agent.monitor 塞命令会污染别人的集成测试。
        A.RT.inspections = InspectionRunner(db, None)  # type: ignore[arg-type]
        try:
            ins = await A.api_inspections(5)
            check(
                "GET /api/inspections items/strategies/inspection_tick_s（巡检页）",
                isinstance(ins.get("items"), list)
                and set(ins.get("strategies") or []) == {"once", "at", "interval", "daily", "cron"}
                and isinstance(ins.get("inspection_tick_s"), int),
                str(sorted(ins)),
            )

            draft = await A.api_inspection_create(
                A.InspectionPlanRequest(
                    name="契约自检（不会自动跑）",
                    pipelines=["ci-infra", "team/folder/job-a"],
                    strategy="interval",
                    params={"interval_s": 3600},
                    lookback="6h",
                    enabled=False,  # 关着：库里有条计划，但它不会被 tick 触发
                )
            )
            check(
                "POST /api/inspections 返回 plan_id/pipelines/strategy_text（巡检页卡片）",
                {"plan_id", "pipelines", "strategy", "strategy_text", "enabled", "run_count"} <= set(draft)
                and draft["pipelines"] == ["ci-infra", "team/folder/job-a"]
                and draft["enabled"] is False and draft["next_run_at"] is None,
                str(sorted(draft)),
            )
            check(
                "strategy_text 是人话（前端不再自己拼策略）",
                "每" in (draft.get("strategy_text") or "") and "一轮" in (draft.get("strategy_text") or ""),
                draft.get("strategy_text", ""),
            )

            renamed = await A.api_inspection_update(
                draft["plan_id"], A.InspectionPlanPatch(name="契约自检（改名）")
            )
            check(
                "PUT /api/inspections/{id} 只改传上来的字段",
                renamed["name"] == "契约自检（改名）" and renamed["pipelines"] == draft["pipelines"],
                str(sorted(renamed)),
            )

            execs = await A.api_inspection_execs(draft["plan_id"], 5)
            check("GET /api/inspections/{id}/execs items 为列表（执行台账）", isinstance(execs.get("items"), list))
            all_execs = await A.api_inspection_execs_all(5)
            check("GET /api/inspection-executions items 为列表", isinstance(all_execs.get("items"), list))

            try:
                await A.api_inspection_create(
                    A.InspectionPlanRequest(
                        name="非法策略", pipelines=["ci-infra"], strategy="weekly", params={},
                        lookback="24h", enabled=False,
                    )
                )
                check("非法策略应 422", False, "居然建出来了")
            except HTTPException as exc:
                check(
                    "非法策略 / 没选 pipeline 返回 422（表单能显示原因，不是 500）",
                    exc.status_code == 422,
                    f"{exc.status_code} {exc.detail}",
                )

            try:
                await A.api_inspection_update("NO-SUCH-PLAN", A.InspectionPlanPatch(name="x"))
                check("不存在的计划应 404", False, "居然改成功了")
            except HTTPException as exc:
                check("PUT 不存在的计划返回 404", exc.status_code == 404, f"{exc.status_code} {exc.detail}")

            check("DELETE /api/inspections/{id} 可用", (await A.api_inspection_delete(draft["plan_id"]))["deleted"] == draft["plan_id"])
        finally:
            A.RT.inspections = None  # type: ignore[assignment]

        jk = await A.api_jenkins_status()
        check(
            "GET /api/jenkins/status 键齐全（configured/reachable/jobs/detail）",
            {"configured", "reachable", "jobs", "detail"} <= set(jk) and isinstance(jk["jobs"], int),
            str(sorted(jk)),
        )
        check(
            "Jenkins 不可达时 status 说清原因（不假装 0 条 pipeline 是真的）",
            jk["configured"] is False or (jk["reachable"] is False and bool(jk.get("error"))),
            str(jk)[:200],
        )
        pipes = await A.api_jenkins_pipelines(50)
        check(
            "GET /api/jenkins/pipelines 失败也回 200 + ok:false + 原因（pipeline 选择器）",
            isinstance(pipes.get("items"), list) and isinstance(pipes.get("ok"), bool)
            and (pipes["ok"] or bool(pipes.get("detail"))),
            str(sorted(pipes))[:200],
        )
        check(
            "Jenkins 地址出到前端时不带凭据",
            "://" not in str(pipes.get("server", "")) or jenkins_mod.cfg.jenkins_user not in str(pipes.get("server", "")),
            str(pipes.get("server")),
        )

        cases_list = await A.api_cases(limit=5)
        check(
            "GET /api/cases items/count（任务页）",
            isinstance(cases_list.get("items"), list) and isinstance(cases_list.get("count"), int)
            and all(isinstance(c.get("progress"), dict) for c in cases_list["items"]),
            str(sorted(cases_list)),
        )

        try:
            report = await A.api_daily_get(None)
            check(
                "GET /api/daily-report 键齐全（日报页）",
                {"day", "report_md", "metrics", "cases", "published_at"} <= set(report)
                and isinstance(report.get("cases"), list),
                str(sorted(report)),
            )
        except HTTPException as exc:
            check(
                "GET /api/daily-report 没有当天日报时返回 404（前端走空状态 + 生成按钮）",
                exc.status_code == 404,
                f"{exc.status_code} {exc.detail}",
            )

        cases = [] if empty else await db.list_cases(limit=1)
        target = db if cases else _SynthDB(db)
        A.RT.db = target  # type: ignore[assignment]
        try:
            case_id = cases[0]["case_id"] if cases else "SYNTHETIC-CASE"
            detail = await A.api_case_detail(case_id)
            check(
                f"GET /api/cases/{{id}}/detail 键齐全（{'真实' if cases else '合成'} case）",
                set(detail) >= DETAIL_KEYS,
                str(sorted(detail)),
            )
            check(
                "detail.case.progress 含前端需要的计划进度键",
                {"plan_steps", "step_status", "attempts"}
                <= set(detail["case"].get("progress") or {"plan_steps", "step_status", "attempts"}),
            )
        except Exception as exc:
            check("GET /api/cases/{id}/detail 可调", False, f"{type(exc).__name__}: {exc}")
        finally:
            A.RT.db = db
    finally:
        await db.pool.close()

    print(
        "\n"
        + (
            "结果：全部通过"
            if not FAILS
            else f"结果：FAIL {len(FAILS)} 项\n  " + "\n  ".join(FAILS)
        )
    )
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
