"""Postgres 访问层（复用集群 infra-database/postgres）。

写权分工（实现期收敛，避免双写竞态）：
- 编排层拥有 tasks / tasks（原 tasks）/ scans / stage_runs / plans / workflows /
- daily_reports / reviews /
  tickets / remediations / verifications / regressions / kb_entries /
  recovery_scans（启动恢复扫描审计，migrations/011），以及
  config_revisions（节点配置的真源，只有发布路径会写，见 doc 09 §6.1）
  和 bus_config_changes（Event Bus 页改配置的流水，见 bus_api.py）；
- Agent 只写 evidence 与 msg_dedup（幂等层 1）。
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import asyncpg

from .config import cfg
from .paths import migrations_dir

log = logging.getLogger("ci_triage.common.db")

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "migrations" / "001_init.sql"

STAGES = (
    "monitor",
    "triage",
    "reviewer",
    "remediation",
    "reproduction",
    "regression",
    "ticketing",
    "reporting",
)

#: 巡检计划可改字段 → 更新片段（`$` 占位符在拼 SQL 时换成 `$i`）。
#: 放模块级而不是类属性：类属性里的可变字典是共享状态，谁都可能改到别人（RUF012）。
PLAN_UPDATE_COLS: dict[str, str] = {
    "name": "name = $",
    "pipelines": "pipelines = $::jsonb",
    "strategy": "strategy = $",
    "params": "params = $::jsonb",
    "lookback": "lookback = $",
    "scenario": "scenario = $",
    "enabled": "enabled = $",
    "next_run_at": "next_run_at = $",
    "last_run_at": "last_run_at = $",
    "last_scan_id": "last_scan_id = $",
    "last_error": "last_error = $::jsonb",
    "run_count": "run_count = $",
    "watch_state": "watch_state = $::jsonb",  # 008：watch 会话上下文（见 migrations/008）
}


def _as_date(day: str | date) -> date:
    """asyncpg 的 date 编码器只接受 date 对象；调用方（含 Agent）传的是 'YYYY-MM-DD' 字符串。"""
    if isinstance(day, date):
        return day
    return date.fromisoformat(str(day)[:10])


class DB:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    @staticmethod
    async def _init_conn(conn: asyncpg.Connection) -> None:
        """jsonb/json 读出来就是 dict/list（写入侧允许直接传已序列化的字符串）。"""

        def _enc(v):
            if v is None or isinstance(v, (str, bytes)):
                return v
            return json.dumps(v, ensure_ascii=False)

        for typ in ("jsonb", "json"):
            await conn.set_type_codec(
                typ, encoder=_enc, decoder=json.loads, schema="pg_catalog", format="text"
            )

    @classmethod
    async def create(cls, dsn: str | None = None, min_size: int = 1, max_size: int = 8) -> DB:
        pool = await asyncpg.create_pool(
            dsn or cfg.pg_dsn,
            min_size=min_size,
            max_size=max_size,
            timeout=15,
            command_timeout=30,
            init=cls._init_conn,
        )
        return cls(pool)

    async def close(self) -> None:
        await self.pool.close()

    async def init_schema(self) -> None:
        """按文件名顺序执行 migrations/*.sql（都是幂等语句，可以重复跑）。

        001 之外还有 002_nodes_config.sql（节点配置真源）。Agent 侧的 common/ 没有
        migrations 目录，也没人调本方法；真被调用时退回只跑 001（它自带全部基础表），
        不该因为找不到目录就把 Agent 起服务卡住。
        """
        files = [SCHEMA_FILE]
        try:
            files += sorted(p for p in migrations_dir().glob("*.sql") if p != SCHEMA_FILE)
        except FileNotFoundError:
            log.debug("没有 migrations 目录（Agent 侧正常），只执行 %s", SCHEMA_FILE.name)
        for f in files:
            async with self.pool.acquire() as conn:
                await conn.execute(f.read_text(encoding="utf-8"))
            log.info("schema applied: %s", f.name)

    # ---------- 幂等层 1 ----------
    async def claim(self, key: str, stage: str) -> bool:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "insert into msg_dedup(dedup_key, stage) values($1,$2) "
                "on conflict (dedup_key) do nothing returning dedup_key",
                key,
                stage,
            )
            return row is not None

    async def has_result(self, key: str) -> bool:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select 1 from stage_runs where idempotency_key=$1 and status='done'", key
            )
            return row is not None

    async def cached_result(self, key: str) -> dict | None:
        """本地缓存的完整 result envelope（agents migrations/002）；没有则 None。"""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("select result from msg_dedup where dedup_key=$1", key)
        return row["result"] if row else None

    async def remember_result(self, key: str, result: dict) -> None:
        """执行完先落结果再 publish；崩溃窗口内重投凭它重发。"""
        async with self.pool.acquire() as conn:
            await conn.execute(
                "update msg_dedup set result=$2::jsonb where dedup_key=$1",
                key,
                json.dumps(result, ensure_ascii=False),
            )

    async def stage_output_by_key(self, key: str) -> dict | None:
        """迁移前旧数据兜底：从编排层 stage_runs 的 done 行取 output 重建 result。"""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select output from stage_runs where idempotency_key=$1 and status='done'", key
            )
        return row["output"] if row else None

    # ---------- 证据 ----------
    async def save_evidence(
        self,
        *,
        task_id: str | None,
        stage: str,
        kind: str,
        meta: dict,
        body: str,
        scan_id: str | None = None,
    ) -> str:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "insert into evidence(task_id, scan_id, stage, kind, meta, body) "
                "values($1,$2,$3,$4,$5::jsonb,$6) returning id",
                task_id,
                scan_id,
                stage,
                kind,
                json.dumps(meta, ensure_ascii=False),
                body[:20000],
            )
        return f"db://evidence/{row['id']}"

    async def evidence(self, task_id: str) -> list[dict]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "select id, task_id, scan_id, stage, kind, uri, meta, left(body,400) as excerpt, created_at "
                "from evidence where task_id=$1 order by id",
                task_id,
            )
        return [dict(r) for r in rows]

    # ---------- Task（唯一任务单元：一个 pipeline job 一条流程；见 common/ids.py 与 migrations/007） ----------
    async def create_task(
        self,
        *,
        task_id: str,
        run_id: str,
        job: str,
        signal: str,
        status: str,
        scan_id: str | None = None,
        dispatch_task_id: str | None = None,
        pipeline: str | None = None,
        pipeline_url: str | None = None,
        build: str | None = None,
        signature: str | None = None,
        source: str = "mock",
        workflow_key: str | None = None,
        plan_id: str | None = None,
        plan_source: str | None = None,
        priority: int = 1,
        payload: dict | None = None,
        scenario_hint: str | None = None,
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into tasks(task_id, run_id, scan_id, dispatch_task_id, pipeline, pipeline_url,
                                     source, job, build, signal, signature, status, workflow_key, plan_id,
                                     plan_source, priority, payload, scenario_hint)
                   values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17::jsonb,$18)
                   on conflict (task_id) do nothing""",
                task_id,
                run_id,
                scan_id,
                dispatch_task_id,
                pipeline,
                pipeline_url,
                source,
                job,
                build,
                signal,
                signature,
                status,
                workflow_key,
                plan_id,
                plan_source,
                priority,
                json.dumps(payload or {}, ensure_ascii=False),
                scenario_hint,
            )

    async def set_task_status(self, task_id: str, status: str, **extra) -> None:
        sets, args = ["status=$2", "updated_at=now()"], [task_id, status]
        for k, v in extra.items():
            sets.append(f"{k}=${len(args) + 1}")
            args.append(json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
        async with self.pool.acquire() as conn:
            await conn.execute(f"update tasks set {', '.join(sets)} where task_id=$1", *args)

    async def get_task(self, task_id: str) -> dict | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("select * from tasks where task_id=$1", task_id)
        return dict(row) if row else None

    async def list_tasks(
        self,
        *,
        status: str | None = None,
        signal: str | None = None,
        plan_source: str | None = None,
        scan_id: str | None = None,
        dispatch_task_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict]:
        """task 台账：附带每个 task 的 stage 次数与最后活动时间（前端列表直接用）。

        offset 供启动恢复扫描分页翻全量（resume_incomplete），普通调用不用传。
        """
        # 过滤值 str + limit/offset int 混装：显式放开元素类型（mypy arg-type）
        where = "where true"
        args: list[Any] = []
        for col, val in (
            ("status", status),
            ("signal", signal),
            ("plan_source", plan_source),
            ("scan_id", scan_id),
            ("dispatch_task_id", dispatch_task_id),
        ):
            if val:
                args.append(val)
                where += f" and {col}=${len(args)}"
        args.append(limit)
        args.append(offset)
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                f"""select t.*,
                       (select count(*) from stage_runs s where s.task_id=t.task_id) as stage_count,
                       (select max(started_at) from stage_runs s where s.task_id=t.task_id) as last_at
                    from tasks t {where} order by t.created_at desc
                    limit ${len(args) - 1} offset ${len(args)}""",
                *args,
            )
        return [dict(r) for r in rows]

    async def list_dispatches(self, limit: int = 50) -> list[dict]:
        """一次下发（monitor 触发）聚合出它派生了哪些 task —— 「最后 16 位」反查的入口。"""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """select split_part(task_id, '_', 3) as trigger_rand,
                          count(distinct dispatch_task_id) as dispatch_count,
                          min(dispatch_task_id) as dispatch_task_id,
                          count(*) as task_count,
                          count(*) filter (where status in ('closed','closed_rejected')) as closed_count,
                          min(created_at) as first_at, max(updated_at) as last_at
                    from tasks
                    group by trigger_rand
                    order by min(created_at) desc limit $1""",
                limit,
            )
        return [dict(r) for r in rows]

    async def find_by_trigger_rand(self, trigger_rand: str) -> list[dict]:
        """给 16 位随机段（日志与 DLQ 里最常看到的那一段）→ 当时触发的下发 id 与它派生的 task。

        走表达式索引 idx_tasks_trigger on tasks ((split_part(task_id, '_', 3)))。
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """select task_id, dispatch_task_id, job, build, signal, status, scan_id
                     from tasks
                    where split_part(task_id, '_', 3) = $1
                    order by created_at""",
                trigger_rand,
            )
        return [dict(r) for r in rows]

    # ---------- 评审暂停（per-task 断点 + 暂停台账；见 migrations/008/009） ----------
    async def add_breakpoint(self, task_id: str, step_id: str) -> None:
        """下断点，幂等 upsert；同 (task, step) 拆后再设 = 复活该行（N5 软删审计）。"""
        async with self.pool.acquire() as conn:
            await conn.execute(
                "insert into review_breakpoints(task_id, step_id) values($1,$2) "
                "on conflict (task_id, step_id) do update set "
                "status = 'standing', removed_at = null, removed_reason = null, "
                "created_at = now()",
                task_id,
                step_id,
            )

    async def get_breakpoint(self, task_id: str, step_id: str) -> dict | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select * from review_breakpoints "
                "where task_id=$1 and step_id=$2 and status='standing'",
                task_id,
                step_id,
            )
        return dict(row) if row else None

    async def list_breakpoints(self, task_id: str | None = None) -> list[dict]:
        async with self.pool.acquire() as conn:
            if task_id is None:
                rows = await conn.fetch(
                    "select * from review_breakpoints "
                    "where status='standing' order by created_at"
                )
            else:
                rows = await conn.fetch(
                    "select * from review_breakpoints "
                    "where task_id=$1 and status='standing' order by created_at",
                    task_id,
                )
        return [dict(r) for r in rows]

    async def delete_breakpoint(self, task_id: str, step_id: str, reason: str = "manual") -> bool:
        """软删除（N5，migrations/009）：留痕供命中率分母（设岗总次数）回溯。

        reason：hit = 流程命中拆（graph 元循环）；manual = 人工经 DELETE API 拆。
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "update review_breakpoints set status='removed', removed_at=now(), "
                "removed_reason=$3 "
                "where task_id=$1 and step_id=$2 and status='standing' returning task_id",
                task_id,
                step_id,
                reason,
            )
        return row is not None

    async def breakpoint_hit_stats(self) -> dict:
        """设岗/命中/在岗计数（doc 16 §5.3，N5 审计）。

        placed = 全表行数 = 出现过的 (task, step) 组合数（软删留痕可回溯；拆后再设是
        复活同一行，复活时清 reason，不重复计数）；
        hits = 命中拆除的行（removed_reason='hit'）——命中率的分子。
        刻意不用 review_pauses 行数当分子：台账里混着声明式岗哨的暂停与 N5 上线前的
        旧数据（分母只覆盖 API 断点），拿它算比率会爆表（实测 733%）；hits ≤ placed 恒成立。
        """
        async with self.pool.acquire() as conn:
            placed = await conn.fetchval("select count(*) from review_breakpoints")
            standing = await conn.fetchval(
                "select count(*) from review_breakpoints where status='standing'"
            )
            hits = await conn.fetchval(
                "select count(*) from review_breakpoints where removed_reason='hit'"
            )
        return {
            "placed": int(placed),
            "standing": int(standing),
            "hits": int(hits),
        }

    async def create_pause(
        self,
        *,
        pause_id: str,
        task_id: str,
        gen: int,
        step_id: str,
        attempt: int,
        mode: str,
        agent_output: dict,
    ) -> None:
        """重入不覆盖已有 decision/status（唯一键 task_id,gen,step_id,attempt）。"""
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into review_pauses(pause_id, task_id, gen, step_id, attempt,
                                             mode, agent_output)
                   values($1,$2,$3,$4,$5,$6,$7::jsonb)
                   on conflict (task_id, gen, step_id, attempt) do nothing""",
                pause_id,
                task_id,
                gen,
                step_id,
                attempt,
                mode,
                json.dumps(agent_output, ensure_ascii=False),
            )

    async def get_pause(self, pause_id: str) -> dict | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select * from review_pauses where pause_id=$1", pause_id
            )
        return dict(row) if row else None

    async def list_pauses(
        self, status: str | None = None, limit: int = 50
    ) -> list[dict]:
        async with self.pool.acquire() as conn:
            if status is None:
                rows = await conn.fetch(
                    "select * from review_pauses order by created_at desc, "
                    "pause_id desc limit $1",
                    limit,
                )
            else:
                rows = await conn.fetch(
                    "select * from review_pauses where status=$1 "
                    "order by created_at desc, pause_id desc limit $2",
                    status,
                    limit,
                )
        return [dict(r) for r in rows]

    async def list_pauses_by_task(self, task_id: str, limit: int = 200) -> list[dict]:
        """A5 交叉视图（doc 16 §3.2）：某 task 的全部暂停行（含历史 gen），旧→新。

        checkpoint_id 不在这张表——业务表只存引用关联，快照链从 checkpointer 读。
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "select * from review_pauses where task_id=$1 "
                "order by created_at, pause_id limit $2",
                task_id,
                limit,
            )
        return [dict(r) for r in rows]

    async def pause_counts_by_task(self) -> list[dict]:
        """按 task 聚合暂停台账（waiting/done/latest），供任务下拉「暂停×N」徽标。

        全量分组不分页：行数 = 有台账的 task 数（演示规模，见 spec §6 边界）；
        resuming 等过渡态不计入 waiting/done 口径，但 task 行仍出现——徽标与
        「待复核」收件箱（全局 waiting 列表）口径互补，对账走 /metrics。
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "select task_id,"
                " count(*) filter (where status='waiting')::int as waiting,"
                " count(*) filter (where status='done')::int as done,"
                " max(created_at) as latest_created_at"
                " from review_pauses group by task_id"
                " order by max(created_at) desc"
            )
        return [dict(r) for r in rows]

    async def pause_waiting_stats(self) -> tuple[int, float]:
        """(waiting 行数, 最老 waiting 行距現在秒数)；无等待时 (0, 0.0)。

        供 /metrics 暴露 gauge；直接库测避免进程内计数在重启/多副本下漂移。
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select count(*)::int as n, "
                "extract(epoch from (now() - min(created_at)))::float8 as oldest "
                "from review_pauses where status='waiting'"
            )
        n = int(row["n"] or 0)
        return n, float(row["oldest"]) if row["oldest"] is not None else 0.0

    async def claim_pause(self, pause_id: str, decision: dict) -> bool:
        """原子 waiting→resuming，decision 落库后不可变；并发只有一个能赢。"""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "update review_pauses set status='resuming', decision=$2::jsonb, "
                "decided_at=now() where pause_id=$1 and status='waiting' "
                "returning pause_id",
                pause_id,
                json.dumps(decision, ensure_ascii=False),
            )
        return row is not None

    async def finish_pause(self, pause_id: str) -> None:
        """业务写入完成后 resuming→done。"""
        async with self.pool.acquire() as conn:
            await conn.execute(
                "update review_pauses set status='done' "
                "where pause_id=$1 and status='resuming'",
                pause_id,
            )

    async def pause_decided_lags(self, limit: int = 5000) -> list[float]:
        """效能口径（16 号 §5.3）：已裁决暂停的响应时延秒数（最新在前取 limit）。

        排除 replay 放行的作废行——它们由系统瞬时落账，不代表人工响应速度。
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """select extract(epoch from (decided_at - created_at)) as secs
                   from review_pauses
                   where decided_at is not null
                     and coalesce(decision->>'action', '') <> 'abandoned_by_replay'
                   order by decided_at desc limit $1""",
                limit,
            )
        return [float(r["secs"]) for r in rows if r["secs"] is not None]

    # ---------- recovery_scans（启动恢复扫描审计，migrations/011） ----------
    async def record_recovery_scan(
        self, *, scanned: int, resumed: int, recovery_failed: int, skipped_busy: int
    ) -> None:
        """resume_incomplete 扫描结束时落一行；成功率指标从全表 SUM 聚合（持久化）。"""
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into recovery_scans(scanned, resumed, recovery_failed, skipped_busy)
                   values($1,$2,$3,$4)""",
                scanned,
                resumed,
                recovery_failed,
                skipped_busy,
            )

    async def recovery_scan_totals(self) -> dict:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select coalesce(sum(scanned),0) as scanned, coalesce(sum(resumed),0) as resumed,"
                "coalesce(sum(recovery_failed),0) as recovery_failed,"
                "coalesce(sum(skipped_busy),0) as skipped_busy from recovery_scans"
            )
        return {k: int(row[k]) for k in ("scanned", "resumed", "recovery_failed", "skipped_busy")}

    # ---------- stage_runs（编排层唯一写者） ----------
    async def stage_run_open(
        self,
        *,
        key: str,
        task_id: str | None,
        run_id: str,
        scan_id: str | None,
        stage: str,
        step_id: str,
        mode: str | None,
        attempt: int,
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into stage_runs(task_id, run_id, scan_id, stage, step_id, mode, attempt,
                                          status, idempotency_key)
                   values($1,$2,$3,$4,$5,$6,$7,'dispatched',$8)
                   on conflict (idempotency_key) do update set status='dispatched', started_at=now()""",
                task_id,
                run_id,
                scan_id,
                stage,
                step_id,
                mode,
                attempt,
                key,
            )

    async def stage_run_close(
        self, *, key: str, status: str, output: dict | None, error: dict | None
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """update stage_runs set status=$2, finished_at=now(),
                          latency_ms=cast(extract(epoch from (now()-started_at))*1000 as int),
                          output=$3::jsonb, error=$4::jsonb
                   where idempotency_key=$1""",
                key,
                status,
                json.dumps(output, ensure_ascii=False) if output is not None else None,
                json.dumps(error, ensure_ascii=False) if error is not None else None,
            )

    async def stage_run_mark_late(
        self, key: str, status: str, output: dict | None, error: dict | None
    ) -> int:
        """迟到的 result（编排层已判超时）：只允许把 dispatched/timeout/failed 改写为 late，
        不能让迟到的成功结果复活已判超时的 attempt。"""
        async with self.pool.acquire() as conn:
            res = await conn.execute(
                """update stage_runs set status='late', finished_at=now(),
                          latency_ms=cast(extract(epoch from (now()-started_at))*1000 as int),
                          output=coalesce($2::jsonb, output), error=coalesce($3::jsonb, error)
                   where idempotency_key=$1 and status in ('dispatched','timeout','failed')""",
                key,
                json.dumps(output, ensure_ascii=False) if output is not None else None,
                json.dumps(error, ensure_ascii=False) if error is not None else None,
            )
        try:
            return int(res.split()[-1])
        except Exception:
            return 0

    async def count_workflows(self) -> int:
        async with self.pool.acquire() as conn:
            return int(await conn.fetchval("select count(*) from workflows"))

    async def max_attempt_by_step(self, task_id: str) -> dict[str, int]:
        """回放（replay）时用它给 attempt 播种：新 attempt 必须比历史上限更大，
        这样 idempotency_key 全新，Agent 不会把重放当成重复消息丢弃。"""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "select step_id, max(attempt) a from stage_runs where task_id=$1 group by step_id",
                task_id,
            )
        return {r["step_id"]: int(r["a"]) for r in rows}

    async def trace(self, task_id: str) -> list[dict]:
        async with self.pool.acquire() as conn:
            task = await conn.fetchrow("select run_id from tasks where task_id=$1", task_id)
            if not task:
                return []
            rows = await conn.fetch(
                """select s.* from stage_runs s
                   where s.task_id=$1 or (s.task_id is null and s.run_id=$2 and s.stage='monitor')
                   order by s.started_at, s.id""",
                task_id,
                task["run_id"],
            )
        return [dict(r) for r in rows]

    async def stage_outputs(self, task_id: str) -> dict[str, list[dict]]:
        """按 stage 聚合本 Case 所有成功的 step 输出（同一 stage 可能执行多次，如 reviewer 三闸门）。"""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "select stage, mode, step_id, attempt, output from stage_runs "
                "where task_id=$1 and status='done' order by id",
                task_id,
            )
        out: dict[str, list[dict]] = {}
        for r in rows:
            out.setdefault(r["stage"], []).append(
                {
                    "mode": r["mode"],
                    "step_id": r["step_id"],
                    "attempt": r["attempt"],
                    "output": r["output"] or {},
                }
            )
        return out

    async def get_stage_output(self, task_id: str, stage: str) -> dict | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select output from stage_runs where task_id=$1 and stage=$2 and status='done' "
                "order by attempt desc limit 1",
                task_id,
                stage,
            )
        return row["output"] if row else None

    # ---------- 计划 / workflow ----------
    async def upsert_plan(
        self,
        *,
        plan_id: str,
        task_id: str | None,
        source: str,
        workflow_key: str | None,
        degraded: bool,
        path: str,
        sha256: str,
        validator: str,
        steps: list[dict],
        rationale: str | None,
        model: str | None,
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into plans(plan_id, task_id, source, workflow_key, degraded, file_path,
                                     yaml_sha256, validator, steps, rationale, model)
                   values($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10,$11)
                   on conflict (plan_id) do nothing""",
                plan_id,
                task_id,
                source,
                workflow_key,
                degraded,
                path,
                sha256,
                validator,
                json.dumps(steps, ensure_ascii=False),
                rationale,
                model,
            )

    async def get_plan(self, task_id: str) -> dict | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select p.* from plans p join tasks c on c.task_id=$1 where p.task_id=c.task_id "
                "order by p.created_at desc limit 1",
                task_id,
            )
        return dict(row) if row else None

    async def list_plans(self, limit: int = 50) -> list[dict]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("select * from plans order by created_at desc limit $1", limit)
        return [dict(r) for r in rows]

    async def upsert_workflow(
        self,
        *,
        key: str,
        title: str,
        enabled: bool,
        priority: int,
        match: dict,
        steps: list[dict],
        source: str,
        version: int,
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into workflows(key, title, enabled, priority, match, steps, source, version)
                   values($1,$2,$3,$4,$5::jsonb,$6::jsonb,$7,$8)
                   on conflict (key) do update set title=$2, enabled=$3, priority=$4, match=$5::jsonb,
                     steps=$6::jsonb, source=$7, version=$8, updated_at=now()""",
                key,
                title,
                enabled,
                priority,
                json.dumps(match, ensure_ascii=False),
                json.dumps(steps, ensure_ascii=False),
                source,
                version,
            )

    # ---------------- 配置世代：nodes.json 的真源（doc 09 §6.1，只有编排层写）----------------
    async def config_publish(
        self,
        *,
        kind: str,
        version: str,
        sha256: str,
        doc: dict,
        note: str | None = None,
        actor: str | None = None,
    ) -> None:
        """发布一个世代：新版 published，同 kind 原来的 published 退成 retired。

        两步必须同事务 —— 中途崩掉会留下两个 published，重启时物化哪一版都不对。
        同 (kind, version) 重复发布按「内容重发」处理：覆盖正文与时间。
        """
        payload = json.dumps(doc, ensure_ascii=False)
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "update config_revisions set status='retired'"
                " where kind=$1 and status='published' and version <> $2",
                kind,
                version,
            )
            await conn.execute(
                """insert into config_revisions
                     (kind, version, sha256, doc, status, note, actor, published_at)
                   values($1,$2,$3,$4::jsonb,'published',$5,$6,now())
                   on conflict (kind, version) do update set
                     sha256=$3, doc=$4::jsonb, status='published',
                     note=$5, actor=$6, published_at=now()""",
                kind,
                version,
                sha256,
                payload,
                note,
                actor,
            )

    async def config_seed(
        self,
        *,
        kind: str,
        version: str,
        sha256: str,
        doc: dict,
        actor: str = "image",
    ) -> bool:
        """库里一版都没有时，把镜像内的那版记进去（有历史就绝不覆盖）。返回是否插入。"""
        async with self.pool.acquire() as conn:
            res = await conn.execute(
                """insert into config_revisions(kind, version, sha256, doc, status, note, actor, published_at)
                   values($1,$2,$3,$4::jsonb,'published',$5,$6,now())
                   on conflict (kind, version) do nothing""",
                kind,
                version,
                sha256,
                json.dumps(doc, ensure_ascii=False),
                "镜像内基线（首次启动登记）",
                actor,
            )
        return res.endswith("1")

    async def config_patch(
        self,
        *,
        kind: str,
        version: str,
        patch: Callable[[dict], None],
        note: str | None = None,
        actor: str | None = None,
    ) -> dict:
        """事务内对当前 published 的 doc 做「读-改-写」（配置面板并发安全的唯一入口）。

        面板一次只改一份 doc 里的一个格子，不能整份覆盖：两人同时改不同 agent 的契约时，
        先读后整份写会把对方刚存的那格冲掉。这里 ``select … for update`` 锁行后再合并，
        合并函数由调用方给（纯函数，读起来像在改内存）。
        """
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                """select doc from config_revisions
                   where kind=$1 and status='published'
                   order by published_at desc limit 1 for update""",
                kind,
            )
            doc: dict = dict(row["doc"] or {}) if row else {}
            patch(doc)
            payload = json.dumps(doc, ensure_ascii=False, sort_keys=True)
            sha = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            await conn.execute(
                "update config_revisions set status='retired'"
                " where kind=$1 and status='published' and version <> $2",
                kind,
                version,
            )
            await conn.execute(
                """insert into config_revisions
                     (kind, version, sha256, doc, status, note, actor, published_at)
                   values($1,$2,$3,$4::jsonb,'published',$5,$6,now())
                   on conflict (kind, version) do update set
                     sha256=$3, doc=$4::jsonb, status='published',
                     note=$5, actor=$6, published_at=now()""",
                kind,
                version,
                sha,
                json.dumps(doc, ensure_ascii=False),
                note,
                actor,
            )
            return {"kind": kind, "version": version, "sha256": sha, "doc": doc}

    async def config_put(
        self,
        *,
        kind: str,
        key: str,
        doc: dict,
        note: str | None = None,
        actor: str | None = None,
    ) -> dict:
        """按 key 存一份独立文档（workflow 草稿用）：**不 retire 其它行**。

        草稿是多档并存的，和「配置世代」语义不同——后者一个 kind 只允许一版生效。
        """
        payload = json.dumps(doc, ensure_ascii=False, sort_keys=True)
        sha = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into config_revisions
                     (kind, version, sha256, doc, status, note, actor, published_at)
                   values($1,$2,$3,$4::jsonb,'published',$5,$6,now())
                   on conflict (kind, version) do update set
                     sha256=$3, doc=$4::jsonb, note=$5, actor=$6, published_at=now()""",
                kind,
                key,
                sha,
                json.dumps(doc, ensure_ascii=False),
                note,
                actor,
            )
        return {"kind": kind, "key": key, "sha256": sha}

    async def config_published(self, kind: str = "nodes") -> dict | None:
        """当前 published 的那一版（含整份 doc）。"""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """select version, sha256, doc, note, actor, published_at
                   from config_revisions
                   where kind=$1 and status='published'
                   order by published_at desc limit 1""",
                kind,
            )
        return dict(row) if row else None

    async def config_revision(self, kind: str, version: str) -> dict | None:
        """按版本号取一版（含 doc），回滚用。"""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select version, sha256, doc, status, note, actor, published_at"
                " from config_revisions where kind=$1 and version=$2",
                kind,
                version,
            )
        return dict(row) if row else None

    async def config_history(
        self, kind: str = "nodes", limit: int = 20, *, include_doc: bool = False
    ) -> list[dict]:
        """最近 N 版清单（默认不带 doc 正文，只给大小与时间，列表页够用）。

        ``include_doc=True`` 才把 doc 正文一起取回（LLM 配置历史要看内容做对比）。
        正文里可能有 api_key —— **调用方必须负责打码再外曝**；
        节点版本对照 / 列表页不需要，别顺手开这个参数。
        """
        cols = (
            "version, sha256, status, note, actor, created_at, published_at, "
            "octet_length(doc::text) as bytes"
        )
        if include_doc:
            cols += ", doc"
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                f"""select {cols}
                   from config_revisions
                   where kind=$1
                   order by coalesce(published_at, created_at) desc
                   limit $2""",
                kind,
                limit,
            )
        return [dict(r) for r in rows]

    # ---------- Event Bus 配置改动台账（见 migrations/003_bus_config.sql） ----------
    async def bus_config_log(
        self,
        *,
        stage: str,
        changed: list[str],
        before: dict,
        after: dict,
        note: str | None,
        actor: str,
        applied: str,
        detail: str | None = None,
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into bus_config_changes(stage, changed, before, after, note, actor, applied, detail)
                   values($1,$2::jsonb,$3::jsonb,$4::jsonb,$5,$6,$7,$8)""",
                stage,
                json.dumps(changed, ensure_ascii=False),
                json.dumps(before, ensure_ascii=False),
                json.dumps(after, ensure_ascii=False),
                note,
                actor,
                applied,
                detail,
            )

    async def bus_config_history(self, limit: int = 20, stage: str | None = None) -> list[dict]:
        sql = "select * from bus_config_changes"
        args: list[Any] = []
        if stage:
            args.append(stage)
            sql += f" where stage=${len(args)}"
        args.append(limit)
        sql += f" order by id desc limit ${len(args)}"
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [dict(r) for r in rows]

    async def prune_workflows(self, keep: list[str]) -> int:
        """注册表镜像：删掉 YAML 里已不存在的旧行（工作流改名/下线的清理）。"""
        async with self.pool.acquire() as conn:
            res = await conn.execute(
                "delete from workflows where source='file' and not (key = any($1::text[]))", keep
            )
        try:
            return int(str(res).split()[-1])
        except (ValueError, IndexError):
            return 0

    async def list_workflows(self) -> list[dict]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("select * from workflows order by key")
        return [dict(r) for r in rows]

    # ---------- Workflow 版本（见 migrations/006_workflow_versions.sql） ----------
    # 写权同「配置世代」段：只有编排层的发布路径写这张表，Agent 与其它服务只读。

    async def workflow_revision_put(
        self,
        *,
        key: str,
        canvas: dict,
        steps: list[dict],
        branch_map: dict | None = None,
        contract_pins: dict | None = None,
        title: str | None = None,
        validator: str | None = None,
        violations: list[Any] | None = None,
        note: str | None = None,
        actor: str | None = None,
    ) -> dict:
        """存一版 workflow（``status='draft'``，version = 该 key 现有最大版本 + 1）。

        与今天草稿用的 config_put 的关键区别：**不覆盖同 key 的旧版**——每存一次多一版，
        历史、对比、回滚都有（config_put 把 key 塞进 version 列，再保存即覆盖，历史丢失）。
        指纹永远由 {key, steps} 现算，不采信调用方传来的 sha。
        """
        payload = json.dumps({"key": key, "steps": steps}, ensure_ascii=False, sort_keys=True)
        sha = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        async with self.pool.acquire() as conn, conn.transaction():
            # 空表没有行可锁，用 advisory lock 把同 key 的取版本串行化，免得撞 unique(key, version)
            await conn.execute("select pg_advisory_xact_lock(hashtext($1))", key)
            row = await conn.fetchrow(
                """insert into workflow_revisions
                     (key, version, status, title, canvas, steps, branch_map, contract_pins,
                      sha256, validator, step_count, violations, note, actor)
                   values($1,
                          (select coalesce(max(version), 0) + 1 from workflow_revisions where key = $1),
                          'draft', $2, $3::jsonb, $4::jsonb, $5::jsonb, $6::jsonb,
                          $7, $8, $9, $10::jsonb, $11, $12)
                   returning id, version, sha256, status""",
                key,
                title,
                json.dumps(canvas or {}, ensure_ascii=False),
                json.dumps(steps or [], ensure_ascii=False),
                json.dumps(branch_map or {}, ensure_ascii=False),
                json.dumps(contract_pins or {}, ensure_ascii=False),
                sha,
                validator,
                len(steps or []),
                json.dumps(violations or [], ensure_ascii=False),
                note,
                actor,
            )
        return dict(row) if row else {}

    async def workflow_publish(
        self,
        *,
        key: str,
        version: int,
        title: str | None = None,
        actor: str | None = None,
    ) -> dict:
        """把某一版设为生效版本（draft → published，旧生效版转 retired），并刷新 workflows 投影行。

        两步同事务（照 config_publish 的口径）：中途崩掉不会留下两个 active。
        切换只决定「此后新建的 case 用哪一版」——进行中的 case 按自己绑定的版本跑完。
        """
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """update workflow_revisions set active=false, status='retired'
                   where key=$1 and active and version <> $2""",
                key,
                version,
            )
            row = await conn.fetchrow(
                """update workflow_revisions
                      set active=true, status='published', published_at=now(), actor=coalesce($3, actor)
                    where key=$1 and version=$2
                    returning id, key, version, sha256, status, active, steps, canvas, branch_map,
                              contract_pins, step_count, title, published_at""",
                key,
                version,
                actor,
            )
            if not row:
                raise LookupError(f"workflow 版本不存在：{key} v{version}")
            await conn.execute(
                """insert into workflows(key, title, enabled, priority, match, steps, source, version,
                                        active_version, canvas, step_count)
                   values($1, coalesce($2, $1), true, 0, '{}'::jsonb, $3::jsonb, 'published', $4, $4, $5::jsonb, $6)
                   on conflict (key) do update set
                     title=coalesce($2, workflows.title),
                     steps=$3::jsonb, source='published', version=$4, active_version=$4,
                     canvas=$5::jsonb, step_count=$6, updated_at=now()""",
                key,
                title or row["title"],
                json.dumps(row["steps"] or [], ensure_ascii=False),
                version,
                json.dumps(row["canvas"] or {}, ensure_ascii=False),
                row["step_count"],
            )
        return dict(row)

    async def workflow_active(self, key: str) -> dict | None:
        """当前生效版本（整份：steps + branch_map + contract_pins）。唯一 workflow 的唯一计划来源。"""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """select id, key, version, sha256, status, title, steps, canvas, branch_map,
                          contract_pins, step_count, validator, published_at
                   from workflow_revisions
                   where key=$1 and active
                   order by published_at desc nulls last limit 1""",
                key,
            )
        return dict(row) if row else None

    async def workflow_deactivate(self, *, key: str, actor: str | None = None) -> int:
        """撤下画布接管：当前 active 版本转 retired（版本保留，可再 activate 回来）。

        返回被撤下的版本号；没有 active 时返回 0。撤下后新任务回落 registry/builtin 链路。
        """
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "update workflow_revisions set active=false, status='retired', "
                "actor=coalesce($2, actor) where key=$1 and active returning version",
                key,
                actor,
            )
            if row:
                await conn.execute(
                    "update workflows set enabled=false, updated_at=now() where key=$1", key
                )
        return int(row["version"]) if row else 0

    async def workflow_revision(self, key: str, version: int) -> dict | None:
        """按版本号取整份快照（排障与回滚用：这条 case 跑的到底是哪一版）。"""
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select * from workflow_revisions where key=$1 and version=$2", key, version
            )
        return dict(row) if row else None

    async def workflow_history(self, key: str | None = None, limit: int = 20) -> list[dict]:
        """版本清单（不带正文，只给大小与时间）；不传 key 则跨 workflow。"""
        sql = """select key, version, status, active, title, sha256, validator, step_count,
                        note, actor, created_at, published_at,
                        octet_length(canvas::text) as canvas_bytes
                 from workflow_revisions"""
        args: list[Any] = []
        if key:
            args.append(key)
            sql += f" where key=${len(args)}"
        args.append(limit)
        sql += f" order by key, version desc limit ${len(args)}"
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(sql, *args)
        return [dict(r) for r in rows]

    # ---------- scans ----------

    async def scan_open(self, scan_id: str, run_id: str, scenario: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                "insert into scans(scan_id, run_id, scenario, started_at) values($1,$2,$3,now()) "
                "on conflict (scan_id) do nothing",
                scan_id,
                run_id,
                scenario,
            )

    async def scan_close(
        self,
        scan_id: str,
        status: str,
        counts: dict,
        error: dict | None,
        dispatch_task_ids: list[str] | None = None,
    ) -> None:
        """收口一次巡检。dispatch_task_ids 是这一批下发的触发 id（task_<ts32>_<rand16>）：
        它们不占 tasks 行，唯一落库位置就是 scans.dispatch_task_ids，反查靠它。"""
        sql = "update scans set finished_at=now(), status=$2, counts=$3::jsonb, error=$4::jsonb"
        args: list = [scan_id, status, json.dumps(counts, ensure_ascii=False),
                       json.dumps(error, ensure_ascii=False) if error else None]
        if dispatch_task_ids is not None:
            args.append(json.dumps(list(dispatch_task_ids), ensure_ascii=False))
            sql += f", dispatch_task_ids=${len(args)}::jsonb"
        sql += " where scan_id=$1"
        async with self.pool.acquire() as conn:
            await conn.execute(sql, *args)

    async def list_scans(self, limit: int = 30) -> list[dict]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("select * from scans order by started_at desc limit $1", limit)
        return [dict(r) for r in rows]

    # ---------- 巡检计划 / 巡检台账 ----------
    async def inspection_plan_upsert(
        self,
        *,
        plan_id: str,
        name: str,
        pipelines: list[dict],
        strategy: str,
        params: dict,
        lookback: str,
        scenario: str | None,
        enabled: bool,
        next_run_at,
    ) -> dict:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """insert into inspection_plans(plan_id, name, pipelines, strategy, params, lookback,
                                                scenario, enabled, next_run_at)
                   values($1,$2,$3::jsonb,$4,$5::jsonb,$6,$7,$8,$9)
                   on conflict (plan_id) do update set
                     name=$2, pipelines=$3::jsonb, strategy=$4, params=$5::jsonb, lookback=$6,
                     scenario=$7, enabled=$8, next_run_at=$9, updated_at=now()
                   returning *""",
                plan_id,
                name,
                json.dumps(pipelines, ensure_ascii=False),
                strategy,
                json.dumps(params, ensure_ascii=False),
                lookback,
                scenario,
                enabled,
                next_run_at,
            )
        return dict(row)

    async def inspection_plan_update(self, plan_id: str, **fields) -> dict | None:
        """只改传进来的字段（next_run_at=None 就是「以后不再自动跑」）。"""
        cols, args = [], []
        for i, (k, v) in enumerate(fields.items(), start=1):
            if k not in PLAN_UPDATE_COLS:
                raise ValueError(f"巡检计划没有这个字段: {k}")
            cols.append(PLAN_UPDATE_COLS[k].replace("$", f"${i}"))
            args.append(
                json.dumps(v, ensure_ascii=False)
                if k in ("pipelines", "params", "last_error", "watch_state")
                else v
            )
        if not cols:
            return await self.inspection_plan_get(plan_id)
        args.append(plan_id)
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                f"update inspection_plans set {', '.join(cols)}, updated_at=now() "
                f"where plan_id=${len(args)} returning *",
                *args,
            )
        return dict(row) if row else None

    async def inspection_plan_get(self, plan_id: str) -> dict | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("select * from inspection_plans where plan_id=$1", plan_id)
        return dict(row) if row else None

    async def list_inspection_plans(self, limit: int = 50) -> list[dict]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "select * from inspection_plans order by enabled desc, next_run_at nulls last, created_at desc "
                "limit $1",
                limit,
            )
        return [dict(r) for r in rows]

    async def delete_inspection_plan(self, plan_id: str) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute("delete from inspection_plans where plan_id=$1", plan_id)
        return res.endswith("1")

    async def due_inspection_plans(self, limit: int = 10) -> list[dict]:
        """到期判定用数据库的 now()：编排层与库同一时钟，不靠应用进程自己算差。"""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "select * from inspection_plans where enabled and next_run_at is not null "
                "and next_run_at <= now() order by next_run_at limit $1",
                limit,
            )
        return [dict(r) for r in rows]

    async def inspection_exec_open(
        self,
        *,
        exec_id: str,
        plan_id: str,
        scan_id: str | None,
        fire_reason: str,
        pipelines: list[dict],
        watched: bool = False,
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                "insert into inspection_execs(exec_id, plan_id, scan_id, fire_reason, pipelines, watched) "
                "values($1,$2,$3,$4,$5::jsonb,$6) on conflict (exec_id) do nothing",
                exec_id,
                plan_id,
                scan_id,
                fire_reason,
                json.dumps(pipelines, ensure_ascii=False),
                watched,
            )

    async def inspection_exec_close(
        self, exec_id: str, status: str, counts: dict, error: dict | None
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                "update inspection_execs set status=$2, counts=$3::jsonb, error=$4::jsonb, finished_at=now() "
                "where exec_id=$1",
                exec_id,
                status,
                json.dumps(counts, ensure_ascii=False),
                json.dumps(error, ensure_ascii=False) if error else None,
            )

    async def list_inspection_execs(
        self, plan_id: str | None = None, limit: int = 20
    ) -> list[dict]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "select * from inspection_execs where $1::text is null or plan_id=$1 "
                "order by started_at desc limit $2",
                plan_id,
                limit,
            )
        return [dict(r) for r in rows]

    # ---------- Jenkins 环境（见 migrations/005_jenkins_envs.sql） ----------
    async def jenkins_env_upsert(
        self, *, env_id: str, name: str, base_url: str, username: str, token: str
    ) -> dict:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """insert into jenkins_envs(env_id, name, base_url, username, token)
                   values($1,$2,$3,$4,$5)
                   on conflict (env_id) do update set
                     name=$2, base_url=$3, username=$4, token=$5, updated_at=now()
                   returning *""",
                env_id,
                name,
                base_url,
                username,
                token,
            )
        return dict(row)

    async def list_jenkins_envs(self) -> list[dict]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("select * from jenkins_envs order by created_at")
        return [dict(r) for r in rows]

    async def jenkins_env_get(self, env_id: str) -> dict | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("select * from jenkins_envs where env_id=$1", env_id)
        return dict(row) if row else None

    async def jenkins_env_find_by_name(self, name: str) -> dict | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("select * from jenkins_envs where name=$1", name)
        return dict(row) if row else None

    async def jenkins_env_update(self, env_id: str, **fields) -> dict | None:
        """白名单字段更新；token 传 None 表示不变更（编辑时留空即保留原值）。"""
        allowed = {"name", "base_url", "username", "token"}
        cols, args = [], []
        for i, (k, v) in enumerate(fields.items(), start=1):
            if k not in allowed:
                raise ValueError(f"Jenkins 环境没有这个字段: {k}")
            if k == "token" and v is None:
                continue  # 留空 = 不改 token
            cols.append(f"{k}=${i}")
            args.append(v)
        if not cols:
            return await self.jenkins_env_get(env_id)
        args.append(env_id)
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                f"update jenkins_envs set {', '.join(cols)}, updated_at=now() "
                f"where env_id=${len(args)} returning *",
                *args,
            )
        return dict(row) if row else None

    async def jenkins_env_delete(self, env_id: str) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute("delete from jenkins_envs where env_id=$1", env_id)
        return res.endswith("1")

    async def jenkins_env_referenced(self, env_id: str) -> list[str]:
        """返回 pipelines 数组里引用了该环境的巡检计划 id（旧字符串元素 ->> 得 NULL，天然跳过）。"""
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """select p.plan_id from inspection_plans p,
                          jsonb_array_elements(p.pipelines) as e
                   where jsonb_typeof(p.pipelines) = 'array' and e->>'env_id' = $1""",
                env_id,
            )
        return [r["plan_id"] for r in rows]

    # ---------- 工单 / 复核 / 日报 ----------
    async def save_ticket(self, *, task_id: str, backend: str, output: dict) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into tickets(task_id, backend, external_key, url, ticket_status, duplicate_of,
                                       ticket_priority, assignee_team, payload)
                   values($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb)
                   on conflict (task_id, backend) do update set external_key=$3, url=$4,
                     ticket_status=$5, duplicate_of=$6, ticket_priority=$7, assignee_team=$8,
                     payload=$9::jsonb, created_at=now()""",
                task_id,
                backend,
                output.get("external_key"),
                output.get("url"),
                output.get("ticket_status"),
                output.get("duplicate_of"),
                output.get("priority") or output.get("ticket_priority"),
                output.get("assignee_team"),
                json.dumps(output, ensure_ascii=False),
            )

    async def save_review(
        self, *, task_id: str, output: dict, loop_seq: int, gate: str | None = None
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into reviews(task_id, gate, verdict, reason_code, requested_info,
                                       checks, quality, loop_seq)
                   values($1,$2,$3,$4,$5::jsonb,$6::jsonb,$7::jsonb,$8)
                   on conflict (task_id, coalesce(gate, ''), loop_seq) do nothing""",
                task_id,
                gate or output.get("gate"),
                output.get("verdict"),
                output.get("reason_code"),
                json.dumps(output.get("requested_info", []), ensure_ascii=False),
                json.dumps(output.get("checks", []), ensure_ascii=False),
                json.dumps(output.get("quality_scores", {}), ensure_ascii=False),
                loop_seq,
            )

    # ---------- 4a 修复 / 5a·4b 复现 / 5b·6c 回归 / 知识库回写 ----------
    async def save_remediation(self, *, task_id: str, output: dict) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into remediations(task_id, change_type, target, fixed, work_item_key,
                                            risk, diff_summary, payload)
                   values($1,$2,$3,$4,$5,$6,$7,$8::jsonb)
                   on conflict (task_id) do update set change_type=$2, target=$3, fixed=$4,
                     work_item_key=$5, risk=$6, diff_summary=$7, payload=$8::jsonb,
                     created_at=now()""",
                task_id,
                output.get("change_type"),
                output.get("target"),
                bool(output.get("fixed")),
                output.get("work_item_key"),
                output.get("risk"),
                output.get("diff_summary"),
                json.dumps(output, ensure_ascii=False),
            )

    async def save_verification(self, *, task_id: str, output: dict) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into verifications(task_id, mode, reproducible, fix_verified, attempts, payload)
                   values($1,$2,$3,$4,$5,$6::jsonb)
                   on conflict (task_id, mode) do update set reproducible=$3, fix_verified=$4,
                     attempts=$5, payload=$6::jsonb, created_at=now()""",
                task_id,
                output.get("mode") or "evidence",
                output.get("reproducible"),
                output.get("fix_verified"),
                int(output.get("attempts") or 0),
                json.dumps(output, ensure_ascii=False),
            )

    async def save_regression(self, *, task_id: str, output: dict) -> None:
        patch = output.get("guilty_patch") or {}
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into regressions(task_id, mode, is_regression, guilty_commit, guilty_pr,
                                           confidence, payload)
                   values($1,$2,$3,$4,$5,$6,$7::jsonb)
                   on conflict (task_id, mode) do update set is_regression=$3, guilty_commit=$4,
                     guilty_pr=$5, confidence=$6, payload=$7::jsonb, created_at=now()""",
                task_id,
                output.get("mode") or "check",
                output.get("is_regression"),
                patch.get("commit"),
                patch.get("pr"),
                patch.get("confidence"),
                json.dumps(output, ensure_ascii=False),
            )

    async def kb_write(self, entry: dict) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into kb_entries(kind, component, signature, summary, task_id)
                   values($1,$2,$3,$4,$5)""",
                entry.get("kind") or "failure",
                entry.get("component") or "unknown",
                entry.get("signature"),
                str(entry.get("summary") or "")[:500],
                entry.get("task_id"),
            )

    async def kb_search(
        self, *, component: str | None = None, signature: str | None = None, limit: int = 5
    ) -> list[dict]:
        family = (signature or "").split(":")[0]
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """select * from kb_entries
                   where ($1::text is null or component=$1)
                      or ($2::text is not null and signature like $2 || '%')
                   order by id desc limit $3""",
                component,
                family or None,
                limit,
            )
        return [dict(r) for r in rows]

    async def save_daily_report(
        self, *, day: str, report_md: str, metrics: dict, tasks: list[dict]
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """insert into daily_reports(day, report_md, metrics, tasks, published_at)
                   values($1::date,$2,$3::jsonb,$4::jsonb,now())
                   on conflict (day) do update set report_md=$2, metrics=$3::jsonb,
                     tasks=$4::jsonb, published_at=now()""",
                _as_date(day),
                report_md,
                json.dumps(metrics, ensure_ascii=False),
                json.dumps(tasks, ensure_ascii=False),
            )

    async def get_daily_report(self, day: str) -> dict | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "select * from daily_reports where day=$1::date", _as_date(day)
            )
        return dict(row) if row else None

    async def daily_metrics(self, day: str) -> dict[str, Any]:
        # 统计窗口 = [REPORT_TZ 下的 day 00:00, 次日 00:00)：不能用 created_at::date，
        # 那是服务器（UTC）的日界，与报表日的时区不一致时会把整段数据算漏。
        from .dates import day_range

        start, end = day_range(day)
        async with self.pool.acquire() as conn:
            tasks = await conn.fetch(
                "select signal, status, plan_source, signature from tasks "
                "where created_at >= $1 and created_at < $2",
                start,
                end,
            )
            rcas = await conn.fetch(
                """select output->>'rca' as rca from stage_runs
                   where stage='triage' and status='done'
                     and started_at >= $1 and started_at < $2""",
                start,
                end,
            )
            tats = await conn.fetch(
                """select extract(epoch from (max(finished_at)-min(started_at)))*1000 as ms
                   from stage_runs where task_id in
                     (select task_id from tasks where created_at >= $1 and created_at < $2)
                   group by task_id having count(*)>1""",
                start,
                end,
            )
            scans = await conn.fetch(
                "select counts from scans where started_at >= $1 and started_at < $2", start, end
            )
        from collections import Counter

        return {
            "tasks_total": len(tasks),
            "errors": sum(1 for c in tasks if c["signal"] == "error"),
            "observed_only": sum(1 for c in tasks if c["signal"] == "none"),
            "status_distribution": dict(Counter(c["status"] for c in tasks)),
            "plan_source_distribution": dict(Counter(c["plan_source"] for c in tasks)),
            "rca_distribution": dict(Counter(r["rca"] for r in rcas if r["rca"])),
            "suppressed": sum(
                (json.loads(s["counts"]) if isinstance(s["counts"], str) else s["counts"]).get(
                    "suppressed", 0
                )
                for s in scans
            ),
            "scans": len(scans),
            "tat_ms_avg": int(sum(r["ms"] for r in tats) / len(tats)) if tats else 0,
        }
