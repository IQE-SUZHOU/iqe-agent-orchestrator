"""巡检执行：pipeline 拆分 → 逐 pipeline 推队 → 汇总分析。

每个 pipeline 关联一个 task（taskid = ``task_<ts32>_<rand16>``）并各发一条 monitor
命令进 ``q.agent.monitor``（prefetch=1 天然串行消费）；全部返回后编排层对每个 task
的 observations 做提升分析，每个提升的 job 拆一个 subtask
（subtaskid = ``<taskid>_<rand16>``，同一 pipeline 返回多个 job 时天然拆出多个）。

pipeline 清单（三者合并去重；均不校验 URL 合法性，按配置原样拼接推送）：
1. 调用方请求参数 ``pipelines=[{name, url?}]``（手填完整 Jenkins pipeline URL 或名字）；
2. 登记文件 ``fixtures/jenkins_pipelines.json``（``[{name, url}]``）；
3. 兜底：scenario mock feed 中出现过的 job 集合（mock 数据源，沿用旧行为）。

前两类视为 Jenkins 巡检意图（source=jenkins），兜底为 mock 数据源（source=mock）。
抑制规则不变：suppressed 的观测不建 subtask，只留 Monitor 证据与计数。
"""

from __future__ import annotations

import asyncio
import logging
import re

from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.common.ids import new_subtask_id, new_task_id
from iqe_orchestrator.common.logs import counters, log_with
from iqe_orchestrator.common.mock import Fixtures

from .dispatch import BusGateway
from .graph import SubtaskEngine

log = logging.getLogger("orchestrator.scan")

PIPELINES_FILE = "jenkins_pipelines.json"

# 手填条目是不是完整地址，就看这个头；合法与否不在这里校验
_URL_RE = re.compile(r"^https?://", re.I)


def _normalize_pipeline(item: dict | str) -> dict:
    """归一化 pipeline 条目为 {name, url, env_id}；手填内容原样透传，不校验 URL 合法性。

    http(s):// 开头的条目一律把 url 字段填上：只进 name 的话，Monitor 会把整条
    URL 当 job 名拼出 {base}/job/http:/... 这种坏地址，整轮 blocked·source_unavailable。
    env_id 是 Jenkins 环境的引用（巡检计划新形状），下发时由 run_scan 解析成凭据。
    """
    if isinstance(item, str):
        s = item.strip()
        url = s if _URL_RE.match(s) else None
        return {"name": s, "url": url, "env_id": None}
    name = str(item.get("name") or item.get("pipeline") or "").strip()
    url = str(item.get("url") or item.get("pipeline_url") or "").strip()
    if not url and _URL_RE.match(name):
        url = name  # dict 条目同口径：name 是完整地址时把 url 也补上
    if not name:
        name = url  # 只有 URL 的条目：pipeline 名就用 URL 本身
    return {"name": name, "url": url or None, "env_id": item.get("env_id") or None}


def _feed_names(scenario: str) -> list[str]:
    """剧本名兼容：与 monitor playbook 的 fixture_names 同口径（连字符/下划线互换）。"""
    out: list[str] = []
    for name in (scenario, scenario.replace("-", "_"), scenario.replace("_", "-")):
        if name and name not in out:
            out.append(name)
    return out


def _feed_jobs(fx: Fixtures, scenario: str) -> list[str]:
    """兜底清单来源：scenario mock feed 中出现过的 job 集合。"""
    for name in _feed_names(scenario):
        try:
            doc = fx.json("ci_feed", f"{name}.json")
        except Exception:
            continue
        return sorted({str(b.get("job")) for b in doc.get("builds") or [] if b.get("job")})
    return []


def _pipeline_manifest(pipelines: list[dict] | None, fx: Fixtures, scenario: str) -> list[dict]:
    """pipeline 清单：请求参数 + 登记文件 + mock feed 兜底，合并去重（先到先得）。

    返回 ``[{pipeline, pipeline_url, source}]``。
    """
    manifest: list[dict] = []
    seen: set[str] = set()

    def _add(item: dict | str, source: str) -> None:
        entry = _normalize_pipeline(item)
        if not entry["name"]:
            return
        key = entry["url"] or entry["name"]
        if key in seen:
            return
        seen.add(key)
        manifest.append(
            {
                "pipeline": entry["name"],
                "pipeline_url": entry["url"],
                "source": source,
                "env_id": entry["env_id"],
            }
        )

    for item in pipelines or []:
        _add(item, "jenkins")
    try:
        registered = fx.json(PIPELINES_FILE) or []
    except Exception:
        registered = []
    for item in registered:
        _add(item, "jenkins")
    if not manifest:  # 兜底：参数与登记文件都为空时，沿用 mock feed 的 job 全集
        for job in _feed_jobs(fx, scenario):
            _add({"name": job}, "mock")
    return manifest


class ScanRunner:
    def __init__(self, db, gateway: BusGateway, engine: SubtaskEngine):
        self.db = db
        self.gw = gateway
        self.engine = engine

    async def run_scan(
        self,
        *,
        scenario: str | None = None,
        lookback: str = "24h",
        jobs_filter: list[str] | None = None,
        pipelines: list[dict] | None = None,
        wait_cases: bool = False,
        scan_id: str | None = None,
        inspection: dict | None = None,
    ) -> dict:
        """一轮巡检：pipeline 拆分 → 逐 pipeline 推队 → 汇总分析。

        scan_id 可由调用方（巡检计划）预生成，便于台账先落「执行中」；inspection
        非空时原样进每条 Monitor 命令的 ``payload.input.inspection``（这轮必须真去
        Jenkins 读数，读不到 Blocked，不回落夹具）。
        """
        scan_id = scan_id or ulid()
        run_id = ulid()
        scenario = scenario or "default"
        await self.db.scan_open(scan_id, run_id, scenario)
        manifest = _pipeline_manifest(pipelines, Fixtures(), scenario)
        zero_counts = {
            "tasks": 0,
            "observed": 0,
            "promoted": 0,
            "suppressed": 0,
            "subtasks_created": 0,
        }
        if inspection:
            zero_counts["plan_id"] = inspection.get("plan_id")
        if not manifest:
            # 语义细分：mock feed 缺失（数据源不可用）≠ 真的没登记任何 pipeline
            fx0 = Fixtures()
            has_feed = any(fx0.exists("ci_feed", f"{n}.json") for n in _feed_names(scenario))
            code = "no_pipelines" if has_feed else "source_unavailable"
            detail = (
                "没有可巡检的 pipeline：请求参数、登记文件与 mock feed 均为空"
                if has_feed
                else f"mock feed 缺失且未登记任何 pipeline（scenario={scenario}）"
            )
            err = {"code": code, "detail": detail}
            await self.db.scan_close(scan_id, "blocked", zero_counts, err)
            counters.inc("ci_scans_total", status="blocked")
            log_with(log, "warn", "scan_blocked", scan_id=scan_id, scenario=scenario, reason=code)
            return {
                "scan_id": scan_id,
                "status": "blocked",
                "counts": zero_counts,
                "tasks": [],
                "tasks_detail": [],
                "subtasks": [],
                "error": err,
            }
        # ---- 拆分：每个 pipeline 一个 task、一条 monitor 命令 ----
        # 环境凭据下发时实时解析（token 不落进计划本身）：同一 env_id 一轮只查一次库。
        env_cache: dict[str, dict | None] = {}

        async def _jenkins_creds(env_id: str | None) -> dict | None:
            if not env_id:
                return None
            if env_id not in env_cache:
                env_cache[env_id] = await self.db.jenkins_env_get(env_id)
            env = env_cache[env_id]
            if not env:
                log_with(log, "warn", "scan_env_missing", scan_id=scan_id, env_id=env_id)
                return None
            return {
                "name": env["name"],
                "base_url": env["base_url"],
                "username": env.get("username") or "",
                "token": env.get("token") or "",
            }

        tasks: list[dict] = []
        dispatches = []
        for i, entry in enumerate(manifest):
            task_id = new_task_id()
            await self.db.create_task(
                task_id=task_id,
                scan_id=scan_id,
                pipeline=entry["pipeline"],
                pipeline_url=entry["pipeline_url"],
                source=entry["source"],
            )
            tasks.append({"task_id": task_id, **entry})
            jenkins_env = await _jenkins_creds(entry.get("env_id"))
            dispatches.append(
                self.gw.dispatch(
                    stage="monitor",
                    mode="scan",
                    payload={
                        "scan_id": scan_id,
                        "task_id": task_id,
                        "pipeline": entry["pipeline"],
                        "pipeline_url": entry["pipeline_url"],
                        "source": entry["source"],
                        "lookback": lookback,
                        "jobs_filter": jobs_filter or [],
                        **({"jenkins": jenkins_env} if jenkins_env else {}),
                        **({"inspection": inspection} if inspection else {}),
                    },
                    run_id=run_id,
                    step_id=f"scan{i}",  # idempotency_key 含 step_id，逐 pipeline 必须唯一
                    attempt=1,
                    subtask_id=None,
                    task_id=task_id,  # 一个 pipeline 一个 task：命令与回执都靠它追踪
                    scan_id=scan_id,
                    scenario_hint=scenario,
                )
            )
        log_with(log, "info", "scan_dispatched", scan_id=scan_id, tasks=len(tasks))

        # ---- 汇总等待：agent 侧 prefetch=1 串行消费，编排层并发收口 ----
        results = await asyncio.gather(*dispatches)

        # ---- 逐 task 分析返回内容：沿提升规则拆 subtask ----
        counts = {
            "tasks": len(tasks),
            "observed": 0,
            "promoted": 0,
            "suppressed": 0,
            "subtasks_created": 0,
        }
        tasks_detail: list[dict] = []
        subtasks_all: list[str] = []
        observations_all: list[dict] = []
        for entry, res in zip(tasks, results, strict=True):
            tid = entry["task_id"]
            detail = {
                "task_id": tid,
                "pipeline": entry["pipeline"],
                "pipeline_url": entry["pipeline_url"],
                "source": entry["source"],
                "status": res.status,
                "subtasks": [],
            }
            if res.status != "ok":
                await self.db.set_task_status(
                    tid, "blocked" if res.status == "blocked" else "failed", error=res.error
                )
                tasks_detail.append(detail)
                continue
            observations = (res.output or {}).get("observations") or []
            observations_all.extend(observations)
            errors = [o for o in observations if o.get("signal") == "error" and not o.get("suppressed")]
            nones = [o for o in observations if o.get("signal") == "none"]
            t_counts = {
                "observed": len(observations),
                "promoted": len(errors),
                "suppressed": sum(1 for o in observations if o.get("suppressed")),
                "subtasks_created": 0,
            }
            for obs in errors + nones:
                sid = new_subtask_id(tid)
                sid = await self.engine.start_subtask(
                    obs=obs, run_id=run_id, scan_id=scan_id, subtask_id=sid, task_id=tid
                )
                detail["subtasks"].append(sid)
                subtasks_all.append(sid)
            t_counts["subtasks_created"] = len(detail["subtasks"])
            counts["promoted"] += t_counts["promoted"]
            counts["observed"] += t_counts["observed"]
            counts["suppressed"] += t_counts["suppressed"]
            counts["subtasks_created"] += t_counts["subtasks_created"]
            await self.db.set_task_status(tid, "done", counts=t_counts)
            if detail["subtasks"]:
                await self.gw.publish_event(
                    rk="ci.event.subtask.created",
                    correlation_id=scan_id,
                    data={
                        "scan_id": scan_id,
                        "task_id": tid,
                        "pipeline": entry["pipeline"],
                        "subtasks": len(detail["subtasks"]),
                    },
                )
            tasks_detail.append(detail)

        # ---- scan 收口：任一 task ok 即 done；全部未成功则 blocked ----
        if inspection:
            counts["plan_id"] = inspection.get("plan_id")
        counts["errors_promoted"] = counts["promoted"]
        counts["observed_only"] = counts["observed"]
        if any(d["status"] == "ok" for d in tasks_detail):
            scan_status, scan_err = "done", None
        else:
            scan_status = "blocked"
            scan_err = next((r.error for r in results if r.error), None) or {
                "code": "monitor_blocked",
                "detail": "所有 pipeline 的 monitor 命令均未成功",
            }
        await self.db.scan_close(scan_id, scan_status, counts, scan_err)
        counters.inc("ci_scans_total", status=scan_status)
        log_with(log, "info", "scan_done" if scan_status == "done" else "scan_blocked",
                 scan_id=scan_id, scenario=scenario, **counts)
        if wait_cases and subtasks_all:
            await self.engine.drain()
        return {
            "scan_id": scan_id,
            "status": scan_status,
            "counts": counts,
            "tasks": [t["task_id"] for t in tasks],
            "tasks_detail": tasks_detail,
            "subtasks": subtasks_all,
            "observations": observations_all,
            "error": scan_err,
            "run_id": run_id,
        }
