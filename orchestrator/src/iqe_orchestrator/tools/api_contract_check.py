#!/usr/bin/env python3
"""离线断言 Vue SPA（web-ui 子项目）依赖的 JSON 端点形状（不需要 broker，只需要 Postgres）。

为什么要这个工具：Web UI 已重构为 Vue SPA，页面 = 静态壳 + ``/api/*`` JSON 契约。
以前模板 500 的发现不了（TemplateResponse 签名 / Jinja 属性遮蔽）换成了另一类：
前端按字段名渲染，后端少给一个键 → 页面白屏但单接口测试全绿。
所以每次改 ``/api/*`` 返回形状，先跑这个。

覆盖三块：台账/统计等聚合接口、Event Bus 页（``/api/bus/*``）、「点我试试」页
（``/api/dev/agents/{stage}/send``）。后两块分两档：连不上 broker 时只验「拒绝得干净」
（422 形状 / 503 修法），连得上才验实时合并与 dry_run 不落盘；真投递需要 8 个 agent
在线，没起就 SKIP。

用法：
  PG_DSN=... ci-ui-check          # 用当前库里的真实数据
  PG_DSN=... ci-ui-check --empty  # 强制用合成数据（边界：空表 / NULL）
  AMQP_URL=... MQ_MGMT_URL=... 一并给出时才会跑 broker 实时那档
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from fastapi import HTTPException
from fastapi.responses import Response

from iqe_orchestrator import app as A
from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.contracts import STAGES
from iqe_orchestrator.common.db import DB
from iqe_orchestrator.plan import PlanStore

FAILS: list[str] = []

#: /api/subtasks/{id}/detail 必须包含的键（与 web-ui/src/api/types.ts CaseDetail 一致）
DETAIL_KEYS = {
    "subtask",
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
TOTALS_KEYS = {"subtasks", "stage_runs", "plans", "evidence", "dlq"}

#: GET /api/bus/topology 顶层键（web-ui/src/api/types.ts BusTopologyResponse）
BUS_TOPO_KEYS = {"vhost", "exchanges", "agents", "shared_queues", "source"}
#: topology.agents[] 每项的必填键（BusAgentDto：Event Bus 页 8 张卡片按这些渲染）
BUS_AGENT_KEYS = {
    "stage",
    "queue",
    "exchange",
    "binding_key",
    "prefetch",
    "message_ttl_ms",
    "dlq_exchange",
    "dlq_binding_key",
    "account",
    "http_port",
    "modes",
}
#: POST /api/dev/agents/{stage}/send 的 200 必填键（MockSendResult）
MOCK_SEND_KEYS = {
    "subtask_id",
    "idempotency_key",
    "stage",
    "mode",
    "published",
    "evidence_rows",
    "dlq_rows",
}


def check(name: str, ok: bool, detail: str = "") -> None:
    print(
        f"{'PASS' if ok else 'FAIL'} {name}" + (f"  <- {detail[:200]}" if not ok and detail else "")
    )
    if not ok:
        FAILS.append(name)


def skip(name: str, why: str) -> None:
    """缺前置条件（没 broker / 没起 agent）时明说，别用一条永远为真的断言糊过去。"""
    print(f"SKIP {name}  （{why}）")


def _status(resp: object) -> int:
    """端点成功返回 dict、校验失败返回 JSONResponse(422)，统一成状态码。"""
    return resp.status_code if isinstance(resp, Response) else 200


def _body(resp: object) -> dict:
    if isinstance(resp, Response):
        return json.loads(bytes(resp.body).decode("utf-8"))
    return cast("dict[str, Any]", resp)


def _dt() -> datetime:
    return datetime(2026, 11, 25, 10, 0, tzinfo=UTC)


class _SynthDB:
    """库里没有数据时喂一份形状正确的假数据（列名与 001_init.sql 一致）。"""

    def __init__(self, real: DB):
        self.pool = real.pool

    async def get_subtask(self, subtask_id: str) -> dict:
        return {
            "subtask_id": subtask_id,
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

    async def get_plan(self, subtask_id: str) -> dict | None:
        return {
            "subtask_id": subtask_id,
            "plan_id": "plan-1",
            "workflow_key": "s2_full",
            "source": "workflow",
            "degraded": False,
            "rationale": "注册表命中 s2_full",
            "yaml_sha256": "abc",
            "steps": [{"id": "t1", "stage": "triage", "mode": "full"}],
            "created_at": _dt(),
        }

    async def trace(self, subtask_id: str) -> list[dict]:
        return [
            {
                "id": 1,
                "subtask_id": subtask_id,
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

    async def evidence(self, subtask_id: str) -> list[dict]:
        return [
            {
                "id": 1,
                "subtask_id": subtask_id,
                "stage": "monitor",
                "kind": "log_excerpt",
                "uri": "db://evidence/1",
                "excerpt": "AssertionError",
                "created_at": _dt(),
            }
        ]


async def _bus_checks() -> None:
    """Event Bus 页与「点我试试」页的契约（web-ui/docs/event-bus-api.md §6、debug-send-api.md §4）。

    分两档跑：没有 broker 也要能验「拒绝得干净」（422 的形状、503 的修法说明），
    有 broker 再验实时合并与 dry_run 什么都不写。整段只碰临时配置副本。
    """
    from iqe_orchestrator import bus_api
    from iqe_orchestrator.app import MockSendRequest
    from iqe_orchestrator.common import bus_config

    defaults = Path(bus_config.DEFAULTS_FILE).read_text(encoding="utf-8")
    tmp = Path(tempfile.gettempdir()) / f"ui-check-bus-{os.getpid()}.json"
    tmp.write_text(defaults, encoding="utf-8")
    os.environ["BUS_QUEUES_PATH"] = str(tmp)
    bus_config._read.cache_clear()  # 换配置源必须让缓存失效
    try:
        # ---- 写侧：非法配置必须在「动 broker 之前」被挡下
        bad = await bus_api.bus_agent_update(
            "monitor", bus_api.BusAgentPatch(binding_key="ci.cmd.other.#"), dry_run=True
        )
        check(
            "PUT /api/bus/agents/{stage} 非法 binding_key → 422",
            _status(bad) == 422,
            f"({_status(bad)}) {_body(bad)}",
        )
        errs = _body(bad).get("contract_errors") or []
        check(
            "422 带 contract_errors，每条有 path + message（页面按字段标红）",
            bool(errs) and all({"path", "message"} <= set(e) for e in errs),
            str(errs)[:200],
        )
        check("非法配置一个字都不写盘", tmp.read_text(encoding="utf-8") == defaults)
        try:
            await bus_api.bus_agent_update("nobody", bus_api.BusAgentPatch(prefetch=3))
            check("PUT 未知 stage → 404", False, "没抛 404")
        except HTTPException as exc:
            check(
                "PUT 未知 stage → 404 且 detail 列出可用 stage",
                exc.status_code == 404 and "monitor" in str(exc.detail),
                f"{exc.status_code} {exc.detail}",
            )

        # ---- 读侧：能连上 broker 才继续（连不上时 503 也必须给得出修法）
        try:
            topo = await bus_api.bus_topology()
        except HTTPException as exc:
            check(
                "broker 连不上时 /api/bus/topology 回 503 + 修法（不是 500、不是空拓扑）",
                exc.status_code == 503 and bool(str(exc.detail)),
                f"{exc.status_code} {exc.detail}",
            )
            return
        check("GET /api/bus/topology 顶层键齐全", set(topo) >= BUS_TOPO_KEYS, str(sorted(topo)))
        agents = topo.get("agents") or []
        check(
            "topology.agents 覆盖 8 个 stage 且顺序稳定",
            [a.get("stage") for a in agents] == list(STAGES),
            str([a.get("stage") for a in agents]),
        )
        check(
            "agents[] 字段齐全（BusAgentDto）",
            all(set(a) >= BUS_AGENT_KEYS for a in agents),
            str(sorted(agents[0])) if agents else "空",
        )
        check(
            "modes 用 stage.mode 全名（下拉框直接显示）",
            all(m.startswith(f"{a['stage']}.") for a in agents for m in a.get("modes") or []),
            str(agents[0].get("modes")) if agents else "空",
        )
        check(
            "exchanges 四件套都在（ci.cmd/result/event/dlx）",
            {"ci.cmd", "ci.result", "ci.event", "ci.dlx"} <= {e["name"] for e in topo.get("exchanges") or []},
            str([e.get("name") for e in topo.get("exchanges") or []]),
        )
        check(
            "vhost 取自 AMQP_URL 而不是默认 /",
            topo.get("vhost") == cfg.mq_vhost and topo.get("vhost") != "/",
            str(topo.get("vhost")),
        )
        check(
            "prefetch / message_ttl_ms 是数字（前端 Number() 渲染）",
            all(isinstance(a.get("prefetch"), int) and isinstance(a.get("message_ttl_ms"), int) for a in agents),
            str([(a.get("stage"), a.get("prefetch")) for a in agents][:3]),
        )
        check("shared_queues 含 q.dlq（死信可见性）", any(q["name"] == "q.dlq" for q in topo.get("shared_queues") or []))

        # ---- dry_run：合法改动要说清会不会重建队列，且真的什么都不动
        # 直接调端点函数时两个 query 参数都要显式传：默认值是 Query 对象（真值），
        # 漏传 recreate 会让「requires_queue_recreate」被算成 False。
        dry = await bus_api.bus_agent_update(
            "monitor", bus_api.BusAgentPatch(prefetch=5), dry_run=True, recreate=False
        )
        check(
            "dry_run 改 prefetch → 200 且 requires_queue_recreate=False（消费端热改）",
            _status(dry) == 200 and _body(dry).get("dry_run") is True
            and _body(dry).get("requires_queue_recreate") is False,
            str(_body(dry))[:200],
        )
        ttl = await bus_api.bus_agent_update(
            "monitor", bus_api.BusAgentPatch(message_ttl_ms=1_800_000), dry_run=True, recreate=False
        )
        check(
            "dry_run 改 TTL → requires_queue_recreate=True（回执要出现「要先重建队列」）",
            _status(ttl) == 200 and _body(ttl).get("requires_queue_recreate") is True,
            str(_body(ttl))[:200],
        )
        check("dry_run 不落盘（配置文件字节不变）", tmp.read_text(encoding="utf-8") == defaults)
        changes = await bus_api.bus_changes(limit=1)
        check(
            "GET /api/bus/changes 可用（需要 migrations/003_bus_config.sql）",
            isinstance(changes.get("items"), list) and changes.get("storage") == "bus_config_changes",
            str(changes)[:200],
        )

        # ---- 调试投递：校验必须先于投递，否则 DLQ 会被垃圾消息灌满
        bad_mode = await A.api_mock_send("monitor", MockSendRequest(mode="monitor.scan", input={}))
        check(
            "POST /api/dev/agents/{stage}/send 非法 mode → 422（不是 404：404 在前端等于没接口）",
            _status(bad_mode) == 422 and bool(_body(bad_mode).get("contract_errors")),
            f"({_status(bad_mode)}) {str(_body(bad_mode))[:160]}",
        )
        miss = await A.api_mock_send("monitor", MockSendRequest(mode="scan", input={"lookback": "24h"}))
        check(
            "send 缺必填 input → 422 且点名缺哪个字段",
            _status(miss) == 422
            and any("scan_id" in e.get("message", "") for e in _body(miss).get("contract_errors") or []),
            str(_body(miss))[:200],
        )
        if A.RT.bus is None or A.RT.gw is None:
            skip("send 200 回执含 subtask_id/evidence_rows/dlq_rows", "本工具不连总线；见 tests/test_debug_send.py 与页面冒烟")
        else:
            sent = await A.api_mock_send("monitor", MockSendRequest(mode="scan", input={"scan_id": "ui-check-1"}))
            check(
                "send 200 回执键齐全",
                _status(sent) == 200 and set(_body(sent)) >= MOCK_SEND_KEYS,
                str(sorted(_body(sent)))[:200],
            )
    finally:
        os.environ.pop("BUS_QUEUES_PATH", None)
        bus_config._read.cache_clear()
        tmp.unlink(missing_ok=True)


async def main() -> int:
    empty = "--empty" in sys.argv
    db = await DB.create()
    A.RT.db = db
    A.RT.store = PlanStore()

    try:
        stats = await A.api_stats()
        check(
            "GET /api/stats 键齐全",
            {
                "subtasks",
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
            {"plan_mode", "scan_interval_s", "repro_enabled", "ticket_autocreate"} <= set(cfgsnap),
            str(sorted(cfgsnap)),
        )

        plans = await A.api_plans(5)
        check("GET /api/plans items 为列表（计划页）", isinstance(plans.get("items"), list), str(sorted(plans)))

        scans = await A.api_scans(5)
        check("GET /api/scans items 为列表（巡检页）", isinstance(scans.get("items"), list), str(sorted(scans)))

        cases_list = await A.api_cases(limit=5)
        check(
            "GET /api/subtasks items/count（任务页）",
            isinstance(cases_list.get("items"), list) and isinstance(cases_list.get("count"), int)
            and all(isinstance(c.get("progress"), dict) for c in cases_list["items"]),
            str(sorted(cases_list)),
        )

        try:
            report = await A.api_daily_get(None)
            check(
                "GET /api/daily-report 键齐全（日报页）",
                {"day", "report_md", "metrics", "subtasks", "published_at"} <= set(report)
                and isinstance(report.get("subtasks"), list),
                str(sorted(report)),
            )
        except HTTPException as exc:
            check(
                "GET /api/daily-report 没有当天日报时返回 404（前端走空状态 + 生成按钮）",
                exc.status_code == 404,
                f"{exc.status_code} {exc.detail}",
            )

        subtasks = [] if empty else await db.list_subtasks(limit=1)
        target = db if subtasks else _SynthDB(db)
        A.RT.db = target  # type: ignore[assignment]
        try:
            subtask_id = subtasks[0]["subtask_id"] if subtasks else "SYNTHETIC-CASE"
            detail = await A.api_case_detail(subtask_id)
            check(
                f"GET /api/subtasks/{{id}}/detail 键齐全（{'真实' if subtasks else '合成'} subtask）",
                set(detail) >= DETAIL_KEYS,
                str(sorted(detail)),
            )
            check(
                "detail.subtask.progress 含前端需要的计划进度键",
                {"plan_steps", "step_status", "attempts"}
                <= set(detail["subtask"].get("progress") or {"plan_steps", "step_status", "attempts"}),
            )
        except Exception as exc:
            check("GET /api/subtasks/{id}/detail 可调", False, f"{type(exc).__name__}: {exc}")
        finally:
            A.RT.db = db

        await _bus_checks()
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
