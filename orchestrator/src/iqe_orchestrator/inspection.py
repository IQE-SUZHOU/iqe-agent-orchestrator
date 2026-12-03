"""巡检计划：自定义要巡检哪些 Jenkins pipeline、按什么策略巡检，到点把任务下发给 Monitor。

一条计划 = 一组 pipeline + 一种策略 + 参数。策略只有五种，口径写死在这里：

| 策略 | params | 语义 | 跑完之后 |
|---|---|---|---|
| `once` | — | 创建/更新后立刻巡检一轮 | `next_run_at = null`（不再自动跑） |
| `at` | `{"at": "2026-12-02T09:00"}` | 指定时刻巡检一轮 | `next_run_at = null` |
| `interval` | `{"interval_s": 3600}` | 创建即跑第一轮，之后每隔 N 秒一轮 | `next_run_at = 本轮时刻 + N` |
| `daily` | `{"daily_at": "09:30"}` | 每天 HH:MM 一轮 | 下一个 HH:MM |
| `cron` | `{"cron": "30 9 * * 1-5"}` | 标准 5 段 cron（分 时 日 月 周） | 下一个匹配分钟 |

`daily` / `cron` 的时刻按 `params.tz`（IANA 名）判定，缺省用 `REPORT_TZ`；算出来的
`next_run_at` 落库，编排层重启后仍然按它跑，不靠进程自己数秒。

到点做的事只有一件：把 `{mode:"scan", input:{scan_id, task_id, pipeline, …}}` 这条 JSON 命令
按绑定键 `ci.cmd.monitor.scan` 发到 Monitor 的 scan mode 队列 `q.agent.monitor.scan`
（见 dispatch.BusGateway.dispatch；一 mode 一队列，Monitor 的四个进程各收各的）；
**计划的每条 pipeline 拆一个 task、各发一条命令**（见 scan.ScanRunner.run_scan 拆分链路）。
巡检这一轮的取数由 Monitor 侧执行：计划指定的 pipeline 视为 Jenkins 巡检意图（source=jenkins），
真取数读不到就整轮 blocked —— 宁可不交，也不拿夹具冒充 Jenkins 真值。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.dates import tz as report_tz
from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.common.logs import counters, log_with

from .scan import ScanRunner

log = logging.getLogger("orchestrator.inspection")

STRATEGIES = ("once", "at", "interval", "daily", "cron")
MAX_PIPELINES = 20
# 回看窗口上限：一周。用秒表达，别再用字符串比大小（"8d" 和 "168h" 比不出关系）。
MAX_LOOKBACK_S = 168 * 3600
_LOOKBACK_UNIT_S = {"s": 1, "m": 60, "h": 3600, "d": 86400}
MIN_INTERVAL_S = 30
MAX_INTERVAL_S = 30 * 24 * 3600
OVERLAP_GRACE_S = 120  # 上一轮还没回来时，把下次时刻往后推这么多秒，不去排队堆事件
CRON_HORIZON_DAYS = 400  # cron 最多往后找这么远（覆盖「每年 1 月 1 日」这种）

# 每种策略只接受自己那几个参数：给 once 传 cron 会被静默忽略，那种「存下来了但不生效」
# 是最难查的坑，所以在入口就挡住。
_PARAMS_BY_STRATEGY = {
    "once": set(),
    "at": {"at", "tz"},
    "interval": {"interval_s"},
    "daily": {"daily_at", "tz"},
    "cron": {"cron", "tz"},
}

_LOOKBACK_RE = re.compile(r"^(\d{1,4})([smhd])$")
_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _pipeline_label(item: object) -> str:
    """jobs_filter 用的展示名：字符串原样，对象取 name/url 第一个非空。"""
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return str(item.get("name") or item.get("url") or item.get("pipeline") or "")
    return str(item or "")

class StrategyError(ValueError):
    """计划本身不合法（API 层直接 422，不落库）。"""


# ────────────────────────── 策略：算下次时刻 ──────────────────────────


def _plan_tz(params: dict) -> ZoneInfo:
    name = (params or {}).get("tz") or ""
    if not name:
        return report_tz()
    try:
        return ZoneInfo(str(name))
    except Exception as exc:
        raise StrategyError(f"params.tz 不是可用的时区名：{name}（{exc}）") from exc


def _aware(dt: datetime, zone: ZoneInfo) -> datetime:
    """没带偏移的时间串按计划的时区解释；带了就照它。"""
    return dt if dt.tzinfo else dt.replace(tzinfo=zone)


def parse_at(value: object, zone: ZoneInfo) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise StrategyError('策略 at 需要 params.at，例如 {"at": "2026-12-02T09:00"}')
    raw = value.strip().replace(" ", "T")
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise StrategyError(f"params.at 不是 ISO8601 时刻：{value}") from exc
    return _aware(dt, zone)


def _cron_fields(expr: str) -> tuple[set[int], set[int], set[int], set[int], set[int]]:
    parts = str(expr or "").split()
    if len(parts) != 5:
        raise StrategyError(f"cron 需要 5 段（分 时 日 月 周），收到 {len(parts)} 段：{expr!r}")
    return (
        _cron_field(parts[0], 0, 59, "分"),
        _cron_field(parts[1], 0, 23, "时"),
        _cron_field(parts[2], 1, 31, "日"),
        _cron_field(parts[3], 1, 12, "月"),
        _cron_dow(parts[4]),
    )


def _cron_dow(raw: str) -> set[int]:
    """cron 的周：0 与 7 都是周日；1=周一 … 6=周六。返回归一到 0-6 的集合。"""
    out = {v % 7 for v in _cron_field(raw, 0, 7, "周")}
    return out


def _cron_field(raw: str, lo: int, hi: int, name: str) -> set[int]:
    vals: set[int] = set()
    for part in str(raw).split(","):
        part = part.strip()
        if not part:
            raise StrategyError(f"cron 的「{name}」段有空项")
        step = 1
        if "/" in part:
            base, _, step_raw = part.partition("/")
            if not step_raw.isdigit() or int(step_raw) < 1:
                raise StrategyError(f"cron 的「{name}」段步进不合法：{part}")
            step, part = int(step_raw), base.strip()
        if part == "*":
            start, end = lo, hi
        elif "-" in part:
            a, _, b = part.partition("-")
            if not (a.isdigit() and b.isdigit()):
                raise StrategyError(f"cron 的「{name}」段范围不合法：{part}")
            start, end = int(a), int(b)
        elif part.isdigit():
            start = end = int(part)
            if step > 1:
                start, end = lo, hi  # 「5/10」按「范围内每 10 个」处理，与 cron 惯用语一致
        else:
            raise StrategyError(f"cron 的「{name}」段看不懂：{part}")
        if start < lo or end > hi:
            raise StrategyError(f"cron 的「{name}」段越界：{part}（允许 {lo}-{hi}）")
        if start > end:
            raise StrategyError(f"cron 的「{name}」段起点大于终点：{part}")
        vals.update(range(start, end + 1, step))
    if not vals:
        raise StrategyError(f"cron 的「{name}」段没有匹配任何值")
    return vals


def next_run_at(strategy: str, params: dict, *, after: datetime) -> datetime | None:
    """算出 after 之后的下一次巡检时刻；None = 这条计划不会再自动跑。"""
    zone = _plan_tz(params)
    now_local = after.astimezone(zone)

    if strategy == "once":
        return after

    if strategy == "at":
        at = parse_at((params or {}).get("at"), zone)
        return at.astimezone(zone)

    if strategy == "interval":
        raw = (params or {}).get("interval_s")
        if not isinstance(raw, (int, float)) or isinstance(raw, bool):
            raise StrategyError("策略 interval 需要 params.interval_s（秒，整数）")
        step = int(raw)
        if step < MIN_INTERVAL_S or step > MAX_INTERVAL_S:
            raise StrategyError(f"interval_s 要在 {MIN_INTERVAL_S} 到 {MAX_INTERVAL_S} 秒之间")
        return after + timedelta(seconds=step)

    if strategy == "daily":
        raw = (params or {}).get("daily_at") or ""
        m = _HHMM_RE.match(str(raw).strip())
        if not m:
            raise StrategyError(f'策略 daily 需要 params.daily_at="HH:MM"，收到 {raw!r}')
        hh, mm = int(m.group(1)), int(m.group(2))
        nxt = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now_local:
            nxt += timedelta(days=1)
        return nxt

    if strategy == "cron":
        minutes, hours, doms, months, dows = _cron_fields(str((params or {}).get("cron") or ""))
        dom_fixed = len(doms) != 31
        dow_fixed = len(dows) != 7
        start = (now_local + timedelta(minutes=1)).replace(second=0, microsecond=0)
        for offset in range(CRON_HORIZON_DAYS):
            day = (start + timedelta(days=offset)).date()
            if day.month not in months:
                continue
            dom_ok = day.day in doms
            dow_ok = ((day.weekday() + 1) % 7) in dows  # Python 周一=0 → cron 周一=1
            if dom_fixed and dow_fixed:
                if not (dom_ok or dow_ok):  # 标准 cron：日和周都限定时，二者满足其一即可
                    continue
            elif (dom_fixed and not dom_ok) or (dow_fixed and not dow_ok):
                continue
            for hh in sorted(hours):
                for mm in sorted(minutes):
                    cand = datetime(day.year, day.month, day.day, hh, mm, tzinfo=zone)
                    if cand > now_local:
                        return cand
        raise StrategyError(
            f"cron {params.get('cron')!r} 在 {CRON_HORIZON_DAYS} 天内没有匹配的时刻"
        )

    raise StrategyError(f"不认识的策略 {strategy!r}（可用：{' / '.join(STRATEGIES)}）")


# ────────────────────────── 计划校验 ──────────────────────────


def normalize_plan(
    *,
    name: object,
    pipelines: object,
    strategy: object,
    params: object,
    lookback: object,
    scenario: object,
    enabled: object,
) -> dict:
    """把外部输入收敛成能落库的形状；不合法就 StrategyError（API 层翻成 422）。"""
    title = str(name or "").strip()
    if not title or len(title) > 80:
        raise StrategyError("计划名不能为空，且不超过 80 字")

    if not isinstance(pipelines, list) or not pipelines:
        raise StrategyError("必须至少选一条 Jenkins pipeline（巡检要有明确对象）")
    cleaned: list = []
    for item in pipelines:
        if isinstance(item, dict):
            # 三层新形状 {env_id?, name, url?}：原样收敛落库，下发时按 env_id 现查凭据
            job = str(item.get("name") or "").strip()
            if not job:
                continue
            if len(job) > 128 or "\n" in job:
                raise StrategyError(f"pipeline 名不合法（1-128 字、不能换行）：{job[:40]!r}")
            url = str(item.get("url") or "").strip()
            if len(url) > 512:
                raise StrategyError(f"pipeline url 过长（≤512）：{url[:60]!r}")
            env_id = str(item.get("env_id") or "").strip()
            entry: dict = {"name": job, "url": url or None}
            if env_id:
                entry["env_id"] = env_id
            if entry not in cleaned:
                cleaned.append(entry)
            continue
        job = str(item or "").strip()
        if not job:
            continue
        if len(job) > 128 or "\n" in job:
            raise StrategyError(f"pipeline 名不合法（1-128 字、不能换行）：{job[:40]!r}")
        if job not in cleaned:
            cleaned.append(job)
    if not cleaned:
        raise StrategyError("pipeline 列表去掉空白以后是空的")
    if len(cleaned) > MAX_PIPELINES:
        raise StrategyError(f"一条计划最多 {MAX_PIPELINES} 个 pipeline（Monitor 契约上限）")

    if strategy not in STRATEGIES:
        raise StrategyError(f"不认识的策略 {strategy!r}（可用：{' / '.join(STRATEGIES)}）")

    # params 可以整体不传（once 就没有参数；Pydantic 那边也声明成 dict|None），
    # 但传了就必须是对象——字符串/数组要挡住，否则 set(raw_params) 会拿到字符或下标。
    if params is None:
        raw_params: dict = {}
    elif isinstance(params, dict):
        raw_params = dict(params)
    else:
        raise StrategyError("params 必须是对象，或者不传")
    allowed = _PARAMS_BY_STRATEGY[str(strategy)]
    extra = sorted(set(raw_params) - allowed)
    if extra:
        raise StrategyError(
            f"策略 {strategy} 不接受 params 里的 {extra}（可用：{sorted(allowed) or '无'}）"
        )
    if strategy == "interval" and "interval_s" not in raw_params:
        raise StrategyError("策略 interval 必须给 params.interval_s")
    if strategy == "daily" and "daily_at" not in raw_params:
        raise StrategyError("策略 daily 必须给 params.daily_at")
    if strategy == "cron" and "cron" not in raw_params:
        raise StrategyError("策略 cron 必须给 params.cron")
    if strategy in ("daily", "cron", "at") and "tz" not in raw_params:
        # 时刻按哪个时区判定必须说清楚：UI 会把用户本地时区写进来，纯 API 调用缺省用 REPORT_TZ。
        raw_params["tz"] = cfg.report_tz

    look = str(lookback or "24h").strip()
    m = _LOOKBACK_RE.match(look)
    if not m:
        raise StrategyError(f"lookback 形如 15m / 1h / 6h / 24h / 168h，收到 {look!r}")
    # 上限统一换算成秒再比：原来只判 "N h" 的数值，"8d"（192h）漏过去，
    # 而字符串恰好等于 "168h" 的合法上限反倒被 `== MAX_LOOKBACK` 挡了。
    secs = int(m.group(1)) * _LOOKBACK_UNIT_S[m.group(2)]
    if secs > MAX_LOOKBACK_S:
        raise StrategyError(
            f"lookback 最多 {MAX_LOOKBACK_S // 3600}h（一周），收到 {look}，再长请先改成按天巡检"
        )

    scen = str(scenario).strip() if scenario else None
    if scen and (len(scen) > 40 or not re.fullmatch(r"[A-Za-z0-9_.-]+", scen)):
        raise StrategyError(f"scenario 只允许字母数字 . _ -，收到 {scen!r}")

    return {
        "name": title,
        "pipelines": cleaned,
        "strategy": str(strategy),
        "params": raw_params,
        "lookback": look,
        "scenario": scen,
        "enabled": bool(True if enabled is None else enabled),
    }


# ────────────────────────── 执行：到点把 JSON 推给 Monitor ──────────────────────────


class InspectionRunner:
    """计划的读写 + 到点触发。触发本身不自己判断 CI 好坏，只把任务下发给 Monitor。"""

    def __init__(self, db, scan: ScanRunner):
        self.db = db
        self.scan = scan
        self._inflight: set[str] = set()

    # ---- CRUD ----
    async def create_plan(self, *, plan_id: str | None = None, **raw) -> dict:
        plan = normalize_plan(**raw)
        now = datetime.now(report_tz())
        nxt = self._schedule(plan, now)
        return await self.db.inspection_plan_upsert(
            plan_id=plan_id or ulid(),
            name=plan["name"],
            pipelines=plan["pipelines"],
            strategy=plan["strategy"],
            params=plan["params"],
            lookback=plan["lookback"],
            scenario=plan["scenario"],
            enabled=plan["enabled"],
            next_run_at=nxt,
        )

    async def update_plan(self, plan_id: str, **raw) -> dict | None:
        old = await self.db.inspection_plan_get(plan_id)
        if old is None:
            return None
        merged = {
            "name": raw.get("name", old["name"]),
            "pipelines": raw.get("pipelines", old.get("pipelines")),
            "strategy": raw.get("strategy", old["strategy"]),
            "params": raw.get("params", old.get("params")),
            "lookback": raw.get("lookback", old["lookback"]),
            "scenario": raw.get("scenario", old.get("scenario")),
            "enabled": raw.get("enabled", old["enabled"]),
        }
        plan = normalize_plan(**merged)
        changed_schedule = (
            plan["strategy"] != old["strategy"]
            or plan["params"] != (old.get("params") or {})
            or plan["enabled"] != old["enabled"]
        )
        fields = dict(plan)
        if changed_schedule:
            # 策略一改就重新排期：否则「每 1 小时」改成「每天 09:30」以后，
            # 旧的 next_run_at 还会照老策略把这一轮触发掉。
            fields["next_run_at"] = self._schedule(plan, datetime.now(report_tz()))
        return await self.db.inspection_plan_update(plan_id, **fields)

    def _schedule(self, plan: dict, now: datetime) -> datetime | None:
        """排下次时刻；`at` 给了过去的时刻直接挡回来，不然它会「创建成功、下一 tick 立刻跑」。"""
        if not plan["enabled"]:
            return None
        nxt = next_run_at(plan["strategy"], plan["params"], after=now)
        if plan["strategy"] == "at" and (nxt is None or nxt <= now):
            raise StrategyError(
                f"指定时刻 {plan['params'].get('at')} 已经过去或无法解析，请选一个未来时刻"
                f"（要立刻巡检就用策略 once）"
            )
        return nxt

    async def list_plans(self, limit: int = 50) -> list[dict]:
        return await self.db.list_inspection_plans(limit)

    async def get_plan(self, plan_id: str) -> dict | None:
        return await self.db.inspection_plan_get(plan_id)

    async def delete_plan(self, plan_id: str) -> bool:
        return await self.db.delete_inspection_plan(plan_id)

    # ---- 触发 ----
    async def run_plan(
        self,
        plan: dict,
        *,
        fire_reason: str = "schedule",
        wait: bool = False,
        reschedule: bool = True,
    ) -> dict:
        """把这一轮巡检以 JSON 命令下发给 Monitor，并记台账；返回台账 + 本轮扫描结果。

        `reschedule=False` 用于「立即执行」按钮：跑是跑了，但不因此挪动计划自己的下次时刻。
        """
        plan_id = plan["plan_id"]
        pipelines = list(plan.get("pipelines") or [])
        exec_id, scan_id = ulid(), ulid()
        strategy, params = plan["strategy"], (plan.get("params") or {})
        await self.db.inspection_exec_open(
            exec_id=exec_id,
            plan_id=plan_id,
            scan_id=scan_id,
            fire_reason=fire_reason,
            pipelines=pipelines,
        )
        self._inflight.add(plan_id)
        try:
            res = await self.scan.run_scan(
                scan_id=scan_id,
                scenario=plan.get("scenario") or None,
                lookback=plan.get("lookback") or "24h",
                jobs_filter=[_pipeline_label(p) for p in pipelines],
                # 计划的 pipeline 原样透传（字符串或 {env_id,name,url} 对象均可）：
                # 逐 pipeline 一个 task，并视为 Jenkins 巡检意图；URL/env_id 的归一化在 scan 侧
                pipelines=list(pipelines),
                wait_cases=wait,
                inspection={
                    "plan_id": plan_id,
                    "plan_name": plan["name"],
                    "strategy": strategy,
                    "params": params,
                    "exec_id": exec_id,
                    "fire_reason": fire_reason,
                },
            )
        finally:
            self._inflight.discard(plan_id)

        status = res.get("status") or "done"
        counts = dict(res.get("counts") or {})
        counts["plan_id"] = (
            plan_id  # pipeline 数量另有一列（inspection_execs.pipelines），不塞进 counts
        )
        await self.db.inspection_exec_close(exec_id, status, counts, res.get("error"))
        await self._advance(
            plan, scan_id=scan_id, status=status, error=res.get("error"), reschedule=reschedule
        )
        counters.inc("ci_inspection_total", plan=plan_id, status=status)
        fields: dict = {
            "plan_id": plan_id,
            "plan_name": plan["name"],
            "strategy": strategy,
            "fire_reason": fire_reason,
            "pipeline_count": len(pipelines),
            "scan_id": scan_id,
            "status": status,
        }
        # Monitor 的计数直接进日志字段；同名的一律让位给上面那份，别让 log_with 撞关键字
        fields.update({k: v for k, v in counts.items() if isinstance(v, int) and k not in fields})
        log_with(log, "info" if status == "done" else "warn", "inspection_fired", **fields)
        return {
            "exec_id": exec_id,
            "scan_id": scan_id,
            "status": status,
            "counts": counts,
            "error": res.get("error"),
        }

    async def _advance(
        self, plan: dict, *, scan_id: str, status: str, error: dict | None, reschedule: bool = True
    ) -> None:
        """跑完以后排下一次。once/at 排空（不再自动跑），循环类照策略往后推；人工触发不排。"""
        strategy, params = plan["strategy"], (plan.get("params") or {})
        now = datetime.now(report_tz())
        nxt: datetime | None = None
        if not reschedule:
            fields: dict = {
                "last_run_at": now,
                "last_scan_id": scan_id,
                "last_error": error,
                "run_count": int(plan.get("run_count") or 0) + 1,
            }
            await self.db.inspection_plan_update(plan["plan_id"], **fields)
            return
        if plan.get("enabled") and strategy not in ("once", "at"):
            try:
                nxt = next_run_at(strategy, params, after=now)
            except StrategyError as exc:
                log_with(
                    log,
                    "error",
                    "inspection_reschedule_failed",
                    plan_id=plan["plan_id"],
                    err=str(exc)[:200],
                )
        await self.db.inspection_plan_update(
            plan["plan_id"],
            next_run_at=nxt,
            last_run_at=now,
            last_scan_id=scan_id,
            last_error=error,
            run_count=int(plan.get("run_count") or 0) + 1,
        )

    async def tick(self, limit: int = 5) -> int:
        """调度器每轮调用：把到点的计划各下发一次，返回触发了几条。"""
        due = await self.db.due_inspection_plans(limit=limit)
        fired = 0
        for plan in due:
            if plan["plan_id"] in self._inflight:
                # 上一轮还没回来：往后推一点，别让这条计划每个 tick 都堆在到期队列里
                await self.db.inspection_plan_update(
                    plan["plan_id"],
                    next_run_at=datetime.now(report_tz()) + timedelta(seconds=OVERLAP_GRACE_S),
                )
                log_with(log, "warn", "inspection_skipped_overlap", plan_id=plan["plan_id"])
                continue
            fired += 1
            await self.run_plan(plan, fire_reason="schedule")
        return fired
