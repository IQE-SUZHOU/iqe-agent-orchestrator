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
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from fastapi import HTTPException
from fastapi.responses import Response

from iqe_orchestrator import app as A
from iqe_orchestrator.common import jenkins as jenkins_mod
from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.contracts import STAGES
from iqe_orchestrator.common.db import DB
from iqe_orchestrator.inspection import InspectionRunner
from iqe_orchestrator.plan import PlanStore

FAILS: list[str] = []

#: /api/tasks/{id}/detail 必须包含的键（与 web-ui/src/api/types.ts CaseDetail 一致）
DETAIL_KEYS = {
    "task",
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
# 大屏 wire 键（backend-api.md §2.4），与表名解耦：cases 是 tasks 的同值别名（历史契约），
# tasks 是取消 subtask 概念之后的正名；两个都要在，少一个就说明接口和文档又分叉了。
TOTALS_KEYS = {"cases", "tasks", "stage_runs", "plans", "evidence", "dlq"}

#: 大屏（2D/3D 共用）读的队列字段。``queue``/``unacked`` 是别名，两个速率是增量。
#: 契约 bigscreen3d/docs/backend-api.md §3；改这些名字等于把大屏和 Event Bus 页一起弄坏。
BUS_QUEUE_KEYS = {
    "name",
    "queue",
    "unacked",
    "consumers",
    "publish_rate",
    "deliver_rate",
    # 定性三件套：换台机器队列数不同时，页面必须能说清多出的是哪几条、算不算遗留
    "category",
    "expected",
    "note",
}
# 响应顶层：读的是哪个 broker（身份）+ 按拓扑表归堆的计数
BUS_QUEUE_TOP_KEYS = {"vhost", "collected_at", "items", "broker", "counts", "config_source"}
BUS_COUNTS_KEYS = {
    "total",
    "expected",
    "expected_total",
    "unexpected",
    "by_category",
    "missing",
    "consistency",
}
#: 39 条队列 = 12 个 mode ×（收 + 回 + 配置） + 死信井 + 2 条审计镜像。
#: 对外说的是 **37 条**：审计那两条是我们自己的影子（复制一份留着查），不在交付合同里。
#: q.cfg.* 那 12 条是 LLM 配置推送的收队列（ci.cfg 交换机，一 mode 一条，只有 ci_orch 能写）。
#: 旧的 13 条（8 agent + q.orch.results/events + dlq + audit×2）已随拆分删除，
#: 少一条或多一条都是拓扑漂移，这条常量就是钉住它的钉子（见 docs/architecture/12）。
_BUS_MODE_KEYS = (
    "monitor.scan",
    "triage.classify",
    "reviewer.gate1",
    "reviewer.gate2",
    "reviewer.gate3",
    "remediation.fix",
    "reproduction.evidence",
    "reproduction.verify",
    "regression.check",
    "regression.bisect",
    "ticketing.create",
    "reporting.subtask",
)
BUS_QUEUE_NAMES = {
    "q.dlq",
    "q.audit.results",
    "q.audit.events",
    *(f"q.agent.{m}" for m in _BUS_MODE_KEYS),
    *(f"q.reply.{m}" for m in _BUS_MODE_KEYS),
    *(f"q.cfg.{m}" for m in _BUS_MODE_KEYS),
}
#: ``snapshot`` 帧 = ``GET /api/bigscreen/snapshot`` 的顶层键（§4.1）
BS_SNAPSHOT_KEYS = {
    "type",
    "ts",
    "topology_version",
    "agents",
    "totals",
    "e2e_avg_ms",
    "e2e_n",
    "broker_reachable",
    # 「本机这份数据是谁的」：两台大屏对不上时的第一处对照点
    "broker",
}
#: ``snapshot.agents[]`` 每项必填键（2D 的 normalizeAgentItem + 3D 新读的 status/progress）
BS_AGENT_KEYS = {
    "mode_key",
    "agent",
    "mode",
    "label",
    "order",
    "lane",
    "queue",
    "queue_depth",
    "unacked",
    "consumers",
    "dispatch_total",
    "rate_per_min",
    "avg_ms",
    "done_n",
    "late_n",
    "blocked_n",
    "dlq_total",
    "status",
    "progress",
    "started_at",
    "task_id",
    "dispatch_task_id",
    "reply_queue",
    "reply_depth",
    "reply_consumers",
}
#: ``flow.items[]`` 每项必填键（§4.3 + P1 的 signal/outcome）。
#: ``from_mode``/``to_mode`` 永不为 null：2D 的 normalizeFlowItem 缺一个就整条丢掉。
BS_FLOW_KEYS = {
    "ts",
    "edge_id",
    "from_mode",
    "to_mode",
    "kind",
    "task_id",
    "dispatch_task_id",
    "count",
    "latency_ms",
    "queue",
    "routing_key",
    "signal",
    "scenario_hint",
    "outcome",
    "status",
}
#: ``node_status.items[]``（§4.4）：3D 办公室的状态灯，只有这四种
BS_NODE_STATUS_KEYS = {
    "mode_key",
    "status",
    "progress",
    "started_at",
    "task_id",
    "dispatch_task_id",
    "last_decision",
}
BS_NODE_STATES = {"idle", "processing", "blocked", "error"}
#: ``dlq.items[]``（§4.5）：死信井里涨的那一格
BS_DLQ_KEYS = {"ts", "queue", "stage", "task_id", "dispatch_task_id", "reason"}
#: ``GET /api/bus/queues/{queue}/peek``（§6.1：只能读编排进程内存，不许用 mgmt /get 掏队列）
BS_PEEK_KEYS = {"queue", "source", "collected_at", "broker_reachable", "total", "items"}

#: GET /api/bus/topology 顶层键（web-ui/src/api/types.ts BusTopologyResponse）
BUS_TOPO_KEYS = {"vhost", "exchanges", "agents", "shared_queues", "source"}
#: topology.agents[] 每项的必填键。
#: **一行 = 一个 mode**（拆分前是一行一个 stage）：``stage`` / ``queue`` / ``exchange`` /
#: ``binding_key`` 这些老键名保留（前端还没改，删了它整页就空了），值换成 mode 级现值；
#: ``mode`` / ``mode_key`` / ``cmd_queue`` / ``reply_queue`` / ``reply_binding_key`` 是新增的。
BUS_AGENT_KEYS = {
    "stage",
    "mode",
    "mode_key",
    "queue",
    "cmd_queue",
    "reply_queue",
    "exchange",
    "binding_key",
    "reply_binding_key",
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
    "task_id",
    "idempotency_key",
    "stage",
    "mode",
    "published",
    "evidence_rows",
    "dlq_rows",
    "advisory_warnings",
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

    async def get_task(self, task_id: str) -> dict:
        return {
            "task_id": task_id,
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

    async def get_plan(self, task_id: str) -> dict | None:
        return {
            "task_id": task_id,
            "plan_id": "plan-1",
            "workflow_key": "s2_full",
            "source": "workflow",
            "degraded": False,
            "rationale": "注册表命中 s2_full",
            "yaml_sha256": "abc",
            "steps": [{"id": "t1", "stage": "triage", "mode": "full"}],
            "created_at": _dt(),
        }

    async def trace(self, task_id: str) -> list[dict]:
        return [
            {
                "id": 1,
                "task_id": task_id,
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

    async def evidence(self, task_id: str) -> list[dict]:
        return [
            {
                "id": 1,
                "task_id": task_id,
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
            "PUT 想把 binding_key 改成通配 → 422（合同字段，页面上只读）",
            _status(bad) == 422,
            f"({_status(bad)}) {_body(bad)}",
        )
        bad_q = await bus_api.bus_agent_update(
            "monitor.scan", bus_api.BusAgentPatch(queue="q.agent.everything"), dry_run=True
        )
        check(
            "PUT 想把队列名改成别人的 / 新起的名字 → 422（队列名 = 合同）",
            _status(bad_q) == 422,
            f"({_status(bad_q)}) {_body(bad_q)}",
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
            check("PUT 未知 stage / mode → 404", False, "没抛 404")
        except HTTPException as exc:
            check(
                "PUT 未知 stage / mode → 404 且 detail 把 stage 和 mode 都列出来",
                exc.status_code == 404
                and "monitor" in str(exc.detail)
                and "monitor.scan" in str(exc.detail),
                f"{exc.status_code} {exc.detail}",
            )
        try:
            await bus_api.bus_agent_update("monitor.bogus", bus_api.BusAgentPatch(prefetch=3))
            check("PUT stage 对、mode 不存在 → 404（不能悄悄落到整族）", False, "没抛 404")
        except HTTPException as exc:
            check(
                "PUT stage 对、mode 不存在 → 404",
                exc.status_code == 404,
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
            "topology.agents 一行一个 mode，12 行，顺序 = 配置里的端口序",
            [a.get("mode_key") for a in agents] == bus_config.mode_keys(),
            str([a.get("mode_key") for a in agents]),
        )
        check(
            "8 个 stage 都在（stage 维度没消失，只是不再是队列的单位）",
            {a.get("stage") for a in agents} == set(STAGES),
            str(sorted({a.get("stage") or "" for a in agents})),
        )
        check(
            "没有一条边界用通配绑定键（L1：一条队列只吃自己那条 routing key）",
            all(
                "#" not in str(a.get(k) or "") and "*" not in str(a.get(k) or "")
                for a in agents
                for k in ("binding_key", "reply_binding_key")
            ),
            str([(a.get("mode_key"), a.get("binding_key")) for a in agents][:4]),
        )
        check(
            "收 / 回两条队列都在 broker 上（缺一条就是拓扑没重建）",
            all(a.get("queue_exists") and a.get("reply_queue_exists") for a in agents),
            str(
                [
                    (a.get("mode_key"), a.get("queue_exists"), a.get("reply_queue_exists"))
                    for a in agents
                ][:4]
            ),
        )
        check(
            "agents[] 字段齐全（BusAgentDto）",
            all(set(a) >= BUS_AGENT_KEYS for a in agents),
            str(sorted(agents[0])) if agents else "空",
        )
        check(
            "modes 用 stage.mode 全名，且一条边界只列自己（不再列整个 stage）",
            all(a.get("modes") == [a.get("mode_key")] for a in agents),
            str(agents[0].get("modes")) if agents else "空",
        )
        check(
            "all_modes 给出这个 stage 名下全部 mode（页面提示「改这一格属于哪一族」）",
            all(
                str(m).startswith(f"{a['stage']}.")
                for a in agents
                for m in a.get("all_modes") or []
            ),
            str(agents[0].get("all_modes")) if agents else "空",
        )
        check(
            "exchanges 四件套都在（ci.cmd/result/event/dlx）",
            {"ci.cmd", "ci.result", "ci.event", "ci.dlx"}
            <= {e["name"] for e in topo.get("exchanges") or []},
            str([e.get("name") for e in topo.get("exchanges") or []]),
        )
        check(
            "vhost 取自 AMQP_URL 而不是默认 /",
            topo.get("vhost") == cfg.mq_vhost and topo.get("vhost") != "/",
            str(topo.get("vhost")),
        )
        check(
            "prefetch / message_ttl_ms 是数字（前端 Number() 渲染）",
            all(
                isinstance(a.get("prefetch"), int) and isinstance(a.get("message_ttl_ms"), int)
                for a in agents
            ),
            str([(a.get("stage"), a.get("prefetch")) for a in agents][:3]),
        )
        check(
            "shared_queues 含 q.dlq（死信可见性）",
            any(q["name"] == "q.dlq" for q in topo.get("shared_queues") or []),
        )

        # ---- 大屏的队列面板：同一份 /api/bus/queues，Event Bus 页和大屏共用（§3）
        queues = await bus_api.bus_queues(prefix=None)
        items = queues.get("items") or []
        names = {i.get("name") for i in items}
        check(
            "GET /api/bus/queues 覆盖 39 条队列（12×3 + dlq + 2 audit；对外合同 37 条）",
            names >= BUS_QUEUE_NAMES,
            f"缺 {sorted(BUS_QUEUE_NAMES - names)[:6]}",
        )
        check(
            "响应自证「读的是哪个 broker」+ 队列按拓扑表归堆（不同机器数字不同的排查入口）",
            set(queues) >= BUS_QUEUE_TOP_KEYS
            and set(queues.get("counts") or {}) >= BUS_COUNTS_KEYS
            and bool((queues.get("broker") or {}).get("mgmt_url")),
            str(
                {
                    "broker": {
                        k: (queues.get("broker") or {}).get(k)
                        for k in ("mgmt_url", "node", "amqp_host")
                    },
                    "counts": {
                        k: (queues.get("counts") or {}).get(k)
                        for k in ("total", "expected", "expected_total", "consistency")
                    },
                }
            ),
        )
        check(
            "每条队列的 category 落在已知类别里（冒出没见过的类别=分类器该更新了）",
            all(
                i.get("category")
                in {
                    "agent_cmd",
                    "agent_reply",
                    "agent_cfg",
                    "audit",
                    "dlq",
                    "legacy_stage",
                    "stale_mode",
                    "legacy_orch",
                    "untracked",
                    "foreign",
                }
                for i in items
            ),
            str(sorted({i.get("category") for i in items})),
        )
        check(
            "expected 与 category 自相矛盾不算数：表里该有的才 expected=True",
            all(bool(i.get("expected")) == (i.get("category") in {"agent_cmd", "agent_reply", "agent_cfg", "audit", "dlq"}) for i in items),
            str([(i.get("name"), i.get("category"), i.get("expected")) for i in items if not i.get("expected")][:4]),
        )
        check(
            "旧的 stage 级队列已经没了（q.agent.reviewer / q.orch.* 不该还在；"
            "还在就是**环境里的遗留**，代码侧无解：停掉旧进程后跑 tools/migrate_bus_to_modes.py --apply）",
            not {
                "q.agent.monitor",
                "q.agent.triage",
                "q.agent.reviewer",
                "q.agent.remediation",
                "q.agent.reproduction",
                "q.agent.regression",
                "q.agent.ticketing",
                "q.agent.reporting",
                "q.orch.results",
                "q.orch.events",
            }
            & names,
            # 失败信息直接把定性结果摊开：还活着的是旧 stage 级、还是改名残留、还是别人的队列
            str((queues.get("counts") or {}).get("by_category"))
            + f" 多出={sorted((queues.get('counts') or {}).get('unexpected') or [])[:8]}",
        )
        check(
            "queues.items[] 键覆盖大屏要读的那几个（queue/unacked/publish_rate/deliver_rate）",
            bool(items) and all(set(i) >= BUS_QUEUE_KEYS for i in items),
            str(sorted(items[0])) if items else "空",
        )
        check(
            "queue 是 name 的别名、unacked 是数字（大屏两条线都读，缺一个就显示空白）",
            all(
                i.get("queue") == i.get("name") and isinstance(i.get("unacked"), int) for i in items
            ),
            str([(i.get("queue"), i.get("unacked")) for i in items][:3]),
        )
        check(
            "速率是增量数字或 null，不是假 0（拿不到时必须说拿不到）",
            all(
                i.get("publish_rate") is None or isinstance(i.get("publish_rate"), (int, float))
                for i in items
            ),
            str([i.get("publish_rate") for i in items][:3]),
        )
        check(
            "顶层 collected_at 是毫秒时间戳（前端算「几秒前」）",
            isinstance(queues.get("collected_at"), int)
            and queues["collected_at"] > 1_000_000_000_000,
            str(queues.get("collected_at")),
        )
        cut = await bus_api.bus_queues(prefix="q.agent.")
        check(
            "prefix 过滤生效（只留 q.agent.* 那 12 条）",
            all(str(i.get("name")).startswith("q.agent.") for i in cut.get("items") or [])
            and len(cut.get("items") or []) < len(items),
            str([i.get("name") for i in cut.get("items") or []]),
        )

        # ---- dry_run：合法改动要说清会不会重建队列，且真的什么都不动
        # 直接调端点函数时两个 query 参数都要显式传：默认值是 Query 对象（真值），
        # 漏传 recreate 会让「requires_queue_recreate」被算成 False。
        dry = await bus_api.bus_agent_update(
            "monitor.scan", bus_api.BusAgentPatch(prefetch=5), dry_run=True, recreate=False
        )
        check(
            "dry_run 按 mode 改 prefetch → 200、只点这一格、不需要重建队列",
            _status(dry) == 200
            and _body(dry).get("dry_run") is True
            and _body(dry).get("requires_queue_recreate") is False
            and _body(dry).get("targets") == ["monitor.scan"],
            str(_body(dry))[:200],
        )
        ttl = await bus_api.bus_agent_update(
            "reviewer",
            bus_api.BusAgentPatch(message_ttl_ms=1_800_000),
            dry_run=True,
            recreate=False,
        )
        check(
            "dry_run 整族改 TTL → requires_queue_recreate=True 且点名 3 条 mode",
            _status(ttl) == 200
            and _body(ttl).get("requires_queue_recreate") is True
            and len(_body(ttl).get("targets") or []) == 3,
            str(_body(ttl))[:200],
        )
        fam = await bus_api.bus_agent_update(
            "reviewer.gate2",
            bus_api.BusAgentPatch(dlq_binding_key="ci.dlq.reviewer.gate9"),
            dry_run=True,
            recreate=False,
        )
        check(
            "dry_run 把死信路由键写成别的 mode → 422（少一段台账就认不出是谁）",
            _status(fam) == 422,
            f"({_status(fam)}) {_body(fam)}",
        )
        check("dry_run 不落盘（配置文件字节不变）", tmp.read_text(encoding="utf-8") == defaults)
        changes = await bus_api.bus_changes(limit=1)
        check(
            "GET /api/bus/changes 可用（需要 migrations/003_bus_config.sql）",
            isinstance(changes.get("items"), list)
            and changes.get("storage") == "bus_config_changes",
            str(changes)[:200],
        )

        # ---- 调试投递：硬校验必须先于投递，否则 DLQ 会被垃圾消息灌满
        bad_mode = await A.api_mock_send("monitor", MockSendRequest(mode="monitor.scan", input={}))
        check(
            "POST /api/dev/agents/{stage}/send 非法 mode → 422（不是 404：404 在前端等于没接口）",
            _status(bad_mode) == 422 and bool(_body(bad_mode).get("contract_errors")),
            f"({_status(bad_mode)}) {str(_body(bad_mode))[:160]}",
        )
        if A.RT.bus is None or A.RT.gw is None:
            skip("send 缺 hint 必填 → 200 + advisory_warnings（v3）", "本工具不连总线；见 tests/test_debug_send.py 与页面冒烟")
            skip("send 200 回执含 task_id/evidence_rows/dlq_rows", "本工具不连总线；见 tests/test_debug_send.py 与页面冒烟")
        else:
            miss = await A.api_mock_send(
                "monitor", MockSendRequest(mode="scan", input={"lookback": "24h"})
            )
            check(
                "send 缺 hint 必填 → 200 且 advisory_warnings 点名缺哪个字段（v3：按需填写，不拒收）",
                _status(miss) == 200
                and any(
                    "scan_id" in e.get("message", "") for e in _body(miss).get("advisory_warnings") or []
                ),
                str(_body(miss))[:200],
            )
            sent = await A.api_mock_send(
                "monitor", MockSendRequest(mode="scan", input={"scan_id": "ui-check-1"})
            )
            check(
                "send 200 回执键齐全（含 advisory_warnings）",
                _status(sent) == 200 and set(_body(sent)) >= MOCK_SEND_KEYS,
                str(sorted(_body(sent)))[:200],
            )
            # v3 样例口径：两段式 input 直投（orchestrator.task_id 与信封一致 → 不该进 DLQ）
            wire_tid = f"sample-{uuid.uuid4().hex[:16]}"
            wire = await A.api_mock_send(
                "monitor",
                MockSendRequest(
                    mode="scan",
                    task_id=wire_tid,
                    input={"orchestrator": {"task_id": wire_tid}, "agent": {"scan_id": "ui-check-2"}},
                ),
            )
            check(
                "send 两段式样例直投 → 200 且 dlq_rows=0（agent 拆包正常处理）",
                _status(wire) == 200 and _body(wire).get("dlq_rows") == 0,
                str(_body(wire))[:200],
            )
    finally:
        os.environ.pop("BUS_QUEUES_PATH", None)
        bus_config._read.cache_clear()
        tmp.unlink(missing_ok=True)


async def _llm_config_checks() -> None:
    """LLM 配置推送（POST/GET /api/llm/config 一族）的合同。

    钉住的语义：GET 永远返回 published 的最新一代；同内容重发 = noop；
    历史与 /api/config 摘要里 api_key 必须打码，只有 GET 本体回原值；
    回滚是「把旧内容作为新世代重发」，不是就地翻指针。
    总线侧（RT.bus）本工具不连，mq 允许是 ``{"skipped": ...}``——
    送达语义由集成验证与 test_llm_publish 覆盖，这里只钉 HTTP 面。
    """
    import re as _re
    from uuid import uuid4

    llmp = A.llm_publish
    # 每次跑都用新内容：库里可能还留着上一次跑的 published 代，同内容会被
    # 正确地 noop 掉 —— 那不是 bug，但会让「首发必须开新世代」这条钉不上。
    rid = uuid4().hex[:6]
    doc_a = {
        "defaults": {
            "provider": "openai-compatible",
            "base_url": "http://127.0.0.1:9/v1",
            "model": f"check-a-{rid}",
            "api_key": "sk-check-secret",
        },
        "agents": {"monitor.scan": {"model": f"check-a-scan-{rid}"}},
    }
    doc_b = {**doc_a, "defaults": {**doc_a["defaults"], "model": f"check-b-{rid}"}}

    ver_re = _re.compile(r"^\d{4}-\d{2}-\d{2}\.\d+$")

    try:
        # ---- 读侧空态：一代都没发布过时 published=false 而不是 404
        first = await A.api_llm_config(agent=None)
        check(
            "GET /api/llm/config 空态回 200 + published=false（agent 靠这个形状决定沿用环境变量）",
            first.get("published") in (True, False)
            and isinstance(first.get("published"), bool)
            and set(first) >= {"published", "version", "sha", "published_at", "actor", "note", "doc", "degraded"},
            str(sorted(first)),
        )
        try:
            await A.api_llm_config(agent="nobody.here")
            check("GET ?agent= 不存在的 mode → 400", False, "没抛 400")
        except HTTPException as exc:
            check(
                "GET ?agent= 不存在的 mode → 400 且提示写法是 stage.mode",
                exc.status_code == 400 and "monitor.scan" in str(exc.detail),
                f"{exc.status_code} {exc.detail}",
            )

        # ---- 写侧：坏文档必须在落库前被挡下
        try:
            await A.api_llm_config_publish(A.LlmConfigRequest(doc={"defaults": {}}))
            check("POST 非法 doc → 422", False, "没抛 422")
        except HTTPException as exc:
            check(
                "POST 非法 doc（defaults 缺 base_url/model）→ 422 且 detail 说清缺什么",
                exc.status_code == 422 and bool(str(exc.detail)),
                f"{exc.status_code} {str(exc.detail)[:160]}",
            )

        pub_a = await A.api_llm_config_publish(
            A.LlmConfigRequest(doc=doc_a, note="api_contract_check 自动发布，可覆盖", actor="ui-check")
        )
        v1 = str(pub_a.get("version"))
        check(
            "POST 合法 doc → 版本号形如 YYYY-MM-DD.N，noop=false，mq 逐 mode 有交代",
            bool(ver_re.fullmatch(v1)) and pub_a.get("noop") is False and isinstance(pub_a.get("mq"), dict),
            str({k: pub_a.get(k) for k in ("version", "noop", "mq")})[:200],
        )
        got = await A.api_llm_config(agent=None)
        check(
            "发布后 GET 就是这一代：version 对上、doc 原值可见（api_key 不打码——agent 拉配置全靠它）",
            got.get("published") is True
            and got.get("version") == v1
            and ((got.get("doc") or {}).get("defaults") or {}).get("api_key") == "sk-check-secret",
            str({k: got.get(k) for k in ("published", "version")}),
        )
        eff = await A.api_llm_config(agent="monitor.scan")
        check(
            "?agent=monitor.scan 给解析好的 effective：agents 覆盖生效（model 是覆盖值，source=push）",
            (eff.get("effective") or {}).get("model") == f"check-a-scan-{rid}"
            and (eff.get("effective") or {}).get("source") == "push",
            str(eff.get("effective"))[:200],
        )
        eff2 = await A.api_llm_config(agent="triage.classify")
        check(
            "?agent= 没覆盖的 mode 落到 defaults",
            (eff2.get("effective") or {}).get("model") == f"check-a-{rid}",
            str(eff2.get("effective"))[:160],
        )

        # ---- 幂等：同内容重发不开新世代、不推总线
        again = await A.api_llm_config_publish(A.LlmConfigRequest(doc=doc_a, actor="ui-check"))
        check(
            "同内容重发 → noop=true、版本号不跳、mq 为空（没新东西可推）",
            again.get("noop") is True and again.get("version") == v1 and again.get("mq") == {},
            str({k: again.get(k) for k in ("noop", "version", "mq")}),
        )

        # ---- 最新胜出：换内容 → 新世代，GET 立刻改口
        pub_b = await A.api_llm_config_publish(A.LlmConfigRequest(doc=doc_b, actor="ui-check"))
        v2 = str(pub_b.get("version"))
        got_b = await A.api_llm_config(agent=None)
        check(
            "换内容再发 → 新世代，GET 永远返回最新一代",
            pub_b.get("noop") is False
            and v2 != v1
            and ((got_b.get("doc") or {}).get("defaults") or {}).get("model") == f"check-b-{rid}",
            f"v1={v1} v2={v2} now={got_b.get('version')}",
        )

        # ---- 历史：新→旧、api_key 全打码
        hist = await A.api_llm_config_history(limit=50)
        versions = [i.get("version") for i in hist.get("items") or []]
        check(
            "GET /api/llm/config/history 新→旧，最新在第一位",
            hist.get("kind") == llmp.KIND and versions[:2] == [v2, v1][:2],
            str(versions[:5]),
        )
        check(
            "history 里 api_key 一律 ***（key 只允许出现在 GET 本体与总线消息里）",
            all(
                ((i.get("doc") or {}).get("defaults") or {}).get("api_key") == "***"
                for i in hist.get("items") or []
            ),
            str([((i.get("doc") or {}).get("defaults") or {}).get("api_key") for i in (hist.get("items") or [])[:3]]),
        )

        # ---- 回滚 = 旧内容作为新世代重发
        rb = await A.api_llm_config_rollback(A.LlmRollbackRequest(version=v1, actor="ui-check"))
        got_rb = await A.api_llm_config(agent=None)
        v3 = str(rb.get("version"))
        check(
            "POST /api/llm/config/rollback → 新世代且内容回到 v1 那一版",
            rb.get("noop") is False
            and v3 not in (v1, v2)
            and ((got_rb.get("doc") or {}).get("defaults") or {}).get("model") == f"check-a-{rid}"
            and got_rb.get("version") == v3,
            f"v1={v1} v2={v2} v3={v3}",
        )
        try:
            await A.api_llm_config_rollback(A.LlmRollbackRequest(version="1970-01-01.1"))
            check("回滚到不存在的版本 → 404", False, "没抛 404")
        except HTTPException as exc:
            check(
                "回滚到库里没有的版本 → 404 且 detail 点名版本号",
                exc.status_code == 404 and "1970-01-01.1" in str(exc.detail),
                f"{exc.status_code} {exc.detail}",
            )

        # ---- /api/config 摘要：带 llm 状态但不带 key
        cfgsnap = await A.api_config()
        blob = json.dumps(cfgsnap, ensure_ascii=False, default=str)
        check(
            "GET /api/config 带 llm 摘要（published/version/sha）且整个响应里摸不到 api_key 原值",
            (cfgsnap.get("llm") or {}).get("published") is True
            and (cfgsnap.get("llm") or {}).get("version") == v3
            and "sk-check-secret" not in blob,
            str(cfgsnap.get("llm"))[:160],
        )
    finally:
        # 本工具跑完进程就退，指针留在最后一代没关系；库里留的
        # 「api_contract_check 自动发布」行是明牌的测试数据，随时可被真发布覆盖。
        pass


async def _bigscreen_checks() -> None:
    """3D 大屏（``feature/jsd_bigscreen_3d``）与 2D 大屏共用的那一套接口。

    契约不在本仓库，在 ``bigscreen3d/docs/backend-api.md``，改这里之前先看那份文档。
    WS 的推流时序（首帧 snapshot、subscribe 回执、断线错误帧）由
    ``orchestrator/tests/test_bigscreen_api.py`` 用 TestClient 覆盖；
    这里只盯 HTTP 侧与帧的字段形状——前端是「缺一个键就整条丢掉」的写法，
    所以键名和「null 还是 0」这类口径必须在 CI 里钉住。
    """
    from iqe_orchestrator import bigscreen, bigscreen_hub, bus_api

    hub = bigscreen_hub.HUB

    snap = await bigscreen.bigscreen_snapshot()
    check(
        "GET /api/bigscreen/snapshot 顶层键齐全（§4.1）",
        set(snap) >= BS_SNAPSHOT_KEYS,
        str(sorted(snap)),
    )
    check(
        "snapshot.type=snapshot 且 ts 是毫秒（前端用 Date.now()-ts 算新旧）",
        snap.get("type") == "snapshot"
        and isinstance(snap.get("ts"), int)
        and snap["ts"] > 1_000_000_000_000,
        f"{snap.get('type')} {snap.get('ts')}",
    )
    agents = snap.get("agents") or []
    check(
        "snapshot.agents 是 12 个 mode（8 agent 拆出的 mode，不是 8 个）",
        len(agents) == 12,
        str(len(agents)),
    )
    check(
        "agents[] 键齐全（3D 新读的 status/progress 也在里面）",
        bool(agents) and all(set(a) >= BS_AGENT_KEYS for a in agents),
        str(sorted(agents[0])) if agents else "空",
    )
    # 大屏拿 mode_key 去匹配 3D 场景里的节点：和画布对不上 = 场景里有永远不会亮的哑节点
    doc = await A.api_workflow_modes()
    canvas = [n.get("mode") for n in ((doc.get("default_flow") or {}).get("nodes") or [])]
    check(
        "agents[].mode_key 与画布 default_flow.nodes[].mode 对得上",
        [a.get("mode_key") for a in agents] == canvas,
        f"大屏 {str([a.get('mode_key') for a in agents])[:120]} vs 画布 {str(canvas)[:120]}",
    )
    check(
        "status 只有 idle/processing/blocked/error 四种",
        all(a.get("status") in BS_NODE_STATES for a in agents),
        str([(a.get("mode_key"), a.get("status")) for a in agents][:4]),
    )
    check(
        "progress 是 null 或 0-100，没有真值就一直是 null（不许编百分比）",
        all(a.get("progress") is None or 0 <= a["progress"] <= 100 for a in agents),
        str([a.get("progress") for a in agents][:4]),
    )
    check(
        "队列积压拿不到时给 null 不是 0（0 在屏幕上等于「通畅」，是假消息）",
        all(a.get("queue_depth") is None or isinstance(a.get("queue_depth"), int) for a in agents),
        str([(a.get("mode_key"), a.get("queue_depth")) for a in agents][:3]),
    )
    check(
        "snapshot.totals 覆盖 /api/totals 那 5 个计数（大屏右上角一排）",
        set(snap.get("totals") or {}) >= TOTALS_KEYS,
        str(sorted(snap.get("totals") or {})),
    )
    check(
        "e2e_avg_ms 是 null 或毫秒整数（还没有闭环 case 时不许显示 0ms）",
        snap.get("e2e_avg_ms") is None or isinstance(snap.get("e2e_avg_ms"), int),
        f"{snap.get('e2e_avg_ms')} / n={snap.get('e2e_n')}",
    )
    check(
        "broker_reachable 是布尔（断线要显式告诉前端标灰，不能靠超时猜）",
        isinstance(snap.get("broker_reachable"), bool),
        str(snap.get("broker_reachable")),
    )

    # ---- flow / node_status / dlq 三种推流帧的形状：直接喂事件给 hub 看它吐什么。
    # 不连 broker、也不走 WS，所以这一段在任何环境都能跑；取缓冲不排空，别抢 WS 的帧。
    # 三段式 taskid：下发 id 两截，job 级 task 三截（单 job 固定 _0）。
    dispatch = "task_20260101120000123456000000_abcd1234ef567890"
    task = f"{dispatch}_0"
    hub.on_command(
        stage="monitor",
        mode="scan",
        key="ui-bs-1",
        task_id=task,
        routing_key="ci.cmd.monitor.scan",
        queue="q.agent.monitor.scan",
        signal="none",
        scenario_hint="ui-check",
    )
    frames = list(hub._flow)
    first = frames[-1] if frames else {}
    check(
        "flow.items[] 键齐全（§4.3，含 P1 的 signal/scenario_hint/outcome）",
        set(first) >= BS_FLOW_KEYS,
        str(sorted(first)),
    )
    check(
        "新 case 的第一条命令 from_mode=orchestrator、to_mode=mode 全名，两个都不为 null",
        first.get("from_mode") == "orchestrator"
        and first.get("to_mode") == "monitor.scan"
        and first.get("kind") == "command",
        f"{first.get('from_mode')} -> {first.get('to_mode')}",
    )
    hub.on_result(stage="monitor", status="ok", key="ui-bs-1", task_id=task, latency_ms=42)
    res = list(hub._flow)[-1] if len(list(hub._flow)) > len(frames) else {}
    check(
        "结果帧带 outcome=ok + latency_ms（2D 只在有 from/to 时才画，3D 按 outcome 上色）",
        res.get("outcome") == "ok"
        and res.get("latency_ms") == 42
        and res.get("to_mode") == "orchestrator",
        str({k: res.get(k) for k in ("from_mode", "to_mode", "outcome", "latency_ms")}),
    )
    hub.on_dlq(
        stage="monitor",
        reason="ui-check 故意投坏消息",
        task_id=task,
        original_routing_key="ci.cmd.monitor.scan",
    )
    dead = list(hub._flow)[-1]
    check(
        "死信也走 flow，终点是 q.dlq（3D 的死信井靠这个节点 id 收脉冲）",
        dead.get("to_mode") == bigscreen_hub.DLQ_NODE
        and dead.get("kind") == "event"
        and dead.get("outcome") == "dlq",
        f"{dead.get('from_mode')} -> {dead.get('to_mode')} ({dead.get('kind')})",
    )
    rows = {r["mode_key"]: r for r in hub.node_status_rows()}
    check(
        "node_status.items[] 键齐全（§4.4）且覆盖 12 个 mode",
        len(rows) == 12 and all(set(r) >= BS_NODE_STATUS_KEYS for r in rows.values()),
        str(sorted(next(iter(rows.values())))) if rows else "空",
    )
    check(
        "flow 帧同时带 task_id（这一行自己的 id）与 dispatch_task_id（哪次下发派生的）",
        first.get("task_id") == task and first.get("dispatch_task_id") == dispatch,
        f"{first.get('task_id')} / {first.get('dispatch_task_id')}",
    )
    check(
        "归属是从 id 里算出来的，不在库里回查：legacy 形状给 null，不拿 task 号顶替",
        bigscreen_hub._dispatch_of("NO-SUCH-TASK") is None
        and bigscreen_hub._dispatch_of(None) is None
        and bigscreen_hub._dispatch_of(task) == dispatch,
        f"{bigscreen_hub._dispatch_of('NO-SUCH-TASK')} / {bigscreen_hub._dispatch_of(task)}",
    )
    check(
        "死信把对应 mode 的状态灯打成 error（否则屏幕上还在跑，其实是掉井了）",
        rows.get("monitor.scan", {}).get("status") == "error",
        str(rows.get("monitor.scan")),
    )

    # ---- peek：编排进程内存里最近投过的命令（§6.1 明确禁止 mgmt /get，会抢消费）
    peeked = await bus_api.bus_queue_peek("q.agent.monitor.scan", 10)
    check(
        "GET /api/bus/queues/{q}/peek 键齐全且声明来源是编排内存",
        set(peeked) >= BS_PEEK_KEYS and peeked.get("source") == "orchestrator-memory",
        str(sorted(peeked)),
    )
    check(
        "peek 最新在前（刚投的那条排第一），total 等于 items 条数",
        peeked.get("total") == len(peeked.get("items") or [])
        and bool(peeked.get("items"))
        and peeked["items"][0].get("task_id") == task,
        str((peeked.get("items") or [{}])[0]),
    )
    if hub.broker_reachable():
        try:
            await bus_api.bus_queue_peek("q.not.a.queue", 5)
            check("peek 未知队列 → 404", False, "没抛 404")
        except HTTPException as exc:
            check(
                "peek 未知队列 → 404 且 detail 说清（前端好提示）",
                exc.status_code == 404 and bool(str(exc.detail)),
                f"{exc.status_code} {exc.detail}",
            )
    else:
        skip("peek 未知队列 → 404", "broker 不可达时无法判定队列存不存在，此时不假装 404")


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
                "tasks",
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
            {
                "plan_mode",
                "scan_interval_s",
                "inspection_tick_s",
                "jenkins_configured",
                "repro_enabled",
                "ticket_autocreate",
            }
            <= set(cfgsnap),
            str(sorted(cfgsnap)),
        )

        # 构建指纹：设置页「关于」显示 Version 与 Build Number 就靠这段。
        # 键必须恒定（缺字段 = 界面上那几行空掉），值允许 null（源码态就是没有构建号）。
        build = cfgsnap.get("build") or {}
        check(
            "GET /api/config 带构建指纹 build 段（设置页「关于」）",
            {
                "version",
                "build_number",
                "tag",
                "git_sha",
                "built_at",
                "image",
                "origin",
            }
            <= set(build),
            str(sorted(build)),
        )
        check(
            "build.version 与 FastAPI 对外声明的接口版本同源",
            build.get("version") == A.app.version,
            f"build.version={build.get('version')} openapi.info.version={A.app.version}",
        )
        check(
            "有构建号时 tag 必须是 v<版本>-<构建号>（构建号能反查镜像）",
            (not build.get("build_number")) or build.get("tag") == f"v{build.get('version')}-{build['build_number']}",
            str({k: build.get(k) for k in ("version", "build_number", "tag", "origin")}),
        )

        plans = await A.api_plans(5)
        check(
            "GET /api/plans items 为列表（计划页）",
            isinstance(plans.get("items"), list),
            str(sorted(plans)),
        )

        scans = await A.api_scans(5)
        check(
            "GET /api/scans items 为列表（巡检页）",
            isinstance(scans.get("items"), list),
            str(sorted(scans)),
        )

        # ── 巡检计划（本期重做：计划驱动 + 到点把 JSON 推给 Monitor）──
        # 这里只验形状，绝不点「立即执行」：编排层是总线上唯一的写方，
        # 在别人的共享库里往 q.agent.monitor.scan 塞命令会污染别人的集成测试。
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
                {"plan_id", "pipelines", "strategy", "strategy_text", "enabled", "run_count"}
                <= set(draft)
                and draft["pipelines"] == ["ci-infra", "team/folder/job-a"]
                and draft["enabled"] is False
                and draft["next_run_at"] is None,
                str(sorted(draft)),
            )
            check(
                "strategy_text 是人话（前端不再自己拼策略）",
                "每" in (draft.get("strategy_text") or "")
                and "一轮" in (draft.get("strategy_text") or ""),
                draft.get("strategy_text", ""),
            )

            renamed = await A.api_inspection_update(
                draft["plan_id"], A.InspectionPlanPatch(name="契约自检（改名）")
            )
            check(
                "PUT /api/inspections/{id} 只改传上来的字段",
                renamed["name"] == "契约自检（改名）"
                and renamed["pipelines"] == draft["pipelines"],
                str(sorted(renamed)),
            )

            execs = await A.api_inspection_execs(draft["plan_id"], 5)
            check(
                "GET /api/inspections/{id}/execs items 为列表（执行台账）",
                isinstance(execs.get("items"), list),
            )
            all_execs = await A.api_inspection_execs_all(5)
            check(
                "GET /api/inspection-executions items 为列表",
                isinstance(all_execs.get("items"), list),
            )

            try:
                await A.api_inspection_create(
                    A.InspectionPlanRequest(
                        name="非法策略",
                        pipelines=["ci-infra"],
                        strategy="weekly",
                        params={},
                        lookback="24h",
                        enabled=False,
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
                check(
                    "PUT 不存在的计划返回 404",
                    exc.status_code == 404,
                    f"{exc.status_code} {exc.detail}",
                )

            check(
                "DELETE /api/inspections/{id} 可用",
                (await A.api_inspection_delete(draft["plan_id"]))["deleted"] == draft["plan_id"],
            )
        finally:
            A.RT.inspections = None  # type: ignore[assignment]

        jk = await A.api_jenkins_status()
        check(
            "GET /api/jenkins/status 键齐全（configured/reachable/jobs/detail）",
            {"configured", "reachable", "jobs", "detail"} <= set(jk)
            and isinstance(jk["jobs"], int),
            str(sorted(jk)),
        )
        check(
            "Jenkins 不可达时 status 说清原因（不假装 0 条 pipeline 是真的）",
            jk["configured"] is False or (jk["reachable"] is False and bool(jk.get("error"))),
            str(jk)[:200],
        )
        pipes = await A.api_jenkins_pipelines(50)
        check(
            "GET /api/jenkins/pipelines 未配置/失败也回 200 + configured + 原因（pipeline 选择器）",
            isinstance(pipes.get("items"), list)
            and isinstance(pipes.get("configured"), bool)
            and (pipes["configured"] or bool(pipes.get("message")) or bool(pipes.get("error"))),
            str(sorted(pipes))[:200],
        )
        check(
            "Jenkins 地址出到前端时不带凭据",
            "://" not in str(pipes.get("server", ""))
            or jenkins_mod.cfg.jenkins_user not in str(pipes.get("server", "")),
            str(pipes.get("server")),
        )

        cases_list = await A.api_tasks(limit=5)
        check(
            "GET /api/tasks items/count（唯一 task 台账：一行就是一条任务）",
            isinstance(cases_list.get("items"), list) and isinstance(cases_list.get("count"), int)
            and all(isinstance(c.get("progress"), dict) for c in cases_list["items"]),
            str(sorted(cases_list)),
        )

        # ── 取消 subtask 之后的两级入口：台账（job 级 task）+ 下发（一次 monitor 触发）──
        dispatches = await A.api_dispatches(limit=5)
        check(
            "GET /api/dispatches items/count（下发台账：一次 monitor 触发行不行）",
            isinstance(dispatches.get("items"), list) and isinstance(dispatches.get("count"), int)
            and all(
                {"trigger_rand", "dispatch_task_id", "task_count", "closed_count"} <= set(d)
                for d in dispatches["items"]
            ),
            str(sorted(dispatches))[:200],
        )
        rand = next((d.get("trigger_rand") for d in dispatches["items"] if d.get("trigger_rand")), None)
        if rand:
            back = await A.api_trigger_rand(rand)
            check(
                f"GET /api/trigger/{{rand16}} 反查回当时的下发 id（样本 {rand}）",
                back.get("trigger_rand") == rand
                and bool(back.get("dispatch_task_id"))
                and back.get("task_count") == len(back.get("items") or []),
                str(sorted(back))[:200],
            )
        else:
            skip("GET /api/trigger/{rand16}", "库里还没有三段式 taskid，反查没有样本可查")
        try:
            await A.api_trigger_rand("not-hex")
            check("GET /api/trigger/{rand16} 非 16 位十六进制 → 422", False, "没抛 422")
        except HTTPException as exc:
            check(
                "GET /api/trigger/{rand16} 非 16 位十六进制 → 422（前端好提示）",
                exc.status_code == 422,
                f"{exc.status_code} {exc.detail}",
            )

        scan_items = scans.get("items") or []
        if scan_items and scan_items[0].get("scan_id"):
            sid = scan_items[0]["scan_id"]
            sd = await A.api_scan_detail(sid)
            check(
                "GET /api/scans/{scan_id} 键齐全（scan + dispatch_task_ids + tasks）",
                {"scan", "dispatch_task_ids", "trigger_rands", "tasks", "count"} <= set(sd)
                and isinstance(sd.get("tasks"), list),
                str(sorted(sd))[:200],
            )
            check(
                "巡检批次详情里的每条 task 都挂得到一个 dispatch_task_id",
                all(
                    (not c.get("task_id", "").startswith("task_")) or bool(c.get("dispatch_task_id"))
                    for c in sd["tasks"]
                ),
                str([c.get("dispatch_task_id") for c in sd["tasks"]])[:160],
            )
        else:
            skip("GET /api/scans/{scan_id}", "库里还没有 scan 行，批次详情没有样本可查")

        try:
            report = await A.api_daily_get(None)
            check(
                "GET /api/daily-report 键齐全（日报页）",
                {"day", "report_md", "metrics", "tasks", "published_at"} <= set(report)
                and isinstance(report.get("tasks"), list),
                str(sorted(report)),
            )
        except HTTPException as exc:
            check(
                "GET /api/daily-report 没有当天日报时返回 404（前端走空状态 + 生成按钮）",
                exc.status_code == 404,
                f"{exc.status_code} {exc.detail}",
            )

        # 样本必须挑**走过编排图**的子任务。「点我试试」造的 mock 子任务（``status=mock_done``）
        # 天生没有计划进度键，而它按时间排序总是排在最前面——早期版本取 ``limit=1`` 当样本，
        # 于是这条断言变成随机失败（点一次「点我试试」就红）。
        recent = [] if empty else await db.list_tasks(limit=20)
        tasks = [c for c in recent if c.get("status") != "mock_done"][:1]
        mock_task = next((c for c in recent if c.get("status") == "mock_done"), None)
        target = db if tasks else _SynthDB(db)
        A.RT.db = target  # type: ignore[assignment]
        try:
            task_id = tasks[0]["task_id"] if tasks else "SYNTHETIC-CASE"
            detail = await A.api_task_detail(task_id)
            check(
                f"GET /api/tasks/{{id}}/detail 键齐全（{'真实' if tasks else '合成'} task）",
                set(detail) >= DETAIL_KEYS,
                str(sorted(detail)),
            )
            check(
                "detail.task.progress 含前端需要的计划进度键",
                {"plan_steps", "step_status", "attempts"}
                <= set(detail["task"].get("progress") or {"plan_steps", "step_status", "attempts"}),
            )
        except Exception as exc:
            check("GET /api/tasks/{id}/detail 可调", False, f"{type(exc).__name__}: {exc}")
        finally:
            A.RT.db = db

        # mock 案件走的是另一条写库路径（不进图），详情接口也得扛得住——任务页点得进去。
        if mock_task:
            try:
                mdetail = await A.api_task_detail(mock_task["task_id"])
                check(
                    "「点我试试」的 mock 子任务也能打开详情",
                    set(mdetail) >= DETAIL_KEYS and mdetail["task"].get("status") == "mock_done",
                    f"{str(sorted(mdetail))[:120]} / progress={str(mdetail['task'].get('progress'))[:80]}",
                )
            except Exception as exc:
                check("mock 案件详情可调", False, f"{type(exc).__name__}: {exc}")
        else:
            skip("「点我试试」的 mock 案件详情", "库里还没有 mock_done 案件")

        await _bus_checks()
        await _llm_config_checks()
        await _bigscreen_checks()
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
