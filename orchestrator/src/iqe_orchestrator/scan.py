"""巡检执行：把统一下发型 ``{url, build}`` 的条目逐条推队 → 汇总分析。

  每个 pipeline 条目各发一条命令进 ``q.agent.monitor.scan``（prefetch=1 天然串行消费），
  命令带的是触发 id ``task_<ts32>_<rand16>``（不占 tasks 行，归档进 dispatch_detail）。
  全部返回后编排对 observations 做提升分析，每个提升的 job 建一条 task：只回一个
  jenkins pipeline job 时 taskid 第三段固定 ``0``，回多个 job 时每个 task 各带新的
  16 位随机段（见 common/ids.py）。

条目来源**只有一个**：调用方（API 或巡检计划）给的 ``pipelines=[{url, build?, env_id?}]``。
``url`` 硬性必填（v1.5）；没有登记文件、没有 mock 兜底 —— 演示假数据是 agent 侧按
``scenario_hint`` 的剧本行为，不占编排层的下发路径。旧字段 pipeline / pipeline_url /
source / jobs_filter / dry_run 已随契约一并退役。

``watch_once`` 是 watch 轮的下发原语（``{url, build:N}``，一次一条）：状态机在
inspection.InspectionRunner 里，这里只管发一条、记一轮 scans 台账、把结果递回去。
``promote_watch_failure`` 把「盯到的失败构建」提升成一条 task（走既有 start_task 链路）。

抑制规则不变：suppressed 的观测不建 task，只留 Monitor 证据与计数。
"""

from __future__ import annotations

import asyncio
import logging

from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.common.ids import new_dispatch_task_id, new_task_id, trigger_rand
from iqe_orchestrator.common.jenkins_url import job_path_from_url, normalize_base
from iqe_orchestrator.common.logs import counters, log_with

from .dispatch import BusGateway
from .graph import TaskEngine

log = logging.getLogger("orchestrator.scan")


def parse_scan_entry(item: object) -> dict:
    """API/计划条目 → 下发条目 ``{url, build:None, env_id?}``（扫描条目 build 必为空）。

    严格形状：只收对象、``url`` 必填；watch 条目（带 build）不走这里 —— 由计划层分流。
    不合法 ValueError（API 层 422），绝不静默兜底。
    """
    if not isinstance(item, dict):
        raise ValueError(f"pipeline 条目必须是对象 {{url, build?, env_id?}}：{item!r}")
    url = normalize_base(item.get("url"))
    build = item.get("build")
    if build is not None:
        raise ValueError(f"扫描条目不带 build（watch 计划由计划层分流）：{item!r}")
    entry: dict = {"url": url, "build": None}
    env_id = str(item.get("env_id") or "").strip()
    if env_id:
        entry["env_id"] = env_id
    return entry


class ScanRunner:
    def __init__(self, db, gateway: BusGateway, engine: TaskEngine):
        self.db = db
        self.gw = gateway
        self.engine = engine

    # ---- 环境凭据：下发时实时解析（token 不落进计划本身），一轮内同 env_id 只查一次库 ----
    async def jenkins_creds(self, env_id: str | None, *, cache: dict | None = None) -> dict | None:
        if not env_id:
            return None
        if cache is None:
            cache = {}
        if env_id not in cache:
            cache[env_id] = await self.db.jenkins_env_get(env_id)
        env = cache[env_id]
        if not env:
            return None
        return {
            "name": env["name"],
            "base_url": env["base_url"],
            "username": env.get("username") or "",
            "token": env.get("token") or "",
        }

    async def run_scan(
        self,
        *,
        pipelines: list[dict],
        scenario: str | None = None,
        lookback: str = "24h",
        wait_tasks: bool = False,
        scan_id: str | None = None,
        inspection: dict | None = None,
    ) -> dict:
        """一轮窗口扫描：逐条目推队 → 汇总分析。

        scan_id 可由调用方（巡检计划）预生成，便于台账先落「执行中」；inspection
        非空时原样进每条 Monitor 命令的 ``agent.inspection``（这轮必须真去 Jenkins
        读数，读不到 Blocked，不回落夹具）。
        """
        scan_id = scan_id or ulid()
        run_id = ulid()
        scenario = scenario or "default"
        await self.db.scan_open(scan_id, run_id, scenario)
        zero_counts = {
            "dispatches": 0,
            "observed": 0,
            "promoted": 0,
            "suppressed": 0,
            "tasks_created": 0,
        }
        if inspection:
            zero_counts["plan_id"] = inspection.get("plan_id")
        if not pipelines:
            # v1.5：无 mock 兜底 —— 没条目就是没条目，直接 blocked（API 层本应先 422 挡住）
            err = {
                "code": "no_pipelines",
                "detail": "没有可巡检的 pipeline：必须给出 [{url, build?, env_id?}]，url 必填",
            }
            await self.db.scan_close(scan_id, "blocked", zero_counts, err)
            counters.inc("ci_scans_total", status="blocked")
            log_with(log, "warn", "scan_blocked", scan_id=scan_id, scenario=scenario, reason="no_pipelines")
            return {
                "scan_id": scan_id,
                "status": "blocked",
                "counts": zero_counts,
                "dispatch_task_ids": [],
                "dispatch_detail": [],
                "tasks": [],
                "observations": [],
                "error": err,
            }
        # ---- 拆分：每个条目一条 monitor 命令 ----
        cred_cache: dict = {}
        dispatches: list[dict] = []  # 每个条目一次下发：dispatch_task_id 不占 tasks 行
        pending = []
        for i, entry in enumerate(pipelines):
            dispatch_id = new_dispatch_task_id()
            dispatches.append({"dispatch_task_id": dispatch_id, **entry})
            jenkins_env = await self.jenkins_creds(entry.get("env_id"), cache=cred_cache)
            pending.append(
                self.gw.dispatch(
                    stage="monitor",
                    mode="scan",
                    payload={
                        "scan_id": scan_id,
                        "task_id": dispatch_id,
                        "lookback": lookback,
                        "url": entry["url"],
                        "build": None,
                        **({"jenkins": jenkins_env} if jenkins_env else {}),
                        **({"inspection": inspection} if inspection else {}),
                    },
                    run_id=run_id,
                    step_id=f"scan{i}",  # idempotency_key 含 step_id，逐条目必须唯一
                    attempt=1,
                    task_id=dispatch_id,  # 下发用的触发 id：回执与派生 task 都靠它对齐
                    scan_id=scan_id,
                    scenario_hint=scenario,
                    # 触发 id 不占 tasks 台账（它归档在 scans.dispatch_task_ids）：
                    # 这一条 stage_runs 记的是「这一轮对这条 pipeline 的下发」，task_id 必须留空，
                    # 否则台账外键会把整轮扫描打死（见 dispatch() 的 occupies_ledger 注释）。
                    occupies_ledger=False,
                )
            )
        log_with(log, "info", "scan_dispatched", scan_id=scan_id, dispatches=len(dispatches))

        # ---- 汇总等待：agent 侧 prefetch=1 串行消费，编排层并发收口 ----
        results = await asyncio.gather(*pending)

        # ---- 逐次下发分析返回内容：沿提升规则，一个 job 一条 task ----
        counts = {
            "dispatches": len(dispatches),
            "observed": 0,
            "promoted": 0,
            "suppressed": 0,
            "tasks_created": 0,
        }
        dispatch_detail: list[dict] = []
        tasks_all: list[str] = []
        observations_all: list[dict] = []
        for entry, res in zip(dispatches, results, strict=True):
            did = entry["dispatch_task_id"]
            detail = {
                "dispatch_task_id": did,
                "url": entry["url"],
                "build": None,
                "status": res.status,
                "tasks": [],
            }
            if res.status != "ok":
                detail["error"] = res.error
                dispatch_detail.append(detail)
                continue
            observations = (res.output or {}).get("observations") or []
            observations_all.extend(observations)
            errors = [o for o in observations if o.get("signal") == "error" and not o.get("suppressed")]
            nones = [o for o in observations if o.get("signal") == "none"]
            jobs = errors + nones
            # 第三段规则：这次下发只有一个 job → 固定 _0；多个 job → 每个 task 各带 16 位随机
            single_job = len(jobs) == 1
            for obs in jobs:
                tid = new_task_id(did, single_job=single_job)
                # job 口径：优先采信 agent 回填的 obs.job，url 解析只是兜底锚点
                job = str(obs.get("job") or "") or job_path_from_url(entry["url"])
                tid = await self.engine.start_task(
                    obs=obs,
                    run_id=run_id,
                    scan_id=scan_id,
                    task_id=tid,
                    dispatch_task_id=did,
                    pipeline=job,
                    pipeline_url=entry["url"],
                )
                detail["tasks"].append(tid)
                tasks_all.append(tid)
            counts["promoted"] += len(errors)
            counts["observed"] += len(observations)
            counts["suppressed"] += sum(1 for o in observations if o.get("suppressed"))
            counts["tasks_created"] += len(jobs)
            if detail["tasks"]:
                await self.gw.publish_event(
                    rk="ci.event.task.created",
                    correlation_id=scan_id,
                    data={
                        "scan_id": scan_id,
                        "dispatch_task_id": did,
                        "trigger_rand": trigger_rand(did),
                        "pipeline": entry["url"],
                        "tasks": len(detail["tasks"]),
                    },
                )
            dispatch_detail.append(detail)

        # ---- scan 收口：任一下发 ok 即 done；全部未成功则 blocked ----
        if inspection:
            counts["plan_id"] = inspection.get("plan_id")
        counts["errors_promoted"] = counts["promoted"]
        counts["observed_only"] = counts["observed"]
        if any(d["status"] == "ok" for d in dispatch_detail):
            scan_status, scan_err = "done", None
        else:
            scan_status = "blocked"
            scan_err = next((r.error for r in results if r.error), None) or {
                "code": "monitor_blocked",
                "detail": "所有 pipeline 的 monitor 命令均未成功",
            }
        await self.db.scan_close(
            scan_id, scan_status, counts, scan_err,
            dispatch_task_ids=[d["dispatch_task_id"] for d in dispatches],
        )
        counters.inc("ci_scans_total", status=scan_status)
        log_with(log, "info", "scan_done" if scan_status == "done" else "scan_blocked",
                 scan_id=scan_id, scenario=scenario, **counts)
        if wait_tasks and tasks_all:
            await self.engine.drain()
        return {
            "scan_id": scan_id,
            "status": scan_status,
            "counts": counts,
            "dispatch_task_ids": [d["dispatch_task_id"] for d in dispatches],
            "dispatch_detail": dispatch_detail,
            "tasks": tasks_all,
            "observations": observations_all,
            "error": scan_err,
            "run_id": run_id,
        }

    # ------------------------------------------------------------------ watch 原语
    async def watch_once(
        self,
        *,
        scan_id: str,
        run_id: str,
        url: str,
        build: int,
        round_no: int,
        lookback: str = "24h",
        jenkins: dict | None = None,
        inspection: dict | None = None,
        scenario: str | None = None,
    ) -> tuple[str, object]:
        """watch 一轮：对 ``{url}{build}`` 发一条检查命令并等回执（step_id=watch{round}）。

        返回 ``(dispatch_task_id, StepResult)``；scans 台账各记一行（这一轮检查的
        实际记录），building 判定与排期由调用方（计划状态机）负责。
        """
        dispatch_id = new_dispatch_task_id()
        await self.db.scan_open(scan_id, run_id, scenario or "default")
        res = await self.gw.dispatch(
            stage="monitor",
            mode="scan",
            payload={
                "scan_id": scan_id,
                "task_id": dispatch_id,
                "lookback": lookback,
                "url": url,
                "build": build,
                **({"jenkins": jenkins} if jenkins else {}),
                **({"inspection": inspection} if inspection else {}),
            },
            run_id=run_id,
            step_id=f"watch{round_no}",  # 同一 watch 会话逐轮唯一，撞幂等键即重放保护
            attempt=1,
            task_id=dispatch_id,
            scan_id=scan_id,
            scenario_hint=scenario,
            occupies_ledger=False,
        )
        out = res.output or {}
        counts = {
            "dispatches": 1,
            "watched": 1,
            "round": round_no,
            "build": build,
            "building": out.get("building") if res.status == "ok" else None,
            "result": out.get("result") if res.status == "ok" else None,
            "tasks_created": 0,
        }
        if inspection:
            counts["plan_id"] = inspection.get("plan_id")
        if res.status == "ok":
            await self.db.scan_close(
                scan_id, "done", counts, None, dispatch_task_ids=[dispatch_id]
            )
        else:
            await self.db.scan_close(
                scan_id, "blocked", counts, res.error, dispatch_task_ids=[dispatch_id]
            )
        counters.inc("ci_watch_total", status=res.status)
        return dispatch_id, res

    async def promote_watch_failure(
        self,
        *,
        scan_id: str,
        run_id: str,
        dispatch_task_id: str,
        url: str,
        build: int,
        watch_output: dict,
    ) -> str:
        """watch 结果 building=false 且 FAILURE/ABORTED → 提升一条 task 进 triage 链路。

        observation 由 watch 回执构造（契约 §2.5 watch 分支）：job 口径优先取回执里的
        ``job``，url 解析兜底；log_excerpt 随行，后续复现链路自己拉全量日志。
        """
        job = str(watch_output.get("job") or "") or job_path_from_url(url)
        obs = {
            "source": "jenkins",
            "job": job,
            "build": build,
            "result": str(watch_output.get("result") or "FAILURE").upper(),
            "signal": "error",
            "log_excerpt": watch_output.get("log_excerpt"),
            "promoted_reason": "watch_failure",
        }
        tid = await self.engine.start_task(
            obs=obs,
            run_id=run_id,
            scan_id=scan_id,
            task_id=new_task_id(dispatch_task_id, single_job=True),
            dispatch_task_id=dispatch_task_id,
            pipeline=job,
            pipeline_url=url,
        )
        await self.gw.publish_event(
            rk="ci.event.task.created",
            correlation_id=scan_id,
            data={
                "scan_id": scan_id,
                "dispatch_task_id": dispatch_task_id,
                "trigger_rand": trigger_rand(dispatch_task_id),
                "pipeline": url,
                "tasks": 1,
                "watch": True,
            },
        )
        log_with(
            log, "info", "watch_failure_promoted",
            scan_id=scan_id, task_id=tid, build=build, result=obs["result"],
        )
        return tid
